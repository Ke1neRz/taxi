import random
from datetime import UTC, datetime, timedelta

import pytest

from generator.generation.anomalies import AnomalyKind, AnomalyPolicy
from generator.generation.catalog import TaxiCatalog
from generator.generation.trips import TripBatchGenerator


def _generator(policy: AnomalyPolicy, seed: int = 12) -> TripBatchGenerator:
    catalog = TaxiCatalog(
        cities=["Moscow", "Kazan"],
        tariffs=["economy", "comfort", "business"],
        weather_types=["clear", "rain"],
        user_count=30,
        seed=seed,
    )
    return TripBatchGenerator(
        catalog=catalog,
        seed=seed,
        anomaly_policy=policy,
        origin=datetime(2026, 1, 1, tzinfo=UTC),
    )


def test_trip_batch_contains_human_readable_metrics_and_links() -> None:
    generator = _generator(AnomalyPolicy(0.0, 2.0, random.Random(12)))

    batch = generator.generate_batch(datetime(2026, 1, 5, 8, tzinfo=UTC), 25)
    driver_ids = {taxist.id for taxist in generator.taxists}

    assert len(batch) == 25
    assert [trip.id for trip in batch] == list(range(1, 26))
    assert all(trip.user_id in {user.id for user in generator.users} for trip in batch)
    assert all(trip.taxist_id in driver_ids for trip in batch)
    assert all(3.0 <= trip.distance_km <= 33.1 for trip in batch)
    assert all(150.0 <= trip.cost <= 1500.0 for trip in batch)
    assert all(0 < trip.travel_time_seconds < 7200 for trip in batch)
    assert all(1 <= trip.rating <= 5 for trip in batch)
    assert all(not trip.is_anomaly for trip in batch)
    # date_end_id / time_end_id must match real datetime_end, not start + 1s
    for trip in batch:
        expected_date, expected_time = generator.dimensions_for(trip.datetime_end)
        assert trip.date_end_id == expected_date.id
        assert trip.time_end_id == expected_time.id


def test_trip_batch_is_reproducible_with_seed() -> None:
    first = _generator(AnomalyPolicy(0.2, 2.0, random.Random(12)))
    second = _generator(AnomalyPolicy(0.2, 2.0, random.Random(12)))
    at = datetime(2026, 1, 5, 18, tzinfo=UTC)

    assert first.generate_batch(at, 10) == second.generate_batch(at, 10)


def test_long_trip_anomaly_increases_duration() -> None:
    class FixedPolicy:
        strength = 3.0

        def decide(self) -> AnomalyKind:
            return AnomalyKind.LONG_TRIP

    normal = _generator(AnomalyPolicy(0.0, 3.0, random.Random(12)), seed=12)
    anomalous = _generator(FixedPolicy(), seed=12)  # type: ignore[arg-type]
    at = datetime(2026, 1, 5, 12, tzinfo=UTC)

    normal_trip = normal.generate_batch(at, 1)[0]
    anomalous_trip = anomalous.generate_batch(at, 1)[0]

    assert anomalous_trip.is_anomaly is True
    assert anomalous_trip.travel_time_seconds > normal_trip.travel_time_seconds


def test_price_spike_anomaly_increases_cost_within_2000_rub_cap() -> None:
    class FixedPriceSpikePolicy:
        strength = 2.5

        def decide(self) -> AnomalyKind:
            return AnomalyKind.PRICE_SPIKE

    normal = _generator(AnomalyPolicy(0.0, 2.5, random.Random(12)), seed=12)
    anomalous = _generator(FixedPriceSpikePolicy(), seed=12)  # type: ignore[arg-type]
    at = datetime(2026, 1, 5, 18, tzinfo=UTC)

    normal_batch = normal.generate_batch(at, 40)
    anomalous_batch = anomalous.generate_batch(at, 40)

    assert all(150.0 <= trip.cost <= 2000.0 for trip in anomalous_batch)
    assert all(
        anom.cost > norm.cost for norm, anom in zip(normal_batch, anomalous_batch, strict=True)
    )


def test_seasonal_batch_produces_more_events_at_evening_peak_than_at_night() -> None:
    generator = _generator(AnomalyPolicy(0.0, 2.0, random.Random(12)))
    night_start = datetime(2026, 6, 10, 2, 0, tzinfo=UTC)
    peak_start = datetime(2026, 6, 10, 18, 0, tzinfo=UTC)

    night_trips, _ = generator.generate_seasonal_batch(
        night_start, night_start + timedelta(hours=1), max_size=200, base_step_seconds=180.0
    )
    peak_trips, _ = generator.generate_seasonal_batch(
        peak_start, peak_start + timedelta(hours=1), max_size=200, base_step_seconds=180.0
    )

    assert len(peak_trips) > len(night_trips) * 2


def test_realtime_batch_always_produces_multiple_trips_scaled_by_demand() -> None:
    generator = _generator(AnomalyPolicy(0.0, 2.0, random.Random(12)))
    night = datetime(2026, 6, 10, 2, 0, tzinfo=UTC)
    peak = datetime(2026, 6, 10, 18, 0, tzinfo=UTC)

    night_batch = generator.generate_realtime_batch(night, 1.0, max_size=10)
    peak_batch = generator.generate_realtime_batch(peak, 1.0, max_size=10)

    assert len(night_batch) >= 2
    assert len(peak_batch) > len(night_batch)


def test_sequence_uses_requested_step() -> None:
    generator = _generator(AnomalyPolicy(0.0, 2.0, random.Random(12)))
    at = datetime(2026, 1, 5, 8, tzinfo=UTC)

    batch = generator.generate_sequence(at, 3, 60.0)

    assert [trip.datetime_start for trip in batch] == [
        at,
        at + timedelta(seconds=60),
        at + timedelta(seconds=120),
    ]


def test_batch_size_must_be_positive() -> None:
    generator = _generator(AnomalyPolicy(0.0, 2.0, random.Random(1)))

    with pytest.raises(ValueError):
        generator.generate_batch(datetime.now(UTC), 0)
