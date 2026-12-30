"""SNMP через net-snmp CLI.

-On: числовые OID (суффикс = индекс, join таблиц возможен).
-t 1 -r 1: недоступное устройство отваливается за ~2 с, а не за дефолтные ~6 с × retries.
snmpbulkwalk для v2c/v3, snmpwalk для v1 (bulk в v1 не существует).
"""
import asyncio
import logging
import re
from typing import Dict, List, Optional

from app.transport.base import SnmpCredentials

logger = logging.getLogger(__name__)

_RECORD_RE = re.compile(r"^\.?(\d+(?:\.\d+)*)\s+=\s+(.*)$")
_TIMETICKS_RE = re.compile(r"^\((\d+)\)")
_SKIP_PREFIXES = ("No Such", "No more variables", "End of MIB", "Timeout:")


def _decode_hex(raw: str) -> str:
    data = bytes.fromhex(raw.replace(" ", ""))
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return ":".join(f"{b:02X}" for b in data)


def _clean_value(vtype: str, raw: str) -> str:
    if vtype == "STRING":
        if raw.startswith('"') and raw.endswith('"') and len(raw) >= 2:
            raw = raw[1:-1]
        return raw.replace('\\"', '"').replace("\\\\", "\\")
    if vtype == "Hex-STRING":
        return _decode_hex(raw)
    if vtype == "Timeticks":
        m = _TIMETICKS_RE.match(raw)
        return m.group(1) if m else raw
    if vtype == "OID":
        return raw.lstrip(".")
    return raw


def parse_output(text: str) -> Dict[str, str]:
    """Разбор вывода snmpget/snmpwalk -On: полный OID -> значение."""
    records: Dict[str, str] = {}
    last_oid: Optional[str] = None
    last_type: Optional[str] = None
    for line in text.splitlines():
        m = _RECORD_RE.match(line)
        if m:
            oid, rest = m.group(1), m.group(2)
            if rest.startswith(_SKIP_PREFIXES):
                last_oid = last_type = None
                continue
            vtype, _, raw = rest.partition(": ")
            if vtype == "STRING" and raw.startswith('"') and not (len(raw) >= 2 and raw.endswith('"')):
                records[oid] = raw[1:]
                last_oid, last_type = oid, "STRING_OPEN"
            else:
                records[oid] = _clean_value(vtype, raw)
                last_oid, last_type = oid, vtype
        elif last_oid is not None and last_type in ("STRING", "STRING_OPEN") and not line.startswith(_SKIP_PREFIXES):
            if last_type == "STRING_OPEN" and line.endswith('"'):
                records[last_oid] += "\n" + line[:-1]
                last_type = "STRING"
            else:
                records[last_oid] += "\n" + line
    return records


def subtree(records: Dict[str, str], base_oid: str) -> Dict[str, str]:
    base = base_oid.strip(".") + "."
    return {oid[len(base):]: value for oid, value in records.items() if oid.startswith(base)}


class CliSnmpTransport:
    def __init__(self, host: str, credentials: SnmpCredentials,
                 timeout_get: float = 5.0, timeout_walk: float = 30.0):
        self.host = host
        self.credentials = credentials
        self.timeout_get = timeout_get
        self.timeout_walk = timeout_walk

    def _auth_args(self) -> List[str]:
        c = self.credentials
        if c.version == "v3":
            return ["-v3", "-u", c.v3_user, "-l", c.v3_security_level,
                    "-a", c.v3_auth_protocol, "-A", c.v3_auth_password,
                    "-x", c.v3_priv_protocol, "-X", c.v3_priv_password]
        return [f"-{c.version}", "-c", c.community]

    def get_command(self, oid: str) -> List[str]:
        return ["snmpget", "-On", "-t", "1", "-r", "1",
                *self._auth_args(), self.host, oid]

    def walk_command(self, base_oid: str) -> List[str]:
        tool = "snmpwalk" if self.credentials.version == "v1" else "snmpbulkwalk"
        return [tool, "-On", "-t", "1", "-r", "1",
                *self._auth_args(), self.host, base_oid]

    async def get(self, oid: str) -> Optional[str]:
        out = await self._run(self.get_command(oid), self.timeout_get)
        if out is None:
            return None
        return next(iter(parse_output(out).values()), None)

    async def walk(self, base_oid: str) -> Dict[str, str]:
        out = await self._run(self.walk_command(base_oid), self.timeout_walk)
        if out is None:
            return {}
        return subtree(parse_output(out), base_oid)

    async def _run(self, cmd: List[str], timeout: float) -> Optional[str]:
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
            )
        except OSError as e:
            logger.error(f"SNMP spawn failed ({cmd[0]}): {e}")
            return None
        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            logger.warning(f"SNMP timeout {timeout}s: {' '.join(cmd[:1])} {self.host}")
            return None
        if proc.returncode != 0:
            logger.debug(f"SNMP rc={proc.returncode} {self.host}: {stderr.decode(errors='replace').strip()}")
            return None
        return stdout.decode("utf-8", errors="replace")