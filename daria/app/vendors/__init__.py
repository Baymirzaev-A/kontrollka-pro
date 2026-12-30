"""Вендор-слой: реестр sysObjectID -> вендор и наследуемые профили (default -> vendor)."""
from pathlib import Path
from typing import Optional

import yaml

_DIR = Path(__file__).parent
_registry = None
_profiles: dict = {}

VENDOR_DISPLAY = {
    "frr": "FRR", "h3c": "H3C", "mikrotik": "MikroTik", "zte": "ZTE",
    "qtech": "QTECH", "dlink": "D-Link", "tplink": "TP-Link",
    "threecom": "3Com", "snr": "SNR", "bdcom": "BDCOM",
}


def _load_registry():
    global _registry
    if _registry is None:
        with open(_DIR / "registry.yaml", encoding="utf-8") as f:
            _registry = yaml.safe_load(f)["vendors"]
        _registry.sort(key=lambda e: len(e["prefix"]), reverse=True)
    return _registry


def resolve_vendor(sys_object_id: Optional[str]) -> str:
    if not sys_object_id:
        return "unknown"
    oid = sys_object_id.lstrip(".")
    for entry in _load_registry():
        if oid.startswith(entry["prefix"]):
            return entry["vendor"]
    return "unknown"


def _deep_merge(base: dict, override: dict) -> dict:
    result = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def get_profile(vendor: str) -> dict:
    if vendor not in _profiles:
        with open(_DIR / "profiles" / "default.yaml", encoding="utf-8") as f:
            base = yaml.safe_load(f)
        vendor_file = _DIR / "profiles" / f"{vendor}.yaml"
        if vendor_file.exists():
            with open(vendor_file, encoding="utf-8") as f:
                base = _deep_merge(base, yaml.safe_load(f) or {})
        _profiles[vendor] = base
    return _profiles[vendor]


def resolve_platform(profile: dict, device_type: str) -> Optional[str]:
    ssh_cfg = profile.get("ssh", {})
    by_type = ssh_cfg.get("platform_by_device_type") or {}
    if device_type in by_type:
        return by_type[device_type]
    return ssh_cfg.get("platform")