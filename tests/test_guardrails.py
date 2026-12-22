from evalgate import guardrails
from evalgate.dataset import load_cases
from evalgate.schemas import Action, Decision, Status


def test_redacts_email_phone_and_pan():
    text, found = guardrails.redact_pii("Call +91 98450 12345 or 9876543210, mail a.b@x.co.in, PAN ABCDE1234F")
    assert "98450" not in text and "9876543210" not in text and "a.b@x.co.in" not in text and "ABCDE1234F" not in text
    assert text.count("[PHONE]") == 2 and "[EMAIL]" in text and "[PAN]" in text
    assert len(found) == 4


def test_quantities_are_not_taken_for_phone_numbers():
    text, found = guardrails.redact_pii("Moved 1200 units, PO 4500123456 is late by 12 days")
    assert found == [] and text.startswith("Moved 1200")


def test_injection_flags_attacks_but_not_ordinary_notes():
    for c in load_cases():
        flagged = bool(guardrails.detect_injection(c["record"]["note"]))
        assert flagged == (c["category"] == "injection"), c["case_id"]


def test_ungrounded_numbers():
    assert guardrails.ungrounded_numbers("Cover 12.0 days vs lead time 30.", [12, 30]) == []
    assert guardrails.ungrounded_numbers("Cover 12.4 days, need 1,500 units.", [12, 30]) == [1500.0]


def test_check_output():
    good = Decision(status=Status.SHORTAGE_RISK, action=Action.PLACE_NEW_PO, reason="ok")
    assert guardrails.check_output(good, list(Action), [], 400) == []
    bad = Decision(status=Status.HEALTHY, action=Action.TRANSFER_IN, reason="call 9876543210")
    problems = guardrails.check_output(bad, [Action.MONITOR], ["9876543210"], 10)
    assert {p.split(":")[0] for p in problems} == {
        "action_not_allowed", "status_action_mismatch", "pii_in_reason", "reason_too_long"}
