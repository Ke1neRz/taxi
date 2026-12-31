"""Веб-панель Taxi Operations UI: статус сервисов, поток данных, ClickHouse и логи.

Второй потребитель данных из ClickHouse (помимо BI/Jupyter): читает таблицу
``trips``, 4 Materialized Views и справочники, проксирует control-plane
генератора (пауза/возобновление/скорость) и показывает логи контейнеров через
read-only ``docker-socket-proxy``.
"""

from __future__ import annotations

import os
import re
import time
from datetime import datetime
from typing import Any

import clickhouse_connect
import httpx
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

DATABASE = os.environ.get("CLICKHOUSE_DATABASE", "taxi")
if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", DATABASE):
    DATABASE = "taxi"

CLICKHOUSE: dict[str, Any] = {
    "host": os.environ.get("CLICKHOUSE_HOST", "clickhouse"),
    "port": int(os.environ.get("CLICKHOUSE_PORT", "8123")),
    "username": os.environ.get("CLICKHOUSE_USER", "default"),
    "password": os.environ.get("CLICKHOUSE_PASSWORD", ""),
    "database": DATABASE,
    "connect_timeout": 3,
    "send_receive_timeout": 8,
}

GENERATOR_URL = os.environ.get("GENERATOR_CONTROL_URL", "http://generator:8080").rstrip("/")
SUPERSET_URL = os.environ.get("SUPERSET_URL", "http://superset:8088").rstrip("/")
JUPYTER_URL = os.environ.get("JUPYTER_URL", "http://jupyter:8888").rstrip("/")
JUPYTER_TOKEN = os.environ.get("JUPYTER_TOKEN", "")
DOCKER_PROXY_URL = os.environ.get("DOCKER_PROXY_URL", "http://docker-socket-proxy:2375").rstrip("/")
SUPERSET_PUBLIC_URL = os.environ.get("SUPERSET_PUBLIC_URL", "http://localhost:8088").rstrip("/")
JUPYTER_PUBLIC_URL = os.environ.get("JUPYTER_PUBLIC_URL", "http://localhost:8888").rstrip("/")
POLL_SECONDS = int(os.environ.get("UI_POLL_SECONDS", "3"))

LOG_CONTAINERS: dict[str, str] = {
    "clickhouse": "ClickHouse",
    "taxi-generator": "Генератор",
    "superset-db": "Superset DB",
    "superset-redis": "Superset Redis",
    "superset": "Superset",
    "superset-dashboard-provisioner": "Dashboard provisioning",
    "taxi-jupyter": "Jupyter",
    "taxi-ui": "Taxi UI",
}

MV_QUERIES: dict[str, tuple[str, str]] = {
    "trips_by_hour": (
        "MV: По часам",
        f"SELECT hour_start, part_of_day, countMerge(count_trip) AS trips, "
        f"round(avgMerge(avg_travel_time) / 60.0, 2) AS avg_duration_min, "
        f"round(avgMerge(average_cost), 2) AS avg_cost "
        f"FROM {DATABASE}.trips_by_hour GROUP BY hour_start, part_of_day ORDER BY hour_start",
    ),
    "trips_by_weekday": (
        "MV: По дням недели",
        f"SELECT day_of_week, part_of_week, countMerge(count_trip) AS trips, "
        f"round(avgMerge(average_cost), 2) AS avg_cost "
        f"FROM {DATABASE}.trips_by_weekday GROUP BY day_of_week, part_of_week ORDER BY trips DESC",
    ),
    "trips_by_tarif": (
        "MV: По тарифам",
        f"SELECT tarif, countMerge(count_trip) AS trips, "
        f"round(avgMerge(average_cost), 2) AS avg_cost, "
        f"round(avgMerge(avg_count_taxist), 1) AS avg_drivers "
        f"FROM {DATABASE}.trips_by_tarif GROUP BY tarif ORDER BY trips DESC",
    ),
    "trips_by_weather": (
        "MV: По погоде",
        f"SELECT weather, countMerge(count_trip) AS trips, "
        f"round(avgMerge(avg_travel_time) / 60.0, 2) AS avg_duration_min, "
        f"round(avgMerge(average_cost), 2) AS avg_cost "
        f"FROM {DATABASE}.trips_by_weather GROUP BY weather ORDER BY trips DESC",
    ),
}

ALLOWED_TABLES: dict[str, str] = {
    "trips": "Факты поездок (trips)",
    "taxists": "Справочник водителей (taxists)",
    "users": "Справочник пассажиров (users)",
    "tarifs": "Тарифы (tarifs)",
    "weather": "Погода (weather)",
    **{key: label for key, (label, _) in MV_QUERIES.items()},
}

_BASE_DIR = os.path.dirname(os.path.abspath(__file__))
_STATIC_DIR = os.path.join(_BASE_DIR, "static")

app = FastAPI(title="Taxi Streaming Analytics — Operations UI")
app.mount("/static", StaticFiles(directory=_STATIC_DIR), name="static")


def _query(sql: str, parameters: dict[str, Any] | None = None) -> Any:
    with clickhouse_connect.get_client(**CLICKHOUSE) as client:
        return client.query(sql, parameters=parameters)


def _probe(url: str, params: dict[str, str] | None = None) -> dict[str, Any]:
    try:
        response = httpx.get(url, params=params, timeout=2.5)
        return {"ok": response.is_success, "http": response.status_code}
    except httpx.HTTPError as exc:
        return {"ok": False, "error": str(exc)}


def _clickhouse_status() -> dict[str, Any]:
    started = time.perf_counter()
    try:
        result = _query("SELECT 1")
        return {
            "ok": result.result_rows[0][0] == 1,
            "latency_ms": round((time.perf_counter() - started) * 1000, 1),
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def _generator_status() -> dict[str, Any]:
    info: dict[str, Any] = {"ok": False, "state": "unavailable", "flowing": False}
    try:
        rows_info = _query(
            f"SELECT count(), uniqExact(taxist_id), min(datetime_start), max(datetime_start), "
            f"countIf(is_anomaly = 1) FROM {DATABASE}.trips"
        ).result_rows[0]
        rows_total = int(rows_info[0] or 0)
        drivers = int(rows_info[1] or 0)
        min_ts, max_ts = rows_info[2], rows_info[3]
        anomalies = int(rows_info[4] or 0)
        span_hours = (
            round((max_ts - min_ts).total_seconds() / 3600.0, 1)
            if isinstance(min_ts, datetime) and isinstance(max_ts, datetime) and rows_total > 0
            else None
        )
        info.update(
            {
                "rows_total": rows_total,
                "drivers": drivers,
                "anomalies_total": anomalies,
                "max_timestamp": max_ts.isoformat() if rows_total and max_ts else None,
                "data_span_hours": span_hours,
            }
        )
    except Exception as exc:
        info["db_error"] = str(exc)

    try:
        status_resp = httpx.get(f"{GENERATOR_URL}/status", timeout=2.5)
        state = status_resp.json().get("status", "unknown")
        rate_resp = httpx.get(f"{GENERATOR_URL}/rate", timeout=2.5)
        rate = rate_resp.json() if rate_resp.is_success else {}
        info.update(
            {
                "ok": status_resp.is_success and state in {"running", "paused"},
                "state": state,
                "flowing": state == "running",
                "mode": rate.get("mode"),
                "current_timestamp": rate.get("current_timestamp"),
                "progress_pct": rate.get("progress_pct"),
                "batch_size": rate.get("batch_size"),
                "interval_seconds": rate.get("interval_seconds"),
            }
        )
    except (httpx.HTTPError, ValueError) as exc:
        info["error"] = str(exc)
    return info


def _docker_get(path: str, params: dict[str, Any] | None = None) -> httpx.Response:
    response = httpx.get(f"{DOCKER_PROXY_URL}{path}", params=params, timeout=6)
    response.raise_for_status()
    return response


def _demux_docker_logs(data: bytes) -> str:
    chunks: list[str] = []
    offset = 0
    while offset + 8 <= len(data):
        stream_type = data[offset]
        size = int.from_bytes(data[offset + 4 : offset + 8], "big")
        end = offset + 8 + size
        if stream_type not in (1, 2) or end > len(data):
            return data.decode("utf-8", "replace")
        chunks.append(data[offset + 8 : end].decode("utf-8", "replace"))
        offset = end
    return "".join(chunks) if offset == len(data) else data.decode("utf-8", "replace")


def _find_container(name: str) -> dict[str, Any] | None:
    if name not in LOG_CONTAINERS:
        return None
    for item in _docker_get("/containers/json", {"all": "1"}).json():
        names = [raw.lstrip("/") for raw in item.get("Names", [])]
        if name in names:
            return dict(item)
    return None


@app.get("/", response_class=FileResponse)
def index() -> str:
    return os.path.join(_STATIC_DIR, "index.html")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/config")
def config() -> dict[str, str]:
    return {
        "superset_url": SUPERSET_PUBLIC_URL,
        "jupyter_url": f"{JUPYTER_PUBLIC_URL}/lab",
    }


@app.get("/api/status")
def status() -> dict[str, Any]:
    return {
        "clickhouse": _clickhouse_status(),
        "generator": _generator_status(),
        "superset": _probe(f"{SUPERSET_URL}/health"),
        "jupyter": _probe(f"{JUPYTER_URL}/api/status", {"token": JUPYTER_TOKEN}),
        "poll_seconds": POLL_SECONDS,
        "checked_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    }


@app.get("/api/overview")
def overview() -> dict[str, Any]:
    """Вернуть агрегаты из Materialized Views для обзорных карточек."""

    try:
        tariffs = _query(
            f"SELECT tarif, countMerge(count_trip) AS trips, round(avgMerge(average_cost), 2) "
            f"FROM {DATABASE}.trips_by_tarif GROUP BY tarif ORDER BY trips DESC"
        ).result_rows
        weather = _query(
            f"SELECT weather, countMerge(count_trip) AS trips, round(avgMerge(average_cost), 2) "
            f"FROM {DATABASE}.trips_by_weather GROUP BY weather ORDER BY trips DESC"
        ).result_rows
        return {
            "tariffs": [
                {"label": str(r[0]), "trips": int(r[1]), "avg_cost": float(r[2])}
                for r in tariffs
            ],
            "weather": [
                {"label": str(r[0]), "trips": int(r[1]), "avg_cost": float(r[2])}
                for r in weather
            ],
        }
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"ClickHouse query failed: {exc}") from exc


@app.get("/api/control")
def control_get() -> dict[str, Any]:
    try:
        resp = httpx.get(f"{GENERATOR_URL}/rate", timeout=3)
        resp.raise_for_status()
        return dict(resp.json())
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=503, detail=f"Generator control unavailable: {exc}"
        ) from exc


@app.post("/api/control")
def control_set(payload: dict[str, Any]) -> dict[str, Any]:
    try:
        resp = httpx.post(f"{GENERATOR_URL}/rate", json=payload, timeout=3)
        if resp.status_code == 400:
            raise HTTPException(
                status_code=422, detail=resp.json().get("error", "Invalid rate settings")
            )
        resp.raise_for_status()
        return dict(resp.json())
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=503, detail=f"Generator control unavailable: {exc}"
        ) from exc


@app.post("/api/control/stop")
def control_stop() -> dict[str, Any]:
    try:
        resp = httpx.post(f"{GENERATOR_URL}/stop", timeout=3)
        resp.raise_for_status()
        return dict(resp.json())
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=503, detail=f"Generator control unavailable: {exc}"
        ) from exc


@app.post("/api/control/start")
def control_start() -> dict[str, Any]:
    try:
        resp = httpx.post(f"{GENERATOR_URL}/start", timeout=3)
        resp.raise_for_status()
        return dict(resp.json())
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=503, detail=f"Generator control unavailable: {exc}"
        ) from exc


MV_KEY_COUNTS: dict[str, str] = {
    "trips_by_hour": f"SELECT uniqExact(hour_start, part_of_day) FROM {DATABASE}.trips_by_hour",
    "trips_by_weekday": (
        f"SELECT uniqExact(day_of_week, part_of_week) FROM {DATABASE}.trips_by_weekday"
    ),
    "trips_by_tarif": f"SELECT uniqExact(tarif) FROM {DATABASE}.trips_by_tarif",
    "trips_by_weather": f"SELECT uniqExact(weather) FROM {DATABASE}.trips_by_weather",
}


@app.get("/api/tables")
def tables() -> dict[str, Any]:
    try:
        rows = _query(
            "SELECT name, coalesce(total_rows, 0) FROM system.tables "
            "WHERE database = {db:String}",
            {"db": DATABASE},
        ).result_rows
        counts = {str(name): int(total) for name, total in rows}
        for mv_name, count_sql in MV_KEY_COUNTS.items():
            if mv_name in counts:
                counts[mv_name] = int(_query(count_sql).result_rows[0][0] or 0)
        items = [
            {"table": key, "label": label, "rows": counts.get(key, 0)}
            for key, label in ALLOWED_TABLES.items()
            if key in counts
        ]
        return {"database": DATABASE, "tables": items}
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"ClickHouse query failed: {exc}") from exc


@app.get("/api/filter-options")
def filter_options() -> dict[str, list[Any]]:
    try:
        res = _query(
            f"SELECT DISTINCT tarif_name, weather_category FROM {DATABASE}.trips "
            "ORDER BY tarif_name, weather_category"
        )
        return {
            "tarifs": sorted({str(row[0]) for row in res.result_rows if row[0]}),
            "weather": sorted({str(row[1]) for row in res.result_rows if row[1]}),
        }
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"ClickHouse query failed: {exc}") from exc


@app.get("/api/data")
def data(
    table: str = Query(default="trips"),
    limit: int = Query(default=30, ge=1, le=200),
    search: str | None = Query(default=None, max_length=80),
    tarif: str | None = Query(default=None, max_length=40),
    weather: str | None = Query(default=None, max_length=40),
    is_anomaly: int | None = Query(default=None, ge=0, le=1),
    from_ts: str | None = Query(default=None),
    to_ts: str | None = Query(default=None),
    agg: str | None = Query(default=None),
) -> dict[str, Any]:
    if table not in ALLOWED_TABLES:
        raise HTTPException(status_code=404, detail="Unknown table")

    try:
        if table in MV_QUERIES:
            _, mv_sql = MV_QUERIES[table]
            res = _query(f"{mv_sql} LIMIT {int(limit)}")
            return {
                "columns": list(res.column_names),
                "rows": [list(r) for r in res.result_rows],
                "row_count": len(res.result_rows),
            }

        if table != "trips":
            res = _query(f"SELECT * FROM {DATABASE}.{table} ORDER BY id LIMIT {int(limit)}")
            return {
                "columns": list(res.column_names),
                "rows": [list(r) for r in res.result_rows],
                "row_count": len(res.result_rows),
            }

        where: list[str] = ["1"]
        params: dict[str, Any] = {}
        if search:
            where.append(
                "(toString(id) ILIKE {search:String} "
                "OR tarif_name ILIKE {search:String} "
                "OR weather_category ILIKE {search:String})"
            )
            params["search"] = f"%{search}%"
        if tarif:
            where.append("tarif_name = {tarif:String}")
            params["tarif"] = tarif
        if weather:
            where.append("weather_category = {weather:String}")
            params["weather"] = weather
        if is_anomaly is not None:
            where.append("is_anomaly = {is_anomaly:UInt8}")
            params["is_anomaly"] = is_anomaly
        if from_ts:
            where.append("datetime_start >= toDateTime64({from_ts:String}, 3)")
            params["from_ts"] = from_ts
        if to_ts:
            where.append("datetime_start <= toDateTime64({to_ts:String}, 3)")
            params["to_ts"] = to_ts
        where_sql = " WHERE " + " AND ".join(where)

        if agg in ("minute", "hour"):
            bucket = (
                "toStartOfMinute(datetime_start)"
                if agg == "minute"
                else "toStartOfHour(datetime_start)"
            )
            sql = (
                f"SELECT {bucket} AS bucket, count() AS trips, "
                f"round(avg(cost), 2) AS avg_cost, "
                f"round(avg(travel_time_seconds) / 60.0, 2) AS avg_duration_min, "
                f"countIf(is_anomaly = 1) AS anomalies "
                f"FROM {DATABASE}.trips{where_sql} "
                f"GROUP BY bucket ORDER BY bucket DESC LIMIT {int(limit)}"
            )
            res = _query(sql, params or None)
            return {
                "columns": list(res.column_names),
                "rows": [list(r) for r in res.result_rows],
                "row_count": len(res.result_rows),
                "agg": agg,
            }

        sql = (
            "SELECT id, datetime_start, tarif_name, weather_category, distance_km, "
            "cost, travel_time_seconds, rating, is_anomaly "
            f"FROM {DATABASE}.trips{where_sql} "
            f"ORDER BY datetime_start DESC, id DESC LIMIT {int(limit)}"
        )
        res = _query(sql, params or None)
        return {
            "columns": list(res.column_names),
            "rows": [list(r) for r in res.result_rows],
            "row_count": len(res.result_rows),
        }
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"ClickHouse query failed: {exc}") from exc


@app.get("/api/containers")
def containers() -> dict[str, Any]:
    try:
        items = _docker_get("/containers/json", {"all": "1"}).json()
        result = []
        for container in items:
            names = [n.lstrip("/") for n in container.get("Names", [])]
            match = next((n for n in names if n in LOG_CONTAINERS), None)
            if match is None:
                continue
            result.append(
                {
                    "name": match,
                    "label": LOG_CONTAINERS[match],
                    "state": container.get("State", "unknown"),
                    "status": container.get("Status", ""),
                }
            )
        result.sort(key=lambda item: item["label"])
        return {"containers": result}
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=503, detail=f"Docker logs unavailable: {exc}") from exc


@app.get("/api/logs")
def logs(name: str = Query(...), tail: int = Query(default=300, ge=10, le=2000)) -> dict[str, Any]:
    try:
        container = _find_container(name)
        if container is None:
            raise HTTPException(status_code=404, detail="Container not found")
        resp = _docker_get(
            f"/containers/{container['Id']}/logs",
            {"stdout": "1", "stderr": "1", "tail": str(tail), "timestamps": "1"},
        )
        return {"name": name, "logs": _demux_docker_logs(resp.content)}
    except HTTPException:
        raise
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=503, detail=f"Docker logs unavailable: {exc}") from exc
