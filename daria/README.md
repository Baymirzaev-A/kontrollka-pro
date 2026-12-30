# DARIA — multi-vendor discovery и CMDB

Отдельный FastAPI-сервис сбора данных с сетевого оборудования.
Основное приложение (`app.py`, Flask) живёт своей жизнью и использует netmiko
для интерактивной консоли — DARIA его не трогает.

## Архитектура

```
app/
├── transport/          # КАК опрашиваем
│   ├── base.py         #   SnmpTransport-протокол + SnmpCredentials (per-device, fallback env)
│   ├── snmp_cli.py     #   net-snmp CLI: -On -t 1 -r 1, bulkwalk, индексы из суффикса OID
│   └── ssh.py          #   scrapli+asyncssh (платформы) / generic asyncssh (prompt из профиля)
├── vendors/            # КТО опрашиваем (только данные, не код)
│   ├── registry.yaml   #   префикс sysObjectID -> вендор
│   └── profiles/*.yaml #   default -> vendor: ssh-команды, paging, нормализация конфига
├── collectors/         # ЧТО собираем (стандартные MIB-и, вендор-специфика минимальна)
│   ├── interfaces.py   #   IF-MIB + ifXTable, join по реальному ifIndex, enum-маппинг
│   ├── neighbors.py    #   LLDP (3-частный индекс + locPortTable), CDP (2-частный)
│   ├── entity.py       #   serial шасси (ENTITY-MIB), firmware (sysDescr regex)
│   └── config.py       #   конфиг только по SSH, нормализация по профилю
├── services/discovery.py  # оркестратор: gather по устройствам, бюджет 180 с на устройство
├── queue.py / worker.py   # Redis-очередь задач; сбор в отдельном worker-контейнере
└── api/                   # REST: устройства, сканирование, история конфигов
```

Хранилища: PostgreSQL (реестр устройств, читается), Neo4j (топология),
ClickHouse (снапшоты + история интерфейсов), Redis (очередь + pub/sub `daria:device:updated`).

## Запуск

- Боевой: `docker-compose.ucmdb.yml` — `daria-api` (REST) + `daria-worker` (сбор).
- Dev без worker-контейнера: `DARIA_WORKER_INPROCESS=1` — сбор в процессе API.
- Тесты (офлайн, на записанных дампах реальных железок): `py -m pytest` из корня проекта.
  Фикстуры: `tests/fixtures/librenms/` (источник и лицензия — в README рядом).

## Как добавить вендора

1. **Реестр**: если префикса sysObjectID нет в `vendors/registry.yaml` — добавить строку.
2. **Профиль** `vendors/profiles/<vendor>.yaml`:
   - есть платформа scrapli (ядро или `scrapli-community`) → указать `ssh.platform`;
   - нет → `platform: null`, прописать `commands`, `paging`, `prompt` (generic asyncssh);
   - специфичные OID/нормализация — только если железка отклоняется от стандартных MIB-ов.
3. **Фикстура**: снять `snmpwalk -On` (или взять готовую запись), положить в `tests/fixtures/`,
   добавить golden-тест по образцу `tests/test_collectors.py`.
4. Прогнать `pytest`, проверить на живой железке.

Большинство вендоров работает без профиля вообще: стандартные IF-MIB/LLDP-MIB/ENTITY-MIB
одинаковы у всех, профиль нужен только для отклонений.

## Credentials

Per-device: колонки `snmp_community`, `snmp_v3_*` в таблице `devices` (миграция автоматическая
при старте основного приложения). NULL → fallback на env (`SNMP_COMMUNITY`, `SNMP_V3_*`).
SSH: `DEVICE_USERNAME` / `DEVICE_PASSWORD` (env). Конфиги собираются только по SSH;
SNMP-copy (CISCO-CONFIG-COPY-MIB + TFTP) удалён 2026-12-30: RW-community и plaintext-TFTP
не нужны, индустриальный стандарт (Oxidized/RANCID) — CLI по SSH.

## Транспорт SNMP

Сейчас реализация одна — CLI (`snmp_cli.py`), она же постоянный fallback.
Вторая реализация (pysnmp 7, asyncio-нативная) подключается за тем же протоколом
`SnmpTransport` переключением одной строки в оркестраторе — см. план в корне проекта.

## Известные ограничения

- Eltex MES / ZTE / QTECH / Dell / Extreme / Brocade идут через generic SSH —
  paging и prompt проверить на живых железках (профили помечены).
- Фикстуры LibreNMS чужих прошивок; финальная верификация на своём железе желательна.
- Ghost-узлы соседей (`unresolved: true`) схлопываются при сборе устройства-соседа;
  до первого сбора топология может показывать имя вместо IP.