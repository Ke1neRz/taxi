"""Идемпотентный провижининг датасетов и чартов Taxi в Apache Superset.

Создаёт physical dataset ``trips``, виртуальный dataset со справочником
водителей (``taxi_trips_enriched``) и 3 виртуальных dataset поверх
Materialized Views (``trips_by_tarif``, ``trips_by_weekday``, ``trips_by_hour``),
затем создаёт 12 визуализаций (KPI, временные ряды, категории, Top-10 и MV).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

from superset_client import SupersetClient

DATABASE_NAME = os.environ.get("SUPERSET_CLICKHOUSE_NAME", "Taxi ClickHouse")
CLICKHOUSE_DATABASE = os.environ.get("CLICKHOUSE_DATABASE", "taxi")


def simple_metric(
    column: str,
    aggregate: str,
    label: str,
    column_type: str = "BIGINT",
) -> dict[str, Any]:
    """Сформировать описание простой агрегирующей метрики Superset."""

    return {
        "expressionType": "SIMPLE",
        "column": {"column_name": column, "type": column_type},
        "aggregate": aggregate,
        "label": label,
    }


def sql_metric(expression: str, label: str) -> dict[str, str]:
    """Сформировать SQL-метрику для вычисляемых выражений."""

    return {
        "expressionType": "SQL",
        "sqlExpression": expression,
        "label": label,
    }


def mv_sql_definitions(database: str = CLICKHOUSE_DATABASE) -> dict[str, str]:
    """Вернуть SQL-определения виртуальных датасетов для MV и JOIN-среза."""

    return {
        "taxi_trips_enriched": (
            "SELECT t.id, t.datetime_start, t.tarif_name, t.weather_category, "
            "t.cost, t.distance_km, t.travel_time_seconds, t.rating, t.is_anomaly, "
            "t.taxist_id, concat(d.name, ' ', d.second_name) AS driver_name, "
            "d.car_model "
            f"FROM {database}.trips AS t "
            f"LEFT JOIN {database}.taxists AS d ON t.taxist_id = d.id"
        ),
        "taxi_trips_by_tarif": (
            "SELECT tarif, countMerge(count_trip) AS trip_count, "
            "round(avgMerge(average_cost), 2) AS avg_cost, "
            "round(avgMerge(avg_travel_time) / 60.0, 2) AS avg_duration_min "
            f"FROM {database}.trips_by_tarif GROUP BY tarif"
        ),
        "taxi_trips_by_weekday": (
            "SELECT day_of_week, part_of_week, countMerge(count_trip) AS trip_count, "
            "round(avgMerge(average_cost), 2) AS avg_cost "
            f"FROM {database}.trips_by_weekday GROUP BY day_of_week, part_of_week"
        ),
        "taxi_trips_by_hour": (
            "SELECT leftPad(toString(hour_start), 2, '0') AS hour_label, "
            "part_of_day, countMerge(count_trip) AS trip_count, "
            "round(avgMerge(avg_travel_time) / 60.0, 2) AS avg_duration_min, "
            "round(avgMerge(average_cost), 2) AS avg_cost "
            f"FROM {database}.trips_by_hour GROUP BY hour_start, part_of_day"
        ),
    }


@dataclass(frozen=True, slots=True)
class ProvisionedResources:
    """Идентификаторы созданных датасетов и чартов для сборки дашборда."""

    trips_dataset_id: int
    enriched_dataset_id: int
    charts: dict[str, int]


def provision_datasets_and_charts(
    client: SupersetClient,
    *,
    database_name: str = DATABASE_NAME,
    clickhouse_database: str = CLICKHOUSE_DATABASE,
) -> ProvisionedResources:
    """Создать все датасеты и 12 чартов Taxi Streaming Analytics."""

    database_id = client.find_database_id(database_name)
    sql_views = mv_sql_definitions(clickhouse_database)

    trips_ds = client.ensure_dataset(database_id, "trips", schema=clickhouse_database)
    enriched_ds = client.ensure_dataset(
        database_id,
        "taxi_trips_enriched",
        schema=clickhouse_database,
        sql=sql_views["taxi_trips_enriched"],
    )
    tariff_mv_ds = client.ensure_dataset(
        database_id,
        "taxi_trips_by_tarif",
        schema=clickhouse_database,
        sql=sql_views["taxi_trips_by_tarif"],
    )
    weekday_mv_ds = client.ensure_dataset(
        database_id,
        "taxi_trips_by_weekday",
        schema=clickhouse_database,
        sql=sql_views["taxi_trips_by_weekday"],
    )
    hour_mv_ds = client.ensure_dataset(
        database_id,
        "taxi_trips_by_hour",
        schema=clickhouse_database,
        sql=sql_views["taxi_trips_by_hour"],
    )

    count_trips = simple_metric("id", "COUNT", "Количество поездок")

    charts = {
        "KPI-TRIPS": client.ensure_chart(
            "Всего поездок",
            "big_number_total",
            trips_ds,
            {
                "datasource": f"{trips_ds}__table",
                "viz_type": "big_number_total",
                "time_range": "Last 30 days",
                "granularity_sqla": "datetime_start",
                "metric": count_trips,
                "subheader": "За выбранный период",
                "y_axis_format": "SMART_NUMBER",
            },
        ),
        "KPI-ANOMALIES": client.ensure_chart(
            "Аномальные поездки",
            "big_number_total",
            trips_ds,
            {
                "datasource": f"{trips_ds}__table",
                "viz_type": "big_number_total",
                "time_range": "Last 30 days",
                "granularity_sqla": "datetime_start",
                "metric": simple_metric("is_anomaly", "SUM", "Аномалии"),
                "subheader": "Зафиксированные выбросы",
                "y_axis_format": "SMART_NUMBER",
            },
        ),
        "KPI-AVG-COST": client.ensure_chart(
            "Средняя стоимость поездки, ₽",
            "big_number_total",
            trips_ds,
            {
                "datasource": f"{trips_ds}__table",
                "viz_type": "big_number_total",
                "time_range": "Last 30 days",
                "granularity_sqla": "datetime_start",
                "metric": simple_metric("cost", "AVG", "Средняя стоимость", "FLOAT"),
                "subheader": "Средний чек",
                "y_axis_format": "SMART_NUMBER",
            },
        ),
        "KPI-AVG-RATING": client.ensure_chart(
            "Средний рейтинг поездки",
            "big_number_total",
            trips_ds,
            {
                "datasource": f"{trips_ds}__table",
                "viz_type": "big_number_total",
                "time_range": "Last 30 days",
                "granularity_sqla": "datetime_start",
                "metric": simple_metric("rating", "AVG", "Средний рейтинг", "FLOAT"),
                "subheader": "Оценка пассажиров",
                "y_axis_format": ".2f",
            },
        ),
        "TRIPS-TREND": client.ensure_chart(
            "Динамика поездок по часам",
            "echarts_timeseries_line",
            trips_ds,
            {
                "datasource": f"{trips_ds}__table",
                "viz_type": "echarts_timeseries_line",
                "time_range": "Last 30 days",
                "granularity_sqla": "datetime_start",
                "time_grain_sqla": "PT1H",
                "x_axis": "datetime_start",
                "metrics": [count_trips],
                "groupby": [],
                "adhoc_filters": [],
                "series_type": "line",
                "smooth": True,
                "row_limit": 10000,
            },
        ),
        "AVG-DURATION-TREND": client.ensure_chart(
            "Средняя длительность поездок, мин",
            "echarts_timeseries_line",
            trips_ds,
            {
                "datasource": f"{trips_ds}__table",
                "viz_type": "echarts_timeseries_line",
                "time_range": "Last 30 days",
                "granularity_sqla": "datetime_start",
                "time_grain_sqla": "PT1H",
                "x_axis": "datetime_start",
                "metrics": [
                    sql_metric("AVG(travel_time_seconds) / 60", "Средняя длительность, мин")
                ],
                "groupby": [],
                "adhoc_filters": [],
                "series_type": "line",
                "smooth": True,
                "row_limit": 10000,
            },
        ),
        "WEATHER-PIE": client.ensure_chart(
            "Поездки по погодным условиям",
            "pie",
            trips_ds,
            {
                "datasource": f"{trips_ds}__table",
                "viz_type": "pie",
                "time_range": "Last 30 days",
                "granularity_sqla": "datetime_start",
                "groupby": ["weather_category"],
                "metric": count_trips,
                "adhoc_filters": [],
                "show_legend": True,
                "label_type": "percent",
                "color_scheme": "supersetColors",
                "row_limit": 20,
                "outerRadius": 68,
            },
        ),
        "ANOMALIES-WEATHER": client.ensure_chart(
            "Аномалии по погодным условиям",
            "dist_bar",
            trips_ds,
            {
                "datasource": f"{trips_ds}__table",
                "viz_type": "dist_bar",
                "time_range": "Last 30 days",
                "granularity_sqla": "datetime_start",
                "metrics": [simple_metric("is_anomaly", "SUM", "Аномалии")],
                "groupby": ["weather_category"],
                "adhoc_filters": [],
                "row_limit": 20,
            },
        ),
        "HOURLY-MV": client.ensure_chart(
            "Суточный профиль поездок по часам (MV)",
            "dist_bar",
            hour_mv_ds,
            {
                "datasource": f"{hour_mv_ds}__table",
                "viz_type": "dist_bar",
                "time_range": "No filter",
                "metrics": [simple_metric("trip_count", "SUM", "Поездки")],
                "groupby": ["hour_label"],
                "order_bars": True,
                "adhoc_filters": [],
                "row_limit": 24,
            },
        ),
        "TARIFF-MV": client.ensure_chart(
            "Средняя стоимость по тарифам (MV)",
            "dist_bar",
            tariff_mv_ds,
            {
                "datasource": f"{tariff_mv_ds}__table",
                "viz_type": "dist_bar",
                "time_range": "No filter",
                "metrics": [
                    simple_metric("avg_cost", "AVG", "Средняя стоимость, ₽", "FLOAT")
                ],
                "groupby": ["tarif"],
                "adhoc_filters": [],
                "row_limit": 20,
            },
        ),
        "WEEKDAY-MV": client.ensure_chart(
            "Поездки по дням недели (MV)",
            "dist_bar",
            weekday_mv_ds,
            {
                "datasource": f"{weekday_mv_ds}__table",
                "viz_type": "dist_bar",
                "time_range": "No filter",
                "metrics": [simple_metric("trip_count", "SUM", "Поездки")],
                "groupby": ["day_of_week"],
                "adhoc_filters": [],
                "row_limit": 20,
            },
        ),
        "TOP-DRIVERS": client.ensure_chart(
            "Топ-10 водителей по поездкам",
            "table",
            enriched_ds,
            {
                "datasource": f"{enriched_ds}__table",
                "viz_type": "table",
                "query_mode": "aggregate",
                "time_range": "Last 30 days",
                "granularity_sqla": "datetime_start",
                "groupby": ["driver_name", "car_model"],
                "metrics": [
                    simple_metric("id", "COUNT", "Количество поездок"),
                    simple_metric("cost", "AVG", "Средний чек, ₽", "FLOAT"),
                    simple_metric("rating", "AVG", "Рейтинг", "FLOAT"),
                ],
                "order_by_cols": ['["Количество поездок",false]'],
                "row_limit": 10,
                "adhoc_filters": [],
            },
        ),
    }

    print(f"[provision] datasets and {len(charts)} charts are ready")
    return ProvisionedResources(
        trips_dataset_id=trips_ds,
        enriched_dataset_id=enriched_ds,
        charts=charts,
    )


def main() -> None:
    client = SupersetClient()
    client.login()
    provision_datasets_and_charts(client)


if __name__ == "__main__":
    main()
