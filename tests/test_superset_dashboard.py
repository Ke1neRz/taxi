"""Unit-тесты для модульного провижининга и сборки дашборда Superset."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

SUPERSET_DIR = Path(__file__).resolve().parents[1] / "superset"
if str(SUPERSET_DIR) not in sys.path:
    sys.path.insert(0, str(SUPERSET_DIR))

import build_dashboard  # noqa: E402
import provision_dashboard  # noqa: E402


class FakeSupersetClient:
    """Фейковый клиент Superset API для изолированного тестирования."""

    def __init__(self, *, existing_dashboard_id: int | None = None) -> None:
        self.requests: list[tuple[str, str, dict[str, Any] | None]] = []
        self.datasets: dict[str, int] = {}
        self.charts: dict[str, tuple[int, str, int, dict[str, Any]]] = {}
        self.existing_dashboard_id = existing_dashboard_id
        self._next_id = 100

    def find_database_id(self, database_name: str) -> int:
        assert database_name
        return 7

    def ensure_dataset(
        self,
        database_id: int,
        table_name: str,
        *,
        schema: str,
        sql: str | None = None,
    ) -> int:
        assert database_id == 7
        assert schema == "taxi"
        self._next_id += 1
        self.datasets[table_name] = self._next_id
        return self._next_id

    def ensure_chart(
        self,
        name: str,
        viz_type: str,
        dataset_id: int,
        params: dict[str, Any],
    ) -> int:
        self._next_id += 1
        self.charts[name] = (self._next_id, viz_type, dataset_id, params)
        return self._next_id

    def list_items(self, path: str) -> list[dict[str, Any]]:
        if self.existing_dashboard_id is not None and path.startswith("/dashboard/"):
            return [{"id": self.existing_dashboard_id, "slug": build_dashboard.DASHBOARD_SLUG}]
        return []

    def request(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        self.requests.append((method, path, payload))
        if method == "GET" and path.startswith("/chart/"):
            return {"result": {"id": int(path.split("/")[-1])}}
        return {"id": self.existing_dashboard_id or 88}


def test_provision_creates_required_viz_types_and_mv_datasets() -> None:
    client = FakeSupersetClient()

    resources = provision_dashboard.provision_datasets_and_charts(
        client,  # type: ignore[arg-type]
        database_name="Taxi ClickHouse",
        clickhouse_database="taxi",
    )

    assert len(resources.charts) == 12
    assert {
        "trips",
        "taxi_trips_enriched",
        "taxi_trips_by_tarif",
        "taxi_trips_by_weekday",
        "taxi_trips_by_hour",
    } <= set(client.datasets)

    viz_types = {viz for _, viz, _, _ in client.charts.values()}
    assert {"big_number_total", "echarts_timeseries_line", "pie", "dist_bar", "table"} <= viz_types

    top_drivers_params = client.charts["Топ-10 водителей по поездкам"][3]
    assert top_drivers_params["groupby"] == ["taxist_id", "driver_name", "car_model"]


def test_build_dashboard_links_charts_and_scopes_both_filters_to_top_drivers() -> None:
    client = FakeSupersetClient()
    resources = provision_dashboard.provision_datasets_and_charts(
        client,  # type: ignore[arg-type]
        database_name="Taxi ClickHouse",
        clickhouse_database="taxi",
    )

    dashboard_id = build_dashboard.ensure_dashboard(client, resources)  # type: ignore[arg-type]

    assert dashboard_id == 88
    post_dash = next(req for req in client.requests if req[0] == "POST" and req[1] == "/dashboard/")
    payload = post_dash[2]
    assert payload is not None
    metadata = json.loads(payload["json_metadata"])
    assert metadata["refresh_frequency"] == 30

    filters = metadata["native_filter_configuration"]
    assert len(filters) == 2
    assert filters[0]["filterType"] == "filter_time"
    assert filters[1]["filterType"] == "filter_select"
    top_drivers_id = resources.charts["TOP-DRIVERS"]
    assert top_drivers_id in filters[0]["chartsInScope"]
    assert top_drivers_id in filters[1]["chartsInScope"]
    assert {"datasetId": resources.enriched_dataset_id, "column": {"name": "tarif_name"}} in (
        filters[1]["targets"]
    )

    mv_ids = {
        resources.charts["HOURLY-MV"],
        resources.charts["TARIFF-MV"],
        resources.charts["WEEKDAY-MV"],
    }
    assert mv_ids.isdisjoint(set(filters[0]["chartsInScope"]))
    assert mv_ids.isdisjoint(set(filters[1]["chartsInScope"]))

    position = json.loads(payload["position_json"])
    assert all(f"CHART-{cid}" in position for cid in resources.charts.values())

    linked = {
        path for method, path, body in client.requests
        if method == "PUT" and path.startswith("/chart/") and body == {"dashboards": [88]}
    }
    assert len(linked) == len(resources.charts)


def test_updating_existing_dashboard_preserves_manual_layout() -> None:
    client = FakeSupersetClient(existing_dashboard_id=55)
    resources = provision_dashboard.provision_datasets_and_charts(
        client,  # type: ignore[arg-type]
        database_name="Taxi ClickHouse",
        clickhouse_database="taxi",
    )

    dashboard_id = build_dashboard.ensure_dashboard(client, resources)  # type: ignore[arg-type]

    assert dashboard_id == 55
    put_dash = next(
        req for req in client.requests if req[0] == "PUT" and req[1] == "/dashboard/55"
    )
    assert put_dash[2] is not None
    assert "position_json" not in put_dash[2]


@pytest.mark.parametrize(
    "mv_key",
    ["taxi_trips_by_tarif", "taxi_trips_by_weekday", "taxi_trips_by_hour"],
)
def test_mv_sql_uses_merge_functions(mv_key: str) -> None:
    sql = provision_dashboard.mv_sql_definitions("taxi")[mv_key]
    assert "countMerge(" in sql
    assert "avgMerge(" in sql
