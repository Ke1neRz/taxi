"""Детерминированные справочники звездообразной модели такси (Factory)."""

from __future__ import annotations

import random
from datetime import datetime, time

from generator.models import (
    DimDate,
    DimTime,
    GeoPoint,
    Route,
    Tarif,
    Taxist,
    User,
    Weather,
    WeatherKind,
)

_NAMES = ("Иван", "Анна", "Павел", "Мария", "Сергей", "Елена", "Дмитрий", "Ольга")
_SURNAMES = ("Петров", "Соколов", "Смирнова", "Волков", "Кузнецов", "Орлова", "Морозов", "Лебедева")
_GENDERS = ("мужчина", "женщина")
_CAR_MODELS = ("Lada Vesta", "Kia Rio", "Hyundai Solaris", "Toyota Camry", "Skoda Octavia")
_WEATHER_LABELS = {
    "clear": WeatherKind.CLEAR.value,
    "cloudy": WeatherKind.CLOUDY.value,
    "rain": WeatherKind.RAIN.value,
    "snow": WeatherKind.SNOW.value,
}
_TARIFF_WEIGHTS = {"economy": 0.55, "comfort": 0.32, "business": 0.13}
_WEATHER_WEIGHTS = {
    WeatherKind.CLEAR.value: 0.46,
    WeatherKind.CLOUDY.value: 0.30,
    WeatherKind.RAIN.value: 0.15,
    WeatherKind.SNOW.value: 0.09,
}
_CITY_COORDS = {
    "Moscow": (55.7558, 37.6173),
    "Kazan": (55.7961, 49.1064),
    "Sochi": (43.5855, 39.7231),
    "Irkutsk": (52.2869, 104.3050),
    "Vladivostok": (43.1155, 131.8855),
}
_DAY_NAMES = ("понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье")


class TaxiCatalog:
    """Создавать и хранить справочники пассажиров, водителей, тарифов, погоды и маршрутов."""

    def __init__(
        self,
        cities: list[str],
        tariffs: list[str],
        weather_types: list[str],
        user_count: int = 100,
        seed: int = 42,
        rng: random.Random | None = None,
    ) -> None:
        """Создать воспроизводимый набор справочных данных."""

        if not cities:
            raise ValueError("необходим хотя бы один город")
        if user_count < 1:
            raise ValueError("количество пользователей должно быть положительным")
        self._rng = rng if rng is not None else random.Random(seed)
        self._users = tuple(self._build_users(user_count))
        self._taxists = tuple(self._build_taxists(max(1, user_count // 5)))
        self._tarifs = tuple(self._build_tarifs(tariffs))
        self._weathers = tuple(self._build_weathers(weather_types))
        self._routes = tuple(self._build_routes(cities))
        if not self._tarifs or not self._weathers or not self._routes:
            raise ValueError("справочники тарифов, погоды и маршрутов не должны быть пустыми")
        self._tarif_weights = [
            _TARIFF_WEIGHTS.get(item.name, 0.2) for item in self._tarifs
        ]
        self._weather_weights = [
            _WEATHER_WEIGHTS.get(item.weather, 0.2) for item in self._weathers
        ]

    def users(self) -> list[User]:
        """Вернуть справочник пассажиров."""

        return list(self._users)

    def taxists(self) -> list[Taxist]:
        """Вернуть справочник водителей."""

        return list(self._taxists)

    def tarifs(self) -> list[Tarif]:
        """Вернуть справочник тарифов."""

        return list(self._tarifs)

    def weathers(self) -> list[Weather]:
        """Вернуть справочник погодных категорий."""

        return list(self._weathers)

    def routes(self) -> list[Route]:
        """Вернуть справочник маршрутов."""

        return list(self._routes)

    def random_user(self, rng: random.Random | None = None) -> User:
        """Выбрать пассажира из справочника."""

        source = rng if rng is not None else self._rng
        return source.choice(self._users)

    def random_taxist(self, rng: random.Random | None = None) -> Taxist:
        """Выбрать водителя из справочника."""

        source = rng if rng is not None else self._rng
        return source.choice(self._taxists)

    def random_route(self, rng: random.Random | None = None) -> Route:
        """Выбрать маршрут с реалистичной вариацией дистанции."""

        source = rng if rng is not None else self._rng
        base = source.choice(self._routes)
        distance_km = round(max(3.0, min(30.0, base.distance_km * source.uniform(0.6, 1.8))), 2)
        return Route(base.start_point, base.end_point, base.intermediate_point, distance_km)

    def random_tarif(self, rng: random.Random | None = None) -> Tarif:
        """Выбрать тариф с реалистичным распределением долей."""

        source = rng if rng is not None else self._rng
        return source.choices(self._tarifs, weights=self._tarif_weights, k=1)[0]

    def random_weather(self, rng: random.Random | None = None) -> Weather:
        """Выбрать категорию погоды с реалистичными вероятностями."""

        source = rng if rng is not None else self._rng
        return source.choices(self._weathers, weights=self._weather_weights, k=1)[0]

    @staticmethod
    def date_dimension(at: datetime) -> DimDate:
        """Построить измерение даты для временной метки."""

        current = at.date()
        return DimDate(
            id=int(current.strftime("%Y%m%d")),
            date_value=current,
            day=current.day,
            month=current.month,
            year=current.year,
            day_of_week=_DAY_NAMES[current.weekday()],
            week=current.isocalendar().week,
            quarter=(current.month - 1) // 3 + 1,
        )

    @staticmethod
    def time_dimension(at: datetime) -> DimTime:
        """Построить измерение времени для временной метки."""

        hour = at.hour
        part = "ночь" if hour < 6 else "утро" if hour < 12 else "день" if hour < 18 else "вечер"
        return DimTime(
            id=hour * 60 + at.minute,
            time_value=time(hour, at.minute),
            hour=hour,
            minute=at.minute,
            part_of_day=part,
        )

    def _build_users(self, count: int) -> list[User]:
        """Создать пользователей с реалистичными базовыми атрибутами."""

        return [
            User(
                id=index,
                name=self._rng.choice(_NAMES),
                second_name=self._rng.choice(_SURNAMES),
                count_trips=self._rng.randint(1, 500),
                rating=round(self._rng.uniform(3.9, 5.0), 2),
                phone_number=f"+7000{index:07d}",
                gender=self._rng.choice(_GENDERS),
            )
            for index in range(1, count + 1)
        ]

    def _build_taxists(self, count: int) -> list[Taxist]:
        """Создать отдельный справочник водителей и автомобилей."""

        return [
            Taxist(
                id=index,
                name=self._rng.choice(_NAMES),
                second_name=self._rng.choice(_SURNAMES),
                phone_number=f"+7999{index:07d}",
                gender=self._rng.choice(_GENDERS),
                rating=round(self._rng.uniform(4.2, 5.0), 2),
                license_number=f"LIC-{index:08d}",
                car_model=self._rng.choice(_CAR_MODELS),
                car_number=f"A{index:03d}AA",
                experience=self._rng.randint(1, 25),
            )
            for index in range(1, count + 1)
        ]

    @staticmethod
    def _build_tarifs(names: list[str]) -> list[Tarif]:
        """Создать тарифы с базовой ценой и ценой километра."""

        defaults = {"economy": (180.0, 32.0), "comfort": (260.0, 45.0), "business": (420.0, 72.0)}
        return [
            Tarif(
                id=index,
                name=name,
                base_cost=defaults.get(name, (200.0, 35.0))[0],
                cost_per_km=defaults.get(name, (200.0, 35.0))[1],
                description=f"Тариф {name}",
            )
            for index, name in enumerate(names, start=1)
        ]

    @staticmethod
    def _build_weathers(names: list[str]) -> list[Weather]:
        """Создать справочник погодных категорий."""

        return [
            Weather(index, _WEATHER_LABELS.get(name, name))
            for index, name in enumerate(names, start=1)
        ]

    @staticmethod
    def _build_routes(cities: list[str]) -> list[Route]:
        """Создать опорные маршруты с координатами выбранных городов."""

        routes: list[Route] = []
        for index, city in enumerate(cities, start=1):
            base_lat, base_lon = _CITY_COORDS.get(city, (55.0 + index * 0.1, 37.0 + index * 0.1))
            start = GeoPoint(round(base_lat, 4), round(base_lon, 4))
            end = GeoPoint(round(base_lat + 0.045, 4), round(base_lon + 0.075, 4))
            routes.append(Route(start, end, (), round(4.5 + index * 2.2, 2)))
        return routes
