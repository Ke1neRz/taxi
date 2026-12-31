"""Тонкий REST-клиент Apache Superset без глобального изменяемого состояния.

Используется скриптами ``provision_dashboard.py``, ``build_dashboard.py``
и ``verify_all.py`` для авторизации (JWT + CSRF + cookie jar + retry при
прогреве API), создания датасетов/чартов/дашборда и проверки ``/chart/data``.
"""

from __future__ import annotations

import http.cookiejar
import json
import os
import time
import urllib.error
import urllib.request
from typing import Any


class SupersetClient:
    """Инкапсулирует HTTP-сессию, JWT и CSRF-токен для Superset REST API v1."""

    def __init__(self, base_url: str | None = None, timeout: int = 60) -> None:
        self.base_url = (
            base_url or os.environ.get("SUPERSET_BASE", "http://superset:8088/api/v1")
        ).rstrip("/")
        self._timeout = timeout
        self._opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())
        )
        self._token: str | None = None
        self._csrf_token: str | None = None

    def request(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Выполнить HTTP-запрос к Superset API и вернуть JSON-ответ."""

        headers = {"Content-Type": "application/json"}
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        if self._csrf_token:
            headers["X-CSRFToken"] = self._csrf_token
        body = json.dumps(payload).encode("utf-8") if payload is not None else None
        req = urllib.request.Request(
            f"{self.base_url}{path}", data=body, headers=headers, method=method
        )
        try:
            with self._opener.open(req, timeout=self._timeout) as response:
                data = json.loads(response.read().decode("utf-8") or "{}")
                return data if isinstance(data, dict) else {}
        except urllib.error.HTTPError as error:
            details = error.read().decode("utf-8", errors="replace")
            raise RuntimeError(
                f"Superset API {method} {path}: {error.code} {details}"
            ) from error
        except urllib.error.URLError as error:
            raise RuntimeError(f"Superset API {method} {path}: {error.reason}") from error

    def login(
        self,
        username: str | None = None,
        password: str | None = None,
        *,
        max_attempts: int = 6,
        base_delay: float = 2.0,
    ) -> None:
        """Авторизоваться с retry/backoff при прогреве Superset и получить JWT + CSRF."""

        user = username or os.environ["SUPERSET_ADMIN_USER"]
        pwd = password or os.environ["SUPERSET_ADMIN_PASSWORD"]
        last_error: Exception | None = None
        for attempt in range(1, max(1, max_attempts) + 1):
            try:
                result = self.request(
                    "POST",
                    "/security/login",
                    {"username": user, "password": pwd, "provider": "db", "refresh": True},
                )
                self._token = str(result["access_token"])
                csrf = self.request("GET", "/security/csrf_token/").get("result")
                self._csrf_token = str(csrf) if csrf else None
                return
            except Exception as exc:
                last_error = exc
                if attempt >= max_attempts:
                    break
                delay = min(15.0, base_delay * (1.5 ** (attempt - 1)))
                print(
                    f"[superset-client] login attempt {attempt}/{max_attempts} failed "
                    f"({exc}); retrying in {delay:.1f}s"
                )
                time.sleep(delay)
        raise RuntimeError(f"Superset login failed after {max_attempts} attempts") from last_error

    def list_items(self, path: str) -> list[dict[str, Any]]:
        items = self.request("GET", path).get("result", [])
        return list(items) if isinstance(items, list) else []

    def find_database_id(self, database_name: str) -> int:
        for item in self.list_items("/database/?q=(page_size:100)"):
            if item.get("database_name") == database_name:
                return int(item["id"])
        raise RuntimeError(f"ClickHouse connection {database_name!r} was not initialized.")

    def ensure_dataset(
        self,
        database_id: int,
        table_name: str,
        *,
        schema: str,
        sql: str | None = None,
    ) -> int:
        for dataset in self.list_items("/dataset/?q=(page_size:500)"):
            if dataset.get("table_name") == table_name and dataset.get("schema") == schema:
                ds_id = int(dataset["id"])
                if sql is not None:
                    self.request("PUT", f"/dataset/{ds_id}", {"sql": sql})
                    self.request("PUT", f"/dataset/{ds_id}/refresh")
                return ds_id

        payload: dict[str, Any] = {
            "database": database_id,
            "table_name": table_name,
            "schema": schema,
            "is_managed_externally": False,
        }
        if sql is not None:
            payload["sql"] = sql
        created = self.request("POST", "/dataset/", payload)
        dataset_id = created.get("id") or created.get("result", {}).get("id")
        if dataset_id is None:
            raise RuntimeError(f"Superset did not return an ID for dataset {table_name!r}.")
        return int(dataset_id)

    def ensure_chart(
        self,
        name: str,
        viz_type: str,
        dataset_id: int,
        params: dict[str, Any],
    ) -> int:
        existing = next(
            (
                chart
                for chart in self.list_items("/chart/?q=(page_size:500)")
                if chart.get("slice_name") == name
            ),
            None,
        )
        payload = {
            "slice_name": name,
            "viz_type": viz_type,
            "datasource_id": dataset_id,
            "datasource_type": "table",
            "params": json.dumps(params),
        }
        if existing is None:
            saved = self.request("POST", "/chart/", payload)
        else:
            saved = self.request("PUT", f"/chart/{existing['id']}", payload)
            saved.setdefault("id", existing["id"])
        chart_id = saved.get("id") or saved.get("result", {}).get("id")
        if chart_id is None:
            raise RuntimeError(f"Superset did not return an ID for chart {name!r}.")
        return int(chart_id)

    def verify_chart(self, dataset_id: int, params: dict[str, Any]) -> tuple[bool, str]:
        """Проверить выполнение SQL-запроса чарта через ``POST /chart/data``."""

        metrics = list(params.get("metrics") or [])
        if not metrics and params.get("metric"):
            metrics = [params["metric"]]

        columns: list[Any] = list(params.get("groupby") or [])
        x_axis = params.get("x_axis")
        if x_axis and x_axis not in columns:
            time_grain = params.get("time_grain_sqla")
            if time_grain:
                columns.insert(
                    0,
                    {
                        "timeGrain": time_grain,
                        "columnType": "BASE_AXIS",
                        "sqlExpression": x_axis,
                        "label": x_axis,
                        "expressionType": "SQL",
                    },
                )
            else:
                columns.insert(0, x_axis)

        query: dict[str, Any] = {
            "metrics": metrics,
            "columns": columns,
            "row_limit": int(params.get("row_limit", 1000)),
        }
        if params.get("granularity_sqla"):
            query["granularity"] = params["granularity_sqla"]
        if params.get("time_range"):
            query["time_range"] = params["time_range"]

        payload = {
            "datasource": {"id": dataset_id, "type": "table"},
            "queries": [query],
        }
        try:
            response = self.request("POST", "/chart/data", payload)
        except RuntimeError as exc:
            return False, str(exc)[:200]
        if response.get("errors"):
            return False, str(response["errors"][0])[:200]
        results = response.get("result") or []
        if not results:
            return False, "empty result"
        first = results[0]
        if first.get("error"):
            return False, str(first["error"])[:200]
        return True, f"rows={len(first.get('data') or [])}"
