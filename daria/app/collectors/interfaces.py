"""Интерфейсы: один walk на колонку, join по реальному ifIndex из суффикса OID.

Стандартные IF-MIB + ifXTable; вендор-специфика не нужна, пока железка честна.
"""
from typing import Dict, List

IF_NAME = "1.3.6.1.2.1.31.1.1.1.1"
IF_DESCR = "1.3.6.1.2.1.2.2.1.2"
IF_TYPE = "1.3.6.1.2.1.2.2.1.3"
IF_SPEED = "1.3.6.1.2.1.2.2.1.5"
IF_ADMIN_STATUS = "1.3.6.1.2.1.2.2.1.7"
IF_OPER_STATUS = "1.3.6.1.2.1.2.2.1.8"
IF_IN_ERRORS = "1.3.6.1.2.1.2.2.1.14"
IF_OUT_ERRORS = "1.3.6.1.2.1.2.2.1.20"
IF_IN_DISCARDS = "1.3.6.1.2.1.2.2.1.13"
IF_OUT_DISCARDS = "1.3.6.1.2.1.2.2.1.19"
IF_HIGH_SPEED = "1.3.6.1.2.1.31.1.1.1.15"
IF_ALIAS = "1.3.6.1.2.1.31.1.1.1.18"

ADMIN_STATUS = {1: "up", 2: "down", 3: "testing"}
OPER_STATUS = {1: "up", 2: "down", 3: "testing", 4: "unknown",
               5: "dormant", 6: "notPresent", 7: "lowerLayerDown"}

IF_TYPES = {
    1: "other", 6: "ethernetCsmacd", 24: "softwareLoopback", 53: "propVirtual",
    62: "fastEther", 71: "ieee80211", 117: "gigabitEthernet", 131: "tunnel",
    135: "l2vlan", 136: "l3ipvlan", 150: "mplsTunnel", 161: "ieee8023adLag",
    166: "mpls", 209: "bridge", 250: "gpon", 251: "vdsl2", 94: "adsl",
    96: "sdsl", 97: "vdsl", 230: "adsl2", 238: "adsl2plus", 18: "ds1",
    19: "e1", 30: "ds3", 23: "ppp", 49: "aal5", 37: "atm", 15: "fddi",
    56: "fibreChannel", 160: "usb", 272: "docsOfdmDownstream",
}


def _to_int(value, default=0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


async def collect_interfaces(transport) -> List[Dict]:
    names = await transport.walk(IF_NAME)
    descrs = await transport.walk(IF_DESCR)
    indices = set(names) | set(descrs)
    if not indices:
        return []

    types = await transport.walk(IF_TYPE)
    speeds = await transport.walk(IF_SPEED)
    high_speeds = await transport.walk(IF_HIGH_SPEED)
    admin = await transport.walk(IF_ADMIN_STATUS)
    oper = await transport.walk(IF_OPER_STATUS)
    in_errors = await transport.walk(IF_IN_ERRORS)
    out_errors = await transport.walk(IF_OUT_ERRORS)
    in_discards = await transport.walk(IF_IN_DISCARDS)
    out_discards = await transport.walk(IF_OUT_DISCARDS)
    aliases = await transport.walk(IF_ALIAS)

    interfaces = []
    for idx in sorted(indices, key=int):
        high = _to_int(high_speeds.get(idx))
        # ifSpeed — Gauge32, врёт выше 4.29 Гбит/с; ifHighSpeed в Мбит/с
        speed = high * 1_000_000 if high > 0 else _to_int(speeds.get(idx))
        type_num = _to_int(types.get(idx), default=-1)
        interfaces.append({
            "index": int(idx),
            "name": names.get(idx) or descrs.get(idx) or f"interface_{idx}",
            "type": IF_TYPES.get(type_num, str(type_num) if type_num >= 0 else "unknown"),
            "speed": speed,
            "admin_status": ADMIN_STATUS.get(_to_int(admin.get(idx)), "unknown"),
            "oper_status": OPER_STATUS.get(_to_int(oper.get(idx)), "unknown"),
            "in_errors": _to_int(in_errors.get(idx)),
            "out_errors": _to_int(out_errors.get(idx)),
            "in_discards": _to_int(in_discards.get(idx)),
            "out_discards": _to_int(out_discards.get(idx)),
            "alias": aliases.get(idx, ""),
        })
    return interfaces