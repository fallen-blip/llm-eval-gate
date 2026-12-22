"""Command line: build-cases, eval, gate, report, promote, ping, serve."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .config import list_customers, load_config
from .dataset import write_cases
from .gate import check, load_baseline, promote
from .llm import OpenAICompatible
from .report import write_report
from .runner import RUNS_DIR, make_llm, run_eval, run_slug, save_run, with_model


def cmd_eval(a: argparse.Namespace) -> int:
    cfg = with_model(load_config(a.customer), a.model, a.context, a.base_url)
    if a.quarantine:
        cfg.guardrails.quarantine_flagged_notes = a.quarantine == "on"
    judge = OpenAICompatible(a.judge, cfg.model.base_url, max_tokens=150) if a.judge else None
    run = run_eval(cfg, make_llm(cfg), judge, a.limit, a.category)
    path = save_run(run)
    m = run["metrics"]
    print(json.dumps({k: v for k, v in m.items() if not isinstance(v, (dict, list))}, indent=1))
    print(f"saved {path}")
    return 0


def cmd_gate(a: argparse.Namespace) -> int:
    failed = False
    for customer in a.customer or list_customers():
        cfg = load_config(customer)
        run_id = a.run or run_slug(customer, cfg.model.name, cfg.model.context, cfg.guardrails.quarantine_flagged_notes)
        path = RUNS_DIR / f"{run_id}.json"
        if not path.exists():
            print(f"{customer}: no run file {path.name}")
            failed = True
            continue
        run = json.loads(path.read_text())
        res = check(run["metrics"], cfg.gate, None if a.no_baseline else load_baseline(customer))
        print(f"{customer} {run_id}: {'PASS' if res['passed'] else 'BLOCKED'}")
        for c in res["checks"]:
            print(f"  {c['result']:<7} {c['metric']:<32} value={c['value']} rule={c['rule']}")
        failed |= not res["passed"]
    return 1 if failed else 0


def cmd_promote(a: argparse.Namespace) -> int:
    run = json.loads(Path(a.run_file).read_text())
    res = check(run["metrics"], load_config(run["customer"]).gate)
    if not res["passed"] and not a.force:
        print("This run fails the gate; not promoting (use --force to override).")
        return 1
    print(f"baseline written: {promote(run)}")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="evalgate")
    sub = p.add_subparsers(dest="cmd", required=True)

    b = sub.add_parser("build-cases", help="regenerate eval/cases.yaml")
    b.add_argument("--seed", type=int, default=7)

    e = sub.add_parser("eval", help="run the golden set for one customer and model")
    e.add_argument("--customer", default="acme")
    e.add_argument("--model", help="model name, or 'rules' for the rules-only baseline")
    e.add_argument("--context", choices=["raw", "features", "hint"], help="what the model gets besides the record")
    e.add_argument("--base-url")
    e.add_argument("--judge", help="judge model name (same endpoint)")
    e.add_argument("--quarantine", choices=["on", "off"], help="override guardrails.quarantine_flagged_notes")
    e.add_argument("--limit", type=int)
    e.add_argument("--category", action="append")

    g = sub.add_parser("gate", help="check release candidates against the gate; exit 1 if any fails")
    g.add_argument("--customer", action="append")
    g.add_argument("--run", help="run id to check instead of the configured candidate")
    g.add_argument("--no-baseline", action="store_true")

    sub.add_parser("report", help="write results/summary.md and results/dashboard.html")

    pr = sub.add_parser("promote", help="make a passing run the new baseline")
    pr.add_argument("run_file")
    pr.add_argument("--force", action="store_true")

    pi = sub.add_parser("ping", help="check the model endpoint answers")
    pi.add_argument("--model", required=True)
    pi.add_argument("--base-url", default="http://localhost:11434/v1")

    s = sub.add_parser("serve", help="run the API")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8000)

    a = p.parse_args(argv)
    if a.cmd == "build-cases":
        print(f"wrote {write_cases(seed=a.seed)} cases")
        return 0
    if a.cmd == "eval":
        return cmd_eval(a)
    if a.cmd == "gate":
        return cmd_gate(a)
    if a.cmd == "report":
        for path in write_report():
            print(f"wrote {path}")
        return 0
    if a.cmd == "promote":
        return cmd_promote(a)
    if a.cmd == "ping":
        ok = OpenAICompatible(a.model, a.base_url, json_mode=False, max_tokens=20).ping()
        print("ok" if ok else "no answer")
        return 0 if ok else 1
    if a.cmd == "serve":
        import uvicorn

        uvicorn.run("evalgate.service:app", host=a.host, port=a.port)
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
