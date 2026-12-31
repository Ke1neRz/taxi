"""Детерминированные справочники звездообразной модели такси (Factory)."""

from __future__ import annotations

import math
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

_MALE_NAMES = ("Иван", "Павел", "Сергей", "Дмитрий", "Алексей", "Михаил")
_MALE_SURNAMES = ("Петров", "Соколов", "Волков", "Кузнецов", "Морозов", "Смирнов")
_FEMALE_NAMES = ("Анна", "Мария", "Елена", "Ольга", "Наталья", "Татьяна")
_FEMALE_SURNAMES = ("Петрова", "Соколова", "Смирнова", "Орлова", "Лебедева", "Морозова")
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


def _haversine_km(a: GeoPoint, b: GeoPoint) -> float:
    """Расстояние по сфере между двумя координатами в километрах."""

    radius_km = 6371.0
    lat1, lon1 = math.radians(a.latitude), math.radians(a.longitude)
    lat2, lon2 = math.radians(b.latitude), math.radians(b.longitude)
    dlat = lat2 - lat1
    dlon = lon2 - lon1
    h = math.sin(dlat / 2.0) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2.0) ** 2
    return 2.0 * radius_km * math.asin(min(1.0, math.sqrt(h)))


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
        if not cities:
            raise ValueError("необходим хотя бы один город")
        if user_count < 1:
            raise ValueError("количество пользователей должно быть положительным")
        self._rng = rng if rng is not None else random.Random(seed)
        self._city_centers = tuple(self._build_city_centers(cities))
        self._users = tuple(self._build_users(user_count))
        self._taxists = tuple(self._build_taxists(max(1, user_count // 5)))
        self._tarifs = tuple(self._build_tarifs(tariffs))
        self._weathers = tuple(self._build_weathers(weather_types))
        self._routes = tuple(self._build_routes(self._city_centers))
        if not self._tarifs or not self._weathers or not self._routes:
            raise ValueError("справочники тарифов, погоды и маршрутов не должны быть пустыми")
        self._tarif_weights = [
            _TARIFF_WEIGHTS.get(item.name, 0.2) for item in self._tarifs
        ]
        self._weather_weights = [
            _WEATHER_WEIGHTS.get(item.weather, 0.2) for item in self._weathers
        ]

    def users(self) -> list[User]:
        return list(self._users)

    def taxists(self) -> list[Taxist]:
        return list(self._taxists)

    def tarifs(self) -> list[Tarif]:
        return list(self._tarifs)

    def weathers(self) -> list[Weather]:
        return list(self._weathers)

    def routes(self) -> list[Route]:
        return list(self._routes)

    def random_user(self, rng: random.Random | None = None) -> User:
        source = rng if rng is not None else self._rng
        return source.choice(self._users)

    def random_taxist(self, rng: random.Random | None = None) -> Taxist:
        source = rng if rng is not None else self._rng
        return source.choice(self._taxists)

    def random_route(self, rng: random.Random | None = None) -> Route:
        """Сгенерировать маршрут с согласованными координатами, промежуточной точкой и длиной."""

        source = rng if rng is not None else self._rng
        center_lat, center_lon = source.choice(self._city_centers)
        start = GeoPoint(
            round(center_lat + source.uniform(-0.08, 0.08), 5),
            round(center_lon + source.uniform(-0.10, 0.10), 5),
        )
        bearing = source.uniform(0.0, 2.0 * math.pi)
        straight_km = source.uniform(2.6, 22.0)
        dlat = (straight_km * math.cos(bearing)) / 111.0
        cos_lat = max(0.2, math.cos(math.radians(center_lat)))
        dlon = (straight_km * math.sin(bearing)) / (111.0 * cos_lat)
        end = GeoPoint(round(start.latitude + dlat, 5), round(start.longitude + dlon, 5))

        waypoints: tuple[GeoPoint, ...] = ()
        if source.random() < 0.35:
            frac = source.uniform(0.3, 0.7)
            mid = GeoPoint(
                round(start.latitude + dlat * frac + source.uniform(-0.008, 0.008), 5),
                round(start.longitude + dlon * frac + source.uniform(-0.010, 0.010), 5),
            )
            waypoints = (mid,)
            raw_dist = _haversine_km(start, mid) + _haversine_km(mid, end)
        else:
            raw_dist = _haversine_km(start, end)

        road_factor = source.uniform(1.12, 1.32)
        distance_km = round(max(3.0, min(32.0, raw_dist * road_factor)), 2)
        return Route(start, end, waypoints, distance_km)

    def random_tarif(self, rng: random.Random | None = None) -> Tarif:
        source = rng if rng is not None else self._rng
        return source.choices(self._tarifs, weights=self._tarif_weights, k=1)[0]

    def random_weather(self, rng: random.Random | None = None) -> Weather:
        source = rng if rng is not None else self._rng
        return source.choices(self._weathers, weights=self._weather_weights, k=1)[0]

    @staticmethod
    def date_dimension(at: datetime) -> DimDate:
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
        hour = at.hour
        part = "ночь" if hour < 6 else "утро" if hour < 12 else "день" if hour < 18 else "вечер"
        return DimTime(
            id=hour * 60 + at.minute,
            time_value=time(hour, at.minute),
            hour=hour,
            minute=at.minute,
            part_of_day=part,
        )

    @staticmethod
    def all_time_dimensions() -> list[DimTime]:
        """Сгенерировать полный справочник всех 1 440 минут суток для разовой загрузки."""

        items: list[DimTime] = []
        for hour in range(24):
            part = (
                "ночь" if hour < 6 else "утро" if hour < 12 else "день" if hour < 18 else "вечер"
            )
            for minute in range(60):
                items.append(
                    DimTime(
                        id=hour * 60 + minute,
                        time_value=time(hour, minute),
                        hour=hour,
                        minute=minute,
                        part_of_day=part,
                    )
                )
        return items

    def _pick_person_name(self) -> tuple[str, str, str]:
        """Выбрать согласованные по роду имя, фамилию и пол."""

        gender = self._rng.choice(_GENDERS)
        if gender == "мужчина":
            return self._rng.choice(_MALE_NAMES), self._rng.choice(_MALE_SURNAMES), gender
        return self._rng.choice(_FEMALE_NAMES), self._rng.choice(_FEMALE_SURNAMES), gender

    def _build_users(self, count: int) -> list[User]:
        users: list[User] = []
        for index in range(1, count + 1):
            name, second_name, gender = self._pick_person_name()
            users.append(
                User(
                    id=index,
                    name=name,
                    second_name=second_name,
                    count_trips=self._rng.randint(1, 500),
                    rating=round(self._rng.uniform(3.9, 5.0), 2),
                    phone_number=f"+7000{index:07d}",
                    gender=gender,
                )
            )
        return users

    def _build_taxists(self, count: int) -> list[Taxist]:
        taxists: list[Taxist] = []
        for index in range(1, count + 1):
            name, second_name, gender = self._pick_person_name()
            taxists.append(
                Taxist(
                    id=index,
                    name=name,
                    second_name=second_name,
                    phone_number=f"+7999{index:07d}",
                    gender=gender,
                    rating=round(self._rng.uniform(4.2, 5.0), 2),
                    license_number=f"LIC-{index:08d}",
                    car_model=self._rng.choice(_CAR_MODELS),
                    car_number=f"A{index:03d}AA",
                    experience=self._rng.randint(1, 25),
                )
            )
        return taxists

    @staticmethod
    def _build_tarifs(names: list[str]) -> list[Tarif]:
        defaults = {"economy": (93.0, 10.1), "comfort": (138.0, 14.6), "business": (215.0, 22.5)}
        return [
            Tarif(
                id=index,
                name=name,
                base_cost=defaults.get(name, (110.0, 12.0))[0],
                cost_per_km=defaults.get(name, (110.0, 12.0))[1],
                description=f"Тариф {name}",
            )
            for index, name in enumerate(names, start=1)
        ]

    @staticmethod
    def _build_weathers(names: list[str]) -> list[Weather]:
        return [
            Weather(index, _WEATHER_LABELS.get(name, name))
            for index, name in enumerate(names, start=1)
        ]

    @staticmethod
    def _build_city_centers(cities: list[str]) -> list[tuple[float, float]]:
        return [
            _CITY_COORDS.get(city, (55.0 + index * 0.1, 37.0 + index * 0.1))
            for index, city in enumerate(cities, start=1)
        ]

    @staticmethod
    def _build_routes(centers: tuple[tuple[float, float], ...]) -> list[Route]:
        routes: list[Route] = []
        for lat, lon in centers:
            start = GeoPoint(round(lat, 4), round(lon, 4))
            end = GeoPoint(round(lat + 0.045, 4), round(lon + 0.075, 4))
            dist = round(max(3.0, _haversine_km(start, end) * 1.2), 2)
            routes.append(Route(start, end, (), dist))
        return routes
