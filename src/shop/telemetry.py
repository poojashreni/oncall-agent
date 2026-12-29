"""Sends metrics and traces with OpenTelemetry. Off unless an address is configured."""

import logging
import os
import uuid

from fastapi import FastAPI
from opentelemetry import metrics, trace
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from opentelemetry.instrumentation.psycopg import PsycopgInstrumentor
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

EXPORT_EVERY_MS = 5_000


def setup_telemetry(service: str) -> bool:
    """Call this before creating HTTP clients or database connections."""
    if not os.environ.get("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"):
        return False
    # The exporters read their addresses from the standard OTEL_* variables.
    resource = Resource.create({"service.name": service, "service.instance.id": str(uuid.uuid4())})
    tracer_provider = TracerProvider(resource=resource)
    tracer_provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(tracer_provider)
    reader = PeriodicExportingMetricReader(OTLPMetricExporter(), EXPORT_EVERY_MS)
    metrics.set_meter_provider(MeterProvider(resource=resource, metric_readers=[reader]))

    HTTPXClientInstrumentor().instrument()
    PsycopgInstrumentor().instrument()
    # Monitoring being down is not a shop problem, so it must not fill the shop's logs.
    logging.getLogger("opentelemetry").setLevel(logging.CRITICAL)
    return True


def watch(app: FastAPI) -> FastAPI:
    """Record every request to this app, except the health checks."""
    FastAPIInstrumentor.instrument_app(app, excluded_urls="healthz,readyz")
    return app


def trace_id() -> str | None:
    context = trace.get_current_span().get_span_context()
    return f"{context.trace_id:032x}" if context.is_valid else None
