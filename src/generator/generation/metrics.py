"""Самплеры метрик поездки (паттерн Strategy).

Каждая аналитическая метрика — отдельный класс-стратегия с единым контрактом
``sample(ctx, rng) -> float``. ``TripGenerator`` комбинирует стратегии,
поэтому добавление новой метрики не требует менять существующие (OCP).
"""

from __future__ import annotations

import random
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime

from generator.models import Route, Tarif, Taxist, Weather, WeatherKind

MIN_TRIP_COST = 150.0
MAX_NORMAL_TRIP_COST = 1500.0
MAX_ANOMALY_TRIP_COST = 2000.0

_WEATHER_DURATION_MULTIPLIER: dict[str, float] = {
    WeatherKind.CLEAR.value: 1.0,
    WeatherKind.CLOUDY.value: 1.05,
    WeatherKind.RAIN.value: 1.20,
    WeatherKind.SNOW.value: 1.32,
}

_WEATHER_COST_MULTIPLIER: dict[str, float] = {
    WeatherKind.CLEAR.value: 1.0,
    WeatherKind.CLOUDY.value: 1.03,
    WeatherKind.RAIN.value: 1.14,
    WeatherKind.SNOW.value: 1.22,
}

_WEATHER_SUPPLY_MULTIPLIER: dict[str, float] = {
    WeatherKind.CLEAR.value: 1.0,
    WeatherKind.CLOUDY.value: 0.96,
    WeatherKind.RAIN.value: 0.85,
    WeatherKind.SNOW.value: 0.78,
}


@dataclass(frozen=True, slots=True)
class TripContext:
    """Общий контекст расчёта метрик одной поездки.

    Содержит выбранные справочники, момент времени, текущий коэффициент спроса
    и уже вычисленную длительность (чтобы стоимость и рейтинг могли с ней
    коррелировать).
    """

    at: datetime
    demand: float
    route: Route
    tarif: Tarif
    taxist: Taxist
    weather: Weather
    duration_seconds: float = 0.0


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


class MetricSampler(ABC):
    """Базовый контракт стратегии расчёта одной метрики поездки."""

    @abstractmethod
    def sample(self, ctx: TripContext, rng: random.Random) -> float:
        """Вычислить значение метрики для контекста поездки."""


class DurationSampler(MetricSampler):
    """Длительность поездки (сек): расстояние, пробки в часы пик, погода и шум."""

    def sample(self, ctx: TripContext, rng: random.Random) -> float:
        speed_kmh = rng.uniform(24.0, 38.0)
        base_seconds = ctx.route.distance_km / speed_kmh * 3600.0
        congestion = 1.0 + ctx.demand * 0.35
        weather_mult = _WEATHER_DURATION_MULTIPLIER.get(ctx.weather.weather, 1.0)
        noise = rng.uniform(0.88, 1.12)
        return max(60.0, round(base_seconds * congestion * weather_mult * noise, 2))


class CostSampler(MetricSampler):
    """Стоимость поездки: тариф + расстояние + время + surge от спроса и погоды."""

    def __init__(
        self,
        per_minute_rate: float = 3.0,
        min_cost: float = MIN_TRIP_COST,
        max_cost: float = MAX_NORMAL_TRIP_COST,
    ) -> None:
        self._per_minute_rate = per_minute_rate
        self._min_cost = min_cost
        self._max_cost = max_cost

    def sample(self, ctx: TripContext, rng: random.Random) -> float:
        base = (
            ctx.tarif.base_cost
            + ctx.route.distance_km * ctx.tarif.cost_per_km
            + (ctx.duration_seconds / 60.0) * self._per_minute_rate
        )
        demand_surge = 1.0 + max(0.0, ctx.demand - 0.5) * 0.35
        weather_surge = _WEATHER_COST_MULTIPLIER.get(ctx.weather.weather, 1.0)
        noise = rng.uniform(0.96, 1.04)
        raw = base * demand_surge * weather_surge * noise
        return round(_clamp(raw, self._min_cost, self._max_cost), 2)


class DriverSupplySampler(MetricSampler):
    """Количество свободных водителей рядом с учётом спроса и погоды."""

    def sample(self, ctx: TripContext, rng: random.Random) -> float:
        weather_mult = _WEATHER_SUPPLY_MULTIPLIER.get(ctx.weather.weather, 1.0)
        mean_drivers = (10.0 + ctx.demand * 11.0) * weather_mult
        return float(max(1, round(rng.gauss(mean_drivers, 2.2))))


class RatingSampler(MetricSampler):
    """Оценка поездки: коррелирует с рейтингом водителя и комфортностью пути."""

    def sample(self, ctx: TripContext, rng: random.Random) -> float:
        bad_weather = {WeatherKind.RAIN.value, WeatherKind.SNOW.value}
        weather_penalty = 0.08 if ctx.weather.weather in bad_weather else 0.0
        raw = (ctx.taxist.rating + rng.uniform(4.1, 5.0)) / 2.0 - weather_penalty
        return round(_clamp(raw, 1.0, 5.0), 2)
