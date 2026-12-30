"""Проверка парсера фикстур на реальных записях.

Эти же данные — эталон для фиксов фазы 2: разреженные ifIndex,
трёхчастный LLDP-индекс, двухчастный CDP-индекс, serial шасси.
"""
from snmprec import load_fixture, decode_value, walk


def test_vrp_sysdescr_and_sysobjectid():
    rec = load_fixture("vrp_5720")
    tag, value = rec["1.3.6.1.2.1.1.2.0"]
    assert tag == "6"
    assert value.startswith("1.3.6.1.4.1.2011")
    descr = decode_value(*rec["1.3.6.1.2.1.1.1.0"])
    assert "Huawei" in descr and "S5720" in descr


def test_ios6500_ifindex_sparse():
    rec = load_fixture("ios_6500")
    names = walk(rec, "1.3.6.1.2.1.2.2.1.2")
    assert names
    indices = sorted(int(i) for i in names)
    assert indices != list(range(1, len(indices) + 1)), \
        "ожидались разреженные ifIndex шасси — enumerate(start=1) здесь ломается"


def test_vrp_lldp_index_three_parts():
    rec = load_fixture("vrp_5720")
    chassis = walk(rec, "1.0.8802.1.1.2.1.4.1.1.5")
    assert chassis
    assert all(len(suffix.split(".")) == 3 for suffix in chassis)


def test_ios2960x_cdp_index_two_parts():
    rec = load_fixture("ios_2960x")
    device_ids = walk(rec, "1.3.6.1.4.1.9.9.23.1.2.1.1.6")
    assert device_ids
    assert all(len(suffix.split(".")) == 2 for suffix in device_ids)


def test_eltex_lldp_and_ifhighspeed():
    rec = load_fixture("eltex-mes23xx_mes2324p")
    assert walk(rec, "1.0.8802.1.1.2.1.4.1.1.5")
    assert walk(rec, "1.3.6.1.2.1.31.1.1.1.15")


def test_ce12804_entity_chassis_class():
    rec = load_fixture("vrp_ce12804-entity")
    classes = walk(rec, "1.3.6.1.2.1.47.1.1.1.1.5")
    assert classes
    assert any(value == "3" for _, value in classes.values()), \
        "entPhysicalClass=3 (chassis) должен присутствовать"