"""Рантайм-состояние и HTTP control-plane генератора такси.

``GeneratorStatus`` — потокобезопасный контейнер состояния (фаза ``init`` /
``backfill`` / ``realtime``, текущий таймстемп, прогресс, ``batch_size``,
``interval_seconds`` и флаг активности). ``ControlServer`` отдаёт состояние и
принимает команды управления по HTTP (``/health``, ``/status``, ``/rate``,
``/stop``, ``/start``).
"""

from __future__ import annotations

import json
import threading
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any


class GeneratorStatus:
    """Потокобезопасный контейнер состояния и рантайм-параметров генерации."""

    def __init__(self, batch_size: int, interval_seconds: float = 1.0) -> None:
        if batch_size < 1:
            raise ValueError("batch_size должен быть >= 1")
        if interval_seconds < 0.0:
            raise ValueError("interval_seconds не может быть отрицательным")
        self._lock = threading.Lock()
        self._batch_size = int(batch_size)
        self._interval_seconds = float(interval_seconds)
        self._mode = "init"
        self._current_timestamp: str | None = None
        self._progress_pct: float = 0.0
        self._active = True

    @property
    def batch_size(self) -> int:
        with self._lock:
            return self._batch_size

    @property
    def interval_seconds(self) -> float:
        with self._lock:
            return self._interval_seconds

    def is_active(self) -> bool:
        with self._lock:
            return self._active

    def pause(self) -> None:
        with self._lock:
            self._active = False

    def resume(self) -> None:
        with self._lock:
            self._active = True

    def update(
        self,
        *,
        mode: str,
        current_timestamp: datetime | str | None,
        progress_pct: float | None,
    ) -> None:
        with self._lock:
            self._mode = mode
            self._current_timestamp = (
                current_timestamp.isoformat()
                if isinstance(current_timestamp, datetime)
                else current_timestamp
            )
            if progress_pct is not None:
                self._progress_pct = round(min(100.0, max(0.0, float(progress_pct))), 1)

    def set_rate(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Провалидировать и обновить ``batch_size`` и/или ``interval_seconds``."""

        allowed = {"batch_size", "interval_seconds"}
        if not payload or set(payload) - allowed:
            raise ValueError("ожидаются поля batch_size и/или interval_seconds")
        with self._lock:
            batch_size = payload.get("batch_size", self._batch_size)
            interval = payload.get("interval_seconds", self._interval_seconds)
            if type(batch_size) is not int or not 1 <= batch_size <= 10000:
                raise ValueError("batch_size должен быть целым числом от 1 до 10000")
            if "interval_seconds" in payload and (
                isinstance(interval, bool)
                or not isinstance(interval, (int, float))
                or not 0.1 <= float(interval) <= 60.0
            ):
                raise ValueError("interval_seconds должен быть числом от 0.1 до 60.0")
            self._batch_size = batch_size
            self._interval_seconds = float(interval)
            return self._snapshot_unlocked()

    def as_dict(self) -> dict[str, Any]:
        with self._lock:
            return self._snapshot_unlocked()

    def _snapshot_unlocked(self) -> dict[str, Any]:
        return {
            "batch_size": self._batch_size,
            "interval_seconds": self._interval_seconds,
            "mode": self._mode,
            "current_timestamp": self._current_timestamp,
            "progress_pct": self._progress_pct,
            "active": self._active,
        }


class ControlServer:
    """HTTP-сервер состояния и управления жизненным циклом генератора."""

    def __init__(
        self,
        host: str,
        port: int,
        stop_event: threading.Event,
        status: GeneratorStatus | None = None,
    ) -> None:
        self._stop_event = stop_event
        self._status = status
        self._server = ThreadingHTTPServer((host, port), self._make_handler(stop_event, status))
        self._thread = threading.Thread(
            target=self._server.serve_forever, name="control-server", daemon=True
        )

    @property
    def address(self) -> tuple[str, int]:
        """Вернуть фактический ``(host, port)`` сервера."""

        host, port = self._server.server_address[:2]
        return str(host), int(port)

    def start(self) -> ControlServer:
        """Запустить HTTP-сервер в фоновом потоке."""

        self._thread.start()
        return self

    def close(self) -> None:
        """Остановить HTTP-сервер и дождаться завершения фонового потока."""

        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=2.0)

    def stop(self) -> None:
        """Синоним ``close()`` для совместимости с паттерном ``proj_example``."""

        self.close()

    @staticmethod
    def _make_handler(
        stop_event: threading.Event,
        status: GeneratorStatus | None,
    ) -> type[BaseHTTPRequestHandler]:
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                del format, args

            def _send_json(self, code: HTTPStatus, payload: dict[str, Any]) -> None:
                body = json.dumps(payload).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:
                if self.path == "/health":
                    self._send_json(HTTPStatus.OK, {"status": "ok"})
                elif self.path == "/status":
                    state = "stopping" if stop_event.is_set() else "running"
                    if not stop_event.is_set() and status is not None and not status.is_active():
                        state = "paused"
                    self._send_json(HTTPStatus.OK, {"status": state})
                elif self.path in ("/rate", "/api/rate") and status is not None:
                    self._send_json(HTTPStatus.OK, status.as_dict())
                else:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "not found"})

            def do_POST(self) -> None:
                if self.path in ("/rate", "/api/rate") and status is not None:
                    self._handle_rate()
                elif self.path == "/stop":
                    if status is None:
                        stop_event.set()
                        self._send_json(HTTPStatus.OK, {"status": "stopping"})
                    else:
                        status.pause()
                        self._send_json(HTTPStatus.OK, {"status": "paused"})
                elif self.path == "/start" and status is not None:
                    status.resume()
                    self._send_json(HTTPStatus.OK, {"status": "running"})
                elif self.path == "/shutdown":
                    stop_event.set()
                    self._send_json(HTTPStatus.OK, {"status": "stopping"})
                else:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "not found"})

            def _handle_rate(self) -> None:
                assert status is not None
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    if not 1 <= length <= 2048:
                        raise ValueError("недопустимый размер тела запроса")
                    payload = json.loads(self.rfile.read(length))
                    if not isinstance(payload, dict):
                        raise ValueError("ожидался JSON-объект")
                    updated = status.set_rate(payload)
                except (TypeError, ValueError) as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                self._send_json(HTTPStatus.OK, updated)

        return Handler
