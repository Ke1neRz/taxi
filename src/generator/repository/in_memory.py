"""In-memory реализация звездообразного репозитория такси (для тестов и локального запуска)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from generator.models import DimDate, DimTime, Tarif, Taxist, Trip, User, Weather


class InMemoryRepository:
    """Хранить справочники и поездки в памяти без внешней БД."""

    def __init__(self) -> None:
        self.users: list[User] = []
        self.taxists: list[Taxist] = []
        self.tarifs: list[Tarif] = []
        self.weathers: list[Weather] = []
        self.dates: list[DimDate] = []
        self.times: list[DimTime] = []
        self.trips: list[Trip] = []

    def ensure_schema(self) -> None:
        """Ничего не делать: памяти не нужна схема базы данных."""

    def upsert_users(self, users: list[User]) -> None:
        self.users = self._upsert(self.users, users)

    def upsert_taxists(self, taxists: list[Taxist]) -> None:
        self.taxists = self._upsert(self.taxists, taxists)

    def upsert_tarifs(self, tarifs: list[Tarif]) -> None:
        self.tarifs = self._upsert(self.tarifs, tarifs)

    def upsert_weathers(self, weathers: list[Weather]) -> None:
        self.weathers = self._upsert(self.weathers, weathers)

    def upsert_dates(self, dates: list[DimDate]) -> None:
        self.dates = self._upsert(self.dates, dates)

    def upsert_times(self, times: list[DimTime]) -> None:
        self.times = self._upsert(self.times, times)

    def max_timestamp(self) -> datetime | None:
        if not self.trips:
            return None
        return max(trip.datetime_start for trip in self.trips)

    def max_trip_id(self) -> int:
        if not self.trips:
            return 0
        return max(trip.id for trip in self.trips)

    def insert_trips(self, trips: list[Trip]) -> None:
        self.trips.extend(trips)

    @staticmethod
    def _upsert(existing: list[Any], incoming: list[Any]) -> list[Any]:
        by_id = {item.id: item for item in existing}
        by_id.update({item.id: item for item in incoming})
        return [by_id[item_id] for item_id in sorted(by_id)]
