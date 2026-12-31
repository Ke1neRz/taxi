"""Сервисный цикл генерации: сезонный бэкфилл + realtime-дополнение.

Две фазы:
- ``backfill`` — заполняет историческое окно (по умолчанию последние 14 дней)
  с сезонной плотностью событий и трендом, возобновляясь без дублей.
- ``realtime`` — записывает пачки поездок с интервалом ``interval_seconds`` и
  размером ``batch_size``, управляемыми на лету через ``GeneratorStatus`` / ``POST /rate``.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from generator.config import Settings
from generator.control import GeneratorStatus
from generator.generation.seasonality import seasonal_step_seconds
from generator.generation.trips import TripBatchGenerator
from generator.models import DimDate, Trip
from generator.repository.base import Repository
from generator.retry import RetryError, RetryPolicy

Clock = Callable[[], datetime]
logger = logging.getLogger(__name__)


def utc_now() -> datetime:
    """Вернуть текущее время UTC."""

    return datetime.now(UTC)


class GeneratorService:
    """Основной цикл генератора: инициализация, бэкфилл и realtime."""

    def __init__(
        self,
        *,
        settings: Settings,
        batch_generator: TripBatchGenerator,
        repository: Repository,
        retry: RetryPolicy,
        stop_event: threading.Event,
        status: GeneratorStatus | None = None,
        clock: Clock = utc_now,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] | None = None,
    ) -> None:
        self._settings = settings
        self._batch_generator = batch_generator
        self._repository = repository
        self._retry = retry
        self._stop_event = stop_event
        self._status = status
        self._clock = clock
        self._monotonic = monotonic
        self._sleep_fn = sleep
        self._seen_date_ids: set[int] = set()

    def _sleep(self, seconds: float) -> None:
        if seconds <= 0.0:
            return
        if self._sleep_fn is not None:
            self._sleep_fn(seconds)
        else:
            self._stop_event.wait(seconds)

    def run(self) -> None:
        """Выполнить инициализацию, сезонный бэкфилл и realtime-поток."""

        try:
            logger.info("Инициализация схемы и справочников такси...")
            self._retry.execute(self._repository.ensure_schema)
            self._write_reference_tables()
            self._resume_trip_ids()
            self._backfill()
            if not self._stop_event.is_set():
                self._run_realtime()
        except RetryError as exc:
            logger.error("Запись данных не удалась: %s", exc)
        finally:
            logger.info("Генератор поездок остановлен.")

    def run_once(self) -> None:
        """Инициализировать хранилище, справочники и записать один batch."""

        self._retry.execute(self._repository.ensure_schema)
        self._write_reference_tables()
        self._resume_trip_ids()
        self._produce_and_store_batch()

    def _resume_trip_ids(self) -> None:
        last_id = self._retry.execute(self._repository.max_trip_id)
        if last_id > 0:
            self._batch_generator.set_next_trip_id(last_id + 1)

    def _backfill(self) -> None:
        g = self._settings.generator
        now = self._clock()
        backfill_start = g.resolve_backfill_start(now)
        horizon_days = g.trend_horizon_days(now)

        last = self._retry.execute(self._repository.max_timestamp)
        if last is not None and last >= backfill_start:
            first_step = seasonal_step_seconds(
                last, backfill_start, g.backfill_step_seconds, horizon_days
            )
            next_ts = last + timedelta(seconds=first_step)
        else:
            next_ts = backfill_start

        total_seconds = max(0.0, (now - backfill_start).total_seconds())
        produced = 0
        self._update_status("backfill", next_ts, 0.0 if total_seconds else 100.0)

        while next_ts <= now and not self._stop_event.is_set():
            if not self._wait_until_active():
                break
            batch_size = self._runtime_values()[0]
            batch, next_ts = self._batch_generator.generate_seasonal_batch(
                next_ts, now, batch_size, g.backfill_step_seconds
            )
            if not batch:
                break
            self._store(batch)
            produced += len(batch)
            progress = (
                100.0
                if total_seconds == 0.0
                else (next_ts - backfill_start).total_seconds() / total_seconds * 100.0
            )
            self._update_status("backfill", batch[-1].datetime_start, progress)
            if produced % max(1, batch_size * 10) < len(batch):
                logger.info(
                    "Бэкфилл: до %s (%d поездок, %.1f%%)",
                    batch[-1].datetime_start.isoformat(),
                    produced,
                    min(100.0, progress),
                )

        logger.info("Бэкфилл завершён: %d поездок, достигнуто %s", produced, next_ts.isoformat())

    def _run_realtime(self) -> None:
        g = self._settings.generator
        if self._status is not None:
            self._status.set_phase_batch_size(g.realtime_batch_size)
        self._update_status("realtime", self._clock(), 100.0)

        while not self._stop_event.is_set():
            if not self._wait_until_active():
                break
            started = self._monotonic()
            rt_batch_size, interval = self._runtime_values()
            window = max(0.1, interval if interval > 0.0 else g.realtime_step_seconds)
            now = self._clock()
            batch = self._batch_generator.generate_realtime_batch(now, window, rt_batch_size)
            self._store(batch)
            self._update_status("realtime", batch[-1].datetime_start, 100.0)

            elapsed = self._monotonic() - started
            sleep_for = max(0.0, interval - elapsed)
            if sleep_for > 0.0 and not self._stop_event.is_set():
                self._sleep(sleep_for)

    def _wait_until_active(self) -> bool:
        while (
            not self._stop_event.is_set()
            and self._status is not None
            and not self._status.is_active()
        ):
            self._sleep(0.25)
        return not self._stop_event.is_set()

    def _runtime_values(self) -> tuple[int, float]:
        if self._status is None:
            return (
                self._settings.generator.realtime_batch_size,
                self._settings.generator.interval_seconds,
            )
        return self._status.batch_size, self._status.interval_seconds

    def _update_status(
        self, mode: str, current_ts: datetime, progress_pct: float | None
    ) -> None:
        if self._status is not None:
            self._status.update(
                mode=mode, current_timestamp=current_ts, progress_pct=progress_pct
            )

    def _write_reference_tables(self) -> None:
        self._retry.execute(lambda: self._repository.upsert_users(self._batch_generator.users))
        self._retry.execute(
            lambda: self._repository.upsert_taxists(self._batch_generator.taxists)
        )
        self._retry.execute(
            lambda: self._repository.upsert_tarifs(self._batch_generator.tarifs)
        )
        self._retry.execute(
            lambda: self._repository.upsert_weathers(self._batch_generator.weathers)
        )
        # Предзагрузка всех 1 440 минут суток один раз при старте без инкрементальных мутаций.
        all_times = self._batch_generator.all_time_dimensions()
        self._retry.execute(lambda: self._repository.upsert_times(all_times))
        logger.info(
            "Справочники загружены: users=%d, taxists=%d, tarifs=%d, weather=%d, dim_time=%d.",
            len(self._batch_generator.users),
            len(self._batch_generator.taxists),
            len(self._batch_generator.tarifs),
            len(self._batch_generator.weathers),
            len(all_times),
        )

    def _store(self, batch: list[Trip]) -> None:
        new_dates: dict[int, DimDate] = {}
        for trip in batch:
            for ts in (trip.datetime_start, trip.datetime_end):
                dim_date, _ = self._batch_generator.dimensions_for(ts)
                if dim_date.id not in self._seen_date_ids:
                    new_dates[dim_date.id] = dim_date
        if new_dates:
            self._retry.execute(lambda: self._repository.upsert_dates(list(new_dates.values())))
            self._seen_date_ids.update(new_dates)
        self._retry.execute(lambda: self._repository.insert_trips(batch))

    def _produce_and_store_batch(self) -> None:
        started = self._monotonic()
        batch = self._batch_generator.generate_batch(
            self._clock(), self._settings.generator.batch_size
        )
        self._store(batch)
        logger.info(
            "Записано поездок: %d, аномалий: %d",
            len(batch),
            sum(trip.is_anomaly for trip in batch),
        )
        elapsed = self._monotonic() - started
        remaining = max(0.0, self._settings.generator.interval_seconds - elapsed)
        if remaining > 0.0:
            self._sleep(remaining)


def build_service(
    *,
    settings: Settings,
    batch_generator: TripBatchGenerator,
    repository: Repository,
    stop_event: threading.Event,
    status: GeneratorStatus | None = None,
    monotonic: Callable[[], float] = time.monotonic,
) -> GeneratorService:
    """Собрать сервис и прерываемую ``RetryPolicy`` из настроек приложения."""

    retry = RetryPolicy(
        max_attempts=settings.generator.retry_max_attempts,
        base_delay=settings.generator.retry_base_delay_seconds,
        max_delay=settings.generator.retry_max_delay_seconds,
        backoff_factor=settings.generator.retry_backoff_factor,
        stop_event=stop_event,
    )
    return GeneratorService(
        settings=settings,
        batch_generator=batch_generator,
        repository=repository,
        retry=retry,
        stop_event=stop_event,
        status=status,
        monotonic=monotonic,
    )
