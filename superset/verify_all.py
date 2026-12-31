"""Проверка выполнения всех чартов дашборда «Taxi Streaming Analytics» через API."""

from __future__ import annotations

import json
import sys

from build_dashboard import DASHBOARD_SLUG
from superset_client import SupersetClient


def verify_dashboard_charts(client: SupersetClient, slug: str = DASHBOARD_SLUG) -> bool:
    """Проверить каждый чарт дашборда запросом ``POST /chart/data``."""

    dashboards = client.list_items(
        f"/dashboard/?q=(filters:!((col:slug,opr:eq,value:'{slug}')))"
    )
    dashboard = next((item for item in dashboards if item.get("slug") == slug), None)
    if dashboard is None:
        print(f"[verify] FAIL dashboard slug={slug!r} not found")
        return False

    dashboard_id = int(dashboard["id"])
    charts = client.list_items(f"/dashboard/{dashboard_id}/charts")
    if not charts:
        print(f"[verify] FAIL dashboard id={dashboard_id} has no charts")
        return False

    all_ok = True
    for item in charts:
        chart_id = int(item["id"])
        detail = client.request("GET", f"/chart/{chart_id}").get("result", {})
        name = detail.get("slice_name", f"chart-{chart_id}")
        params = json.loads(detail.get("params") or "{}")
        raw_ds = detail.get("datasource_id") or str(params.get("datasource", "")).split("__")[0]
        dataset_id = int(raw_ds)
        ok, info = client.verify_chart(dataset_id, params)
        print(f"  {'OK  ' if ok else 'FAIL'} id={chart_id:2d} {name} ({info})")
        all_ok = all_ok and ok

    print(f"[verify] {'PASS' if all_ok else 'FAIL'} ({len(charts)} charts checked)")
    return all_ok


def main() -> None:
    client = SupersetClient()
    client.login()
    if not verify_dashboard_charts(client):
        sys.exit(1)


if __name__ == "__main__":
    main()
