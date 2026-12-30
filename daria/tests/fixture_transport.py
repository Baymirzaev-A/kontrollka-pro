"""SnmpTransport поверх .snmprec-фикстур — офлайн-тесты коллекторов без железок."""
from snmprec import load_fixture, walk


def _decode(tag: str, value: str) -> str:
    if tag == "4x":
        data = bytes.fromhex(value)
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError:
            return ":".join(f"{b:02X}" for b in data)
    return value


class FixtureSnmpTransport:
    def __init__(self, name: str):
        self.records = load_fixture(name)

    async def get(self, oid: str):
        rec = self.records.get(oid.strip("."))
        return _decode(*rec) if rec else None

    async def walk(self, base_oid: str):
        return {suffix: _decode(*rec) for suffix, rec in walk(self.records, base_oid).items()}