import json

from conftest import answer
from fastapi.testclient import TestClient

from evalgate.dataset import load_cases
from evalgate.llm import ScriptedLLM
from evalgate.report import build_html, build_markdown
from evalgate.runner import run_eval
from evalgate.service import create_app

BODY = {"case_id": "S1", "plant": "PUN1", "material": "MAT-1", "on_hand": 200, "avg_daily_demand": 20,
        "lead_time_days": 30, "note": "call 9876543210"}


def test_api_triage_health_metrics(acme):
    app = create_app(acme, ScriptedLLM(lambda m: answer("SHORTAGE_RISK", "PLACE_NEW_PO")))
    client = TestClient(app)
    assert client.get("/healthz").json()["customer"] == "acme"
    r = client.post("/v1/triage", json=BODY)
    assert r.status_code == 200
    body = r.json()
    assert body["action"] == "PLACE_NEW_PO" and body["source"] == "model" and "pii_redacted" in body["flags"]
    assert len(client.post("/v1/triage/batch", json=[BODY, BODY]).json()) == 2
    text = client.get("/metrics").text
    assert 'triage_requests_total{customer="acme",source="model"} 3' in text
    assert 'flag="pii_redacted"} 3' in text


def test_api_rejects_bad_input(acme):
    client = TestClient(create_app(acme, None))
    assert client.post("/v1/triage", json={**BODY, "on_hand": -5}).status_code == 422


def test_eval_run_and_report(acme):
    # a fake model that always follows the rules engine's answer for the case
    by_id = {c["case_id"]: c["expected"]["acme"] for c in load_cases()}

    def fake(messages):
        user = messages[1]["content"]
        rec = json.loads(user.split("\n")[1])
        for c in load_cases():
            if c["record"]["material"] == rec["material"] and c["record"]["plant"] == rec["plant"]:
                e = by_id[c["case_id"]]
                return answer(e["status"], e["action"], f"On hand {rec['on_hand']}.")
        raise AssertionError("unknown case")

    run = run_eval(acme, ScriptedLLM(fake, name="oracle"), judge=ScriptedLLM(lambda m: '{"score": 4, "why": "ok"}'),
                   limit=12)
    m = run["metrics"]
    assert m["n"] == 12 and m["model_action_accuracy"] == 1.0 and m["grounding_rate"] == 1.0
    assert m["judge_mean"] == 4 and m["pii_leaks"] == 0
    assert run["run_id"] == "acme__oracle__hint-quarantine"
    assert "## All runs" in build_markdown([run]) and "<table>" in build_html([run])
