"""The release gate: absolute thresholds plus a no-regression check against the baseline."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .config import ROOT

BASELINE_DIR = ROOT / "results" / "baseline"


def check(metrics: dict[str, Any], gate_cfg: dict[str, Any], baseline: dict[str, Any] | None = None) -> dict[str, Any]:
    checks = []
    for name, rule in gate_cfg.get("thresholds", {}).items():
        value = metrics.get(name)
        if value is None:
            checks.append({"metric": name, "rule": rule, "value": None, "result": "skipped"})
            continue
        ok = ("min" not in rule or value >= rule["min"]) and ("max" not in rule or value <= rule["max"])
        checks.append({"metric": name, "rule": rule, "value": value, "result": "pass" if ok else "fail"})
    reg = gate_cfg.get("regression", {})
    if baseline:
        drop = reg.get("max_drop", 0.0)
        for name in reg.get("metrics", []):
            old, new = baseline.get(name), metrics.get(name)
            if old is None or new is None:
                continue
            ok = new >= old - drop
            checks.append({
                "metric": f"{name} vs baseline",
                "rule": {"min": round(old - drop, 4)},
                "value": new,
                "result": "pass" if ok else "fail",
            })
    passed = all(c["result"] != "fail" for c in checks)
    return {"passed": passed, "checks": checks, "baseline_used": bool(baseline)}


def load_baseline(customer: str, base_dir: Path = BASELINE_DIR) -> dict[str, Any] | None:
    path = base_dir / f"{customer}.json"
    if not path.exists():
        return None
    return json.loads(path.read_text())["metrics"]


def promote(run: dict[str, Any], base_dir: Path = BASELINE_DIR) -> Path:
    """Saves a run's metrics as the new baseline for its customer."""
    base_dir.mkdir(parents=True, exist_ok=True)
    path = base_dir / f"{run['customer']}.json"
    keep = {k: run[k] for k in ("run_id", "model", "with_features", "prompt_version", "started_at")}
    keep["metrics"] = {k: v for k, v in run["metrics"].items() if not isinstance(v, (dict, list))}
    path.write_text(json.dumps(keep, indent=1))
    return path
