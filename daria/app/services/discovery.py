import asyncio
import os
import asyncpg
import logging
import json
from datetime import datetime
from typing import Optional
from app.core.db import get_neo4j_driver, get_clickhouse_client

logger = logging.getLogger(__name__)

from app.transport import CliSnmpTransport, SnmpCredentials
from app.collectors import collect_interfaces, collect_neighbors, collect_serial, collect_firmware
from app.collectors.config import build_ssh_transport, collect_config
from app.vendors import VENDOR_DISPLAY, get_profile, resolve_vendor

DEVICE_QUERY = (
    'SELECT id, name, host, device_type, snmp_version, "group", '
    'snmp_community, snmp_v3_user, snmp_v3_auth_protocol, snmp_v3_auth_password, '
    'snmp_v3_priv_protocol, snmp_v3_priv_password FROM devices'
)


class DiscoveryEngine:
    def __init__(self):
        self.ssh_semaphore = asyncio.Semaphore(int(os.getenv("DARIA_SSH_CONCURRENCY", "50")))
        self.device_semaphore = asyncio.Semaphore(int(os.getenv("DARIA_DEVICE_CONCURRENCY", "20")))
        self.tasks = {}

    def clean_value(self, value):
        if not value:
            return ""
        value = value.strip()
        if value.startswith('"') and value.endswith('"'):
            value = value[1:-1]
        if value.startswith("'") and value.endswith("'"):
            value = value[1:-1]
        value = value.replace('\\"', '"')
        return value

    async def _collect_with_budget(self, device, budget: float = 180.0):
        async with self.device_semaphore:
            try:
                errors = await asyncio.wait_for(self._collect_device_data(device), timeout=budget)
                return device["name"], device["host"], errors or {}
            except asyncio.TimeoutError:
                logger.error(f"Collection budget {budget}s exceeded for {device['name']} ({device['host']})")
                return device["name"], device["host"], {"collection": f"превышен бюджет сбора {budget} с"}
            except Exception as e:
                logger.error(f"Failed to collect {device['name']}: {e}")
                return device["name"], device["host"], {"collection": str(e)}

    async def collect_all_devices(self):
        """Сбор данных по всем устройствам из PostgreSQL"""
        conn = await asyncpg.connect(
            host=os.getenv("POSTGRES_HOST", "postgres"),
            database=os.getenv("POSTGRES_DB", "kontrollka"),
            user=os.getenv("POSTGRES_USER", "kontrollka"),
            password=os.getenv("POSTGRES_PASSWORD", "")
        )

        devices = await conn.fetch(DEVICE_QUERY)
        await conn.close()

        logger.info(f"Starting collection for {len(devices)} devices")
        results = await asyncio.gather(*(self._collect_with_budget(device) for device in devices))
        return {name: {"ip": ip, "errors": errors} for name, ip, errors in results}

    async def collect_single_device(self, device_id: str):
        """Сбор данных по одному устройству"""
        conn = await asyncpg.connect(
            host=os.getenv("POSTGRES_HOST", "postgres"),
            database=os.getenv("POSTGRES_DB", "kontrollka"),
            user=os.getenv("POSTGRES_USER", "kontrollka"),
            password=os.getenv("POSTGRES_PASSWORD", "")
        )

        device = await conn.fetchrow(DEVICE_QUERY + ' WHERE id = $1', int(device_id))
        await conn.close()

        if not device:
            logger.error(f"Device {device_id} not found")
            return {"collection": f"устройство {device_id} не найдено"}

        errors = await self._collect_device_data(device)
        logger.info(f"Collected data for {device['name']}")
        return errors

    async def _collect_device_data(self, device):
        ip = device["host"]
        errors = {}
        credentials = SnmpCredentials.from_device(device)
        transport = CliSnmpTransport(ip, credentials)

        try:
            firmware = await collect_firmware(transport)
        except Exception as e:
            firmware = "Unknown"
            errors["firmware"] = str(e)

        try:
            serial = await collect_serial(transport)
        except Exception as e:
            serial = "Unknown"
            errors["serial"] = str(e)

        try:
            sys_object_id = await transport.get("1.3.6.1.2.1.1.2.0")
            vendor_key = resolve_vendor(sys_object_id)
            # device_type уточняет вендора там, где sysObjectID общий (net-snmp у FRR)
            if (device.get("device_type") or "").startswith("frr"):
                vendor_key = "frr"
            vendor = VENDOR_DISPLAY.get(vendor_key, vendor_key.capitalize() if vendor_key != "unknown" else "Unknown")
            if not sys_object_id:
                errors["snmp"] = "нет ответа по SNMP (sysObjectID)"
        except Exception as e:
            vendor_key = "unknown"
            vendor = "Unknown"
            errors["vendor"] = str(e)

        try:
            location = self.clean_value(await transport.get("1.3.6.1.2.1.1.6.0") or "")
        except Exception as e:
            location = ""
            errors["location"] = str(e)

        try:
            contact = self.clean_value(await transport.get("1.3.6.1.2.1.1.4.0") or "")
        except Exception as e:
            contact = ""
            errors["contact"] = str(e)

        try:
            interfaces = await collect_interfaces(transport)
        except Exception as e:
            interfaces = []
            errors["interfaces"] = str(e)

        try:
            neighbors = await collect_neighbors(transport)
        except Exception as e:
            neighbors = []
            errors["neighbors"] = str(e)

        # Конфиг: SSH-first по профилю вендора, SNMP-copy fallback только Cisco
        try:
            config = await self._get_config(ip, device.get("device_type", ""), vendor_key)
            if not config:
                logger.warning(f"No config for {ip}")
                errors["config"] = "No config collected"
        except Exception as e:
            config = ""
            errors["config"] = str(e)

        current_time = datetime.now()
        sysname = self.clean_value(await transport.get("1.3.6.1.2.1.1.5.0") or "")
        # Собственный chassis-id устройства (lldpLocChassisId) — ключ резолвинга соседей
        lldp_chassis_id = self.clean_value(await transport.get("1.0.8802.1.1.2.1.3.2.0") or "")

        data = {
            "ip": ip,
            "name": device["name"],
            "device_type": device["device_type"],
            "firmware": firmware or "Unknown",
            "serial": serial or "Unknown",
            "vendor": vendor or "Unknown",
            "location": location or "",
            "contact": contact or "",
            "interfaces": interfaces or [],
            "neighbors": neighbors or [],
            "sysname": sysname,
            "lldp_chassis_id": lldp_chassis_id,
            "config": config or "",
            "last_collected": current_time
        }

        logger.info(f"Final config for {ip}: length={len(data['config'])}")
        logger.info(
            f"Saving to Neo4j and ClickHouse: {len(interfaces)} interfaces, firmware={firmware}, serial={serial}")

        await self._save_to_neo4j(data)
        await self._save_to_clickhouse(data)

        if errors:
            logger.warning(f"Partial collection for {ip}: {errors}")
        return errors

    async def _get_config(self, ip: str, device_type: str, vendor: str) -> str:
        """Конфиг только по SSH (scrapli/generic по профилю вендора).

        SNMP-copy (CISCO-CONFIG-COPY-MIB + TFTP) удалён: требует RW-community
        и plaintext-TFTP; индустриальный стандарт (Oxidized/RANCID) — CLI по SSH.
        """
        profile = get_profile(vendor)
        async with self.ssh_semaphore:
            try:
                ssh_transport = build_ssh_transport(
                    ip, profile, device_type,
                    username=os.getenv("DEVICE_USERNAME", ""),
                    password=os.getenv("DEVICE_PASSWORD", ""),
                )
                config = await asyncio.wait_for(collect_config(ssh_transport, profile), timeout=90)
                if config and len(config) >= 100:
                    logger.info(f"SSH config collected for {ip}: {len(config)} chars")
                    return config
            except Exception as e:
                logger.warning(f"SSH config failed for {ip}: {e}")
        return ""

    async def start_scan(self, task_id: str, params: dict):
        """Запуск сканирования сети по расписанию или вручную"""
        self.tasks[task_id] = {"status": "running", "devices_found": 0}
        try:
            device_id = params.get("device_id")
            if device_id:
                await self.collect_single_device(device_id)
                self.tasks[task_id]["devices_found"] = 1
            else:
                await self.collect_all_devices()
                conn = await asyncpg.connect(
                    host=os.getenv("POSTGRES_HOST", "postgres"),
                    database=os.getenv("POSTGRES_DB", "kontrollka"),
                    user=os.getenv("POSTGRES_USER", "kontrollka"),
                    password=os.getenv("POSTGRES_PASSWORD", "")
                )
                count = await conn.fetchval('SELECT COUNT(*) FROM devices')
                await conn.close()
                self.tasks[task_id]["devices_found"] = count
            self.tasks[task_id]["status"] = "completed"
        except Exception as e:
            logger.error(f"Scan {task_id} failed: {e}")
            self.tasks[task_id] = {
                "status": "failed",
                "devices_found": 0,
                "error": str(e)
            }

    def get_status(self, task_id: str) -> Optional[dict]:
        """Получить статус задачи сканирования"""
        return self.tasks.get(task_id)

    def _vendor_from_oid(self, sys_object_id: str) -> str:
        """Определение вендора по sysObjectID"""
        vendors = {
            "1.3.6.1.4.1.9": "Cisco",
            "1.3.6.1.4.1.2011": "Huawei",
            "1.3.6.1.4.1.2636": "Juniper",
            "1.3.6.1.4.1.30065": "Arista",
            "1.3.6.1.4.1.6527": "Nokia",
            "1.3.6.1.4.1.25506": "H3C",
            "1.3.6.1.4.1.674": "Dell",
            "1.3.6.1.4.1.11": "HP",
            "1.3.6.1.4.1.45": "Aruba",
            "1.3.6.1.4.1.12356": "Fortinet",
            "1.3.6.1.4.1.25461": "PaloAlto",
            "1.3.6.1.4.1.2620": "CheckPoint",
            "1.3.6.1.4.1.1916": "Extreme",
            "1.3.6.1.4.1.1588": "Brocade",
            "1.3.6.1.4.1.35265": "Eltex",
            "1.3.6.1.4.1.14988": "MikroTik",
            "1.3.6.1.4.1.41112": "Ubiquiti",
            "1.3.6.1.4.1.8072": "Linux",
            "1.3.6.1.4.1.12325": "FreeBSD",
            "1.3.6.1.4.1.6876": "VMware",
        }

        for oid, vendor in vendors.items():
            if sys_object_id.startswith(oid):
                return vendor
        return "Unknown"

    async def _resolve_neighbor_ip(self, session, neighbor: dict, own_ip: str):
        """Ищем реальное устройство по chassis-id / sysname / name / ip (как Netdisco)."""
        chassis = neighbor.get("neighbor_chassis") or ""
        neighbor_id = neighbor.get("neighbor_id") or ""
        result = await session.run("""
            MATCH (n:Device)
            WHERE (n.unresolved IS NULL OR n.unresolved = false)
              AND n.ip <> $own_ip
              AND (($chassis <> '' AND n.lldp_chassis_id = $chassis)
                   OR n.sysname = $neighbor_id OR n.name = $neighbor_id OR n.ip = $neighbor_id)
            RETURN n.ip AS ip LIMIT 1
        """, chassis=chassis, neighbor_id=neighbor_id, own_ip=own_ip)
        record = await result.single()
        return record["ip"] if record else None

    async def _save_to_neo4j(self, data: dict):
        """Сохранение в Neo4j"""
        driver = get_neo4j_driver()
        async with driver.session() as session:
            await session.run("""
                MERGE (d:Device {ip: $ip})
                SET d.name = $name,
                    d.device_type = $device_type,
                    d.vendor = $vendor,
                    d.firmware = $firmware,
                    d.serial = $serial,
                    d.location = $location,
                    d.contact = $contact,
                    d.sysname = $sysname,
                    d.lldp_chassis_id = $lldp_chassis_id,
                    d.unresolved = false,
                    d.config = $config,
                    d.last_collected = $last_collected
            """, **data)

            # Схлопываем ghost-узлы прошлых сборов: переносим рёбра на реальное устройство
            if data.get("lldp_chassis_id"):
                await session.run("""
                    MATCH (d:Device {ip: $ip})
                    MATCH (g:Device {unresolved: true, lldp_chassis_id: $chassis})
                    MATCH (src)-[r:CONNECTS_TO]->(g)
                    MERGE (src)-[nr:CONNECTS_TO {local_port: r.local_port}]->(d)
                    SET nr.protocol = r.protocol,
                        nr.remote_port = r.remote_port,
                        nr.last_seen = r.last_seen
                    DETACH DELETE g
                """, ip=data["ip"], chassis=data["lldp_chassis_id"])

            ifaces = data.get("interfaces", [])
            if ifaces:
                await session.run("""
                    MATCH (d:Device {ip: $ip})
                    UNWIND $ifaces AS iface
                    MERGE (i:Interface {device_ip: $ip, name: iface.name})
                    SET i.index = iface.index,
                        i.type = iface.type,
                        i.speed = iface.speed,
                        i.admin_status = iface.admin_status,
                        i.oper_status = iface.oper_status,
                        i.in_errors = iface.in_errors,
                        i.out_errors = iface.out_errors,
                        i.in_discards = iface.in_discards,
                        i.out_discards = iface.out_discards
                """, ip=data["ip"], ifaces=[{
                    "name": f.get("name"),
                    "index": f.get("index"),
                    "type": f.get("type"),
                    "speed": f.get("speed"),
                    "admin_status": f.get("admin_status", "unknown"),
                    "oper_status": f.get("oper_status", "unknown"),
                    "in_errors": f.get("in_errors", 0),
                    "out_errors": f.get("out_errors", 0),
                    "in_discards": f.get("in_discards", 0),
                    "out_discards": f.get("out_discards", 0),
                } for f in ifaces])

            edges = []
            for neighbor in data.get("neighbors", []):
                target_ip = await self._resolve_neighbor_ip(session, neighbor, data["ip"])
                if target_ip is None:
                    # Неизвестный сосед — ghost-узел, схлопнется при сборе этого устройства
                    chassis = neighbor.get("neighbor_chassis") or neighbor.get("neighbor_id") or "unknown"
                    target_ip = f"lldp:{chassis}"
                    await session.run("""
                        MERGE (n:Device {ip: $ip})
                        SET n.unresolved = true,
                            n.sysname = $sysname,
                            n.lldp_chassis_id = $chassis
                    """, ip=target_ip,
                         sysname=neighbor.get("neighbor_id") or "",
                         chassis=neighbor.get("neighbor_chassis") or "")
                edges.append({
                    "target_ip": target_ip,
                    "local_port": neighbor.get("local_port"),
                    "protocol": neighbor.get("protocol"),
                    "remote_port": neighbor.get("remote_port"),
                })
            if edges:
                await session.run("""
                    MATCH (d:Device {ip: $ip})
                    UNWIND $edges AS e
                    MATCH (n:Device {ip: e.target_ip})
                    MERGE (d)-[r:CONNECTS_TO {local_port: e.local_port}]->(n)
                    SET r.protocol = e.protocol,
                        r.remote_port = e.remote_port,
                        r.last_seen = datetime()
                """, ip=data["ip"], edges=edges)

    async def _save_to_clickhouse(self, data: dict):
        client = get_clickhouse_client()
        logger.info(f"DEBUG sysname: {data.get('sysname', 'NOT FOUND')}")

        # 1. Вставляем снапшот устройства (синхронный клиент — в поток, чтобы не блокировать loop)
        await asyncio.to_thread(client.execute, """
            INSERT INTO device_snapshots (
                ip, name, device_type, vendor, firmware, serial,
                location, contact, sysname, config, interfaces_count, last_collected
            ) VALUES
        """, [{
            "ip": data["ip"],
            "name": data["name"],
            "device_type": data["device_type"],
            "vendor": data["vendor"],
            "firmware": data["firmware"],
            "serial": data["serial"],
            "location": data["location"],
            "contact": data["contact"],
            "sysname": data.get("sysname", ""),
            "config": data.get("config", ""),
            "interfaces_count": len(data.get("interfaces", [])),
            "last_collected": data["last_collected"]
        }])

        logger.info(f"DEBUG sysname inserted for {data['ip']}")

        # 2. Удаляем старые данные интерфейсов для этого IP
        await asyncio.to_thread(client.execute, """
            ALTER TABLE interface_history DELETE WHERE device_ip = %(ip)s
        """, {"ip": data["ip"]})

        # 3. Вставляем новые данные интерфейсов
        if data.get("interfaces"):
            batch_size = 1000
            interfaces_batch = []

            for iface in data.get("interfaces", []):
                interfaces_batch.append({
                    "device_ip": data["ip"],
                    "interface_name": iface["name"],
                    "interface_index": iface["index"],
                    "interface_type": iface["type"],
                    "speed": iface.get("speed"),
                    "admin_status": iface.get("admin_status", "unknown"),
                    "oper_status": iface.get("oper_status", "unknown"),
                    "in_errors": iface.get("in_errors", 0),
                    "out_errors": iface.get("out_errors", 0),
                    "in_discards": iface.get("in_discards", 0),
                    "out_discards": iface.get("out_discards", 0),
                    "collected_at": data["last_collected"]
                })

                if len(interfaces_batch) >= batch_size:
                    await asyncio.to_thread(client.execute, """
                        INSERT INTO interface_history (
                            device_ip, interface_name, interface_index,
                            interface_type, speed, admin_status, oper_status,
                            in_errors, out_errors, in_discards, out_discards, collected_at
                        ) VALUES
                    """, interfaces_batch)
                    interfaces_batch = []

            # Оставшиеся интерфейсы
            if interfaces_batch:
                await asyncio.to_thread(client.execute, """
                    INSERT INTO interface_history (
                        device_ip, interface_name, interface_index,
                        interface_type, speed, admin_status, oper_status,
                        in_errors, out_errors, in_discards, out_discards, collected_at
                    ) VALUES
                """, interfaces_batch)

        # 3. Redis уведомление
        try:
            import redis.asyncio as redis
            r = await redis.from_url(os.getenv("REDIS_URL", "redis://redis:6379"))
            await r.publish("daria:device:updated", json.dumps({
                "device_id": data.get("id") or data.get("ip"),
                "device_ip": data["ip"],
                "device_name": data["name"],
                "timestamp": datetime.now().isoformat()
            }))
        except Exception as e:
            logger.warning(f"Failed to publish to Redis: {e}")