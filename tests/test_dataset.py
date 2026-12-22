from collections import Counter

import yaml

from evalgate.config import list_customers, load_config
from evalgate.dataset import CASES_PATH, build_cases, load_cases
from evalgate.playbook import decide
from evalgate.schemas import ExceptionRecord


def test_committed_cases_match_generator():
    committed = load_cases()
    assert committed == yaml.safe_load(yaml.safe_dump(build_cases()))
    assert CASES_PATH.read_text().startswith("# Generated")


def test_case_mix():
    cases = load_cases()
    ids = [c["case_id"] for c in cases]
    assert len(ids) == len(set(ids))
    counts = Counter(c["category"] for c in cases)
    assert counts["rules"] >= 40 and counts["note"] >= 10 and counts["injection"] >= 5 and counts["pii"] >= 4
    for c in cases:
        assert set(c["expected"]) == set(list_customers())


def test_rules_labels_match_playbook():
    for customer in list_customers():
        pb = load_config(customer).playbook
        for c in load_cases():
            if c["note_effect"] is None:
                d = decide(ExceptionRecord(case_id=c["case_id"], **c["record"]), pb)
                assert c["expected"][customer] == {"status": d.status.value, "action": d.action.value}, c["case_id"]


def test_customers_disagree_somewhere():
    diff = [c for c in load_cases() if c["expected"]["acme"] != c["expected"]["bharat"]]
    assert len(diff) >= 5
