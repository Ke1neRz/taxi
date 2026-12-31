<p align="center">
  <h1 align="center">Taxi Streaming Analytics</h1>
  <p align="center">End-to-end система сбора, хранения и потоковой аналитики поездок на такси</p>
  <p align="center">
    <em>Python generator → ClickHouse (+ Materialized Views) → Apache Superset / Jupyter Notebook / Operations UI</em>
  </p>
  <p align="center">
    <img alt="Python" src="https://img.shields.io/badge/Python-3.12+-3776AB?style=for-the-badge&logo=python&logoColor=white" />
    <img alt="ClickHouse" src="https://img.shields.io/badge/ClickHouse-24.8-FFCC01?style=for-the-badge&logo=clickhouse&logoColor=black" />
    <img alt="Superset" src="https://img.shields.io/badge/Apache_Superset-4.1.1-20A7C9?style=for-the-badge&logo=apachesuperset&logoColor=white" />
    <img alt="pytest" src="https://img.shields.io/badge/tests-pytest-0A9EDC?style=for-the-badge&logo=pytest&logoColor=white" />
    <img alt="ruff" src="https://img.shields.io/badge/lint-ruff-D7FF64?style=for-the-badge&logo=ruff&logoColor=black" />
    <img alt="mypy" src="https://img.shields.io/badge/types-mypy_strict-2A6DB2?style=for-the-badge&logo=python&logoColor=white" />
  </p>
</p>

---

## О проекте и предметной области

Предметная область — **«Такси / доставка» (вариант 5)**: поток поездок такси со связанными справочниками (`taxists`, `users`, `tarifs`, `weather`, `dim_date`, `dim_time`). **Зерно таблицы фактов `taxi.trips` — одна строка соответствует одной завершённой поездке.**

Каждая поездка (`taxi.trips`) содержит все обязательные поля предметной области — координаты отправления и назначения (`start_latitude`, `start_longitude`, `end_latitude`, `end_longitude`), расстояние (`distance_km`), стоимость (`cost`), рейтинг (`rating`), а также длительность (`travel_time_seconds`), размерности (`tarif_name`, `weather_category`), количество доступных водителей (`taxist_count`), флаг аномалии (`is_anomaly`) и внешние ключи на справочники (включая справочник водителей `taxi.taxists`).

Ключевые возможности:
- **Двухфазная генерация:** быстрый сезонный бэкфилл исторических данных с ростом по тренду + непрерывный realtime-поток батчами (не по одной строке), воспроизводимый по сиду `GENERATOR_SEED`.
- **Реалистичная динамика:** суточная сезонность (утренний ~08:00 и вечерний ~18:00 пики, ночной спад), недельная сезонность (будни/выходные), годовой тренд спроса и 4 типа заложенных аномалий (`long_trip`, `price_spike`, `traffic_jam`, `driver_shortage`).
- **Real-time аналитика в ClickHouse:** автоматическая инициализация схемы через SQL init-скрипт (`clickhouse/init/01_schema.sql`), партиционирование `trips` по месяцам (`PARTITION BY toYYYYMM(datetime_start)`), 4 `AggregatingMergeTree`-таблицы и 4 `Materialized View`.
- **Полная автоматизация BI:** Apache Superset с метаданными в PostgreSQL и кэшем в Redis автоматически выполняет миграции, создаёт админа, подключение `clickhouse-connect`, датасеты, 12 графиков, дашборд с двумя интерактивными фильтрами и проверяет все чарты через REST API.
- **JupyterLab и второй потребитель (Operations UI):** готовый аналитический ноутбук `notebooks/taxi_analysis.ipynb` и веб-панель мониторинга `ui/` с live-графиками, просмотром таблиц/MV, управлением генератором и чтением логов контейнеров.

---

## Архитектура

Подробный разбор слоёв, паттернов проектирования (`Strategy`, `Facade`, `Factory`, `Ports & Adapters`, `DI`) и схемы данных — в [docs/architecture.md](docs/architecture.md).

```mermaid
flowchart LR
    ENV[.env] --> GEN[Python Generator]
    INIT[clickhouse/init/01_schema.sql] -->|initdb| CH[(ClickHouse)]
    GEN -->|batch insert| CH
    CH --> MV[Materialized Views<br/>AggregatingMergeTree]
    MV --> SUPERSET[Apache Superset]
    CH --> SUPERSET
    SUPERSET --> PG[(PostgreSQL metadata)]
    SUPERSET --> REDIS[(Redis cache)]
    CH --> JUPYTER[Jupyter Notebook]
    MV --> JUPYTER
    CH --> UI[Taxi Operations UI]
    MV --> UI
    GEN -->|control API| UI
    UI -->|read-only logs| PROXY[Docker Socket Proxy]
```

### Структура проекта

```text
.
├── clickhouse/init/01_schema.sql  # Автоматическая инициализация таблиц и 4 Materialized Views
├── src/generator/                 # Чистая архитектура генератора (Strategy, Facade, Protocol, DI)
│   ├── models.py                  # Чистые доменные модели (frozen dataclasses)
│   ├── config.py                  # Настройки из .env / env (pydantic-settings)
│   ├── control.py                 # HTTP control-plane (/health, /status, /rate, /stop, /start)
│   ├── retry.py                   # RetryPolicy (экспоненциальный backoff + jitter)
│   ├── generation/                # seasonality, metrics (Strategy), anomalies, catalog, trips (Facade)
│   ├── repository/                # Repository (Protocol), InMemoryRepository, ClickHouseRepository
│   └── service/generator.py       # GeneratorService (сезонный бэкфилл + батчевый realtime)
├── superset/                      # Dockerfile, bootstrap, REST-клиент, provision/build/verify дашборда
├── jupyter/                       # Образ JupyterLab с clickhouse-connect
├── notebooks/taxi_analysis.ipynb  # Аналитический ноутбук (запросы к trips/taxists/MV, графики, выводы)
├── ui/                            # Второй потребитель данных: FastAPI + нативный SVG-интерфейс
├── docs/                          # architecture.md и актуальные скриншоты стенда
├── demos/                         # Локальные демонстрационные скрипты
├── tests/                         # Unit-тесты генератора, Superset и ноутбука
├── docker-compose.yml             # Полный стек одной командой
└── .env.example                   # Шаблон всех переменных окружения и кредов
```

---

## Быстрый запуск

```bash
cp .env.example .env
docker compose up -d --build
```

Проверка состояния всех сервисов:

```bash
docker compose ps -a
```

Остановка стека **с сохранением данных** (volumes не удаляются):

```bash
docker compose down
```

---

## Порты и доступы по умолчанию

Все пароли, ключи и параметры генерации вынесены в `.env` (шаблон — в [`.env.example`](.env.example)), в коде и `docker-compose.yml` секреты не захардкожены.

| Сервис | URL / порт | Логин / доступ (из `.env.example`) |
|---|---|---|
| **ClickHouse HTTP / Native** | `http://localhost:8123` (`9000` TCP) | `default` / пустой пароль |
| **Generator Control API** | `http://localhost:8080` | `/health`, `/status`, `/rate`; `POST /rate`, `/stop`, `/start` |
| **Apache Superset** | `http://localhost:8088` | `admin` / `change-me-local` |
| **JupyterLab** | `http://localhost:8888/lab` | токен `change-me-jupyter-token` (`JUPYTER_TOKEN` из `.env`) |
| **Taxi Operations UI** | `http://localhost:8090` | без авторизации (локальный доступ) |
| **Superset PostgreSQL** | внутренняя сеть (`5432`) | `superset` / `change-me-local` |
| **Superset Redis** | внутренняя сеть (`6379`) | без пароля (внутренняя сеть Compose) |

> Перед развёртыванием в недоверенной сети обязательно замените `SUPERSET_SECRET_KEY`, `SUPERSET_ADMIN_PASSWORD`, `SUPERSET_DB_PASSWORD`, `JUPYTER_TOKEN` и пароль ClickHouse в `.env`.

---

## Скриншоты работы системы

### Дашборд Apache Superset (`Taxi Streaming Analytics`)

Дашборд автоматически собирается контейнером `superset-dashboard` (4 KPI, 2 временных ряда, 3 графика на Materialized Views, круговая диаграмма и bar-chart по погоде/аномалиям, таблица Топ-10 водителей с `JOIN` к `taxists`) и содержит два интерактивных фильтра слева (**«Период поездок»** и **«Тариф»**):

![Дашборд Apache Superset — Taxi Streaming Analytics](docs/images/superset-dashboard.png)

### Графики и анализ из Jupyter Notebook (`notebooks/taxi_analysis.ipynb`)

Суточная динамика спроса, длительности и среднего чека (Materialized View `trips_by_hour`):

![Суточная динамика поездок по часам](docs/images/jupyter-diurnal.png)

Дневной тренд роста объёма поездок (по полным суткам) и недельная сезонность (MV `trips_by_weekday`):

![Дневной тренд и поездки по дням недели](docs/images/jupyter-trend-weekday.png)

Распределение по тарифам и влияние погоды на стоимость поездки (MV `trips_by_tarif`, `trips_by_weather`):

![Тарифы и погодные условия](docs/images/jupyter-tariffs-weather.png)

Обнаружение аномалий по дням (`is_anomaly = 1`, ~2% потока):

![Обнаруженные аномалии по дням](docs/images/jupyter-anomalies.png)

### Taxi Operations UI (второй потребитель данных)

![Taxi Operations UI](docs/images/taxi-ui.png)

---

## Проверка работы и демонстрация

### 1. Проверка ClickHouse и Materialized Views

```bash
docker exec clickhouse clickhouse-client --query \
  "SELECT count() AS trips, countIf(is_anomaly=1) AS anomalies, min(datetime_start), max(datetime_start) FROM taxi.trips FORMAT PrettyCompact"

docker exec clickhouse clickhouse-client --query \
  "SELECT hour_start, part_of_day, countMerge(count_trip) AS trips, round(avgMerge(average_cost), 2) AS avg_cost FROM taxi.trips_by_hour GROUP BY hour_start, part_of_day ORDER BY hour_start FORMAT PrettyCompact"

docker exec clickhouse clickhouse-client --query \
  "SELECT tarif, countMerge(count_trip) AS trips, round(avgMerge(average_cost), 2) AS avg_cost FROM taxi.trips_by_tarif GROUP BY tarif ORDER BY trips DESC FORMAT PrettyCompact"
```

### 2. Проверка дашборда Superset и автоверификация чартов

Контейнер `superset-dashboard-provisioner` при старте создаёт дашборд и проверяет все 12 чартов через `POST /api/v1/chart/data`:

```bash
docker logs superset-dashboard-provisioner
```

Откройте `http://localhost:8088/superset/dashboard/taxi-streaming-analytics/` (`admin` / `change-me-local`) и проверьте фильтры **«Период поездок»** и **«Тариф»**.

### 3. Проверка Jupyter Notebook

Откройте `http://localhost:8888/lab` (значение `JUPYTER_TOKEN` из `.env`), выберите `taxi_analysis.ipynb` и запустите **Run → Run All Cells** (либо через CLI):

```bash
docker exec taxi-jupyter jupyter nbconvert --to notebook --execute --inplace /home/jovyan/work/taxi_analysis.ipynb
```

### 4. Проверка сохранности данных (named volumes)

```bash
docker exec clickhouse clickhouse-client --query "SELECT count() FROM taxi.trips"
docker compose down
docker compose up -d
docker exec clickhouse clickhouse-client --query "SELECT count() FROM taxi.trips"
```

Количество записей сохраняется и продолжает расти в realtime; справочники (`users`, `taxists`, `tarifs`, `weather`) не дублируются благодаря идемпотентному `upsert`.

---

## Локальная разработка, тесты и линтеры

```bash
uv sync
uv run pytest
uv run ruff check .
uv run mypy src superset ui
```

Локальные демо генератора:

```bash
uv run python demos/01_in_memory.py
uv run python demos/02_to_clickhouse.py
uv run python demos/03_wait_for_clickhouse.py
uv run python demos/04_control_api.py
```
