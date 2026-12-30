"""Конфиг: SSH-first, нормализация по профилю вендора (Oxidized-style).

Нормализация срезает шум (timestamps, счётчики), чтобы diff между версиями
показывал реальные изменения, а не мусор каждого сбора.
"""
import re
from typing import List, Optional

from app.transport.ssh import GenericSshTransport, ScrapliSshTransport
from app.vendors import resolve_platform


def normalize_config(text: str, strip_patterns: List[str]) -> str:
    compiled = [re.compile(p) for p in strip_patterns]
    lines = []
    for line in text.splitlines():
        line = line.rstrip()
        if any(p.search(line) for p in compiled):
            continue
        lines.append(line)
    result = "\n".join(lines).strip()
    return result + "\n" if result else ""


def build_ssh_transport(host: str, profile: dict, device_type: str,
                        username: str, password: str, port: int = 22):
    ssh_cfg = profile.get("ssh", {})
    platform = resolve_platform(profile, device_type)
    if platform:
        return ScrapliSshTransport(host, platform, username, password, port=port)
    return GenericSshTransport(
        host, username, password, port=port,
        prompt=ssh_cfg.get("prompt") or r"[>#]\s*$",
        paging=ssh_cfg.get("paging"),
    )


async def collect_config(ssh_transport, profile: dict) -> str:
    commands = profile.get("ssh", {}).get("commands") or []
    if not commands:
        return ""
    outputs = await ssh_transport.exec_commands(commands)
    text = "\n".join(outputs)
    patterns = profile.get("normalize", {}).get("strip_patterns") or []
    return normalize_config(text, patterns)