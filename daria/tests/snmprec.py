"""Загрузчик фикстур snmpsim (.snmprec): строки вида OID|tag|value.

Теги: 2=INTEGER, 4=OCTET STRING, 4x=HEX-STRING, 6=OID, 64=IpAddress,
65=Counter32, 66=Gauge32, 67=TimeTicks, 70=Counter64.
"""
from pathlib import Path

FIXTURES_DIR = Path(__file__).parent / "fixtures" / "librenms"


def load_snmprec(path) -> dict:
    """OID (без ведущей точки) -> (tag, value)."""
    records = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        oid, tag, value = line.split("|", 2)
        records[oid.lstrip(".")] = (tag, value)
    return records


def load_fixture(name: str) -> dict:
    return load_snmprec(FIXTURES_DIR / f"{name}.snmprec")


def decode_value(tag: str, value: str) -> str:
    if tag == "4x":
        return bytes.fromhex(value).decode("utf-8", errors="replace")
    return value


def walk(records: dict, base_oid: str) -> dict:
    """Поддерево OID: суффикс после base (индекс, возможно многочастный) -> (tag, value)."""
    base = base_oid.strip(".") + "."
    return {oid[len(base):]: rec for oid, rec in records.items() if oid.startswith(base)}