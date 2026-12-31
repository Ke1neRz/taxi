"""Идемпотентная сборка дашборда «Taxi Streaming Analytics» в Apache Superset.

Собирает адаптивную раскладку v2 из созданных чартов, привязывает чарты к
дашборду и настраивает два интерактивных native-фильтра:
- «Период поездок» (``filter_time`` по ``datetime_start``)
- «Тариф» (``filter_select`` по ``tarif_name``, включая таблицу Топ-10 водителей)
"""

from __future__ import annotations

import json
import os
from typing import Any

from provision_dashboard import ProvisionedResources, provision_datasets_and_charts
from superset_client import SupersetClient

DASHBOARD_TITLE = "Taxi Streaming Analytics"
DASHBOARD_SLUG = "taxi-streaming-analytics"

FACT_CHART_KEYS = (
    "KPI-TRIPS",
    "KPI-ANOMALIES",
    "KPI-AVG-COST",
    "KPI-AVG-RATING",
    "TRIPS-TREND",
    "AVG-DURATION-TREND",
    "WEATHER-PIE",
    "ANOMALIES-WEATHER",
)

TOP_DRIVERS_KEY = "TOP-DRIVERS"

ROW_SPECS: tuple[tuple[str, list[tuple[str, int, int]]], ...] = (
    (
        "ROW-KPI",
        [
            ("KPI-TRIPS", 3, 18),
            ("KPI-ANOMALIES", 3, 18),
            ("KPI-AVG-COST", 3, 18),
            ("KPI-AVG-RATING", 3, 18),
        ],
    ),
    (
        "ROW-TRENDS",
        [
            ("TRIPS-TREND", 6, 48),
            ("AVG-DURATION-TREND", 6, 48),
        ],
    ),
    (
        "ROW-MV",
        [
            ("HOURLY-MV", 6, 48),
            ("WEEKDAY-MV", 6, 48),
        ],
    ),
    (
        "ROW-CATEGORIES",
        [
            ("TARIFF-MV", 4, 46),
            ("WEATHER-PIE", 4, 46),
            ("ANOMALIES-WEATHER", 4, 46),
        ],
    ),
    (
        "ROW-TOP-DRIVERS",
        [
            ("TOP-DRIVERS", 12, 46),
        ],
    ),
)


def _chart_node(chart_id: int, name: str, width: int, height: int) -> dict[str, Any]:
    return {
        "children": [],
        "id": f"CHART-{chart_id}",
        "type": "CHART",
        "meta": {
            "width": width,
            "height": height,
            "sliceId": chart_id,
            "sliceName": name,
            "chartId": chart_id,
        },
    }


def build_layout(charts: dict[str, int]) -> dict[str, Any]:
    """Собрать JSON раскладки v2 из фактически созданных ``chart_id``."""

    position: dict[str, Any] = {
        "DASHBOARD_VERSION_KEY": "v2",
        "ROOT_ID": {"children": ["GRID_ID"], "id": "ROOT_ID", "type": "ROOT"},
        "HEADER_ID": {
            "id": "HEADER_ID",
            "type": "HEADER",
            "meta": {"text": DASHBOARD_TITLE},
        },
    }
    row_ids: list[str] = []
    for row_id, specs in ROW_SPECS:
        row_ids.append(row_id)
        columns: list[str] = []
        for key, width, height in specs:
            chart_id = charts[key]
            col_id = f"COLUMN-{key}"
            node_id = f"CHART-{chart_id}"
            columns.append(col_id)
            position[col_id] = {
                "children": [node_id],
                "id": col_id,
                "type": "COLUMN",
                "meta": {"width": width, "background": "BACKGROUND_TRANSPARENT"},
            }
            position[node_id] = _chart_node(chart_id, key, width, height)
        position[row_id] = {
            "children": columns,
            "id": row_id,
            "type": "ROW",
            "meta": {"background": "BACKGROUND_TRANSPARENT"},
        }

    position["GRID_ID"] = {
        "children": row_ids,
        "id": "GRID_ID",
        "type": "GRID",
        "meta": {"width": 12, "chartConfiguration": {}},
    }
    return position


def build_native_filters(resources: ProvisionedResources) -> list[dict[str, Any]]:
    """Настроить интерактивные фильтры времени и тарифа для всех fact-чартов."""

    charts = resources.charts
    mv_excluded = [charts["HOURLY-MV"], charts["TARIFF-MV"], charts["WEEKDAY-MV"]]
    fact_scope = [charts[key] for key in FACT_CHART_KEYS] + [charts[TOP_DRIVERS_KEY]]

    time_filter = {
        "id": "NATIVE_FILTER-trip-time",
        "controlValues": {
            "enableEmptyFilter": False,
            "defaultToFirstItem": False,
            "multiSelect": False,
        },
        "name": "Период поездок",
        "filterType": "filter_time",
        "targets": [
            {"datasetId": resources.trips_dataset_id, "column": {"name": "datetime_start"}},
            {"datasetId": resources.enriched_dataset_id, "column": {"name": "datetime_start"}},
        ],
        "defaultDataMask": {
            "extraFormData": {"time_range": "Last 30 days"},
            "filterState": {"value": "Last 30 days"},
            "ownState": {},
        },
        "cascadeParentIds": [],
        "type": "NATIVE_FILTER",
        "scope": {"rootPath": ["ROOT_ID"], "excluded": mv_excluded},
        "chartsInScope": fact_scope,
        "tabsInScope": [],
        "description": "Фильтр по времени начала поездки",
    }

    tariff_filter = {
        "id": "NATIVE_FILTER-trip-tariff",
        "controlValues": {
            "enableEmptyFilter": False,
            "defaultToFirstItem": False,
            "multiSelect": True,
            "searchAllOptions": False,
            "inverseSelection": False,
        },
        "name": "Тариф",
        "filterType": "filter_select",
        "targets": [
            {"datasetId": resources.trips_dataset_id, "column": {"name": "tarif_name"}},
            {"datasetId": resources.enriched_dataset_id, "column": {"name": "tarif_name"}},
        ],
        "defaultDataMask": {"extraFormData": {}, "filterState": {}, "ownState": {}},
        "cascadeParentIds": [],
        "type": "NATIVE_FILTER",
        "scope": {"rootPath": ["ROOT_ID"], "excluded": mv_excluded},
        "chartsInScope": fact_scope,
        "tabsInScope": [],
        "description": "Фильтр по категории тарифа (economy / comfort / business)",
    }
    return [time_filter, tariff_filter]


def link_charts_to_dashboard(
    client: SupersetClient, charts: dict[str, int], dashboard_id: int
) -> None:
    """Явно привязать все чарты к дашборду через REST API."""

    for chart_id in charts.values():
        chart = client.request("GET", f"/chart/{chart_id}").get("result", {})
        if chart:
            client.request("PUT", f"/chart/{chart_id}", {"dashboards": [dashboard_id]})


def ensure_dashboard(
    client: SupersetClient,
    resources: ProvisionedResources,
    *,
    force_layout: bool = False,
) -> int:
    """Создать или обновить опубликованный дашборд с native-фильтрами."""

    metadata = {
        "timed_refresh_immune_slices": [],
        "expanded_slices": {},
        "refresh_frequency": 30,
        "default_filters": "{}",
        "chart_configuration": {},
        "color_scheme": "supersetColors",
        "cross_filters_enabled": True,
        "native_filter_configuration": build_native_filters(resources),
    }
    payload: dict[str, Any] = {
        "dashboard_title": DASHBOARD_TITLE,
        "slug": DASHBOARD_SLUG,
        "published": True,
        "json_metadata": json.dumps(metadata),
    }
    existing = next(
        (
            dashboard
            for dashboard in client.list_items(
                f"/dashboard/?q=(filters:!((col:slug,opr:eq,value:'{DASHBOARD_SLUG}')))"
            )
            if dashboard.get("slug") == DASHBOARD_SLUG
        ),
        None,
    )
    if existing is None:
        payload["position_json"] = json.dumps(build_layout(resources.charts))
        saved = client.request("POST", "/dashboard/", payload)
    else:
        if force_layout:
            payload["position_json"] = json.dumps(build_layout(resources.charts))
        saved = client.request("PUT", f"/dashboard/{existing['id']}", payload)
        saved.setdefault("id", existing["id"])

    dashboard_id = saved.get("id") or saved.get("result", {}).get("id")
    if dashboard_id is None:
        raise RuntimeError("Superset did not return an ID for the taxi dashboard.")
    dashboard_int = int(dashboard_id)
    link_charts_to_dashboard(client, resources.charts, dashboard_int)
    return dashboard_int


def main() -> None:
    client = SupersetClient()
    client.login()
    resources = provision_datasets_and_charts(client)
    dashboard_id = ensure_dashboard(client, resources)
    public_port = os.environ.get("SUPERSET_PORT", "8088")
    print(
        f"[dashboard] ready: http://localhost:{public_port}/superset/dashboard/{dashboard_id}/ "
        f"({len(resources.charts)} charts)"
    )


if __name__ == "__main__":
    main()
