import json
import logging

from opentelemetry.sdk.trace import TracerProvider

from shop.logs import JsonFormatter
from shop.telemetry import setup_telemetry


def log_line() -> dict:
    record = logging.LogRecord("shop", logging.INFO, "", 0, "hello", None, None)
    return json.loads(JsonFormatter("catalog").format(record))


def test_off_without_configuration(monkeypatch):
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", raising=False)
    assert setup_telemetry("catalog") is False


def test_log_line_carries_the_trace_id():
    assert "trace_id" not in log_line()
    with TracerProvider().get_tracer("test").start_as_current_span("request") as span:
        assert log_line()["trace_id"] == f"{span.get_span_context().trace_id:032x}"
