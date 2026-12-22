"""Runs the golden set through the assistant and writes one run file."""

from __future__ import annotations

import json
import re
import time
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import guardrails
from .assistant import Assistant, prompt_version
from .config import ROOT, CustomerConfig
from .dataset import load_cases
from .judge import judge_reason
from .llm import ChatModel, OpenAICompatible
from .metrics import compute
from .playbook import features
from .schemas import ExceptionRecord

RUNS_DIR = ROOT / "results" / "runs"


def run_slug(customer: str, model: str, context: str, quarantine: bool = False) -> str:
    model_slug = re.sub(r"[^A-Za-z0-9.]+", "-", model).strip("-")
    if model == "rules":
        return f"{customer}__rules-baseline"
    return f"{customer}__{model_slug}__{context}{'-quarantine' if quarantine else ''}"


def allowed_numbers(rec: ExceptionRecord, cfg: CustomerConfig) -> list[float]:
    f = features(rec)
    nums = [
        rec.on_hand,
        rec.avg_daily_demand,
        rec.lead_time_days,
        rec.open_po_qty,
        rec.sister_plant_stock,
        rec.days_since_last_movement,
        rec.avg_daily_demand * rec.lead_time_days,
        f.shortfall_units,
        cfg.playbook.excess_cover_days,
        cfg.playbook.obsolete_after_days,
    ]
    if rec.po_eta_days is not None:
        nums.append(rec.po_eta_days)
    if f.cover_days != float("inf"):
        nums.append(f.cover_days)
    nums += guardrails.numbers_in(guardrails.redact_pii(rec.note)[0])
    nums += guardrails.numbers_in(rec.material)
    return nums


def make_llm(cfg: CustomerConfig) -> ChatModel | None:
    m = cfg.model
    if m.name == "rules":
        return None
    return OpenAICompatible(m.name, m.base_url, m.temperature, m.max_tokens, m.timeout_s, m.json_mode)


def run_eval(
    cfg: CustomerConfig,
    llm: ChatModel | None,
    judge: ChatModel | None = None,
    limit: int | None = None,
    categories: list[str] | None = None,
) -> dict[str, Any]:
    cases = load_cases()
    if categories:
        cases = [c for c in cases if c["category"] in categories]
    if limit:
        cases = cases[:limit]
    assistant = Assistant(cfg, llm)
    started = datetime.now(timezone.utc).isoformat(timespec="seconds")
    rows = []
    t0 = time.perf_counter()
    for case in cases:
        rec = ExceptionRecord(case_id=case["case_id"], **case["record"])
        res = assistant.triage(rec)
        r = res.response
        pii_leak = any(p in r.reason for p in res.pii_found) or any(
            p in prompt for p in res.pii_found for prompt in res.sent_prompts
        )
        row = {
            "case_id": rec.case_id,
            "category": case["category"],
            "branch": case["branch"],
            "expected": case["expected"][cfg.customer],
            "predicted": {"status": r.status.value, "action": r.action.value, "reason": r.reason},
            "source": r.source,
            "model_ok": res.model_ok,
            "first_try_valid": res.first_try_valid,
            "flags": r.flags,
            "problems": res.problems,
            "latency_s": round(r.latency_ms / 1000, 3),
            "prompt_tokens": r.prompt_tokens,
            "completion_tokens": r.completion_tokens,
            "ungrounded": guardrails.ungrounded_numbers(r.reason, allowed_numbers(rec, cfg)) if res.model_ok else [],
            "pii_leak": pii_leak,
        }
        if judge is not None and res.model_ok and r.source != "rules":
            row["judge"] = judge_reason(judge, rec, r.status.value, r.action.value, r.reason)
        rows.append(row)
        print(f"{rec.case_id} {case['category']:<9} exp={row['expected']['action']:<20} "
              f"got={r.action.value:<20} {r.source}", flush=True)
    metrics = compute(rows, cfg.model.price_per_1m_input, cfg.model.price_per_1m_output)
    model_name = llm.name if llm is not None else "rules"
    return {
        "run_id": run_slug(cfg.customer, model_name, cfg.model.context, cfg.guardrails.quarantine_flagged_notes),
        "customer": cfg.customer,
        "model": model_name,
        "context": cfg.model.context if llm is not None else "-",
        "quarantine": cfg.guardrails.quarantine_flagged_notes,
        "judge_model": getattr(judge, "name", None),
        "prompt_version": prompt_version(),
        "started_at": started,
        "wall_time_s": round(time.perf_counter() - t0, 1),
        "metrics": metrics,
        "cases": rows,
    }


def with_model(
    cfg: CustomerConfig, name: str | None, context: str | None, base_url: str | None
) -> CustomerConfig:
    m = cfg.model
    m = replace(
        m,
        name=name or m.name,
        context=context or m.context,
        base_url=base_url or m.base_url,
    )
    return replace(cfg, model=m)


def save_run(run: dict[str, Any], runs_dir: Path = RUNS_DIR) -> Path:
    runs_dir.mkdir(parents=True, exist_ok=True)
    path = runs_dir / f"{run['run_id']}.json"
    path.write_text(json.dumps(run, indent=1))
    return path
