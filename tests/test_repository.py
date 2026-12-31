from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock, patch

import pytest

from generator.config import ClickHouseSettings
from generator.models import GeoPoint, Trip, User, Weather
from generator.repository.clickhouse import ClickHouseRepository
from generator.repository.in_memory import InMemoryRepository


def _user(user_id: int) -> User:
    return User(
        id=user_id,
        name="Ivan",
        second_name="Petrov",
        count_trips=10,
        rating=4.8,
        phone_number=f"+7000{user_id:07d}",
        gender="male",
    )


def _trip(trip_id: int, user_id: int, taxist_id: int) -> Trip:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    return Trip(
        id=trip_id,
        user_id=user_id,
        taxist_id=taxist_id,
        tarif_id=1,
        weather_id=1,
        date_start_id=20260101,
        time_start_id=0,
        date_end_id=20260101,
        time_end_id=20,
        start_point=GeoPoint(55.7, 37.6),
        end_point=GeoPoint(55.8, 37.7),
        intermediate_point=(),
        datetime_start=start,
        datetime_end=start + timedelta(minutes=20),
        child_seat=False,
        pets=False,
        rating=5.0,
        cost=500.0,
        distance_km=8.5,
        taxist_count=8,
    )


def test_in_memory_repository_upserts_users_and_inserts_trip_batch() -> None:
    repository = InMemoryRepository()
    repository.ensure_schema()
    repository.upsert_users([_user(1), _user(2)])
    repository.insert_trips([_trip(5, user_id=1, taxist_id=2)])

    assert len(repository.users) == 2
    assert repository.users[0].id == 1
    assert len(repository.trips) == 1
    assert repository.max_timestamp() == repository.trips[0].datetime_start
    assert repository.max_trip_id() == 5
    assert repository.trips[0].taxist_id == 2


def test_clickhouse_repository_loads_schema_from_single_sql_init_file() -> None:
    client = MagicMock()

    with patch(
        "generator.repository.clickhouse.clickhouse_connect.get_client",
        return_value=client,
    ):
        repository = ClickHouseRepository(ClickHouseSettings(database="taxi"))
        repository.ensure_schema()

    commands = [call.args[0] for call in client.command.call_args_list]
    for table_name in (
        "trips_by_hour",
        "trips_by_weekday",
        "trips_by_weather",
        "trips_by_tarif",
    ):
        assert any(table_name in command for command in commands)
        assert any("MATERIALIZED VIEW" in command for command in commands)
    assert sum("AggregatingMergeTree" in command for command in commands) == 4
    assert sum("ReplacingMergeTree" in command for command in commands) == 6
    weekday_mv = next(cmd for cmd in commands if "trips_by_weekday_mv" in cmd)
    assert "toDayOfWeek(datetime_start)" in weekday_mv
    assert "toDayOfWeek(datetime_start, 1)" not in weekday_mv
    hour_tbl = next(
        cmd for cmd in commands if "CREATE TABLE IF NOT EXISTS taxi.trips_by_hour" in cmd
    )
    assert "ORDER BY (hour_start, part_of_day)" in hour_tbl


def test_clickhouse_repository_validates_database_identifier() -> None:
    with pytest.raises(ValueError, match="Недопустимое имя базы данных"):
        ClickHouseRepository(ClickHouseSettings(database="taxi; DROP TABLE trips"))


def test_clickhouse_repository_inserts_only_missing_reference_rows_without_mutations() -> None:
    client = MagicMock()
    client.query.return_value.result_rows = [(1,)]

    with patch(
        "generator.repository.clickhouse.clickhouse_connect.get_client",
        return_value=client,
    ):
        repository = ClickHouseRepository(ClickHouseSettings(database="taxi"))
        repository.upsert_weathers([Weather(1, "ясно"), Weather(2, "дождь")])

    # Никаких синхронных ALTER TABLE ... DELETE мутаций
    client.command.assert_not_called()
    table_name, rows = client.insert.call_args.args
    assert table_name == "taxi.weather"
    assert rows == [(2, "дождь")]


def test_clickhouse_repository_inserts_trip_batch_once() -> None:
    client = MagicMock()

    with patch(
        "generator.repository.clickhouse.clickhouse_connect.get_client",
        return_value=client,
    ):
        repository = ClickHouseRepository(ClickHouseSettings(database="taxi"))
        repository.insert_trips([_trip(1, user_id=1, taxist_id=2)])

    client.insert.assert_called_once()
    table_name, rows = client.insert.call_args.args
    assert table_name == "taxi.trips"
    assert len(rows) == 1


def test_clickhouse_max_timestamp_handles_empty_table() -> None:
    client = MagicMock()
    client.query.return_value.result_rows = [(None,)]

    with patch(
        "generator.repository.clickhouse.clickhouse_connect.get_client",
        return_value=client,
    ):
        repository = ClickHouseRepository(ClickHouseSettings(database="taxi"))
        assert repository.max_timestamp() is None
        assert "maxOrNull(datetime_start)" in client.query.call_args.args[0]
