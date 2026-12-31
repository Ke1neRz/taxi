"""Командная точка входа и композиционный корень генератора такси."""

from __future__ import annotations

import argparse
import logging
import random
import signal
import threading
from collections.abc import Sequence
from datetime import UTC, datetime

from generator.config import get_settings
from generator.control import ControlServer, GeneratorStatus
from generator.generation.anomalies import AnomalyPolicy
from generator.generation.catalog import TaxiCatalog
from generator.generation.trips import TripBatchGenerator
from generator.repository.base import Repository
from generator.repository.clickhouse import ClickHouseRepository
from generator.repository.in_memory import InMemoryRepository
from generator.service.generator import build_service


def _setup_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    )


def _install_signal_handlers(stop_event: threading.Event) -> None:
    def handler(signum: int, frame: object) -> None:
        del signum, frame
        stop_event.set()

    signal.signal(signal.SIGINT, handler)
    signal.signal(signal.SIGTERM, handler)


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="taxi-generator")
    parser.add_argument("--once", action="store_true", help="записать один batch и выйти")
    parser.add_argument("--repository", choices=("in-memory", "clickhouse"), default="in-memory")
    return parser.parse_args(argv)


def _make_repository(kind: str) -> Repository:
    if kind == "clickhouse":
        return ClickHouseRepository(get_settings().clickhouse)
    return InMemoryRepository()


def main(argv: Sequence[str] | None = None) -> int:
    """Собрать все зависимости (единый сидированный RNG, DI) и запустить генератор."""

    args = _parse_args(argv)
    settings = get_settings()
    g = settings.generator
    _setup_logging(g.log_level)

    now = datetime.now(UTC)
    origin = g.resolve_backfill_start(now)
    horizon_days = g.trend_horizon_days(now)

    rng = random.Random(g.seed)
    catalog = TaxiCatalog(
        g.city_list,
        g.tariff_list,
        g.weather_type_list,
        seed=g.seed,
        rng=rng,
    )
    anomaly_policy = AnomalyPolicy(g.anomaly_probability, g.anomaly_strength, rng)
    batch_generator = TripBatchGenerator(
        catalog=catalog,
        seed=g.seed,
        anomaly_policy=anomaly_policy,
        origin=origin,
        rng=rng,
        trend_horizon_days=horizon_days,
    )
    stop_event = threading.Event()
    status = GeneratorStatus(g.batch_size, g.interval_seconds)
    _install_signal_handlers(stop_event)

    service = build_service(
        settings=settings,
        batch_generator=batch_generator,
        repository=_make_repository(args.repository),
        stop_event=stop_event,
        status=status,
    )
    if args.once:
        service.run_once()
    else:
        control = ControlServer(g.control_host, g.control_port, stop_event, status)
        control.start()
        try:
            service.run()
        finally:
            control.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
