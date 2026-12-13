"""A 500 response must not wait for watchdog alerting (webhook or email provider)."""
import threading
import time

from fastapi.testclient import TestClient

import app as app_module

SLOW_ALERT_SECONDS = 3


def test_unhandled_error_responds_without_waiting_for_alert(monkeypatch):
    alerted = threading.Event()

    def slow_capture(**kwargs):
        time.sleep(SLOW_ALERT_SECONDS)
        alerted.set()
        return kwargs

    monkeypatch.setattr(app_module.watchdog, "capture_runtime_incident", slow_capture)

    def boom():
        raise RuntimeError("boom")

    app_module.app.add_api_route("/__test_boom", boom)
    try:
        # Keep the client's event loop open while timing; closing it joins background threads.
        with TestClient(app_module.app, raise_server_exceptions=False) as client:
            started = time.monotonic()
            response = client.get("/__test_boom")
            elapsed = time.monotonic() - started
            alert_sent = alerted.wait(SLOW_ALERT_SECONDS + 2)  # the alert still goes out, in the background
    finally:
        app_module.app.router.routes[:] = [
            r for r in app_module.app.router.routes if getattr(r, "path", "") != "/__test_boom"
        ]

    assert response.status_code == 500
    assert elapsed < SLOW_ALERT_SECONDS
    assert alert_sent
