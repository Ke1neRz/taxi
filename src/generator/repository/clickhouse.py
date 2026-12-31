"""ClickHouse-адаптер batch-хранилища taxi-звезды.

Единый источник DDL — ``clickhouse/init/01_schema.sql`` (используется и при
автоинициализации контейнера ClickHouse, и как страховка в ``ensure_schema()``).
Справочники используют ``ReplacingMergeTree``; при записи добавляются только
отсутствующие ``id``, без синхронных ``ALTER TABLE ... DELETE`` мутаций.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import clickhouse_connect

from generator.config import ClickHouseSettings
from generator.models import DimDate, DimTime, Tarif, Taxist, Trip, User, Weather

from .base import Repository

_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_SCHEMA_SQL_PATH = Path(__file__).resolve().parents[3] / "clickhouse" / "init" / "01_schema.sql"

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


def _validate_identifier(name: str) -> str:
    if not _IDENTIFIER_RE.fullmatch(name):
        raise ValueError(f"Недопустимое имя базы данных ClickHouse: {name!r}")
    return name


def load_schema_statements(database: str, sql_path: Path = _SCHEMA_SQL_PATH) -> list[str]:
    """Прочитать DDL-операторы из ``01_schema.sql`` и подставить имя БД."""

    db = _validate_identifier(database)
    raw = sql_path.read_text(encoding="utf-8")
    if db != "taxi":
        raw = re.sub(r"\btaxi\b", db, raw)
    return [stmt.strip() for stmt in raw.split(";") if stmt.strip()]


class ClickHouseRepository(Repository):
    """Пишет справочники и факты поездок в ClickHouse через ``clickhouse-connect``."""

    def __init__(self, settings: ClickHouseSettings) -> None:
        self._database = _validate_identifier(settings.database)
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
        """Идемпотентно применить DDL из ``clickhouse/init/01_schema.sql``."""

        client = self._conn()
        for statement in load_schema_statements(self._database):
            client.command(statement)

    def _insert(
        self, table: str, columns: list[str], rows: list[tuple[Any, ...]]
    ) -> None:
        if rows:
            self._conn().insert(f"{self._database}.{table}", rows, column_names=columns)

    def _insert_missing_by_id(
        self,
        table: str,
        columns: list[str],
        ids: list[int],
        rows: list[tuple[Any, ...]],
    ) -> None:
        """Вставить только отсутствующие справочные строки без синхронных мутаций."""

        if not rows:
            return
        id_list = ", ".join(str(int(item_id)) for item_id in ids)
        existing_rows = self._conn().query(
            f"SELECT id FROM {self._database}.{table} WHERE id IN ({id_list})"
        ).result_rows
        existing = {int(r[0]) for r in existing_rows}
        missing = [row for item_id, row in zip(ids, rows, strict=True) if item_id not in existing]
        self._insert(table, columns, missing)

    def upsert_users(self, users: list[User]) -> None:
        self._insert_missing_by_id(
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
        self._insert_missing_by_id(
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
        self._insert_missing_by_id(
            "tarifs",
            _TARIFS_COLUMNS,
            [item.id for item in tarifs],
            [
                (item.id, item.name, item.base_cost, item.cost_per_km, item.description)
                for item in tarifs
            ],
        )

    def upsert_weathers(self, weathers: list[Weather]) -> None:
        self._insert_missing_by_id(
            "weather",
            _WEATHER_COLUMNS,
            [item.id for item in weathers],
            [(item.id, item.weather) for item in weathers],
        )

    def upsert_dates(self, dates: list[DimDate]) -> None:
        self._insert_missing_by_id(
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
        self._insert_missing_by_id(
            "dim_time",
            _DIM_TIME_COLUMNS,
            [item.id for item in times],
            [(item.id, item.hour, item.minute, item.part_of_day) for item in times],
        )

    def max_timestamp(self) -> datetime | None:
        """Вернуть максимальный ``datetime_start`` в UTC (``None`` для пустой таблицы)."""

        value = self._conn().query(
            f"SELECT maxOrNull(datetime_start) FROM {self._database}.trips"
        ).result_rows[0][0]
        if not isinstance(value, datetime):
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)

    def max_trip_id(self) -> int:
        """Вернуть максимальный ``id`` поездки (0, если таблица пуста)."""

        value = self._conn().query(
            f"SELECT coalesce(maxOrNull(id), 0) FROM {self._database}.trips"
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
