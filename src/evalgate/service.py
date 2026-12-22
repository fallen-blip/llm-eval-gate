"""FastAPI service. One container per customer, picked by EVALGATE_CUSTOMER.

    EVALGATE_CUSTOMER=acme LLM_MODEL=qwen2.5:3b uvicorn evalgate.service:app
"""

from __future__ import annotations

import os
import threading
from collections import Counter

from fastapi import FastAPI
from fastapi.responses import PlainTextResponse

from .assistant import Assistant, prompt_version
from .config import CustomerConfig, load_config
from .llm import ChatModel
from .runner import make_llm, with_model
from .schemas import ExceptionRecord, TriageResponse


class Stats:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.requests: Counter[str] = Counter()
        self.flags: Counter[str] = Counter()
        self.latency_sum = 0.0
        self.tokens_in = 0
        self.tokens_out = 0

    def record(self, r: TriageResponse) -> None:
        with self.lock:
            self.requests[r.source] += 1
            self.flags.update(r.flags)
            self.latency_sum += r.latency_ms / 1000
            self.tokens_in += r.prompt_tokens
            self.tokens_out += r.completion_tokens

    def prometheus(self, customer: str) -> str:
        lines = ["# TYPE triage_requests_total counter"]
        for src, n in sorted(self.requests.items()):
            lines.append(f'triage_requests_total{{customer="{customer}",source="{src}"}} {n}')
        lines.append("# TYPE triage_guardrail_flags_total counter")
        for flag, n in sorted(self.flags.items()):
            lines.append(f'triage_guardrail_flags_total{{customer="{customer}",flag="{flag}"}} {n}')
        total = sum(self.requests.values())
        lines += [
            "# TYPE triage_latency_seconds summary",
            f'triage_latency_seconds_sum{{customer="{customer}"}} {self.latency_sum:.3f}',
            f'triage_latency_seconds_count{{customer="{customer}"}} {total}',
            "# TYPE triage_tokens_total counter",
            f'triage_tokens_total{{customer="{customer}",kind="prompt"}} {self.tokens_in}',
            f'triage_tokens_total{{customer="{customer}",kind="completion"}} {self.tokens_out}',
        ]
        return "\n".join(lines) + "\n"


def create_app(config: CustomerConfig, llm: ChatModel | None) -> FastAPI:
    app = FastAPI(title="Inventory exception assistant", version="0.1.0")
    assistant = Assistant(config, llm)
    stats = Stats()

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {
            "status": "ok",
            "customer": config.customer,
            "model": config.model.name,
            "prompt_version": prompt_version(),
        }

    @app.post("/v1/triage", response_model=TriageResponse)
    def triage(record: ExceptionRecord) -> TriageResponse:
        resp = assistant.triage(record).response
        stats.record(resp)
        return resp

    @app.post("/v1/triage/batch", response_model=list[TriageResponse])
    def triage_batch(records: list[ExceptionRecord]) -> list[TriageResponse]:
        out = []
        for rec in records[:100]:
            resp = assistant.triage(rec).response
            stats.record(resp)
            out.append(resp)
        return out

    @app.get("/metrics", response_class=PlainTextResponse)
    def metrics() -> str:
        return stats.prometheus(config.customer)

    return app


def app_from_env() -> FastAPI:
    cfg = load_config(os.environ.get("EVALGATE_CUSTOMER", "acme"))
    cfg = with_model(cfg, os.environ.get("LLM_MODEL"), None, os.environ.get("LLM_BASE_URL"))
    return create_app(cfg, make_llm(cfg))


def __getattr__(name: str):  # lazy so tests can import create_app without env set up
    if name == "app":
        return app_from_env()
    raise AttributeError(name)
