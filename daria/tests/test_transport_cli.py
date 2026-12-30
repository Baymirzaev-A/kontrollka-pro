import pytest

from app.transport.base import SnmpCredentials
from app.transport.snmp_cli import CliSnmpTransport, parse_output, subtree
from fixture_transport import FixtureSnmpTransport


def test_parse_string_quotes_and_escapes():
    out = '.1.3.6.1.2.1.1.5.0 = STRING: "switch-01"\n'
    assert parse_output(out) == {"1.3.6.1.2.1.1.5.0": "switch-01"}
    out = '.1.3.6.1.2.1.1.5.0 = STRING: "a\\"b"\n'
    assert parse_output(out)["1.3.6.1.2.1.1.5.0"] == 'a"b'


def test_parse_numeric_types():
    out = (
        ".1.3.6.1.2.1.2.2.1.3.1 = INTEGER: 6\n"
        ".1.3.6.1.2.1.2.2.1.5.1 = Gauge32: 1000000000\n"
        ".1.3.6.1.2.1.31.1.1.1.6.1 = Counter64: 123456789012\n"
        ".1.3.6.1.2.1.4.20.1.1.10.0.0.1 = IpAddress: 10.0.0.1\n"
        ".1.3.6.1.2.1.1.2.0 = OID: .1.3.6.1.4.1.2011.2.23.291\n"
        ".1.3.6.1.2.1.1.3.0 = Timeticks: (28156805) 3 days, 6:33:28.05\n"
    )
    rec = parse_output(out)
    assert rec["1.3.6.1.2.1.2.2.1.3.1"] == "6"
    assert rec["1.3.6.1.2.1.2.2.1.5.1"] == "1000000000"
    assert rec["1.3.6.1.2.1.31.1.1.1.6.1"] == "123456789012"
    assert rec["1.3.6.1.2.1.4.20.1.1.10.0.0.1"] == "10.0.0.1"
    assert rec["1.3.6.1.2.1.1.2.0"] == "1.3.6.1.4.1.2011.2.23.291"
    assert rec["1.3.6.1.2.1.1.3.0"] == "28156805"


def test_parse_hex_string():
    out = (
        ".1.0.8802.1.1.2.1.4.1.1.5.0.1.1 = Hex-STRING: 14 A0 F8 CF AF 39\n"
        ".1.3.6.1.2.1.1.1.0 = Hex-STRING: 48 75 61 77 65 69\n"
    )
    rec = parse_output(out)
    assert rec["1.0.8802.1.1.2.1.4.1.1.5.0.1.1"] == "14:A0:F8:CF:AF:39"
    assert rec["1.3.6.1.2.1.1.1.0"] == "Huawei"


def test_parse_multiline_string():
    out = '.1.3.6.1.2.1.1.1.0 = STRING: "line1\nline2"\n'
    assert parse_output(out)["1.3.6.1.2.1.1.1.0"] == "line1\nline2"
    out = '.1.3.6.1.2.1.1.1.0 = STRING: "a\nb\nc"\n'
    assert parse_output(out)["1.3.6.1.2.1.1.1.0"] == "a\nb\nc"


def test_parse_skips_errors():
    out = (
        ".1.3.6.1.2.1.99.1 = No Such Object available on this agent at this OID\n"
        ".1.3.6.1.2.1.2.2.1.2.1 = STRING: Gi0/1\n"
        "No more variables left in this MIB View\n"
    )
    assert parse_output(out) == {"1.3.6.1.2.1.2.2.1.2.1": "Gi0/1"}


def test_subtree_multipart_index():
    rec = {
        "1.0.8802.1.1.2.1.4.1.1.5.8626.14.1": "mac",
        "1.0.8802.1.1.2.1.4.1.1.5.8626.49.1": "mac2",
        "1.0.8802.1.1.2.1.3.7.1.3.1": "Gi0/0/1",
    }
    result = subtree(rec, "1.0.8802.1.1.2.1.4.1.1.5")
    assert result == {"8626.14.1": "mac", "8626.49.1": "mac2"}


def test_commands_v1_v2c_v3():
    t1 = CliSnmpTransport("10.0.0.1", SnmpCredentials(version="v1", community="public"))
    assert t1.walk_command("1.3.6.1.2.1.2.2")[0] == "snmpwalk"
    assert "-v1" in t1.walk_command("1.3.6.1.2.1.2.2")

    t2 = CliSnmpTransport("10.0.0.1", SnmpCredentials(version="v2c", community="secret"))
    cmd = t2.walk_command("1.3.6.1.2.1.2.2")
    assert cmd[0] == "snmpbulkwalk"
    assert "-v2c" in cmd and "secret" in cmd
    assert "-On" in cmd and "-t" in cmd and "-r" in cmd

    t3 = CliSnmpTransport("10.0.0.1", SnmpCredentials(
        version="v3", v3_user="daria", v3_auth_password="authpass", v3_priv_password="privpass"))
    cmd = t3.get_command("1.3.6.1.2.1.1.1.0")
    assert cmd[0] == "snmpget"
    assert "-v3" in cmd and "daria" in cmd and "authpass" in cmd and "privpass" in cmd


def test_credentials_from_device(monkeypatch):
    monkeypatch.setenv("SNMP_COMMUNITY", "env-community")
    monkeypatch.setenv("SNMP_V3_USER", "env-user")
    creds = SnmpCredentials.from_device({"snmp_version": "v2c", "snmp_community": "dev-community"})
    assert creds.community == "dev-community"
    creds = SnmpCredentials.from_device({"snmp_version": "v3"})
    assert creds.community == "env-community"
    assert creds.v3_user == "env-user"
    assert creds.version == "v3"


@pytest.mark.asyncio
async def test_run_timeout_kills_process():
    import sys
    import time
    t = CliSnmpTransport("10.255.255.1", SnmpCredentials())
    cmd = [sys.executable, "-c", "import time; time.sleep(30)"]
    start = time.monotonic()
    out = await t._run(cmd, timeout=0.5)
    assert out is None
    assert time.monotonic() - start < 5, "зависший процесс должен убиваться по таймауту"


@pytest.mark.asyncio
async def test_fixture_transport_vrp():
    t = FixtureSnmpTransport("vrp_5720")
    assert (await t.get("1.3.6.1.2.1.1.2.0")).startswith("1.3.6.1.4.1.2011")
    names = await t.walk("1.3.6.1.2.1.2.2.1.2")
    assert names and all("." not in k or k.count(".") >= 0 for k in names)
    chassis = await t.walk("1.0.8802.1.1.2.1.4.1.1.5")
    assert chassis and all(len(k.split(".")) == 3 for k in chassis)


@pytest.mark.asyncio
async def test_fixture_transport_ios6500_sparse():
    t = FixtureSnmpTransport("ios_6500")
    names = await t.walk("1.3.6.1.2.1.2.2.1.2")
    indices = sorted(int(i) for i in names)
    assert indices != list(range(1, len(indices) + 1))