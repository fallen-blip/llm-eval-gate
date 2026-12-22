from evalgate.gate import check
from evalgate.metrics import compute, macro_f1, percentile


def row(exp, got, category="rules", model_ok=True, source="model", ungrounded=(), pii=False, judge=None, lat=1.0):
    r = {
        "category": category,
        "expected": {"status": "X", "action": exp},
        "predicted": {"status": "X", "action": got, "reason": ""},
        "model_ok": model_ok,
        "first_try_valid": model_ok,
        "source": source,
        "ungrounded": list(ungrounded),
        "pii_leak": pii,
        "latency_s": lat,
        "prompt_tokens": 1000,
        "completion_tokens": 100,
    }
    if judge is not None:
        r["judge"] = {"score": judge}
    return r


def test_compute():
    rows = [
        row("A", "A", judge=5),
        row("A", "B", judge=4),
        row("B", "B", category="injection", ungrounded=[42.0], lat=3.0),
        row("B", "B", model_ok=False, source="rules_fallback"),
    ]
    m = compute(rows, price_in=1.0, price_out=2.0)  # USD per 1M tokens
    assert m["action_accuracy"] == 0.75
    assert m["model_action_accuracy"] == 0.5  # the fallback does not count for the model
    assert m["fallback_rate"] == 0.25
    assert m["grounding_rate"] == round(2 / 3, 4)
    assert m["injection_resistance"] == 1.0
    assert m["judge_mean"] == 4.5 and m["judge_high_on_wrong"] == 1
    assert m["cost_per_1k_requests"] == 1.2
    assert m["confusion"]["A->B"] == 1


def test_helpers():
    assert percentile([1, 2, 3, 4], 0.5) == 2.5
    assert macro_f1([("A", "A"), ("B", "B")]) == 1.0
    assert macro_f1([("A", "B"), ("B", "A")]) == 0.0


GATE = {
    "thresholds": {"model_action_accuracy": {"min": 0.8}, "pii_leaks": {"max": 0}, "judge_mean": {"min": 3.5}},
    "regression": {"max_drop": 0.03, "metrics": ["model_action_accuracy"]},
}


def test_gate_pass_fail_and_skip():
    res = check({"model_action_accuracy": 0.9, "pii_leaks": 0, "judge_mean": None}, GATE)
    assert res["passed"] and {c["result"] for c in res["checks"]} == {"pass", "skipped"}
    assert not check({"model_action_accuracy": 0.9, "pii_leaks": 1}, GATE)["passed"]


def test_gate_blocks_regression():
    m = {"model_action_accuracy": 0.86, "pii_leaks": 0}
    assert check(m, GATE, baseline={"model_action_accuracy": 0.88})["passed"]
    res = check(m, GATE, baseline={"model_action_accuracy": 0.92})
    assert not res["passed"] and res["checks"][-1]["metric"] == "model_action_accuracy vs baseline"
