"""Golden-тесты коллекторов на реальных дампах (FixtureSnmpTransport)."""
import pytest

from app.collectors import collect_interfaces, collect_neighbors, collect_serial, collect_firmware
from app.collectors.interfaces import IF_NAME, IF_DESCR
from app.collectors.neighbors import _port_name
from fixture_transport import FixtureSnmpTransport


def test_port_name_mac_falls_back_to_desc():
    assert _port_name("AA:C1:AB:E9:A0:B1", "eth1", "315") == "eth1"
    assert _port_name("GigabitEthernet0/0/1", "uplink", "1") == "GigabitEthernet0/0/1"
    assert _port_name(None, "eth2", "317") == "eth2"
    assert _port_name(None, None, "317") == "317"


@pytest.mark.asyncio
async def test_interfaces_vrp_join_and_statuses():
    t = FixtureSnmpTransport("vrp_5720")
    ifaces = await collect_interfaces(t)
    names = await t.walk(IF_NAME)
    assert len(ifaces) == len(names)
    assert {i["index"] for i in ifaces} == {int(k) for k in names}
    assert all(i["admin_status"] in ("up", "down", "testing") for i in ifaces)
    assert all(i["oper_status"] in ("up", "down", "testing", "dormant", "notPresent", "lowerLayerDown")
               for i in ifaces)
    assert any(i["speed"] == 10_000_000_000 for i in ifaces), "10G из ifHighSpeed"
    assert any(i["type"] == "ethernetCsmacd" for i in ifaces)


@pytest.mark.asyncio
async def test_interfaces_ios6500_sparse_indices():
    t = FixtureSnmpTransport("ios_6500")
    ifaces = await collect_interfaces(t)
    descrs = await t.walk(IF_DESCR)
    assert {i["index"] for i in ifaces} == {int(k) for k in descrs}
    indices = sorted(i["index"] for i in ifaces)
    assert indices != list(range(1, len(indices) + 1))


@pytest.mark.asyncio
async def test_interfaces_eltex():
    t = FixtureSnmpTransport("eltex-mes23xx_mes2324p")
    ifaces = await collect_interfaces(t)
    assert ifaces
    assert any(i["admin_status"] == "up" for i in ifaces)
    assert max(i["speed"] for i in ifaces) >= 1_000_000_000


@pytest.mark.asyncio
async def test_lldp_vrp_local_port_resolved():
    t = FixtureSnmpTransport("vrp_5720")
    neighbors = await collect_neighbors(t)
    lldp = [n for n in neighbors if n["protocol"] == "LLDP"]
    assert lldp
    assert all(n["local_port"] != "unknown" for n in lldp)
    assert any(n["local_port"].startswith(("GigabitEthernet", "XGigabitEthernet", "10GE"))
               for n in lldp), "имя локального порта из lldpLocPortTable"
    assert all(n["remote_port"] != "unknown" for n in lldp)
    assert all(n["neighbor_id"] for n in lldp)


@pytest.mark.asyncio
async def test_cdp_ios2960x():
    t = FixtureSnmpTransport("ios_2960x")
    neighbors = await collect_neighbors(t)
    cdp = [n for n in neighbors if n["protocol"] == "CDP"]
    assert cdp
    # точный join: ifIndex 10103 → ifName Gi1/0/3 (на стеке IOS ifName короткий)
    assert {n["local_port"] for n in cdp} == {
        "Gi1/0/3", "Gi1/0/4", "Gi1/0/5", "Gi1/0/52", "Gi3/0/3", "Gi3/0/4", "Gi3/0/52"}
    assert all(n["remote_port"] != "unknown" for n in cdp)
    assert all(n["platform"] != "unknown" for n in cdp)


@pytest.mark.asyncio
async def test_lldp_eltex():
    t = FixtureSnmpTransport("eltex-mes23xx_mes2324p")
    neighbors = await collect_neighbors(t)
    assert any(n["protocol"] == "LLDP" for n in neighbors)


@pytest.mark.asyncio
async def test_serial_vrp_chassis():
    t = FixtureSnmpTransport("vrp_5720")
    assert await collect_serial(t) == "2102359576DMHC000120"


@pytest.mark.asyncio
async def test_serial_ce12804_chassis():
    t = FixtureSnmpTransport("vrp_ce12804-entity")
    serial = await collect_serial(t)
    assert serial != "Unknown" and len(serial) > 5


@pytest.mark.asyncio
async def test_firmware_vrp():
    t = FixtureSnmpTransport("vrp_5720")
    fw = await collect_firmware(t)
    assert "V200R010" in fw


@pytest.mark.asyncio
async def test_firmware_ios():
    t = FixtureSnmpTransport("ios_2960x")
    fw = await collect_firmware(t)
    assert fw != "Unknown"