"""Порт репозитория для звездообразной модели аналитики такси (Ports & Adapters)."""

from __future__ import annotations

from datetime import datetime
from typing import Protocol

from generator.models import DimDate, DimTime, Tarif, Taxist, Trip, User, Weather


class Repository(Protocol):
    """Контракт batch-хранилища справочников и фактов поездок."""

    def ensure_schema(self) -> None:
        """Создать структуру хранилища, если её ещё нет."""
        ...

    def upsert_users(self, users: list[User]) -> None:
        """Идемпотентно сохранить справочник пассажиров."""
        ...

    def upsert_taxists(self, taxists: list[Taxist]) -> None:
        """Идемпотентно сохранить справочник водителей."""
        ...

    def upsert_tarifs(self, tarifs: list[Tarif]) -> None:
        """Идемпотентно сохранить справочник тарифов."""
        ...

    def upsert_weathers(self, weathers: list[Weather]) -> None:
        """Идемпотентно сохранить справочник погодных условий."""
        ...

    def upsert_dates(self, dates: list[DimDate]) -> None:
        """Идемпотентно сохранить измерение дат."""
        ...

    def upsert_times(self, times: list[DimTime]) -> None:
        """Идемпотентно сохранить измерение времени."""
        ...

    def max_timestamp(self) -> datetime | None:
        """Вернуть последний timestamp фактов или None при пустом хранилище."""
        ...

    def max_trip_id(self) -> int:
        """Вернуть максимальный ID поездки (0, если таблица пуста)."""
        ...

    def insert_trips(self, trips: list[Trip]) -> None:
        """Сохранить batch фактов поездок."""
        ...
