"""Чистые функции сезонности и тренда спроса на поездки такси."""

from __future__ import annotations

import math
from datetime import datetime


def diurnal_demand_factor(at: datetime) -> float:
    """Вернуть суточный множитель спроса в диапазоне ``[0.12, 1.0]``.

    Утренний пик приходится на ~08:00, вечерний — на ~18:00,
    ночью (23:00–06:00) спрос заметно снижается.
    """

    hour = at.hour + at.minute / 60.0 + at.second / 3600.0
    morning_peak = math.exp(-((hour - 8.0) ** 2) / 8.0)
    evening_peak = math.exp(-((hour - 18.0) ** 2) / 10.0)
    night_penalty = 0.16 if hour < 6.0 or hour >= 23.0 else 0.0
    raw = 0.24 + 0.52 * morning_peak + 0.68 * evening_peak - night_penalty
    return max(0.12, min(1.0, raw))


def weekly_demand_factor(at: datetime) -> float:
    """Вернуть множитель спроса для буднего дня или выходного."""

    return 0.95 if at.weekday() < 5 else 0.72


def trend_factor(at: datetime, origin: datetime, horizon_days: float = 365.0) -> float:
    """Вернуть плавный линейный тренд роста спроса (до +35% за ``horizon_days``)."""

    horizon = max(1.0, horizon_days)
    days = max(0.0, (at - origin).total_seconds() / 86400.0)
    return 1.0 + min(days, horizon) / horizon * 0.35


def demand_factor(at: datetime, origin: datetime, horizon_days: float = 365.0) -> float:
    """Объединить суточную сезонность, день недели и долгосрочный тренд."""

    return (
        diurnal_demand_factor(at)
        * weekly_demand_factor(at)
        * trend_factor(at, origin, horizon_days)
    )


def seasonal_step_seconds(
    at: datetime,
    origin: datetime,
    base_step_seconds: float,
    horizon_days: float = 365.0,
) -> float:
    """Рассчитать интервал между историческими поездками обратно пропорционально спросу.

    В часы пик и по мере роста тренда шаг короче (событий больше),
    ночью и в выходные — длиннее (событий меньше).
    """

    if base_step_seconds <= 0.0:
        raise ValueError("базовый шаг времени должен быть положительным")
    factor = max(0.12, demand_factor(at, origin, horizon_days))
    return base_step_seconds / factor
