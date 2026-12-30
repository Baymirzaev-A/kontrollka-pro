import asyncio

from fastapi import APIRouter, HTTPException, Query
from typing import List, Optional, Dict, Any
from app.core.db import get_neo4j_driver, get_clickhouse_client
from app.models.device import DeviceResponse
import logging
import os
logger = logging.getLogger(__name__)

router = APIRouter()


@router.get("/", response_model=List[DeviceResponse])
async def get_devices(
        limit: int = Query(100, ge=1, le=1000),
        offset: int = Query(0, ge=0),
        vendor: Optional[str] = None
):
    driver = get_neo4j_driver()

    if vendor:
        query = ("MATCH (d:Device {vendor: $vendor}) "
                 "WHERE d.unresolved IS NULL OR d.unresolved = false "
                 "RETURN d SKIP $offset LIMIT $limit")
        params = {"vendor": vendor, "offset": offset, "limit": limit}
    else:
        query = ("MATCH (d:Device) "
                 "WHERE d.unresolved IS NULL OR d.unresolved = false "
                 "RETURN d SKIP $offset LIMIT $limit")
        params = {"offset": offset, "limit": limit}

    async with driver.session() as session:
        result = await session.run(query, params)
        devices = []
        async for record in result:
            d = record["d"]
            devices.append(DeviceResponse(
                id=d.get("ip"),
                ip=d.get("ip"),
                name=d.get("name"),
                vendor=d.get("vendor"),
                device_type=d.get("device_type"),
                sys_descr=d.get("sys_descr"),
                sys_object_id=d.get("sys_object_id"),
                community=d.get("community"),
                location=d.get("location"),
                contact=d.get("contact"),
                last_seen=d.get("last_seen")
            ))
        return devices


@router.get("/{device_id}")
async def get_device(device_id: int) -> Dict[str, Any]:  # ← int вместо str
    """Получить полную информацию об устройстве из ClickHouse и Neo4j"""
    import asyncpg

    driver = get_neo4j_driver()
    clickhouse = get_clickhouse_client()

    # 0. Получаем IP устройства из PostgreSQL по ID
    conn = await asyncpg.connect(
        host=os.getenv("POSTGRES_HOST", "postgres"),
        database=os.getenv("POSTGRES_DB", "kontrollka"),
        user=os.getenv("POSTGRES_USER", "kontrollka"),
        password=os.getenv("POSTGRES_PASSWORD", "")
    )
    device_ip = await conn.fetchval("SELECT host FROM devices WHERE id = $1", device_id)
    await conn.close()

    if not device_ip:
        raise HTTPException(status_code=404, detail="Device not found")

    # 1. Базовые данные из Neo4j по IP
    async with driver.session() as session:
        result = await session.run(
            "MATCH (d:Device {ip: $ip}) RETURN d",
            ip=device_ip
        )
        record = await result.single()
        if not record:
            raise HTTPException(status_code=404, detail="Device not found in Neo4j")
        d = record["d"]

    # 2. Данные SNMP из ClickHouse (последний снапшот)
    snmp_data = {
        "firmware": "Unknown",
        "serial": "Unknown",
        "interfaces": [],
        "neighbors": [],
        "config": "",
        "last_collected": None,
        "config_history": []
    }

    try:
        # Получаем все снапшоты по IP (без ограничения)
        snapshot_result = await asyncio.to_thread(clickhouse.execute, """
            SELECT firmware, serial, config, last_collected, interfaces_count, sysname
            FROM device_snapshots
            WHERE ip = %(ip)s
            ORDER BY last_collected DESC
        """, {"ip": device_ip})

        # Берём последний снапшот для базовых данных
        if snapshot_result:
            latest = snapshot_result[0]  # первый = последний (ORDER BY last_collected DESC)
            snmp_data["firmware"] = latest[0] or "Unknown"
            snmp_data["serial"] = latest[1] or "Unknown"
            snmp_data["config"] = latest[2] or ""
            snmp_data["last_collected"] = latest[3]
            snmp_data["interfaces_count"] = latest[4] or 0
            snmp_data["sysname"] = latest[5] or ""
            
            # История: только реальные изменения (пропускаем подряд идущие одинаковые конфиги)
            history = []
            previous = None
            for row in snapshot_result:
                config_text = row[2] or ""
                if config_text == previous:
                    continue
                previous = config_text
                history.append({
                    "timestamp": row[3].isoformat() if row[3] else None,
                    "config": config_text
                })
            snmp_data["config_history"] = history

        # Получаем интерфейсы (старые уже удалены, берём все)
        interfaces_result = await asyncio.to_thread(clickhouse.execute, """
            SELECT
                interface_name as name,
                interface_index as index,
                interface_type as type,
                speed,
                admin_status,
                oper_status,
                in_errors,
                out_errors,
                in_discards,
                out_discards
            FROM interface_history 
            WHERE device_ip = %(ip)s 
            ORDER BY interface_name
        """, {"ip": device_ip})

        snmp_data["interfaces"] = []
        for row in interfaces_result:
            snmp_data["interfaces"].append({
                "name": row[0],
                "index": row[1],
                "type": row[2],
                "speed": row[3],
                "admin_status": row[4],
                "oper_status": row[5],
                "in_errors": row[6] or 0,
                "out_errors": row[7] or 0,
                "in_discards": row[8] or 0,
                "out_discards": row[9] or 0
            })

    except Exception as e:
        logger.error(f"ClickHouse query failed: {e}")

    # 3. Соседей берем из Neo4j по IP
    neighbors = []
    async with driver.session() as session:
        neighbors_result = await session.run("""
            MATCH (d:Device {ip: $ip})-[r:CONNECTS_TO]->(n:Device)
            RETURN CASE WHEN n.unresolved THEN coalesce(n.sysname, n.ip) ELSE n.ip END as neighbor_id,
                   n.name as neighbor_name, n.sysname as neighbor_sysname,
                   r.local_port as local_port, r.remote_port as remote_port, r.protocol as protocol
        """, ip=device_ip)
        async for record in neighbors_result:
            neighbors.append({
                "neighbor_id": record["neighbor_id"],
                "neighbor_name": record["neighbor_name"] or record["neighbor_sysname"] or record["neighbor_id"],
                "local_port": record["local_port"] or "unknown",
                "remote_port": record["remote_port"] or "unknown",
                "protocol": record["protocol"] or "unknown"
            })

    # Сосед из базы устройств? добавляем id/имя для ссылки на страницу устройства
    if neighbors:
        import asyncpg
        conn = await asyncpg.connect(
            host=os.getenv("POSTGRES_HOST", "postgres"),
            database=os.getenv("POSTGRES_DB", "kontrollka"),
            user=os.getenv("POSTGRES_USER", "kontrollka"),
            password=os.getenv("POSTGRES_PASSWORD", "")
        )
        try:
            rows = await conn.fetch(
                "SELECT id, name, host FROM devices WHERE host = ANY($1::text[])",
                [n["neighbor_id"] for n in neighbors]
            )
        finally:
            await conn.close()
        by_ip = {r["host"]: r for r in rows}
        for n in neighbors:
            dev = by_ip.get(n["neighbor_id"])
            n["device_id"] = dev["id"] if dev else None
            if dev:
                n["neighbor_name"] = dev["name"]

    # 4. Формируем полный ответ
    return {
        "id": device_id,
        "ip": d.get("ip"),
        "name": d.get("name"),
        "vendor": d.get("vendor") or "Unknown",
        "device_type": d.get("device_type"),
        "sys_descr": d.get("sys_descr"),
        "sys_object_id": d.get("sys_object_id"),
        "community": d.get("community"),
        "location": (d.get("location") or snmp_data.get("location", "")).strip('"').strip("'"),
        "contact": d.get("contact") or "",
        "last_seen": d.get("last_seen"),
        "snmp_version": d.get("snmp_version", "v2c"),
        "snmp_v3_config": d.get("snmp_v3_config"),
        "firmware": snmp_data["firmware"],
        "sysname": d.get("sysname", "") or snmp_data.get("sysname", ""),
        "serial": snmp_data["serial"],
        "interfaces": snmp_data["interfaces"],
        "neighbors": neighbors,
        "config": snmp_data["config"],
        "last_collected": snmp_data["last_collected"],
        "config_history": snmp_data["config_history"]
    }

@router.delete("/{device_id}")
async def delete_device(device_id: int):
    """Удаляет устройство из ClickHouse и Neo4j"""
    import asyncpg
    
    # Получаем IP из PostgreSQL
    conn = await asyncpg.connect(
        host=os.getenv("POSTGRES_HOST", "postgres"),
        database=os.getenv("POSTGRES_DB", "kontrollka"),
        user=os.getenv("POSTGRES_USER", "kontrollka"),
        password=os.getenv("POSTGRES_PASSWORD", "")
    )
    device_ip = await conn.fetchval("SELECT host FROM devices WHERE id = $1", device_id)
    await conn.close()
    
    if not device_ip:
        raise HTTPException(status_code=404, detail="Device not found")
    
    # Удаляем из ClickHouse
    clickhouse = get_clickhouse_client()
    try:
        await asyncio.to_thread(clickhouse.execute,
                                "ALTER TABLE kontrollka_metrics.device_snapshots DELETE WHERE ip = %(ip)s",
                                {"ip": device_ip})
        await asyncio.to_thread(clickhouse.execute,
                                "ALTER TABLE kontrollka_metrics.interface_history DELETE WHERE device_ip = %(ip)s",
                                {"ip": device_ip})
    except Exception as e:
        logger.error(f"ClickHouse delete error: {e}")
    
    # Удаляем из Neo4j
    driver = get_neo4j_driver()
    try:
        with driver.session() as session:
            session.run("MATCH (d:Device {ip: $ip}) DETACH DELETE d", ip=device_ip)
    except Exception as e:
        logger.error(f"Neo4j delete error: {e}")
    
    return {"success": True, "message": f"Device {device_ip} deleted from ClickHouse and Neo4j"}