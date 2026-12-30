import pytest

from app.collectors.config import build_ssh_transport, collect_config, normalize_config
from app.transport.ssh import GenericSshTransport, ScrapliSshTransport
from app.vendors import get_profile, resolve_platform, resolve_vendor
from snmprec import load_fixture


def test_resolve_vendor_from_fixtures():
    for name, expected in [
        ("vrp_5720", "huawei"),
        ("ios_2960x", "cisco"),
        ("iosxe_c9300", "cisco"),
        ("eltex-mes23xx_mes2324p", "eltex"),
        ("routeros_crs317", "mikrotik"),
        ("junos_ex4200-24t-vc", "juniper"),
        ("arista_eos_dcs-7010tx-48-dc", "arista"),
        ("nxos_n9k-c93180yc-fx3", "cisco"),
    ]:
        rec = load_fixture(name)
        _, sys_object_id = rec["1.3.6.1.2.1.1.2.0"]
        assert resolve_vendor(sys_object_id) == expected, name


def test_resolve_vendor_unknown_and_edge():
    assert resolve_vendor(None) == "unknown"
    assert resolve_vendor("1.3.6.1.4.1.99999.1") == "unknown"
    assert resolve_vendor("1.3.6.1.4.1.3902.3.1") == "zte"
    assert resolve_vendor("1.3.6.1.4.1.27514.1") == "qtech"
    assert resolve_vendor(".1.3.6.1.4.1.2011.2.23") == "huawei"


def test_profile_inheritance():
    huawei = get_profile("huawei")
    assert huawei["ssh"]["platform"] == "huawei_vrp"
    assert huawei["ssh"]["commands"] == ["display current-configuration"]
    assert huawei["normalize"]["strip_patterns"]  # унаследовано от default

    unknown = get_profile("nonexistent-vendor")
    assert unknown["ssh"]["commands"] == ["show running-config"]

    assert get_profile("linux")["ssh"]["commands"] == []


def test_frr_profile():
    frr = get_profile("frr")
    assert frr["ssh"]["commands"] == ["show running-config"]
    assert frr["ssh"]["paging"] == "terminal length 0"
    assert resolve_platform(frr, "frr") is None  # generic asyncssh, vtysh


def test_resolve_platform():
    cisco = get_profile("cisco")
    assert resolve_platform(cisco, "cisco_ios") == "cisco_iosxe"
    assert resolve_platform(cisco, "cisco_nxos") == "cisco_nxos"
    eltex = get_profile("eltex")
    assert resolve_platform(eltex, "eltex_esr") == "eltex_esr"
    assert resolve_platform(eltex, "eltex") is None


def test_build_ssh_transport():
    cisco = get_profile("cisco")
    t = build_ssh_transport("10.0.0.1", cisco, "cisco_ios", "u", "p")
    assert isinstance(t, ScrapliSshTransport) and t.platform == "cisco_iosxe"
    eltex = get_profile("eltex")
    t = build_ssh_transport("10.0.0.1", eltex, "eltex", "u", "p")
    assert isinstance(t, GenericSshTransport) and t.paging == "terminal length 0"


def test_normalize_config():
    raw = (
        "Building configuration...\n"
        "Current configuration : 1234 bytes\n"
        "! Last configuration change at 10:00:00 UTC Mon Dec 28 2026\n"
        "ntp clock-period 17179869\n"
        "hostname switch-01\n"
        "interface Gi0/1\n"
        " description uplink\n"
    )
    result = normalize_config(raw, get_profile("cisco")["normalize"]["strip_patterns"])
    assert "Building configuration" not in result
    assert "Last configuration" not in result
    assert "ntp clock-period" not in result
    assert "hostname switch-01" in result
    assert "description uplink" in result


class FakeSshTransport:
    def __init__(self, outputs):
        self.outputs = outputs
        self.commands = None

    async def exec_commands(self, commands):
        self.commands = commands
        return self.outputs


@pytest.mark.asyncio
async def test_collect_config_joins_and_normalizes():
    profile = get_profile("cisco")
    fake = FakeSshTransport(["Building configuration...\nhostname r1\n", "interface Gi0/1\n"])
    config = await collect_config(fake, profile)
    assert fake.commands == ["show running-config"]
    assert "hostname r1" in config and "interface Gi0/1" in config
    assert "Building configuration" not in config


@pytest.mark.asyncio
async def test_collect_config_linux_skips():
    assert await collect_config(FakeSshTransport([]), get_profile("linux")) == ""