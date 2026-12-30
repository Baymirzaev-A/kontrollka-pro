# Kontrollka PRO — корпоративная система управления сетевым оборудованием и серверами

**Kontrollka PRO** — веб-приложение для централизованного управления сетевым оборудованием
и Linux-серверами: интерактивная консоль, скрипты, конфигурации с diff-сравнением,
автоматический сбор данных (DARIA), топология сети, статусы в реальном времени и полный аудит.

---

## 📸 Скриншоты

![Главная страница](images/status.jpg)

![Консоль](images/console.jpg)

![Скрипты](images/scripts.jpg)

![Конфигурации](images/configs.jpg)

![Интеграция Ansible](images/ansible_playbook.jpg)

---

## 🏗️ Архитектура

```
┌────────────────────────────┐        ┌─────────────────────────────────┐
│  kontrollka (Flask)        │        │  DARIA (FastAPI)                │
│  UI, консоль (netmiko),    │        │  daria-api: REST, статусы       │
│  скрипты, аудит, AD/роли,  │◄──────►│  daria-worker: сбор данных      │
│  Celery (расписание,       │ Redis  │  (отдельный контейнер)          │
│  Ansible)                  │        └───────────────┬─────────────────┘
└─────────────┬──────────────┘                        │
              │                                SNMP (net-snmp CLI)
   PostgreSQL │                                SSH (scrapli + asyncssh)
   (реестр    │                                       │
   устройств) │                              ┌────────▼────────┐
              │                              │  Сетевые        │
   Neo4j Community (топология: устройства,   │  устройства     │
   интерфейсы, связи LLDP/CDP)               └─────────────────┘
   ClickHouse (снапшоты, история интерфейсов и конфигов)
   Redis (очередь задач, pub/sub → WebSocket в UI)
```

- **Основное приложение** (`app.py`, Flask + SocketIO) — UI, консоль, скрипты, аудит,
  Celery-beat для расписаний и Ansible.
- **DARIA** (`daria/`) — отдельный сервис сбора: API + worker. Сбор вынесен из API-процесса
  в worker-контейнер через Redis-очередь, поэтому тяжёлый опрос не влияет на отзывчивость API.
- **PostgreSQL** — реестр устройств (источ правды для списка и credentials).
- **Neo4j Community** (GPLv3, свободная) — граф топологии.
- **ClickHouse** — история снапшотов и интерфейсов, версии конфигураций.

## 🔄 Как работает сбор данных (DARIA)

1. **Запуск**: массовый опрос — **только по расписанию** `DARIA_SCHEDULE` (cron, по умолчанию
   `0 2 * * 0` — воскресенье 2:00) через Celery-beat. Одиночный опрос устройства — кнопкой
   «Опросить сейчас» в окошке «Последний сбор». Ручного массового запуска из UI нет.
2. **Очередь**: задача попадает в Redis (`daria:tasks`), worker забирает её и пишет статус
   (`queued → running → completed/failed`) с per-device ошибками.
3. **Параллелизм**: устройства собираются через `asyncio.gather` (семафор 20),
   бюджет 180 с на устройство; недоступное устройство отваливается за ~2 с и не тормозит остальные.
4. **SNMP-транспорт**: `snmpbulkwalk -On -t 1 -r 1` — один walk на колонку, числовые OID,
   индекс берётся из суффикса OID (join таблиц по реальному ifIndex). Честные v1/v2c/v3,
   per-device credentials (колонки в БД, fallback на env).
5. **Коллекторы** (стандартные MIB-и, вендор-специфика минимальна):
   - интерфейсы: IF-MIB + ifXTable, enum-маппинг типов/статусов, скорости >4G из ifHighSpeed;
   - соседи: LLDP (3-частный индекс + lldpLocPortTable), CDP (2-частный индекс);
   - serial: ENTITY-MIB, шасси (entPhysicalClass=3); firmware: sysDescr + regex профиля.
6. **Вендор**: реестр `vendors/registry.yaml` (41 префикс sysObjectID) → профиль
   `vendors/profiles/*.yaml` (наследование default → vendor). Профиль — только отклонения
   от стандартов; честный вендор работает без профиля.
7. **Конфигурации — только по SSH** (scrapli+asyncssh для платформ ядра/community,
   generic asyncssh с промптом из профиля для остальных). Команды, paging и нормализация —
   в профиле вендора. Нормализация срезает шум (timestamps, «Building configuration»),
   поэтому diff между версиями показывает реальные изменения; в историю пишется только
   изменившийся конфиг. SNMP-copy (CISCO-CONFIG-COPY-MIB + TFTP) **удалён**: RW-community
   и plaintext-TFTP не нужны, индустриальный стандарт (Oxidized/RANCID) — CLI по SSH.
8. **Хранение и UI**: Neo4j (топология; соседи резолвятся по chassis-id/sysname в реальные
   узлы, неизвестные — ghost-узлы, схлопываются при сборе соседа), ClickHouse (снапшоты),
   Redis pub/sub → обновление UI без перезагрузки. Вкладка «Соседи» показывает имя соседа
   ссылкой на его страницу, если он есть в базе.
9. **Статусы**: «Последний сбор» — кнопка с окошком: одиночный опрос этого устройства +
   результат последнего планового опроса для этого устройства; ошибки раскрываются кликом.
   Полный отчёт по всем устройствам — на Dashboard (свёрнут по умолчанию, поиск по IP,
   фильтр, раскрытие ошибок, скачивание CSV).

## 🛠️ Что исправлено и переработано (рефакторинг DARIA)

- Последовательный сбор → параллельный с бюджетами; сбор вынесен из API в worker.
- Блокирующий netmiko внутри event loop → нативный asyncio (scrapli + asyncssh).
- Сотни `snmpget`-процессов на устройство → один bulkwalk на колонку.
- Дефолтные ~6 с таймауты SNMP → `-t 1 -r 1` + kill зависших процессов по бюджету.
- `-Oqv` терял индексы → `-On`, join по реальному ifIndex (разреженные индексы шасси/стеков).
- Вечные «unknown» статусов портов → сбор ifAdminStatus/ifOperStatus + enum-маппинг.
- LLDP/CDP с одночастным индексом `range(1,100)` → реальные 3-/2-частные индексы.
- Мусорные узлы соседей `{ip: sysName}` → резолвинг по chassis-id, ghost-узлы схлопываются.
- Подмена v1→v2c и глобальная community → честные версии и per-device credentials.
- Конфиги: SSH-first вместо SNMP-copy; нормализация + дедупликация истории; diff без шума.
- ClickHouse-клиент обёрнут в `asyncio.to_thread`; Neo4j пишет батчами UNWIND.
- Neo4j enterprise → **Community (GPLv3)** — полностью свободная, enterprise-функции не использовались.
- Удалены мёртвые зависимости (netmikro) и опасные команды (`cat /etc/passwd` как «конфиг»).
- Проверено вживую на containerlab-лабе (`labs/snmp-lab/`): FRR+snmpd+lldpd, v2c и **v3 (authPriv)**,
  конфиги FRR через vtysh, топология, статусы, отчёты. 40 автотестов на реальных SNMP-дампах.

## 🔌 Поддерживаемые устройства

### Сбор информации по SNMP — мультивендорный по умолчанию

Коллекторы работают по **стандартным MIB-ам** (IF-MIB, ifXTable, LLDP-MIB, CDP, ENTITY-MIB),
поэтому информация собирается с любого вендора, реализующего стандарты, — профиль не нужен.
Реестр вендоров: **41 префикс sysObjectID** (Cisco, Huawei, Juniper, Arista, Nokia, Eltex,
MikroTik, ZTE, QTECH, BDCOM, SNR, H3C, HP, Dell, Extreme, Brocade/Ruckus, Fortinet, D-Link,
TP-Link, Ubiquiti, Linux/net-snmp, FRR и др.).

### Сбор конфигураций по SSH — 21 профиль

| Вендор / ОС | Платформа / транспорт | Команда |
|---|---|---|
| Cisco IOS/IOS-XE | scrapli `cisco_iosxe` | `show running-config` |
| Cisco NX-OS / IOS-XR / ASA | scrapli `cisco_nxos` / `cisco_iosxr` / `cisco_asa` | `show running-config` |
| Huawei VRP / SmartAX | community `huawei_vrp` / `huawei_smartax` | `display current-configuration` |
| Juniper JunOS | scrapli `juniper_junos` | `show configuration \| display set` |
| Arista EOS | scrapli `arista_eos` | `show running-config` |
| Nokia SR-OS / SR Linux | community `nokia_sros` / `nokia_srlinux` | `admin display-config` |
| MikroTik RouterOS | community `mikrotik_routeros` | `export` |
| Eltex ESR | community `eltex_esr` | `show running-config` |
| Eltex MES / ZTE / QTECH / Dell / Extreme / Brocade | generic asyncssh (промпт/paging из профиля) | `show running-config` и др. |
| Fortinet FortiOS | community `fortinet_fortios` | `show full-configuration` |
| HP Comware / H3C | community `hp_comware` | `display current-configuration` |
| Alcatel AOS / Aruba AOS-CX / D-Link | community | `show running-config` |
| **FRRouting** | generic asyncssh (vtysh) | `show running-config` |
| Linux-серверы | конфиги не собираются (сознательно) | — |

**Будет ли работать в мультивендорной среде?** Да: стандартные MIB-и + реестр + наследуемые
профили + generic-fallback. Новый вендор добавляется данными, не кодом: строка в registry.yaml,
профиль (если есть отклонения), фикстура `snmpwalk -On` + golden-тест. Неизвестный вендор
с честными MIB-ами собирается без профиля; конфиг — через generic-профиль с промптом.

### Консоль и скрипты (основное приложение)

Netmiko 4.6 — 60+ типов устройств (Cisco, Huawei, Juniper, Arista, HP/Aruba, Dell, Extreme,
Fortinet, Alcatel/Nokia, Brocade/Ruckus, Eltex, MikroTik и др.), Linux-серверы с отдельными
credentials и SSH-ключами, generic terminal server. Для FRR консоль подключается как linux
(shell — vtysh).

## 👥 Ролевая модель

| Роль | Консоль | Скрипты | Конфигурации | Управление пользователями | Аудит | Ansible |
|------|---------|---------|--------------|---------------------------|-------|---------|
| **Admin** | ✅ | ✅ | ✅ Полный доступ | ✅ | ✅ | ✅ |
| **Operator** | ✅ | ✅ | ✅ Просмотр и сохранение | ❌ | ❌ | ❌ |
| **Viewer** | ✅ | ❌ | ✅ Просмотр | ❌ | ❌ | ❌ |

Active Directory / LDAP + локальный режим; маппинг ролей через группы AD
(`AD_GROUP_ADMIN`, `AD_GROUP_OPERATOR`, `AD_GROUP_VIEWER` в `.env`).

## 🚀 Ключевые возможности

- CRUD устройств, импорт из CSV/Excel с предпросмотром, поиск и фильтры.
- Групповые команды (до 40 устройств), Python-скрипты, запрет опасных команд в консоли.
- Конфигурации: сохранение, просмотр, скачивание, поиск, **diff-сравнение версий**.
- TCP-ping статусы (работает при закрытом ICMP), WebSocket real-time, оптимизация по видимым устройствам.
- Аудит всех команд и действий; страница аудита для админов.
- Ansible playbook'и асинхронно через Celery (интеграция в стадии тестирования).
- Кеширование устройств/статусов, пагинация, PostgreSQL + Redis, Gunicorn.

## 📦 Установка

### Локально (разработка)

```bash
git clone https://github.com/Baymirzaev-A/kontrollka-pro.git
cd kontrollka-pro
python -m venv venv && venv\Scripts\activate   # Windows; Linux: source venv/bin/activate
pip install -r requirements.txt
cp .env.template .env                          # отредактируйте .env
python app.py                                  # http(s)://localhost:5000, admin/admin
```

### Docker (production)

```bash
cp .env.production.template .env               # SECRET_KEY, DEVICE_*, DB_PASSWORD, REDIS_URL...
docker network create kontrollka_network
docker compose -f docker-compose.yml -f docker-compose.ucmdb.yml up -d --build
```

Поднимаются: kontrollka (UI), celery-worker/beat, postgres, redis, neo4j (Community),
clickhouse, daria-api, daria-worker. HTTPS — сертификаты в `certs/` (см. dockerfile).

Основные переменные `.env`:

```bash
SECRET_KEY=...                      # openssl rand -hex 32
AUTH_MODE=local                     # local / ldap
DEVICE_USERNAME=admin               # SSH для сетевого оборудования
DEVICE_PASSWORD=...
DARIA_SCHEDULE=0 2 * * 0            # cron массового опроса (только расписание)
SNMP_COMMUNITY=public               # fallback; per-device значения — в карточке устройства
DATABASE_URL=postgresql://kontrollka:...@postgres:5432/kontrollka
REDIS_URL=redis://redis:6379
```

### Тесты и лаборатория

```bash
pip install -r daria/requirements-dev.txt
pytest                              # 40 тестов на реальных SNMP-дампах (daria/tests/fixtures)
```

`labs/snmp-lab/` — containerlab-лаба (FRR + snmpd + lldpd, v2c/v3) для живой проверки сбора:
развёртывание, регистрация устройств и проверка — в `labs/snmp-lab/README.md`.

## 📈 Масштабирование

Всё вынесено в `.env` — масштабирование без правки кода:

| Компонент | Переменная | Как масштабируется |
|---|---|---|
| UI (Flask) | `GUNICORN_WORKERS`, `GUNICORN_THREADS` | процессы/потоки gunicorn+eventlet внутри контейнера; горизонтально — несколько реплик за nginx (заготовка в compose) |
| Celery-воркеры | `CELERY_WORKERS`, `CELERY_CONCURRENCY` | реплики контейнеров × параллельные задачи |
| Celery-beat | — | **ровно один** отдельный сервис `celery-beat` (иначе расписание дублировалось бы по числу воркеров) |
| DARIA API | `DARIA_API_WORKERS` | процессы gunicorn/UvicornWorker (формула: 2 × ядра CPU) |
| DARIA worker | `DARIA_WORKERS` | реплики контейнеров; конкурируют за задачи Redis-очереди (BRPOP атомарен — задача достаётся ровно одному) |
| Параллелизм сбора | `DARIA_DEVICE_CONCURRENCY`, `DARIA_SSH_CONCURRENCY` | устройств / SSH-сессий одновременно внутри одного worker |

Пример: 4 ядра, ~200 устройств → `GUNICORN_WORKERS=2`, `CELERY_WORKERS=2`,
`DARIA_API_WORKERS=4`, `DARIA_WORKERS=2`, `DARIA_DEVICE_CONCURRENCY=20`.
Применить: `docker compose -f docker-compose.yml -f docker-compose.ucmdb.yml up -d`.

Очереди и хранилища горизонтальным репликам не мешают: Postgres/Neo4j/ClickHouse держат
конкурентные записи, статусы задач изолированы по task_id в Redis.

## 🛡️ Безопасность

- HTTPS + HSTS, ролевая модель, проверка сессии, аудит действий.
- Запрет опасных команд в консоли (save, write, configure, reload, shutdown, reboot...).
- Сбор конфигов только по SSH; **RW-community и TFTP не используются**.
- Per-device SNMP credentials; пароли узлов лаборатории не хранятся в репозитории.

## 🧰 Технологии

| Компонент | Технология |
|-----------|------------|
| Backend UI | Flask 3.1, SQLAlchemy 2.0, Flask-SocketIO, eventlet |
| Консоль/скрипты | Netmiko 4.6 (60+ вендоров) |
| Сбор данных | DARIA: FastAPI, asyncio, net-snmp CLI, scrapli + asyncssh |
| Очереди/расписание | Celery 5.6, Redis |
| Базы | PostgreSQL, Neo4j Community 5, ClickHouse 24.3 |
| Аутентификация | LDAP3 / локальная, ролевая модель |
| Deploy | Docker, docker-compose, Gunicorn |

## Лицензия

Kontrollka PRO распространяется под лицензией **Elastic License 2.0 (ELv2)**.

- **Бесплатно для внутреннего использования**: Вы можете бесплатно использовать, модифицировать и распространять Kontrollka PRO внутри вашей организации.
- **Коммерческое использование требует коммерческую лицензию**: Если вы хотите предоставлять Kontrollka PRO как услугу (SaaS, Managed On-Premise) или встраивать в коммерческий продукт, вам необходимо приобрести коммерческую лицензию.

### Что запрещает ELv2 (без коммерческой лицензии):
- Предоставление Kontrollka PRO третьим лицам как услуги (хостинг, managed service)
- Создание публичной SaaS-платформы на основе Kontrollka PRO
- Обход механизмов лицензионной защиты

### Коммерческая лицензия
По вопросам приобретения коммерческой лицензии обращайтесь: **andreybaymir@gmail.com**

Коммерческая лицензия даёт право:
- Предоставлять Kontrollka PRO как managed service
- Приоритетную поддержку и обновления
- Не раскрывать свои модификации кода

[Полный текст лицензии](LICENSE)