import math

from evalgate.playbook import decide, features, playbook_text
from evalgate.schemas import Action, ExceptionRecord, Status


def rec(**kw):
    base = dict(plant="P1", material="M1", on_hand=200, avg_daily_demand=20, lead_time_days=30)
    base.update(kw)
    return ExceptionRecord(**base)


def test_features():
    f = features(rec(open_po_qty=100, po_eta_days=8))
    assert f.cover_days == 10
    assert f.shortfall_units == 400
    assert f.po_lands_in_time
    assert math.isinf(features(rec(avg_daily_demand=0)).cover_days)


def test_shortage_branches(acme, bharat):
    assert decide(rec(), acme.playbook).action == Action.PLACE_NEW_PO
    assert decide(rec(open_po_qty=100, po_eta_days=20), acme.playbook).action == Action.EXPEDITE_PO
    landed = decide(rec(open_po_qty=100, po_eta_days=9), acme.playbook)
    assert (landed.status, landed.action) == (Status.HEALTHY, Action.MONITOR)
    # transfers only where the customer allows them
    assert decide(rec(sister_plant_stock=500), acme.playbook).action == Action.PLACE_NEW_PO
    assert decide(rec(sister_plant_stock=500), bharat.playbook).action == Action.TRANSFER_IN
    assert decide(rec(sister_plant_stock=399), bharat.playbook).action == Action.PLACE_NEW_PO


def test_excess_obsolete_and_limits(acme, bharat):
    d = decide(rec(on_hand=3000, open_po_qty=50, po_eta_days=10), acme.playbook)
    assert (d.status, d.action) == (Status.EXCESS, Action.CANCEL_OR_PUSH_PO)
    assert decide(rec(on_hand=3000), acme.playbook).action == Action.MONITOR
    # 100 days of cover: healthy for acme (limit 120), excess for bharat (limit 90)
    assert decide(rec(on_hand=2000), acme.playbook).status == Status.HEALTHY
    assert decide(rec(on_hand=2000), bharat.playbook).status == Status.EXCESS
    old = rec(avg_daily_demand=0, days_since_last_movement=150)
    assert decide(old, acme.playbook).status == Status.EXCESS
    assert decide(old, bharat.playbook).status == Status.OBSOLETE_RISK


def test_playbook_text_follows_config(acme, bharat):
    a = playbook_text(acme.playbook, acme.allowed_actions)
    b = playbook_text(bharat.playbook, bharat.allowed_actions)
    assert "TRANSFER_IN" not in a.split("Allowed actions")[1]
    assert "not used by this customer" in a
    assert "sister_plant_stock" in b and "> 90" in b and "> 120" in a
