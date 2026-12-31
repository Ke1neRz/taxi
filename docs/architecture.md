# Архитектура Taxi Streaming Analytics

> Разбор архитектуры end-to-end платформы потоковой аналитики поездок на такси:
> слои, применённые паттерны проектирования, схема ClickHouse с Materialized Views,
> автоматизация Apache Superset, Jupyter Notebook и Taxi Operations UI.

---

## 1. Общая схема системы

```mermaid
flowchart LR
    ENV[.env] --> GEN[Python Generator]
    INIT[clickhouse/init/01_schema.sql] -->|initdb| CH[(ClickHouse)]
    GEN -->|batch insert| CH
    CH --> MV[4 Materialized Views<br/>AggregatingMergeTree]
    MV --> SS[Apache Superset]
    CH --> SS
    SS --> PG[(PostgreSQL metadata)]
    SS --> RD[(Redis cache)]
    CH --> JP[JupyterLab Notebook]
    MV --> JP
    CH --> UI[Taxi Operations UI]
    MV --> UI
    GEN -->|control API| UI
    UI -->|read-only logs| DSP[Docker Socket Proxy]
```

Все сервисы поднимаются одной командой `docker compose up -d --build`:
- `clickhouse` — аналитическая СУБД с автоматической инициализацией схемы и Materialized Views из `clickhouse/init/01_schema.sql`;
- `generator` — двухфазный Python-сервис (сезонный бэкфилл + realtime-пачки) с HTTP control-plane;
- `superset-db` (PostgreSQL) и `superset-redis` (Redis) — метаданные и кэш BI-системы;
- `superset` + `superset-dashboard` — автоматические миграции, админ, подключение `clickhouse-connect`, 12 чартов, дашборд с фильтрами и автопроверка запросов;
- `jupyter` — контейнер с `clickhouse-connect`, `pandas`, `matplotlib` и ноутбуком `notebooks/taxi_analysis.ipynb`;
- `ui` + `docker-socket-proxy` — второй потребитель данных (операционная панель со статусами, live-графиками, просмотром таблиц/MV и логов).

---

## 2. Слоистая архитектура генератора (`src/generator/`)

Ядро генератора построено по принципам **чистой архитектуры**: доменные модели не зависят от ClickHouse, Pydantic или HTTP, а направления зависимостей идут строго внутрь к домену.

```mermaid
flowchart TB
    subgraph CFG["Конфигурация (config.py)"]
        c["GeneratorSettings / ClickHouseSettings<br/>env + .env, валидация pydantic-settings"]
    end
    subgraph SVC["Сервисный слой (service/generator.py + control.py)"]
        s["GeneratorService: backfill + realtime,<br/>RetryPolicy, graceful shutdown, GeneratorStatus"]
    end
    subgraph GEN["Слой генерации (generation/)"]
        g["seasonality, metrics (Strategy), anomalies,<br/>catalog (Factory), trips (Facade)"]
    end
    subgraph REPO["Слой хранения (repository/)"]
        port["Repository (Protocol)"]
        mem["InMemoryRepository"]
        ch["ClickHouseRepository"]
    end
    subgraph DOM["Домен (models.py)"]
        dom["Trip, Taxist, User, Tarif, Weather, DimDate, DimTime<br/>frozen dataclasses с slots=True"]
    end

    c --> s
    s --> g
    g --> dom
    s -->|DIP| port
    port -.-> mem
    port -.-> ch
    port --> dom
```

### Применённые паттерны

| Паттерн | Где применён | Зачем нужен |
|---|---|---|
| **Strategy** | `src/generator/generation/metrics.py` (`MetricSampler`: `DurationSampler`, `CostSampler`, `DriverSupplySampler`, `RatingSampler`) | Каждая метрика инкапсулирована в отдельном классе с единым контрактом `sample(ctx, rng) -> float` (принцип OCP). |
| **Facade** | `src/generator/generation/trips.py` (`TripGenerator`, `TripBatchGenerator`) | Объединяет выбор из справочников, самплеры метрик, аномалии и расчёт `datetime_end` / ключей измерений в простой интерфейс батчевой генерации. |
| **Factory** | `src/generator/generation/catalog.py` (`TaxiCatalog`) | Детерминированно собирает справочники пассажиров, водителей, тарифов, погоды, маршрутов и измерений даты/времени. |
| **Ports & Adapters (DIP)** | `src/generator/repository/base.py` (`Repository(Protocol)`), `in_memory.py`, `clickhouse.py` | Сервис не зависит от ClickHouse напрямую: unit-тесты и демо работают на `InMemoryRepository`, продакшен — на `ClickHouseRepository`. |
| **Composition Root & DI** | `src/generator/cli.py` | Единая точка сборки с одним сидированным `random.Random(seed)` для воспроизводимости, инъекцией часов/пауз и `SIGINT`/`SIGTERM` обработчиками. |

### Временная динамика и отказоустойчивость

- **Суточная сезонность:** утренний пик (~08:00), вечерний пик (~18:00) и ночной спад (00:00–05:00) влияют одновременно на **плотность событий** (через `seasonal_step_seconds` в 14-дневном backfill и размер батча в realtime с сопоставимой плотностью) и на **метрики** (пробки, surge цены, число водителей).
- **Недельная сезонность и тренд:** будни нагружены сильнее выходных; линейный тренд в окне `GENERATOR_BACKFILL_DAYS` обеспечивает плавный рост спроса.
- **Аномалии:** 4 типа выбросов (`long_trip`, `price_spike`, `traffic_jam`, `driver_shortage`) с флагом `is_anomaly`.
- **Надёжность:** все операции записи обёрнуты в прерываемую `RetryPolicy` (экспоненциальный backoff + jitter + `stop_event.wait`); справочники работают на `ReplacingMergeTree` со вставкой только отсутствующих ID (без синхронных `ALTER TABLE ... DELETE` мутаций), `dim_time` (1 440 минут) предзагружается один раз при старте; ID поездок продолжаются с `maxOrNull(id) + 1`.

---

## 3. Схема ClickHouse и Materialized Views

Схема создаётся автоматически при первом старте контейнера ClickHouse из `clickhouse/init/01_schema.sql`. **Зерно таблицы фактов `taxi.trips` — одна строка соответствует одной завершённой поездке.**

- **Таблица фактов `taxi.trips`** (`ENGINE = MergeTree`, `PARTITION BY toYYYYMM(datetime_start)`, `ORDER BY (datetime_start, id)`): хранит координаты отправления/назначения (`start_*`, `end_*`), `distance_km`, `cost`, `rating`, `travel_time_seconds`, `taxist_count`, `is_anomaly`, `tarif_name`, `weather_category` и внешние ключи на все справочники.
- **Справочники (`ReplacingMergeTree ORDER BY id`):** `users`, `taxists` (водители), `tarifs`, `weather`, `dim_date`, `dim_time`.
- **4 real-time витрины (`AggregatingMergeTree` с полным ключом `ORDER BY` + `MATERIALIZED VIEW ... TO ...`):**
  - `trips_by_hour` (`trips_by_hour_mv`) — спрос, длительность, чек и водители по часам и части суток;
  - `trips_by_weekday` (`trips_by_weekday_mv`) — нагрузка по дням недели (будни/выходные);
  - `trips_by_tarif` (`trips_by_tarif_mv`) — объём и средний чек по тарифам;
  - `trips_by_weather` (`trips_by_weather_mv`) — влияние погодных условий на поездки.

---

## 4. BI, Notebook и Operations UI

- **Apache Superset (`superset/`):** разделён на `bootstrap.py` (админ + подключение `clickhousedb://`), `superset_client.py` (REST-клиент без глобального состояния), `provision_dashboard.py` (датасеты, включая 3 MV и JOIN с `taxists`, и 12 чартов), `build_dashboard.py` (раскладка v2 + 2 native-фильтра «Период поездок» и «Тариф» + автообновление) и `verify_all.py` (автопроверка `/chart/data` для каждого чарта).
- **JupyterLab (`jupyter/`, `notebooks/taxi_analysis.ipynb`):** подключается к ClickHouse по переменным окружения Compose, выполняет запросы к `trips`, `taxists` и всем 4 MV, строит графики суточной динамики, тренда, тарифов/погоды и аномалий с текстовыми выводами.
- **Taxi Operations UI (`ui/`):** второй потребитель данных ClickHouse (FastAPI + нативный SVG-фронтенд без внешних CDN), отображающий состояние сервисов, live-графики, MV-сводки, таблицу данных с фильтрацией/агрегацией, управление паузой/темпом генератора и просмотр логов через read-only `docker-socket-proxy`.
