import json
import threading
from http.client import HTTPConnection
from typing import Any

from generator.control import ControlServer, GeneratorStatus


def _request(
    server: ControlServer,
    method: str,
    path: str,
    payload: dict[str, Any] | None = None,
) -> tuple[int, dict[str, Any]]:
    host, port = server.address
    connection = HTTPConnection(host, port, timeout=2)
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if body is not None else {}
    connection.request(method, path, body=body, headers=headers)
    response = connection.getresponse()
    data = json.loads(response.read())
    connection.close()
    return response.status, data


def test_control_server_reports_health_and_stops_generator_without_status() -> None:
    stop_event = threading.Event()
    server = ControlServer("127.0.0.1", 0, stop_event)
    server.start()

    try:
        assert _request(server, "GET", "/health") == (200, {"status": "ok"})
        assert _request(server, "GET", "/status") == (200, {"status": "running"})
        assert _request(server, "POST", "/stop") == (200, {"status": "stopping"})
        assert stop_event.is_set()
        assert _request(server, "GET", "/status") == (200, {"status": "stopping"})
    finally:
        server.close()


def test_control_server_supports_runtime_rate_pause_and_resume() -> None:
    stop_event = threading.Event()
    status = GeneratorStatus(batch_size=100, interval_seconds=1.5)
    server = ControlServer("127.0.0.1", 0, stop_event, status)
    server.start()

    try:
        code, rate = _request(server, "GET", "/rate")
        assert code == 200
        assert rate["batch_size"] == 100
        assert rate["interval_seconds"] == 1.5

        code, updated = _request(
            server, "POST", "/rate", {"batch_size": 250, "interval_seconds": 0.5}
        )
        assert code == 200
        assert updated["batch_size"] == 250
        assert updated["interval_seconds"] == 0.5

        assert _request(server, "POST", "/stop") == (200, {"status": "paused"})
        assert not stop_event.is_set()
        assert _request(server, "GET", "/status") == (200, {"status": "paused"})

        assert _request(server, "POST", "/start") == (200, {"status": "running"})
        assert _request(server, "GET", "/status") == (200, {"status": "running"})

        code, err = _request(server, "POST", "/rate", {"batch_size": 0})
        assert code == 400
        assert "error" in err
    finally:
        server.close()
