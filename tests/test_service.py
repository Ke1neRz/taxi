import random
import threading
from datetime import UTC, datetime

from generator.config import ClickHouseSettings, GeneratorSettings, Settings
from generator.control import GeneratorStatus
from generator.generation.anomalies import AnomalyPolicy
from generator.generation.catalog import TaxiCatalog
from generator.generation.trips import TripBatchGenerator
from generator.repository.in_memory import InMemoryRepository
from generator.retry import RetryPolicy
from generator.service.generator import GeneratorService


def _service() -> tuple[GeneratorService, InMemoryRepository, GeneratorStatus]:
    settings = Settings(
        generator=GeneratorSettings(
            batch_size=4,
            interval_seconds=0.5,
            backfill_start="2026-01-05T07:55:00",
            backfill_step_seconds=120.0,
            realtime_batch_size=3,
            seed=5,
        ),
        clickhouse=ClickHouseSettings(),
    )
    rng = random.Random(settings.generator.seed)
    catalog = TaxiCatalog(
        settings.generator.city_list,
        settings.generator.tariff_list,
        settings.generator.weather_type_list,
        user_count=20,
        seed=settings.generator.seed,
        rng=rng,
    )
    batch_generator = TripBatchGenerator(
        catalog=catalog,
        seed=settings.generator.seed,
        anomaly_policy=AnomalyPolicy(0.0, 2.0, rng),
        origin=settings.generator.backfill_start_dt,
        rng=rng,
    )
    repository = InMemoryRepository()
    status = GeneratorStatus(settings.generator.batch_size, settings.generator.interval_seconds)
    service = GeneratorService(
        settings=settings,
        batch_generator=batch_generator,
        repository=repository,
        retry=RetryPolicy(2, 0.0, 1.0, sleep=lambda _: None),
        stop_event=threading.Event(),
        status=status,
        clock=lambda: datetime(2026, 1, 5, 8, 0, tzinfo=UTC),
        sleep=lambda _: None,
    )
    return service, repository, status


def test_backfill_writes_seasonal_historical_batches_and_preloads_dim_time() -> None:
    service, repository, status = _service()

    service._repository.ensure_schema()
    service._write_reference_tables()
    assert len(repository.times) == 1440
    service._backfill()

    assert repository.trips
    assert repository.trips[-1].datetime_start <= datetime(2026, 1, 5, 8, 0, tzinfo=UTC)
    assert all(
        trip.datetime_start >= service._settings.generator.backfill_start_dt
        for trip in repository.trips
    )
    assert status.as_dict()["mode"] == "backfill"


def test_run_once_writes_references_and_trip_batch_and_resumes_ids() -> None:
    service, repository, _ = _service()

    service.run_once()
    assert len(repository.users) == 20
    assert len(repository.trips) == 4
    assert repository.max_trip_id() == 4

    service.run_once()
    assert len(repository.trips) == 8
    assert repository.max_trip_id() == 8
    assert len({trip.id for trip in repository.trips}) == 8


def test_realtime_respects_runtime_batch_size_and_interval_updates() -> None:
    service, repository, status = _service()
    sleeps: list[float] = []
    service._sleep_fn = sleeps.append
    service._monotonic = lambda: 0.0
    status.set_rate({"batch_size": 7, "interval_seconds": 4.5})
    stop_event = service._stop_event

    def stop_after_first_insert(trips: list) -> None:  # type: ignore[type-arg]
        InMemoryRepository.insert_trips(repository, trips)

    original_sleep = sleeps.append

    def record_and_stop(delay: float) -> None:
        original_sleep(delay)
        stop_event.set()

    service._sleep_fn = record_and_stop
    repository.insert_trips = stop_after_first_insert  # type: ignore[method-assign]
    service._run_realtime()

    assert 2 <= len(repository.trips) <= 7
    assert status.as_dict()["mode"] == "realtime"
    assert status.as_dict()["batch_size"] == 7
    assert sleeps == [4.5]
