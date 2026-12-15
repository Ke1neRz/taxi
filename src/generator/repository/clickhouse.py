"""ClickHouse-адаптер batch-хранилища taxi-звезды.

Батчевая вставка фактов одним запросом ``INSERT`` и идемпотентное обновление
справочников (удаление старых id перед вставкой, чтобы перезапуск контейнера не
плодил дубликаты в ``MergeTree``). Соединение создаётся лениво.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import clickhouse_connect

from generator.config import ClickHouseSettings
from generator.models import DimDate, DimTime, Tarif, Taxist, Trip, User, Weather

from .base import Repository

_USERS_COLUMNS = [
    "id",
    "name",
    "second_name",
    "count_trips",
    "rating",
    "phone_number",
    "gender",
]
_TAXISTS_COLUMNS = [
    "id",
    "name",
    "second_name",
    "phone_number",
    "gender",
    "rating",
    "license_number",
    "car_model",
    "car_number",
    "experience",
]
_TARIFS_COLUMNS = ["id", "name", "base_cost", "cost_per_km", "description"]
_WEATHER_COLUMNS = ["id", "weather"]
_DIM_DATE_COLUMNS = [
    "id",
    "date_value",
    "day",
    "month",
    "year",
    "day_of_week",
    "week",
    "quarter",
]
_DIM_TIME_COLUMNS = ["id", "hour", "minute", "part_of_day"]
_TRIPS_COLUMNS = [
    "id",
    "user_id",
    "taxist_id",
    "tarif_id",
    "weather_id",
    "date_start_id",
    "time_start_id",
    "date_end_id",
    "time_end_id",
    "start_latitude",
    "start_longitude",
    "end_latitude",
    "end_longitude",
    "intermediate_points",
    "datetime_start",
    "datetime_end",
    "child_seat",
    "pets",
    "rating",
    "cost",
    "distance_km",
    "travel_time_seconds",
    "taxist_count",
    "is_anomaly",
    "weather_category",
    "tarif_name",
]


class ClickHouseRepository(Repository):
    """Пишет справочники и факты поездок в ClickHouse через ``clickhouse-connect``."""

    def __init__(self, settings: ClickHouseSettings) -> None:
        self._settings = settings
        self._client: Any | None = None

    def _conn(self) -> Any:
        if self._client is None:
            self._client = clickhouse_connect.get_client(
                host=self._settings.host,
                port=self._settings.port,
                username=self._settings.user,
                password=self._settings.password,
            )
        return self._client

    def ensure_schema(self) -> None:
        """Идемпотентно гарантировать наличие таблиц и Materialized Views.

        Основная инициализация выполняется SQL init-скриптом ClickHouse
        (``clickhouse/init/01_schema.sql``); этот метод служит страховкой
        для локальных прогонов и кастомных БД.
        """

        db = self._settings.database
        client = self._conn()
        client.command(f"CREATE DATABASE IF NOT EXISTS {db}")

        tables = (
            (
                "users",
                "id UInt64, name String, second_name String, count_trips UInt32, "
                "rating Float32, phone_number String, gender LowCardinality(String)",
                "",
                "id",
            ),
            (
                "taxists",
                "id UInt64, name String, second_name String, phone_number String, "
                "gender LowCardinality(String), rating Float32, license_number String, "
                "car_model String, car_number String, experience UInt16",
                "",
                "id",
            ),
            (
                "tarifs",
                "id UInt64, name LowCardinality(String), base_cost Float64, "
                "cost_per_km Float64, description String",
                "",
                "id",
            ),
            ("weather", "id UInt64, weather LowCardinality(String)", "", "id"),
            (
                "dim_date",
                "id UInt32, date_value Date, day UInt8, month UInt8, year UInt16, "
                "day_of_week LowCardinality(String), week UInt8, quarter UInt8",
                "",
                "id",
            ),
            (
                "dim_time",
                "id UInt32, hour UInt8, minute UInt8, part_of_day LowCardinality(String)",
                "",
                "id",
            ),
            (
                "trips",
                "id UInt64, user_id UInt64, taxist_id UInt64, tarif_id UInt64, "
                "weather_id UInt64, date_start_id UInt32, time_start_id UInt32, "
                "date_end_id UInt32, time_end_id UInt32, start_latitude Float64, "
                "start_longitude Float64, end_latitude Float64, end_longitude Float64, "
                "intermediate_points Array(Tuple(Float64, Float64)), "
                "datetime_start DateTime64(3, 'UTC'), datetime_end DateTime64(3, 'UTC'), "
                "child_seat UInt8, pets UInt8, rating Float32, cost Float64, "
                "distance_km Float64, travel_time_seconds UInt32, taxist_count UInt32, "
                "is_anomaly UInt8, weather_category LowCardinality(String), "
                "tarif_name LowCardinality(String)",
                " PARTITION BY toYYYYMM(datetime_start)",
                "(datetime_start, id)",
            ),
        )
        for name, columns, partition, order_by in tables:
            client.command(
                f"CREATE TABLE IF NOT EXISTS {db}.{name} ({columns}) "
                f"ENGINE = MergeTree{partition} ORDER BY {order_by}"
            )

        aggregations = (
            (
                "trips_by_hour",
                "hour_start UInt8, part_of_day LowCardinality(String), "
                "count_trip AggregateFunction(count), "
                "avg_travel_time AggregateFunction(avg, UInt32), "
                "avg_count_taxist AggregateFunction(avg, UInt32), "
                "average_cost AggregateFunction(avg, Float64)",
                "hour_start",
            ),
            (
                "trips_by_weekday",
                "day_of_week LowCardinality(String), part_of_week LowCardinality(String), "
                "count_trip AggregateFunction(count), "
                "avg_travel_time AggregateFunction(avg, UInt32), "
                "average_cost AggregateFunction(avg, Float64)",
                "day_of_week",
            ),
            (
                "trips_by_weather",
                "weather LowCardinality(String), count_trip AggregateFunction(count), "
                "avg_travel_time AggregateFunction(avg, UInt32), "
                "avg_count_taxist AggregateFunction(avg, UInt32), "
                "average_cost AggregateFunction(avg, Float64)",
                "weather",
            ),
            (
                "trips_by_tarif",
                "tarif LowCardinality(String), count_trip AggregateFunction(count), "
                "avg_travel_time AggregateFunction(avg, UInt32), "
                "average_cost AggregateFunction(avg, Float64), "
                "avg_count_taxist AggregateFunction(avg, UInt32)",
                "tarif",
            ),
        )
        for name, columns, order_by in aggregations:
            client.command(
                f"CREATE TABLE IF NOT EXISTS {db}.{name} ({columns}) "
                f"ENGINE = AggregatingMergeTree ORDER BY {order_by}"
            )

        materialized_views = (
            (
                "trips_by_hour_mv",
                "trips_by_hour",
                "toHour(datetime_start) AS hour_start, "
                "multiIf(toHour(datetime_start) < 6, 'ночь', "
                "toHour(datetime_start) < 12, 'утро', "
                "toHour(datetime_start) < 18, 'день', 'вечер') AS part_of_day, "
                "countState() AS count_trip, "
                "avgState(travel_time_seconds) AS avg_travel_time, "
                "avgState(taxist_count) AS avg_count_taxist, avgState(cost) AS average_cost",
                f"FROM {db}.trips GROUP BY hour_start, part_of_day",
            ),
            (
                "trips_by_weekday_mv",
                "trips_by_weekday",
                "arrayElement(['понедельник', 'вторник', 'среда', 'четверг', "
                "'пятница', 'суббота', 'воскресенье'], "
                "toDayOfWeek(datetime_start, 1)) AS day_of_week, "
                "multiIf(toDayOfWeek(datetime_start, 1) >= 6, 'выходные', 'будни') "
                "AS part_of_week, "
                "countState() AS count_trip, "
                "avgState(travel_time_seconds) AS avg_travel_time, avgState(cost) AS average_cost",
                f"FROM {db}.trips GROUP BY day_of_week, part_of_week",
            ),
            (
                "trips_by_weather_mv",
                "trips_by_weather",
                "weather_category AS weather, countState() AS count_trip, "
                "avgState(travel_time_seconds) AS avg_travel_time, "
                "avgState(taxist_count) AS avg_count_taxist, avgState(cost) AS average_cost",
                f"FROM {db}.trips GROUP BY weather_category",
            ),
            (
                "trips_by_tarif_mv",
                "trips_by_tarif",
                "tarif_name AS tarif, countState() AS count_trip, "
                "avgState(travel_time_seconds) AS avg_travel_time, "
                "avgState(cost) AS average_cost, avgState(taxist_count) AS avg_count_taxist",
                f"FROM {db}.trips GROUP BY tarif_name",
            ),
        )
        for mv_name, target, select_columns, source in materialized_views:
            client.command(
                f"CREATE MATERIALIZED VIEW IF NOT EXISTS {db}.{mv_name} "
                f"TO {db}.{target} AS SELECT {select_columns} {source}"
            )

    def _insert(
        self, table: str, columns: list[str], rows: list[tuple[Any, ...]]
    ) -> None:
        if rows:
            self._conn().insert(
                f"{self._settings.database}.{table}", rows, column_names=columns
            )

    def _replace_by_id(
        self,
        table: str,
        columns: list[str],
        ids: list[int],
        rows: list[tuple[Any, ...]],
    ) -> None:
        """Идемпотентная замена справочных строк по ``id`` без дублей при рестарте."""

        if not rows:
            return
        db = self._settings.database
        conn = self._conn()
        id_list = ", ".join(str(int(item_id)) for item_id in ids)
        conn.command(
            f"ALTER TABLE {db}.{table} DELETE WHERE id IN ({id_list}) SETTINGS mutations_sync = 1"
        )
        self._insert(table, columns, rows)

    def upsert_users(self, users: list[User]) -> None:
        self._replace_by_id(
            "users",
            _USERS_COLUMNS,
            [item.id for item in users],
            [
                (
                    item.id,
                    item.name,
                    item.second_name,
                    item.count_trips,
                    item.rating,
                    item.phone_number,
                    item.gender,
                )
                for item in users
            ],
        )

    def upsert_taxists(self, taxists: list[Taxist]) -> None:
        self._replace_by_id(
            "taxists",
            _TAXISTS_COLUMNS,
            [item.id for item in taxists],
            [
                (
                    item.id,
                    item.name,
                    item.second_name,
                    item.phone_number,
                    item.gender,
                    item.rating,
                    item.license_number,
                    item.car_model,
                    item.car_number,
                    item.experience,
                )
                for item in taxists
            ],
        )

    def upsert_tarifs(self, tarifs: list[Tarif]) -> None:
        self._replace_by_id(
            "tarifs",
            _TARIFS_COLUMNS,
            [item.id for item in tarifs],
            [
                (item.id, item.name, item.base_cost, item.cost_per_km, item.description)
                for item in tarifs
            ],
        )

    def upsert_weathers(self, weathers: list[Weather]) -> None:
        self._replace_by_id(
            "weather",
            _WEATHER_COLUMNS,
            [item.id for item in weathers],
            [(item.id, item.weather) for item in weathers],
        )

    def upsert_dates(self, dates: list[DimDate]) -> None:
        self._replace_by_id(
            "dim_date",
            _DIM_DATE_COLUMNS,
            [item.id for item in dates],
            [
                (
                    item.id,
                    item.date_value,
                    item.day,
                    item.month,
                    item.year,
                    item.day_of_week,
                    item.week,
                    item.quarter,
                )
                for item in dates
            ],
        )

    def upsert_times(self, times: list[DimTime]) -> None:
        self._replace_by_id(
            "dim_time",
            _DIM_TIME_COLUMNS,
            [item.id for item in times],
            [(item.id, item.hour, item.minute, item.part_of_day) for item in times],
        )

    def max_timestamp(self) -> datetime | None:
        """Вернуть максимальный ``datetime_start`` в UTC (``None`` для пустой таблицы)."""

        value = self._conn().query(
            f"SELECT maxOrNull(datetime_start) FROM {self._settings.database}.trips"
        ).result_rows[0][0]
        if not isinstance(value, datetime):
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)

    def max_trip_id(self) -> int:
        """Вернуть максимальный ``id`` поездки (0, если таблица пуста)."""

        value = self._conn().query(
            f"SELECT coalesce(maxOrNull(id), 0) FROM {self._settings.database}.trips"
        ).result_rows[0][0]
        return int(value or 0)

    def insert_trips(self, trips: list[Trip]) -> None:
        rows = [
            (
                item.id,
                item.user_id,
                item.taxist_id,
                item.tarif_id,
                item.weather_id,
                item.date_start_id,
                item.time_start_id,
                item.date_end_id,
                item.time_end_id,
                item.start_point.latitude,
                item.start_point.longitude,
                item.end_point.latitude,
                item.end_point.longitude,
                [(point.latitude, point.longitude) for point in item.intermediate_point],
                item.datetime_start,
                item.datetime_end,
                int(item.child_seat),
                int(item.pets),
                item.rating,
                item.cost,
                item.distance_km,
                item.travel_time_seconds,
                item.taxist_count,
                int(item.is_anomaly),
                item.weather_category,
                item.tarif_name,
            )
            for item in trips
        ]
        self._insert("trips", _TRIPS_COLUMNS, rows)
