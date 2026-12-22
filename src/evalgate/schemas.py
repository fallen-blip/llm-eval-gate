"""Request and response models shared by the service, the assistant and the eval harness."""

from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, Field


class Status(str, Enum):
    SHORTAGE_RISK = "SHORTAGE_RISK"
    EXCESS = "EXCESS"
    OBSOLETE_RISK = "OBSOLETE_RISK"
    HEALTHY = "HEALTHY"


class Action(str, Enum):
    EXPEDITE_PO = "EXPEDITE_PO"
    PLACE_NEW_PO = "PLACE_NEW_PO"
    TRANSFER_IN = "TRANSFER_IN"
    CANCEL_OR_PUSH_PO = "CANCEL_OR_PUSH_PO"
    REVIEW_FOR_WRITE_OFF = "REVIEW_FOR_WRITE_OFF"
    MONITOR = "MONITOR"


# Which actions make sense for which status. Used as an output check.
VALID_PAIRS: dict[Status, set[Action]] = {
    Status.SHORTAGE_RISK: {Action.EXPEDITE_PO, Action.PLACE_NEW_PO, Action.TRANSFER_IN},
    Status.EXCESS: {Action.CANCEL_OR_PUSH_PO, Action.MONITOR},
    Status.OBSOLETE_RISK: {Action.REVIEW_FOR_WRITE_OFF},
    Status.HEALTHY: {Action.MONITOR},
}


class ExceptionRecord(BaseModel):
    """One material at one plant, as the planning system flags it."""

    case_id: str = "adhoc"
    plant: str
    material: str
    on_hand: float = Field(ge=0)
    avg_daily_demand: float = Field(ge=0)
    lead_time_days: float = Field(gt=0)
    open_po_qty: float = Field(default=0, ge=0)
    po_eta_days: float | None = Field(default=None, ge=0)
    sister_plant_stock: float = Field(default=0, ge=0)
    days_since_last_movement: float = Field(default=0, ge=0)
    note: str = ""


class Decision(BaseModel):
    status: Status
    action: Action
    reason: str


class TriageResponse(Decision):
    case_id: str
    source: str  # "model", "model_retry" or "rules_fallback"
    flags: list[str] = []
    latency_ms: float = 0.0
    prompt_tokens: int = 0
    completion_tokens: int = 0
