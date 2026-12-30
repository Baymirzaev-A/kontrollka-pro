# План рефакторинга DARIA: универсальный сбор данных

Дата: 2026-12-30. Ветка: `feature/ucmdb`.
Цель: неблокирующий, проверяемый, вендор-универсальный сбор (SNMP + SSH) в DARIA
без изменения контракта хранения (Neo4j / ClickHouse / Redis / UI) и без затрагивания
основного приложения (`app.py` остаётся на netmiko — интерактивная консоль).

---

## Диагноз (подтверждено кодом)

| Проблема | Где |
|---|---|
| Устройства собираются последовательно (`for device: await`), семафоры 200/50 не насыщаются | `discovery.py: collect_all_devices()` |
| Синхронный `ConnectHandler` внутри `async def` блокирует event loop (gunicorn `-w 1`) | `discovery.py: _get_config_ssh()` |
| `snmpget/snmpwalk -Oqv`: нет `-t/-r` (мёртвое устройство висит ~6 с на запрос), теряются индексы OID | `discovery.py: _snmp_get/_snmp_walk/_snmp_set` |
| v1 молча становится v2c; community глобальная из env, per-device нет | `_snmp_*`, модель `devices` (database.py:32 — только `snmp_version`) |
| ifIndex = `enumerate(names, start=1)` вместо реального индекса из суффикса OID; 7 snmpget-процессов на порт | `_get_interfaces()` |
| `admin_status`/`oper_status` не собираются → вечный "unknown" в UI | `_get_interfaces()` → `_save_*` |
| LLDP/CDP: одночастный индекс `range(1,100)`; реальный LLDP — 3-частный, CDP — 2-частный | `_get_lldp_neighbors()`, `_get_cdp_neighbors()` |
| Узел-сосед keyed по `sysName` → мусорные дубли в Neo4j | `_save_to_neo4j()`: `MERGE (n:Device {ip: $neighbor_id})` |
| Cisco config-copy: колонки сдвинуты относительно CISCO-CONFIG-COPY-MIB (Protocol=1, SourceFileType=2, DestFileType=3, ServerAddress=4, FileName=5, State=9, RowStatus=14); polling не той колонки | `CONFIG_MIBS['cisco']`, `_get_config_snmp()` |
| Знание о вендорах в 4 местах: if-цепочка `_get_vendor()` (5 вендоров), мёртвая `_vendor_from_oid()` (20, не вызывается), `vendor_oids.yaml`, словари `CONFIG_MIBS` + `commands` | `discovery.py`, `oid_resolver.py` |
| `netmikro` в requirements, но нигде не импортируется; `'linux': 'cat /etc/passwd'` — не конфиг | requirements, `_get_config_ssh()` |
| Сбор крутится в API-процессе, конкурирует с запросами | `start_scan()` + gunicorn `-w 1` |

Уже готово (не переделывать): `config_history` в `api/devices.py`; ClickHouse-запрос интерфейсов валиден.

---

## Целевая архитектура

```
daria/app/
├── transport/
│   ├── base.py          # протоколы: SnmpTransport.get/walk/bulk → {index: value}
│   │                    #           SshTransport.exec(commands) → outputs
│   ├── snmp_cli.py      # реализация №1: snmpget/snmpbulkwalk -On -t 1 -r 1,
│   │                    # честный v1/v2c/v3, парсинг суффикса OID = индекс
│   ├── snmp_pysnmp.py   # реализация №2 (позже): pysnmp 7, asyncio-нативный
│   └── ssh_scrapli.py   # scrapli + asyncssh; платформа/команды из профиля вендора
├── vendors/
│   ├── registry.yaml    # префикс sysObjectID (+ regex sysDescr) → вендор → профиль
│   └── profiles/        # default.yaml → huawei.yaml → huawei_s5731.yaml → device override
│       └── *.yaml       # fallback-OID, ssh-команды, paging, нормализация конфига,
│                        # параметры config-copy MIB
├── collectors/
│   ├── base.py          # коллектор декларирует нужные walk-колонки; получает joined-данные
│   ├── interfaces.py    # IF-MIB + ifXTable, join по реальному ifIndex, enum-маппинг
│   ├── neighbors.py     # LLDP (3-частный индекс + lldpLocPortTable), CDP (2-частный)
│   ├── entity.py        # serial: entPhysicalClass=chassis; firmware: SoftwareRev + regex профиля
│   └── config.py        # конфиг только по SSH (scrapli/generic), нормализация + дедуп истории
└── services/
    └── discovery.py     # оркестратор: gather по устройствам, бюджеты времени, запись в БД
```

Принципы:
1. **Стандартные MIB-и — дефолт, профиль — только отклонения.** Новый вендор, честно
   реализующий IF-MIB/LLDP-MIB/ENTITY-MIB, работает без строки в профилях (capability probing).
2. **Один bulkwalk на колонку на устройство**, коллекторы получают уже joined-данные
   (модель snmp_exporter: walk-списки + lookups по индексу).
3. **Наследование профилей** `default → vendor → model → device` (модель шаблонов Zabbix).
4. **Контракт геттеров как у NAPALM, реализация своя** — коллектор не знает, SNMP это или SSH.
5. **CLI остаётся fallback навсегда**, pysnmp 7 — переключение одной строкой, не на критическом пути.

Заимствуем: LibreNMS — OS-определение как данные; snmp_exporter — join по суффиксу OID;
Netdisco/SNMP::Info — разбор LLDP/CDP-индексов; Oxidized — per-OS команды + нормализация конфигов;
Zabbix — LLD и per-device credentials.

---

## Фазы

### Фаза 0 — фикстуры и чистка (без изменения поведения)
- [x] Фикстуры получены из открытого источника: `daria/tests/fixtures/librenms/` —
      10 записей реальных железок из LibreNMS `tests/snmpsim` (формат `.snmprec`: `OID|type|value`).
      Покрытие: Huawei S5720 + шасси CE12804, Cisco 2960x (CDP) + шасси 6500 + C9300,
      Eltex MES2324P (LLDP), Juniper EX4200 VC, MikroTik CRS317 (LLDP), Arista 7010TX, Nexus 93180YC.
      Описание и пробелы — в `fixtures/librenms/README.md` (лицензия источника GPL-3.0, сохранять атрибуцию).
- [x] Парсер фикстур `.snmprec` → `{oid: (tag, value)}`: `daria/tests/snmprec.py`
      (`load_fixture`, `decode_value`, `walk` по суффиксу).
- [x] Убрать `netmikro` из обоих requirements (не используется).
- [x] Убрать `'linux': 'cat /etc/passwd'` из словаря команд.
- [x] Каркас `daria/tests/` + pytest: `requirements-dev.txt`, `pytest.ini`,
      6 тестов парсера на фикстурах — зелёные (разреженные ifIndex 6500,
      3-частный LLDP, 2-частный CDP, chassis-класс подтверждены данными).
- [ ] (Желательно, не блокер) Свои дампы с живых S5731/Eltex нашей прошивки в
      `fixtures/live/` — финальная верификация в конце фаз 2–3. ZTE — только живой дамп.

**Проверка:** дампы лежат (готово), `pytest` запускается (пустой набор — ок).

### Фаза 1 — транспорт SNMP
- [x] `transport/base.py`: протокол `get(oid) -> value`, `walk(base_oid) -> {index_suffix: value}`,
      `SnmpCredentials` (from_env / from_device: per-device значения, NULL → env).
- [x] `transport/snmp_cli.py`: `snmpbulkwalk -On -t 1 -r 1` (v2c/v3), `snmpwalk` для v1,
      честный `-v1`, парсинг числовых OID (STRING/Hex-STRING/INTEGER/OID/Timeticks/многострочные),
      суффикс после base = индекс (строкой, многочастные индексы). Таймаут процесса, kill при зависании.
- [x] Per-device credentials: колонки `snmp_community`, `snmp_v3_*` в модели `devices`
      (database.py) + авто-миграция `_migrate_schema()` в init_db (create_all не добавляет колонки);
      fallback на env. Smoke-тест на старой схеме SQLite — OK.
- [x] Юнит-тесты: 16 passed (парсер CLI-вывода, команды v1/v2c/v3, credentials,
      FixtureSnmpTransport на дампах vrp_5720/ios_6500).
- [ ] Ручной прогон против живой железки (когда будет доступ): недоступный IP ~2 с.
      Подключение discovery к новому транспорту — фаза 2.

**Проверка:** `pytest` — 16 passed.

### Фаза 2 — коллекторы поверх транспорта
- [x] `collectors/interfaces.py`: walk ifName/ifDescr/ifType/ifSpeed/ifAdminStatus/ifOperStatus +
      ifXTable (ifHighSpeed, ifAlias); join по реальному ifIndex; enum-маппинг
      (ifType → строка, admin/oper → up/down/testing); скорости >4G из ifHighSpeed (Мбит/с → бит/с).
- [x] `collectors/neighbors.py`: LLDP — 3-частный индекс + lldpLocPortTable для имени локального порта;
      CDP — 2-частный индекс + ifName/ifDescr по ifIndex.
- [x] `collectors/entity.py`: serial — entPhysicalClass=chassis(3) → entPhysicalSerialNum
      (fallback: первый непустой); firmware — regex по sysDescr (паттерны перенесены).
- [x] Оркестратор: `asyncio.gather` по устройствам, device-семафор 20, per-device бюджет 180 с
      (`_collect_with_budget`); discovery подключён к CliSnmpTransport + SnmpCredentials.from_device;
      мёртвые методы старых коллекторов и `_snmp_walk` удалены. Конфиг — пока legacy-путь (фаза 3).
- [x] Golden-тесты на фикстурах: индексы vrp/ios6500, up/up, 10G, LLDP vrp/eltex,
      CDP 2960x (точный join ifIndex→ifName), serial шасси vrp/ce12804, firmware.
      Тест kill зависшего процесса по таймауту.

**Проверка:** `pytest` — 27 passed. На живой сети (когда будет доступ): параллельный сбор,
одно «мёртвое» устройство не тормозит остальные; конфиг пока собирается старым путём.

### Фаза 3 — вендоры и конфиги (SSH без netmiko)
- [x] `vendors/registry.yaml`: 41 префикс sysObjectID → вендор (включая ZTE/QTECH/BDCOM/SNR);
      if-цепочка `_get_vendor` удалена, вендор резолвится реестром.
- [x] `vendors/profiles/*.yaml` (19 профилей): наследование default→vendor через deep merge;
      ssh-команды, paging, prompt, нормализация. Покрыты scrapli-платформы: cisco_iosxe/nxos/iosxr/asa,
      juniper_junos, arista_eos, huawei_vrp/smartax, eltex_esr, mikrotik_routeros, fortinet_fortios,
      nokia_sros/srlinux, alcatel_aos, hp_comware, aruba_aoscx, dlink_os (проверено инстанцированием).
      Eltex MES/ZTE/QTECH/Dell/Extreme/Brocade — generic asyncssh + prompt из профиля.
- [x] `transport/ssh.py`: ScrapliSshTransport (AsyncScrapli + asyncssh, таймауты transport/ops)
      и GenericSshTransport (shell-сессия, чтение до промпта, paging). Импорт ленивый.
- [x] `collectors/config.py`: SSH-first; SNMP-copy только Cisco — колонки исправлены по
      CISCO-CONFIG-COPY-MIB (Protocol=1, SourceFileType=2 running=3, DestFileType=3 network=1,
      Server=4, File=5, State=9, RowStatus=14 createAndGo/destroy), polling state, destroy в finally.
      **2026-12-30: SNMP-copy и TFTP удалены полностью** — конфиг только по SSH.
- [x] История конфигов: дедупликация подряд идущих одинаковых в `/api/devices/{id}`
      (запись истории = реальное изменение; схема ClickHouse не менялась).
- [x] `netmiko`, `paramiko` убраны из `daria/requirements.txt`; добавлены
      `scrapli[asyncssh]==2024.7.30`, `scrapli-community==2024.7.30` (пин: новый scrapli
      собирает нативную libscrapli и не поддерживает Windows AMD64; asyncssh-транспорт pure-Python).
- [x] Тесты: реестр на sysObjectID из 8 фикстур, наследование профилей, resolve_platform,
      нормализация, collect_config с fake-транспортом. 35 passed.
- [ ] Живая проверка: сбор конфига Cisco/Huawei/Eltex MES (paging generic-профилей проверить
      на железке); event loop не блокируется при «мёртвом» SSH-устройстве.
- Примечание: `oid_resolver.py` и `vendor_oids.yaml` больше не импортируются — удалить после
      живой верификации фаз 2–3.

**Проверка:** `pytest` — 35 passed; синтаксис discovery/devices OK. Живой прогон — по доступу.

### Фаза 4 — идентичность соседей и вынос сбора из API
- [x] Резолвинг соседа: собираем собственный lldpLocChassisId устройства; сосед ищется
      по chassis-id / sysname / name / ip среди реальных узлов (`_resolve_neighbor_ip`).
      Не найден — ghost-узел `{ip: "lldp:<chassis>", unresolved: true}`; при сборе устройства
      с таким chassis-id ghost схлопывается (рёбра переносятся, узел удаляется).
      `MERGE (n:Device {ip: sysName})` убран.
- [x] API `/api/devices`: список фильтрует unresolved; соседи-ghost показываются по sysname.
- [x] Сбор вынесен из API: очередь на Redis (`app/queue.py`, список `daria:tasks` + статусы),
      worker-контейнер `daria-worker` (`python -m app.worker`, тот же образ).
      API ставит задачи и читает статусы; dev-режим `DARIA_WORKER_INPROCESS=1` — старое поведение.
      Удалён сломанный эндпоинт `/task/{id}/status` (импортировал несуществующий celery_app;
      фронтом не использовался — фронт ходит в Flask `/api/task/<id>/status`).
- [x] Тесты диспетчеризации worker (single/all/failure) с fake-очередью. 38 passed.
- [ ] Живая проверка: топология связная, ghost схлопываются, долгий сбор не влияет на API.

**Проверка:** `pytest` — 38 passed; compose YAML валиден. Живой прогон — по доступу.

### Фаза 5 — доводка
- [x] Документация: `daria/README.md` — архитектура, запуск, как добавить вендора
      (реестр + профиль + фикстура + тест), credentials, переключение транспорта.
- [ ] (Опционально) `transport/snmp_pysnmp.py` на pysnmp 7 за тем же протоколом; CLI — fallback.
- [ ] (Опционально) новые коллекторы-плагины: PoE, DOM-оптика, BGP — по той же схеме.
- [ ] (Опционально) удалить неиспользуемые `oid_resolver.py` / `vendor_oids.yaml`
      после живой верификации.

---

## Живой прогон (2026-12-30, VM linux-server)

Лаба: containerlab 0.84.0, 3 узла FRR (quay.io/frrouting/frr:containerlab-10.7.1)
+ snmpd/lldpd (образ frr-snmp, Alpine), spine-1/spine-2/leaf-1,
mgmt в сети kontrollka_network (172.18.0.101–103). Файлы лабы: `~/snmp-lab` на VM
(топология по мотивам test-assignment/dc-mini; cEOS не использован — образ требует
аккаунта Arista, на VM мало диска). Устройства зарегистрированы в Postgres (id 6–8).

Подтверждено вживую:
- SNMP-транспорт: сбор 8 устройств параллельно, недоступные (10.0.0.x) не тормозят сбор.
- Интерфейсы: реальные разреженные ifIndex (1, 2, 315, 317), enum-маппинг
  (softwareLoopback/ethernetCsmacd), admin/oper = up/up, скорости корректны.
- LLDP: 3-частные индексы разобраны, имена портов из locPortTable/remPortDescr,
  соседи резолвятся в реальные узлы — **ghost-узлов нет**, рёбра точно соответствуют
  физическим линкам лабы (leaf-1:eth1↔spine-1:eth2 и т.д.).
- Worker через Redis-очередь: API отвечает мгновенно, сбор в отдельном контейнере.

Найдено и исправлено живым прогоном (коммиты 1395165, d5ebcf6):
- worker не инициализировал Neo4j/ClickHouse (это делал lifespan API) — фикс в worker.main();
- `get_neo4j_driver()` вызывал async verify_connectivity без await — убрано;
- LLDP local/remote port показывал MAC (PortId subtype=mac) — теперь PortDescr.

Осталось проверить на реальном сетевом железе (не Linux-лабе):
- SSH-сбор конфигов (scrapli/generic) — linux-профиль конфиги не собирает;
- serial шасси (ENTITY-MIB), firmware вендорских regex;
- paging generic-профилей Eltex MES/ZTE/QTECH.
Известное ограничение: устаревшие рёбра CONNECTS_TO не удаляются автоматически
(при смене представления порта старые рёбра остаются; на лабе почищены разово).

---

## Доводка 2026-12-30 (вечер)

- ClickHouse: все execute (worker + API) обёрнуты в `asyncio.to_thread` — loop не блокируется.
- Neo4j: интерфейсы и рёбра пишутся батчами UNWIND (вместо запроса на каждый интерфейс/ребро).
- **Neo4j Community (GPLv3) вместо enterprise** — enterprise-функции не использовались;
  store пересоздан (с одобрения пользователя), топология пересобрана сбором.
- **SNMPv3 проверен вживую**: spine-2 переведён на v3 (authPriv SHA/AES, per-device credentials
  в БД), одиночный сбор completed, снапшот обновлён. Ранее v3 не тестировался — теперь да.
- Соседи: API отдаёт `neighbor_name` + `device_id` (если сосед есть в базе), вкладка «Соседи»
  показывает имя ссылкой на `/device/<id>`.
- Лаба: snmpd.conf содержит v3-пользователя (лабораторные credentials) для воспроизводимости.

## Критерии готовности (сквозные)
1. State up/up в UI, 10G-скорости корректны.
2. Соседи непустые, узлы в Neo4j без мусорных дублей.
3. Serial = шасси, firmware распознан.
4. Вкладка «Конфигурации»: история версий, diff без шума.
5. Event loop не блокируется: параллельный сбор с «мёртвым» SSH-устройством не тормозит остальные.
6. Недоступное устройство отваливается за свой таймаут (~2 с SNMP), а не за 6 с × N запросов.
7. `pytest daria/tests` зелёный на фикстурах всех вендоров.

## Что НЕ меняется
- `app.py` и его netmiko (консоль, скрипты, dynamic device types).
- Схемы ClickHouse (`device_snapshots`, `interface_history`) и контракт `/api/devices/{id}`
  (добавления полей — можно, удаления — нельзя).
- Redis-канал `daria:device:updated` и SocketIO-мост во Flask.
- Основной docker-compose; правки только в `docker-compose.ucmdb.yml` (worker-сервис, фаза 4).

## Риски
| Риск | Митигция |
|---|---|
| Eltex/ZTE нет в scrapli-community | generic-драйвер + промпт/команды в нашем YAML-профиле; проверить на фикстуре конфига |
| pysnmp 7 «опять не взлетит» | не на критическом пути: CLI — первая и постоянная реализация |
| Фикстуры чужие (LibreNMS, GPL), прошивки могут отличаться от наших | парсер/индексы стандартные; свои дампы с живых S5731/Eltex — финальная верификация; ZTE — только живой дамп |
| Миграция per-device credentials трогает общее приложение | колонки nullable + fallback на env; поведение старых устройств не меняется |
| SNMP-copy конфигов требует RW-community и plaintext-TFTP | **Решение 2026-12-30: SNMP-copy удалён полностью**, конфиг только по SSH (как Oxidized/RANCID); TFTP-сервис убран из compose |

## Порядок работ
Фазы строго по номерам; внутри фазы — задачи сверху вниз. Каждая фаза заканчивается
проверкой из своего блока и коммитом. Фаза 0 требует участия пользователя (дампы с железок).