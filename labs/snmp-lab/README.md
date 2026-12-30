# SNMP-лаба для проверки DARIA (containerlab + FRR)

3 виртуальных коммутатора (FRR + net-snmp + lldpd) в сети `kontrollka_network`,
чтобы DARIA опрашивала их напрямую. Проверено вживую 2026-12-30:
разреженные ifIndex, up/up, LLDP с 3-частными индексами, резолвинг соседей.

cEOS/Oblakoteka не использован: образ Arista требует аккаунта и не тянется
автоматически; FRR-образ лёгкий (~211 МБ) и проверен.

## Требования

- Linux-хост с Docker и контейнерами kontrollka (сеть `kontrollka_network`, 172.18.0.0/16).
- containerlab >= 0.84 (`dpkg -i containerlab_*_linux_amd64.deb` с GitHub releases).
- ~1 ГБ свободного диска.

## Развёртывание

```bash
cd labs/snmp-lab
docker build -t frr-snmp:latest .
# DEVICE_PASSWORD из .env kontrollka попадёт в узлы как пароль admin (консоль работает)
set -a; . ../../.env; set +a
sudo -E containerlab deploy -t snmp-lab.clab.yml
# регистрация устройств в реестре
docker exec -i kontrollka_db psql -U kontrollka -d kontrollka < devices.sql
# запуск сбора
curl -sk -X POST https://localhost:8000/api/discovery/collect-all
# проверка
bash check.sh
```

## Что важно

- **SSH-пароль узлов** = `DEVICE_PASSWORD` из env (через `LAB_SSH_PASSWORD` в топологии).
  Shell пользователя admin — **vtysh**: команды FRR (`show run`, `show ip route`), не Linux.
- **LLDP только на data-портах** (`lldpd -I eth2` / `-I eth1,eth2`): eth0 — общий mgmt-bridge,
  иначе все узлы видят друг друга через eth0 и топология засоряется.
- SNMP: community `public` (v2c), snmpd + lldpd через AgentX (LLDP-MIB).
- Вендор определяется как Linux (sysObjectID net-snmp 1.3.6.1.4.1.8072) — конфиги не собираются
  (linux-профиль), serial Unknown. Лаба проверяет SNMP-транспорт/коллекторы/топологию,
  но не SSH-сбор конфигов и не ENTITY-MIB — для них нужно реальное сетевое железо.
- Перезапуск lldpd после деплоя иногда нужен: первый запуск до готовности линков
  может не начать передачу (`killall lldpd; lldpd -x -I <порты>`).

## Удаление

```bash
sudo containerlab destroy -t snmp-lab.clab.yml
docker exec kontrollka_db psql -U kontrollka -d kontrollka -c "DELETE FROM devices WHERE name IN ('spine-1','spine-2','leaf-1')"
```