"""OpenTelemetry setup (C10): spans per graph node, tool call and LLM call; metrics for
tokens, latency, tool errors, escalations, guard blocks. Exported via OTLP/HTTP to the
collector, which fans out to Tempo / Prometheus / Loki. If OTEL_EXPORTER_OTLP_ENDPOINT is
unset (unit tests, CI evals) everything still works with in-process no-op export."""
from __future__ import annotations

import contextlib
import logging
import os

from opentelemetry import metrics, trace
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider

from opspilot import config

_tracer = trace.get_tracer("opspilot")
_meter = metrics.get_meter("opspilot")
_inst: dict = {}


def setup(service_name: str, variant: str = "stable") -> None:
    global _tracer, _meter
    res = Resource.create({
        "service.name": service_name, "service.namespace": "opspilot",
        "service.version": config.VERSION, "opspilot.version": config.VERSION, "opspilot.variant": variant,
    })
    endpoint = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT")
    tp = TracerProvider(resource=res)
    readers = []
    if endpoint:
        from opentelemetry.exporter.otlp.proto.http._log_exporter import OTLPLogExporter
        from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.instrumentation.logging.handler import LoggingHandler
        from opentelemetry.sdk.logs import LoggerProvider
        from opentelemetry.sdk.logs.export import BatchLogRecordProcessor
        from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
        from opentelemetry.sdk.trace.export import BatchSpanProcessor
        from opentelemetry._logs import set_logger_provider

        tp.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
        readers.append(PeriodicExportingMetricReader(OTLPMetricExporter(), export_interval_millis=10000))
        lp = LoggerProvider(resource=res)
        lp.add_log_record_processor(BatchLogRecordProcessor(OTLPLogExporter()))
        set_logger_provider(lp)
        logging.getLogger().addHandler(LoggingHandler(level=logging.INFO, logger_provider=lp))
    logging.getLogger().setLevel(logging.INFO)
    trace.set_tracer_provider(tp)
    metrics.set_meter_provider(MeterProvider(resource=res, metric_readers=readers))
    _tracer = trace.get_tracer("opspilot", config.VERSION)
    _meter = metrics.get_meter("opspilot", config.VERSION)
    _inst.clear()


def _c(name, desc="", unit=""):
    if name not in _inst:
        _inst[name] = _meter.create_counter(name, unit=unit, description=desc)
    return _inst[name]


def _h(name, desc="", unit=""):
    if name not in _inst:
        _inst[name] = _meter.create_histogram(name, unit=unit, description=desc)
    return _inst[name]


@contextlib.contextmanager
def span(name: str, attrs: dict | None = None):
    with _tracer.start_as_current_span(name) as sp:
        for k, v in (attrs or {}).items():
            if v is not None:
                sp.set_attribute(k, v if isinstance(v, (str, bool, int, float)) else str(v))
        yield sp


def current_trace_id() -> str:
    ctx = trace.get_current_span().get_span_context()
    return format(ctx.trace_id, "032x") if ctx.is_valid else ""


def record_tool(tool: str, ok: bool, latency_ms: float, error_code: str = "") -> None:
    _c("opspilot.tool.calls", "Tool invocations").add(1, {"tool": tool, "ok": str(ok).lower(), "error_code": error_code})
    _h("opspilot.tool.latency", "Tool latency", "ms").record(latency_ms, {"tool": tool})


def record_llm(model: str, node: str, prompt_version: str, in_tok: int, out_tok: int, latency_ms: float, ok: bool) -> None:
    a = {"model": model, "node": node, "prompt_version": prompt_version}
    _c("opspilot.llm.tokens", "LLM tokens").add(in_tok, {**a, "direction": "input"})
    _c("opspilot.llm.tokens", "LLM tokens").add(out_tok, {**a, "direction": "output"})
    _c("opspilot.llm.calls", "LLM calls").add(1, {**a, "ok": str(ok).lower()})
    _h("opspilot.llm.latency", "LLM latency", "ms").record(latency_ms, a)


def record_session(outcome: str, variant: str, steps: int, confidence: float | None, latency_s: float, scenario: str = "") -> None:
    a = {"outcome": outcome, "variant": variant}
    _c("opspilot.sessions", "Agent sessions").add(1, a)
    _h("opspilot.session.steps", "Steps per session").record(steps, {"variant": variant})
    _h("opspilot.session.duration", "Session duration", "s").record(latency_s, {"variant": variant})
    if confidence is not None:
        _h("opspilot.confidence", "Diagnosis confidence").record(confidence, {"variant": variant})


def count(name: str, attrs: dict | None = None, n: int = 1) -> None:
    _c(f"opspilot.{name}").add(n, attrs or {})


def gauge(name: str, value: float, attrs: dict | None = None) -> None:
    key = "g:" + name
    if key not in _inst:
        _inst[key] = _meter.create_gauge(f"opspilot.{name}")
    _inst[key].set(value, attrs or {})
