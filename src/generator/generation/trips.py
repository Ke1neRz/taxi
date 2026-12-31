"""Фасад генерации фактов поездок такси поверх Strategy-самплеров метрик.

``TripGenerator`` собирает одну поездку: выбирает сущности из справочников,
вычисляет метрики через самплеры (``DurationSampler``, ``CostSampler``,
``DriverSupplySampler``, ``RatingSampler``), применяет аномалии и корректно
рассчитывает ``datetime_end`` вместе с ключами ``date_end_id`` / ``time_end_id``.

``TripBatchGenerator`` формирует батчи для разового запуска, сезонного бэкфилла
и realtime-потока с общим сидированным ``rng``.
"""

from __future__ import annotations

import random
from datetime import datetime, timedelta

from generator.generation.anomalies import AnomalyKind, AnomalyPolicy
from generator.generation.catalog import TaxiCatalog
from generator.generation.metrics import (
    MAX_ANOMALY_TRIP_COST,
    MIN_TRIP_COST,
    CostSampler,
    DriverSupplySampler,
    DurationSampler,
    MetricSampler,
    RatingSampler,
    TripContext,
)
from generator.generation.seasonality import demand_factor, seasonal_step_seconds
from generator.models import DimDate, DimTime, Tarif, Taxist, Trip, User, Weather


class TripGenerator:
    """Фасад генерации одной реалистичной поездки с поддержкой аномалий."""

    def __init__(
        self,
        catalog: TaxiCatalog,
        anomaly_policy: AnomalyPolicy,
        origin: datetime,
        rng: random.Random,
        *,
        trend_horizon_days: float = 365.0,
        duration_sampler: MetricSampler | None = None,
        cost_sampler: MetricSampler | None = None,
        supply_sampler: MetricSampler | None = None,
        rating_sampler: MetricSampler | None = None,
    ) -> None:
        self._catalog = catalog
        self._anomaly_policy = anomaly_policy
        self._origin = origin
        self._trend_horizon_days = trend_horizon_days
        self._rng = rng
        self._duration: MetricSampler = duration_sampler or DurationSampler()
        self._cost: MetricSampler = cost_sampler or CostSampler()
        self._supply: MetricSampler = supply_sampler or DriverSupplySampler()
        self._rating: MetricSampler = rating_sampler or RatingSampler()

    def generate(self, trip_id: int, start: datetime) -> Trip:
        """Сгенерировать один факт поездки со всеми связями и метриками."""

        rng = self._rng
        passenger = self._catalog.random_user(rng)
        taxist = self._catalog.random_taxist(rng)
        route = self._catalog.random_route(rng)
        tarif = self._catalog.random_tarif(rng)
        weather = self._catalog.random_weather(rng)

        anomaly = self._anomaly_policy.decide()
        demand = demand_factor(start, self._origin, self._trend_horizon_days)

        ctx = TripContext(
            at=start,
            demand=demand,
            route=route,
            tarif=tarif,
            taxist=taxist,
            weather=weather,
        )
        duration = self._apply_duration_anomaly(self._duration.sample(ctx, rng), anomaly)
        ctx = TripContext(
            at=start,
            demand=demand,
            route=route,
            tarif=tarif,
            taxist=taxist,
            weather=weather,
            duration_seconds=duration,
        )
        cost = self._apply_cost_anomaly(self._cost.sample(ctx, rng), anomaly)
        taxist_count = self._apply_supply_anomaly(int(self._supply.sample(ctx, rng)), anomaly)
        rating = self._rating.sample(ctx, rng)

        end = start + timedelta(seconds=duration)
        date_start = self._catalog.date_dimension(start)
        time_start = self._catalog.time_dimension(start)
        date_end = self._catalog.date_dimension(end)
        time_end = self._catalog.time_dimension(end)

        return Trip(
            id=trip_id,
            user_id=passenger.id,
            taxist_id=taxist.id,
            tarif_id=tarif.id,
            weather_id=weather.id,
            date_start_id=date_start.id,
            time_start_id=time_start.id,
            date_end_id=date_end.id,
            time_end_id=time_end.id,
            start_point=route.start_point,
            end_point=route.end_point,
            intermediate_point=route.intermediate_point,
            datetime_start=start,
            datetime_end=end,
            child_seat=rng.random() < 0.08,
            pets=rng.random() < 0.05,
            rating=rating,
            cost=cost,
            distance_km=route.distance_km,
            taxist_count=taxist_count,
            is_anomaly=anomaly is not None,
            weather_category=weather.weather,
            tarif_name=tarif.name,
        )

    def _apply_duration_anomaly(self, value: float, anomaly: AnomalyKind | None) -> float:
        strength = self._anomaly_policy.strength
        if anomaly is AnomalyKind.LONG_TRIP:
            return round(value * max(1.5, strength), 2)
        if anomaly is AnomalyKind.TRAFFIC_JAM:
            return round(value * (1.0 + strength), 2)
        return value

    def _apply_cost_anomaly(self, value: float, anomaly: AnomalyKind | None) -> float:
        if anomaly is AnomalyKind.PRICE_SPIKE:
            spiked = value * max(1.5, self._anomaly_policy.strength)
            return round(max(MIN_TRIP_COST, min(MAX_ANOMALY_TRIP_COST, spiked)), 2)
        return value

    def _apply_supply_anomaly(self, value: int, anomaly: AnomalyKind | None) -> int:
        if anomaly is AnomalyKind.DRIVER_SHORTAGE:
            return max(1, int(value / max(1.0, self._anomaly_policy.strength)))
        return value


class TripBatchGenerator:
    """Формировать батчи поездок для разового запуска, сезонного бэкфилла и realtime."""

    def __init__(
        self,
        catalog: TaxiCatalog,
        seed: int,
        anomaly_policy: AnomalyPolicy,
        origin: datetime,
        *,
        rng: random.Random | None = None,
        start_trip_id: int = 1,
        trend_horizon_days: float = 365.0,
    ) -> None:
        self._catalog = catalog
        self._origin = origin
        self._trend_horizon_days = trend_horizon_days
        self._rng = rng if rng is not None else random.Random(seed)
        self._trip_generator = TripGenerator(
            catalog=catalog,
            anomaly_policy=anomaly_policy,
            origin=origin,
            rng=self._rng,
            trend_horizon_days=trend_horizon_days,
        )
        self._next_trip_id = max(1, start_trip_id)

    def set_next_trip_id(self, next_id: int) -> None:
        self._next_trip_id = max(self._next_trip_id, next_id)

    @property
    def users(self) -> list[User]:
        return self._catalog.users()

    @property
    def taxists(self) -> list[Taxist]:
        return self._catalog.taxists()

    @property
    def tarifs(self) -> list[Tarif]:
        return self._catalog.tarifs()

    @property
    def weathers(self) -> list[Weather]:
        return self._catalog.weathers()

    def all_time_dimensions(self) -> list[DimTime]:
        return self._catalog.all_time_dimensions()

    def dimensions_for(self, at: datetime) -> tuple[DimDate, DimTime]:
        return self._catalog.date_dimension(at), self._catalog.time_dimension(at)

    def _next_trip(self, start: datetime) -> Trip:
        trip = self._trip_generator.generate(self._next_trip_id, start)
        self._next_trip_id += 1
        return trip

    def generate_batch(self, at: datetime, size: int) -> list[Trip]:
        if size < 1:
            raise ValueError("размер batch должен быть положительным")
        return [self._next_trip(at + timedelta(seconds=index)) for index in range(size)]

    def generate_sequence(
        self, start: datetime, size: int, step_seconds: float
    ) -> list[Trip]:
        if size < 1:
            raise ValueError("размер batch должен быть положительным")
        if step_seconds <= 0.0:
            raise ValueError("шаг времени должен быть положительным")
        return [
            self._next_trip(start + timedelta(seconds=index * step_seconds))
            for index in range(size)
        ]

    def generate_seasonal_batch(
        self,
        start: datetime,
        end: datetime,
        max_size: int,
        base_step_seconds: float,
    ) -> tuple[list[Trip], datetime]:
        """Сформировать батч исторического бэкфилла с сезонной плотностью и трендом."""

        if max_size < 1:
            raise ValueError("размер batch должен быть положительным")
        if base_step_seconds <= 0.0:
            raise ValueError("шаг времени должен быть положительным")
        trips: list[Trip] = []
        cursor = start
        while cursor <= end and len(trips) < max_size:
            trips.append(self._next_trip(cursor))
            step = seasonal_step_seconds(
                cursor, self._origin, base_step_seconds, self._trend_horizon_days
            )
            cursor = cursor + timedelta(seconds=step)
        return trips, cursor

    def generate_realtime_batch(
        self, at: datetime, window_seconds: float, max_size: int
    ) -> list[Trip]:
        """Создать realtime-пачку (минимум 2 поездки при ``max_size >= 2``) в окне до ``at``."""

        if max_size < 1:
            raise ValueError("размер realtime batch должен быть положительным")
        if window_seconds <= 0.0:
            raise ValueError("окно времени должно быть положительным")
        if max_size == 1:
            return [self._next_trip(at)]
        demand = demand_factor(at, self._origin, self._trend_horizon_days)
        size = max(2, min(max_size, round(max_size * demand)))
        step = window_seconds / size
        start = at - timedelta(seconds=step * (size - 1))
        return self.generate_sequence(start, size, step)
