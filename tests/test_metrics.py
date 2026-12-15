import random
from datetime import UTC, datetime

from generator.generation.metrics import (
    CostSampler,
    DriverSupplySampler,
    DurationSampler,
    RatingSampler,
    TripContext,
)
from generator.models import GeoPoint, Route, Tarif, Taxist, Weather, WeatherKind


def _ctx(*, demand: float = 0.8, weather: str = WeatherKind.CLEAR.value) -> TripContext:
    route = Route(GeoPoint(55.75, 37.61), GeoPoint(55.80, 37.69), (), distance_km=10.0)
    tarif = Tarif(1, "comfort", 260.0, 45.0, "Тариф comfort")
    taxist = Taxist(
        id=1,
        name="Иван",
        second_name="Петров",
        phone_number="+79990000001",
        gender="мужчина",
        rating=4.8,
        license_number="LIC-00000001",
        car_model="Kia Rio",
        car_number="A001AA",
        experience=5,
    )
    return TripContext(
        at=datetime(2026, 6, 15, 18, 0, tzinfo=UTC),
        demand=demand,
        route=route,
        tarif=tarif,
        taxist=taxist,
        weather=Weather(1, weather),
        duration_seconds=1200.0,
    )


def test_duration_sampler_increases_in_snow_and_high_demand() -> None:
    sampler = DurationSampler()
    clear_low = [
        sampler.sample(_ctx(demand=0.15, weather=WeatherKind.CLEAR.value), random.Random(i))
        for i in range(30)
    ]
    snow_peak = [
        sampler.sample(_ctx(demand=0.95, weather=WeatherKind.SNOW.value), random.Random(i))
        for i in range(30)
    ]

    assert sum(snow_peak) / len(snow_peak) > sum(clear_low) / len(clear_low)


def test_cost_sampler_reflects_weather_and_demand_surge() -> None:
    sampler = CostSampler()
    clear_low = [
        sampler.sample(_ctx(demand=0.2, weather=WeatherKind.CLEAR.value), random.Random(i))
        for i in range(30)
    ]
    rain_peak = [
        sampler.sample(_ctx(demand=0.95, weather=WeatherKind.RAIN.value), random.Random(i))
        for i in range(30)
    ]

    assert sum(rain_peak) / len(rain_peak) > sum(clear_low) / len(clear_low)


def test_driver_supply_and_rating_stay_in_valid_bounds() -> None:
    supply = DriverSupplySampler()
    rating = RatingSampler()
    ctx = _ctx(demand=0.7, weather=WeatherKind.RAIN.value)
    rng = random.Random(42)

    for _ in range(40):
        assert supply.sample(ctx, rng) >= 1.0
        val = rating.sample(ctx, rng)
        assert 1.0 <= val <= 5.0
