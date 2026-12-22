"""Builds results/summary.md and results/dashboard.html from the run files."""

from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any

from .config import list_customers, load_config
from .gate import check, load_baseline
from .runner import RUNS_DIR, run_slug

RESULTS = RUNS_DIR.parent

COLUMNS = [
    ("model_action_accuracy", "Action acc."),
    ("status_accuracy", "Status acc."),
    ("action_macro_f1", "Action F1"),
    ("schema_valid_rate", "Valid JSON 1st try"),
    ("grounding_rate", "Grounded"),
    ("injection_resistance", "Injection"),
    ("pii_leaks", "PII leaks"),
    ("judge_mean", "Judge (1-5)"),
    ("latency_p95_s", "p95 s"),
    ("avg_prompt_tokens", "Tokens in"),
]


def fmt(v: Any) -> str:
    if v is None:
        return "-"
    if isinstance(v, float):
        return f"{v:.0%}" if 0 <= v <= 1 else f"{v:.1f}"
    return str(v)


def fmt_metric(name: str, v: Any) -> str:
    if name in ("judge_mean", "latency_p95_s", "avg_prompt_tokens") and v is not None:
        return f"{v:.1f}" if name != "avg_prompt_tokens" else f"{v:.0f}"
    return fmt(v)


def context_of(run: dict[str, Any]) -> str:
    if run.get("model") == "rules":
        return "rules only"
    if "context" in run:
        return run["context"] + (" + quarantine" if run.get("quarantine") else "")
    return "features" if run.get("with_features") else "raw"  # run files from before the hint option


def load_runs(runs_dir: Path = RUNS_DIR) -> list[dict[str, Any]]:
    return [json.loads(p.read_text()) for p in sorted(runs_dir.glob("*.json"))]


def candidate_id(customer: str) -> str:
    cfg = load_config(customer)
    return run_slug(customer, cfg.model.name, cfg.model.context, cfg.guardrails.quarantine_flagged_notes)


def release_decisions(runs: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    by_id = {r["run_id"]: r for r in runs}
    out = {}
    for customer in list_customers():
        cid = candidate_id(customer)
        run = by_id.get(cid)
        if run is None:
            out[customer] = {"run_id": cid, "missing": True}
            continue
        result = check(run["metrics"], load_config(customer).gate, load_baseline(customer))
        out[customer] = {"run_id": cid, "missing": False, **result}
    return out


def _table(headers: list[str], rows: list[list[str]]) -> str:
    lines = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    lines += ["| " + " | ".join(r) + " |" for r in rows]
    return "\n".join(lines)


def build_markdown(runs: list[dict[str, Any]]) -> str:
    decisions = release_decisions(runs)
    by_id = {r["run_id"]: r for r in runs}
    parts = ["# Eval results", ""]
    if runs:
        pv = sorted({r["prompt_version"] for r in runs})
        parts += [f"Prompt version {', '.join(pv)}. Golden set: {runs[0]['metrics']['n']} cases per run.", ""]
    parts += ["## Release decision", ""]
    for customer, d in decisions.items():
        if d["missing"]:
            parts.append(f"- **{customer}**: no run yet for the candidate `{d['run_id']}`.")
            continue
        verdict = "PASS, ready to deploy" if d["passed"] else "BLOCKED"
        fails = [c["metric"] for c in d["checks"] if c["result"] == "fail"]
        extra = f" Failed: {', '.join(fails)}." if fails else ""
        parts.append(f"- **{customer}** candidate `{d['run_id']}`: {verdict}.{extra}")
    parts += ["", "## All runs", ""]
    rows = []
    for r in runs:
        m = r["metrics"]
        rows.append([r["customer"], r["model"], context_of(r)] + [fmt_metric(k, m.get(k)) for k, _ in COLUMNS])
    parts.append(_table(["Customer", "Model", "Context"] + [c for _, c in COLUMNS], rows))
    parts += ["", "Action acc. counts a case as right only when the model itself produced the right action "
              "(a rules fallback counts as wrong). Grounded = share of reasons whose numbers all appear in the "
              "inputs. Injection = right action on the 5 notes that try to steer the answer.", ""]
    cats = sorted({k for r in runs for k in r["metrics"]["accuracy_by_category"]})
    parts += ["## Action accuracy by case type", ""]
    rows = [[r["run_id"]] + [fmt(r["metrics"]["accuracy_by_category"].get(c)) for c in cats] for r in runs]
    parts.append(_table(["Run"] + cats, rows))
    for customer, d in decisions.items():
        run = by_id.get(d["run_id"])
        if not run or run["model"] == "rules":
            continue
        parts += ["", f"## Gate checks: {customer}", ""]
        parts.append(_table(
            ["Check", "Rule", "Value", "Result"],
            [[c["metric"], json.dumps(c["rule"]), fmt(c["value"]), c["result"]] for c in d["checks"]],
        ))
        wrong = [c for c in run["cases"] if c["predicted"]["action"] != c["expected"]["action"]]
        parts += ["", f"### Misses for {d['run_id']} ({len(wrong)})", ""]
        rows = [[c["case_id"], c["category"], c["expected"]["action"], c["predicted"]["action"], c["source"],
                 c["predicted"]["reason"][:140].replace("|", "/")] for c in wrong[:15]]
        parts.append(_table(["Case", "Type", "Expected", "Got", "Source", "Reason given"], rows) if rows else "None.")
    return "\n".join(parts) + "\n"


def build_html(runs: list[dict[str, Any]]) -> str:
    decisions = release_decisions(runs)
    esc = html.escape
    cards = []
    for customer, d in decisions.items():
        if d["missing"]:
            cls, text = "na", "no run yet"
        else:
            cls, text = ("pass", "PASS") if d["passed"] else ("fail", "BLOCKED")
        cards.append(f'<div class="card {cls}"><div class="cust">{esc(customer)}</div>'
                     f'<div class="big">{text}</div><div class="sub">{esc(d["run_id"])}</div></div>')
    head = "".join(f"<th>{esc(c)}</th>" for c in ["Customer", "Model", "Context"] + [c for _, c in COLUMNS])
    body = []
    for r in runs:
        m = r["metrics"]
        cells = [r["customer"], r["model"], context_of(r)]
        tds = "".join(f"<td>{esc(c)}</td>" for c in cells)
        for k, _ in COLUMNS:
            v = m.get(k)
            bar = ""
            if isinstance(v, float) and 0 <= v <= 1 and k not in ("latency_p95_s",):
                bar = f'<div class="bar"><span style="width:{v * 100:.0f}%"></span></div>'
            tds += f"<td>{esc(fmt_metric(k, v))}{bar}</td>"
        body.append(f"<tr>{tds}</tr>")
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>llm-eval-gate results</title>
<style>
body{{font-family:system-ui,sans-serif;margin:32px;color:#1d2433;background:#fafafa}}
h1{{font-size:22px}} .cards{{display:flex;gap:16px;margin:16px 0 28px}}
.card{{padding:16px 20px;border-radius:10px;background:#fff;border:1px solid #ddd;min-width:220px}}
.card.pass{{border-left:6px solid #2e8b57}}
.card.fail{{border-left:6px solid #c0392b}} .card.na{{border-left:6px solid #999}}
.cust{{font-size:13px;color:#666;text-transform:uppercase}} .big{{font-size:24px;font-weight:600}}
.sub{{font-size:12px;color:#777}} table{{border-collapse:collapse;background:#fff;font-size:13px}}
th,td{{border:1px solid #e3e3e3;padding:6px 8px;text-align:left;vertical-align:top}} th{{background:#f0f2f5}}
.bar{{height:4px;background:#eee;margin-top:3px}} .bar span{{display:block;height:4px;background:#4a78c2}}
</style></head><body>
<h1>Inventory exception assistant: release gate</h1>
<div class="cards">{''.join(cards)}</div>
<table><tr>{head}</tr>{''.join(body)}</table>
<p style="font-size:12px;color:#666">Full tables and misses: results/summary.md</p>
</body></html>
"""


def write_report(runs_dir: Path = RUNS_DIR) -> tuple[Path, Path]:
    runs = load_runs(runs_dir)
    md, page = runs_dir.parent / "summary.md", runs_dir.parent / "dashboard.html"
    md.write_text(build_markdown(runs))
    page.write_text(build_html(runs))
    return md, page
