"""LLDP/CDP соседи по реальным индексам таблиц.

LLDP remTable: трёхчастный индекс timeMark.locPortNum.remIndex;
локальный порт резолвится через lldpLocPortTable по locPortNum.
CDP cacheTable: двухчастный индекс ifIndex.deviceIndex;
локальный порт — ifName/ifDescr по ifIndex.
"""
import asyncio
import re
from typing import Dict, List, Optional

from app.collectors.interfaces import IF_NAME, IF_DESCR

LLDP_REM_CHASSIS_ID = "1.0.8802.1.1.2.1.4.1.1.5"
LLDP_REM_PORT_ID = "1.0.8802.1.1.2.1.4.1.1.7"
LLDP_REM_PORT_DESC = "1.0.8802.1.1.2.1.4.1.1.8"
LLDP_REM_SYS_NAME = "1.0.8802.1.1.2.1.4.1.1.9"
LLDP_LOC_PORT_ID = "1.0.8802.1.1.2.1.3.7.1.3"
LLDP_LOC_PORT_DESC = "1.0.8802.1.1.2.1.3.7.1.4"

_MAC_RE = re.compile(r"(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}")


def _port_name(port_id: Optional[str], port_desc: Optional[str], fallback: str) -> str:
    """PortIdsubtype=mac даёт MAC вместо имени — берём PortDescr."""
    if port_id and not _MAC_RE.fullmatch(port_id):
        return port_id
    return port_desc or port_id or fallback

CDP_CACHE_DEVICE_ID = "1.3.6.1.4.1.9.9.23.1.2.1.1.6"
CDP_CACHE_DEVICE_PORT = "1.3.6.1.4.1.9.9.23.1.2.1.1.7"
CDP_CACHE_PLATFORM = "1.3.6.1.4.1.9.9.23.1.2.1.1.8"


async def collect_lldp(transport) -> List[Dict]:
    chassis = await transport.walk(LLDP_REM_CHASSIS_ID)
    if not chassis:
        return []
    port_ids, port_descs, sys_names, loc_ids, loc_descs = await asyncio.gather(
        transport.walk(LLDP_REM_PORT_ID),
        transport.walk(LLDP_REM_PORT_DESC),
        transport.walk(LLDP_REM_SYS_NAME),
        transport.walk(LLDP_LOC_PORT_ID),
        transport.walk(LLDP_LOC_PORT_DESC),
    )
    neighbors = []
    for suffix, chassis_id in chassis.items():
        parts = suffix.split(".")
        if len(parts) != 3:
            continue
        loc_port_num = parts[1]
        neighbors.append({
            "protocol": "LLDP",
            "neighbor_id": sys_names.get(suffix) or chassis_id,
            "neighbor_chassis": chassis_id,
            "local_port": _port_name(loc_ids.get(loc_port_num), loc_descs.get(loc_port_num), loc_port_num),
            "remote_port": _port_name(port_ids.get(suffix), port_descs.get(suffix), "unknown"),
            "platform": "unknown",
        })
    return neighbors


async def collect_cdp(transport) -> List[Dict]:
    device_ids = await transport.walk(CDP_CACHE_DEVICE_ID)
    if not device_ids:
        return []
    ports, platforms, if_names, if_descrs = await asyncio.gather(
        transport.walk(CDP_CACHE_DEVICE_PORT),
        transport.walk(CDP_CACHE_PLATFORM),
        transport.walk(IF_NAME),
        transport.walk(IF_DESCR),
    )
    neighbors = []
    for suffix, device_id in device_ids.items():
        parts = suffix.split(".")
        if len(parts) != 2:
            continue
        if_index = parts[0]
        local_port = if_names.get(if_index) or if_descrs.get(if_index) or if_index
        neighbors.append({
            "protocol": "CDP",
            "neighbor_id": device_id,
            "local_port": local_port,
            "remote_port": ports.get(suffix) or "unknown",
            "platform": platforms.get(suffix) or "unknown",
        })
    return neighbors


async def collect_neighbors(transport) -> List[Dict]:
    lldp, cdp = await asyncio.gather(collect_lldp(transport), collect_cdp(transport))
    return lldp + cdp