"""Serial и firmware: ENTITY-MIB + sysDescr.

Serial: entPhysicalClass=3 (chassis) → entPhysicalSerialNum;
если шасси нет — первый непустой serial (модульные железки).
Firmware: regex по sysDescr (порядок: специфичные вендоры → общий).
"""
import re
from typing import Optional

ENT_PHYSICAL_CLASS = "1.3.6.1.2.1.47.1.1.1.1.5"
ENT_PHYSICAL_SERIAL_NUM = "1.3.6.1.2.1.47.1.1.1.1.11"
SYS_DESCR = "1.3.6.1.2.1.1.1.0"

FIRMWARE_PATTERNS = [
    (r'Version\s+(.+?)(?:["\r\n]|$)', re.IGNORECASE),   # Huawei VRP
    (r'Version\s+(\S+),?\s*\w*\s*\w*', re.IGNORECASE),  # Cisco IOS
    (r'[Jj]unos\s+(\S+)', 0),
    (r'EOS\s+(\S+)', 0),
    (r'TiMOS[^\s]*\s+(\S+)', 0),
    (r'Version\s+(\S+)', re.IGNORECASE),
]


async def collect_serial(transport) -> str:
    classes = await transport.walk(ENT_PHYSICAL_CLASS)
    serials = await transport.walk(ENT_PHYSICAL_SERIAL_NUM)
    for idx, cls in classes.items():
        if cls == "3":
            serial = (serials.get(idx) or "").strip()
            if serial:
                return serial
    for serial in serials.values():
        serial = serial.strip()
        if serial:
            return serial
    return "Unknown"


async def collect_firmware(transport) -> str:
    descr = await transport.get(SYS_DESCR)
    if not descr or "No Such" in descr:
        return "Unknown"
    for pattern, flags in FIRMWARE_PATTERNS:
        match = re.search(pattern, descr, flags)
        if match:
            return match.group(1).strip()
    return descr.strip()[:100]