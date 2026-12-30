"""Контракт SNMP-транспорта. Реализации: snmp_cli (net-snmp CLI), позже pysnmp 7."""
import os
from dataclasses import dataclass
from typing import Dict, Optional, Protocol


@dataclass(frozen=True)
class SnmpCredentials:
    version: str = "v2c"
    community: str = "public"
    v3_user: str = ""
    v3_security_level: str = "authPriv"
    v3_auth_protocol: str = "SHA"
    v3_auth_password: str = ""
    v3_priv_protocol: str = "AES"
    v3_priv_password: str = ""

    @classmethod
    def from_env(cls, version: str = "v2c") -> "SnmpCredentials":
        return cls(
            version=version,
            community=os.getenv("SNMP_COMMUNITY", "public"),
            v3_user=os.getenv("SNMP_V3_USER", "daria"),
            v3_auth_protocol=os.getenv("SNMP_V3_AUTH_PROTOCOL", "SHA"),
            v3_auth_password=os.getenv("SNMP_V3_AUTH_PASSWORD", ""),
            v3_priv_protocol=os.getenv("SNMP_V3_PRIV_PROTOCOL", "AES"),
            v3_priv_password=os.getenv("SNMP_V3_PRIV_PASSWORD", ""),
        )

    @classmethod
    def from_device(cls, device: dict) -> "SnmpCredentials":
        """Per-device значения из БД, NULL/пусто — fallback на env."""
        env = cls.from_env(device.get("snmp_version") or "v2c")
        return cls(
            version=device.get("snmp_version") or env.version,
            community=device.get("snmp_community") or env.community,
            v3_user=device.get("snmp_v3_user") or env.v3_user,
            v3_auth_protocol=device.get("snmp_v3_auth_protocol") or env.v3_auth_protocol,
            v3_auth_password=device.get("snmp_v3_auth_password") or env.v3_auth_password,
            v3_priv_protocol=device.get("snmp_v3_priv_protocol") or env.v3_priv_protocol,
            v3_priv_password=device.get("snmp_v3_priv_password") or env.v3_priv_password,
        )


class SnmpTransport(Protocol):
    async def get(self, oid: str) -> Optional[str]:
        """Значение одного OID (с .0 для скаляров) или None."""
        ...

    async def walk(self, base_oid: str) -> Dict[str, str]:
        """Поддерево: суффикс OID после base (индекс, возможно многочастный) -> значение."""
        ...