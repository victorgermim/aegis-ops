"""Structured JSON logging with secret redaction and OpenTelemetry trace propagation."""

from __future__ import annotations

import logging
import re
from typing import Any

import structlog
from opentelemetry import trace
from opentelemetry.propagate import extract, inject
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider

_SENSITIVE_KEYS = frozenset(
    {
        "api_key",
        "apikey",
        "authorization",
        "x-api-key",
        "secret",
        "password",
        "token",
        "access_token",
        "webhook_secret",
        "signature",
        "x-aegis-signature",
    }
)

_SECRET_PATTERNS = (
    re.compile(r"ghp_[A-Za-z0-9]{20,}"),
    re.compile(r"AIza[0-9A-Za-z\-_]{20,}"),
    re.compile(r"sk-[A-Za-z0-9\-_]{20,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"Bearer\s+[A-Za-z0-9\-\._~\+\/]+=*", re.IGNORECASE),
)


def redact_value(value: Any) -> Any:
    """Recursively redact sensitive keys and secret-like token patterns."""
    if isinstance(value, dict):
        redacted: dict[str, Any] = {}
        for k, v in value.items():
            if str(k).lower() in _SENSITIVE_KEYS:
                redacted[k] = "[REDACTED]"
            else:
                redacted[k] = redact_value(v)
        return redacted
    if isinstance(value, list):
        return [redact_value(item) for item in value]
    if isinstance(value, str):
        result = value
        for pattern in _SECRET_PATTERNS:
            result = pattern.sub("[REDACTED]", result)
        return result
    return value


def _redaction_processor(
    _logger: Any,
    _method_name: str,
    event_dict: structlog.typing.EventDict,
) -> structlog.typing.EventDict:
    return {
        k: "[REDACTED]" if k.lower() in _SENSITIVE_KEYS else redact_value(v)
        for k, v in event_dict.items()
    }


def configure_logging(log_level: str = "INFO") -> None:
    """Configure structlog for JSON output with secret redaction."""
    level = getattr(logging, log_level.upper(), logging.INFO)
    logging.basicConfig(level=level, format="%(message)s")
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            _redaction_processor,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(level),
        context_class=dict,
        logger_factory=structlog.PrintLoggerFactory(),
        cache_logger_on_first_use=False,
    )


_CONFIGURED_TRACER_SERVICES: set[str] = set()


def configure_tracing(
    service_name: str, otlp_endpoint: str | None = None, enabled: bool = True
) -> None:
    """Initialize OpenTelemetry TracerProvider idempotently with optional OTLP gRPC export."""
    if not enabled:
        return
    if service_name in _CONFIGURED_TRACER_SERVICES:
        return
    existing = trace.get_tracer_provider()
    if isinstance(existing, TracerProvider):
        _CONFIGURED_TRACER_SERVICES.add(service_name)
        return

    resource = Resource.create({"service.name": service_name})
    provider = TracerProvider(resource=resource)
    if otlp_endpoint:
        try:
            from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
            from opentelemetry.sdk.trace.export import BatchSpanProcessor

            exporter = OTLPSpanExporter(endpoint=otlp_endpoint, insecure=True)
            provider.add_span_processor(BatchSpanProcessor(exporter))
        except ImportError:
            pass
    trace.set_tracer_provider(provider)
    _CONFIGURED_TRACER_SERVICES.add(service_name)


def current_traceparent() -> str | None:
    """Serialize current OpenTelemetry span context as W3C traceparent."""
    carrier: dict[str, str] = {}
    inject(carrier)
    return carrier.get("traceparent")


def extract_trace_context(traceparent: str | None) -> Any:
    """Extract an OpenTelemetry context from a W3C traceparent header."""
    if not traceparent:
        return None
    return extract({"traceparent": traceparent})
