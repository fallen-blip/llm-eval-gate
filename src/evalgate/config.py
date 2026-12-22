"""Per-customer deployment config.

The same service is deployed for different customers. Each one gets a YAML file
under configs/customers with its own planning thresholds, allowed actions, model
settings, guardrail switches and release gate. Nothing customer specific lives in code.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from .schemas import Action

# Repo root. Set EVALGATE_HOME when the package is installed outside the repo (Docker).
ROOT = Path(os.environ.get("EVALGATE_HOME", Path(__file__).resolve().parents[2]))
CONFIG_DIR = ROOT / "configs" / "customers"


@dataclass
class Playbook:
    excess_cover_days: float = 120
    obsolete_after_days: float = 180
    transfers_enabled: bool = False


@dataclass
class ModelSettings:
    name: str = "rules"
    base_url: str = "http://localhost:11434/v1"
    temperature: float = 0.0
    max_tokens: int = 300
    timeout_s: float = 120.0
    json_mode: bool = True
    # What the model gets besides the record:
    #   raw      - the record only, the model applies the playbook itself
    #   features - plus cover days, shortfall and whether the PO lands in time
    #   hint     - plus the playbook's answer from the numbers alone; the model applies the
    #              planner note on top and writes the reason
    context: str = "features"
    price_per_1m_input: float = 0.0
    price_per_1m_output: float = 0.0


@dataclass
class Guardrails:
    redact_pii: bool = True
    flag_injection: bool = True
    # Withhold a note the injection check flags, so it cannot reach the model at all.
    quarantine_flagged_notes: bool = False
    max_reason_chars: int = 400


@dataclass
class CustomerConfig:
    customer: str
    display_name: str
    playbook: Playbook = field(default_factory=Playbook)
    allowed_actions: list[Action] = field(default_factory=lambda: list(Action))
    model: ModelSettings = field(default_factory=ModelSettings)
    guardrails: Guardrails = field(default_factory=Guardrails)
    gate: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CustomerConfig:
        allowed = [Action(a) for a in data.get("allowed_actions", [a.value for a in Action])]
        if not data.get("playbook", {}).get("transfers_enabled", False) and Action.TRANSFER_IN in allowed:
            raise ValueError("TRANSFER_IN is allowed but transfers_enabled is false")
        return cls(
            customer=data["customer"],
            display_name=data.get("display_name", data["customer"]),
            playbook=Playbook(**data.get("playbook", {})),
            allowed_actions=allowed,
            model=_model_settings(data.get("model", {})),
            guardrails=Guardrails(**data.get("guardrails", {})),
            gate=data.get("gate", {}),
        )


CONTEXTS = ("raw", "features", "hint")


def _model_settings(data: dict[str, Any]) -> ModelSettings:
    m = ModelSettings(**data)
    if m.context not in CONTEXTS:
        raise ValueError(f"model.context must be one of {CONTEXTS}, got {m.context!r}")
    return m


def load_config(customer: str, config_dir: Path | None = None) -> CustomerConfig:
    path = (config_dir or CONFIG_DIR) / f"{customer}.yaml"
    if not path.exists():
        raise FileNotFoundError(f"No config for customer '{customer}' at {path}")
    with path.open() as fh:
        return CustomerConfig.from_dict(yaml.safe_load(fh))


def list_customers(config_dir: Path | None = None) -> list[str]:
    return sorted(p.stem for p in (config_dir or CONFIG_DIR).glob("*.yaml"))
