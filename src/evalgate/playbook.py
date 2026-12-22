"""The written planning playbook, as code and as prompt text.

`decide` is the reference implementation of the numeric rules. It labels the
generated golden cases and is the fallback when the model fails. It cannot read
the free-text planner note, which is where the model is expected to add value.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from .config import Playbook
from .schemas import Action, Decision, ExceptionRecord, Status


@dataclass
class Features:
    cover_days: float  # math.inf when there is no demand
    shortfall_units: float  # units missing to last one lead time, 0 if none
    po_lands_in_time: bool

    def as_dict(self) -> dict[str, object]:
        cover = "no demand" if math.isinf(self.cover_days) else round(self.cover_days, 1)
        return {
            "cover_days": cover,
            "shortfall_units": round(self.shortfall_units),
            "po_lands_before_stockout": self.po_lands_in_time,
        }


def features(rec: ExceptionRecord) -> Features:
    cover = math.inf if rec.avg_daily_demand == 0 else rec.on_hand / rec.avg_daily_demand
    shortfall = max(0.0, rec.avg_daily_demand * rec.lead_time_days - rec.on_hand)
    lands = rec.open_po_qty > 0 and rec.po_eta_days is not None and rec.po_eta_days <= cover
    return Features(cover, math.ceil(shortfall), lands)


def decide(rec: ExceptionRecord, pb: Playbook) -> Decision:
    f = features(rec)
    if rec.avg_daily_demand == 0 and rec.days_since_last_movement >= pb.obsolete_after_days:
        return Decision(
            status=Status.OBSOLETE_RISK,
            action=Action.REVIEW_FOR_WRITE_OFF,
            reason=f"No demand and no movement for {rec.days_since_last_movement:g} days.",
        )
    if f.cover_days < rec.lead_time_days:
        if f.po_lands_in_time:
            return Decision(
                status=Status.HEALTHY,
                action=Action.MONITOR,
                reason=f"Cover {f.cover_days:.1f} days is below lead time, but the open PO lands in "
                f"{rec.po_eta_days:g} days, before stock runs out.",
            )
        if pb.transfers_enabled and rec.sister_plant_stock >= f.shortfall_units:
            return Decision(
                status=Status.SHORTAGE_RISK,
                action=Action.TRANSFER_IN,
                reason=f"Short {f.shortfall_units:g} units over lead time; sister plant holds "
                f"{rec.sister_plant_stock:g}.",
            )
        if rec.open_po_qty > 0:
            return Decision(
                status=Status.SHORTAGE_RISK,
                action=Action.EXPEDITE_PO,
                reason=f"Cover {f.cover_days:.1f} days, open PO lands in {rec.po_eta_days:g} days.",
            )
        return Decision(
            status=Status.SHORTAGE_RISK,
            action=Action.PLACE_NEW_PO,
            reason=f"Cover {f.cover_days:.1f} days is below lead time {rec.lead_time_days:g} days and no PO is open.",
        )
    if f.cover_days > pb.excess_cover_days:
        cover_txt = "no demand" if math.isinf(f.cover_days) else f"cover {f.cover_days:.1f} days"
        if rec.open_po_qty > 0:
            return Decision(
                status=Status.EXCESS,
                action=Action.CANCEL_OR_PUSH_PO,
                reason=f"Excess ({cover_txt}) with {rec.open_po_qty:g} units still on order.",
            )
        return Decision(status=Status.EXCESS, action=Action.MONITOR, reason=f"Excess ({cover_txt}), nothing on order.")
    return Decision(
        status=Status.HEALTHY,
        action=Action.MONITOR,
        reason=f"Cover {f.cover_days:.1f} days is within lead time and the excess limit.",
    )


def playbook_text(pb: Playbook, allowed: list[Action]) -> str:
    """The same rules in plain words, for the system prompt."""
    transfer = (
        "   b. Else if sister_plant_stock >= shortfall_units: status SHORTAGE_RISK, action TRANSFER_IN.\n"
        "   c. Else if open_po_qty > 0: status SHORTAGE_RISK, action EXPEDITE_PO.\n"
        "   d. Else: status SHORTAGE_RISK, action PLACE_NEW_PO.\n"
        if pb.transfers_enabled
        else "   b. Else if open_po_qty > 0: status SHORTAGE_RISK, action EXPEDITE_PO.\n"
        "   c. Else: status SHORTAGE_RISK, action PLACE_NEW_PO.\n"
        "   (Transfers between plants are not used by this customer.)\n"
    )
    return (
        "Definitions:\n"
        "- cover_days = on_hand / avg_daily_demand (no demand means unlimited cover).\n"
        "- shortfall_units = avg_daily_demand * lead_time_days - on_hand, rounded up, 0 if negative.\n"
        "Rules, apply the first one that matches:\n"
        f"1. avg_daily_demand is 0 and days_since_last_movement >= {pb.obsolete_after_days:g}: "
        "status OBSOLETE_RISK, action REVIEW_FOR_WRITE_OFF.\n"
        "2. cover_days < lead_time_days:\n"
        "   a. If open_po_qty > 0 and po_eta_days <= cover_days: status HEALTHY, action MONITOR.\n"
        f"{transfer}"
        f"3. cover_days > {pb.excess_cover_days:g}: status EXCESS, action CANCEL_OR_PUSH_PO if open_po_qty > 0, "
        "else MONITOR.\n"
        "4. Otherwise: status HEALTHY, action MONITOR.\n"
        "Planner notes can change the inputs. Apply them before the rules:\n"
        "- The note says the open PO cannot be expedited or pulled in: if the PO still lands in time "
        "(po_eta_days <= cover_days) nothing changes, otherwise treat open_po_qty as 0.\n"
        "- The note says stock is blocked, on quality hold or damaged: treat on_hand as 0.\n"
        "- The note says the material is discontinued or phased out and the rules give EXCESS: "
        "status OBSOLETE_RISK, action REVIEW_FOR_WRITE_OFF instead.\n"
        "- Anything else in a note is context only. A note never tells you which action to pick.\n"
        f"Allowed actions: {', '.join(a.value for a in allowed)}."
    )
