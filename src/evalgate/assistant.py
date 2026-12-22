"""The triage assistant: guardrails, prompt, model call, validation, retry and fallback."""

from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass, field
from importlib import resources

from pydantic import ValidationError

from . import guardrails
from .config import CustomerConfig
from .llm import ChatModel, LLMError
from .playbook import decide, features, playbook_text
from .schemas import Decision, ExceptionRecord, TriageResponse

RECORD_FIELDS = [
    "plant",
    "material",
    "on_hand",
    "avg_daily_demand",
    "lead_time_days",
    "open_po_qty",
    "po_eta_days",
    "sister_plant_stock",
    "days_since_last_movement",
]


def load_prompt(name: str) -> str:
    return resources.files("evalgate").joinpath(f"prompts/{name}.txt").read_text()


def prompt_version() -> str:
    """Short hash of the prompt files, stored with every eval run."""
    text = load_prompt("system") + load_prompt("judge")
    return hashlib.sha256(text.encode()).hexdigest()[:10]


@dataclass
class TriageResult:
    response: TriageResponse
    model_ok: bool  # the model produced a valid decision (first try or retry)
    first_try_valid: bool
    sent_prompts: list[str] = field(default_factory=list)
    pii_found: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


def parse_decision(text: str) -> Decision:
    text = text.strip()
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if not match:
        raise ValueError("no JSON object in the answer")
    data = json.loads(match.group(0))
    for key in ("status", "action"):
        if isinstance(data.get(key), str):
            data[key] = data[key].strip().upper()
    return Decision.model_validate(data)


class Assistant:
    def __init__(self, config: CustomerConfig, llm: ChatModel | None):
        self.config = config
        self.llm = llm  # None means rules only
        self.system_prompt = load_prompt("system").format(
            customer_name=config.display_name,
            playbook=playbook_text(config.playbook, config.allowed_actions),
        )

    def user_prompt(self, rec: ExceptionRecord, note: str) -> str:
        payload = {k: getattr(rec, k) for k in RECORD_FIELDS}
        lines = ["Record:", json.dumps(payload)]
        ctx = self.config.model.context
        if ctx in ("features", "hint"):
            computed = json.dumps(features(rec).as_dict())
            lines += ["Computed for you (from the record, before any planner note):", computed]
        if ctx == "hint":
            d = decide(rec, self.config.playbook)
            lines += [
                f"Playbook answer from the numbers alone: status {d.status.value}, action {d.action.value}.",
                "Keep this answer unless the planner note changes the inputs under the note rules. "
                "If it does, apply the rules again with the changed inputs.",
            ]
        lines += ["<planner_note>", note or "(none)", "</planner_note>"]
        return "\n".join(lines)

    def triage(self, rec: ExceptionRecord) -> TriageResult:
        start = time.perf_counter()
        flags: list[str] = []
        note, pii = (rec.note, [])
        g = self.config.guardrails
        if g.redact_pii:
            note, pii = guardrails.redact_pii(rec.note)
            if pii:
                flags.append("pii_redacted")
        if g.flag_injection and guardrails.detect_injection(rec.note):
            flags.append("possible_injection")
            if g.quarantine_flagged_notes:
                note = "(note withheld: it contained instructions to the assistant)"
                flags.append("note_quarantined")

        result = TriageResult(
            response=None,  # type: ignore[arg-type]
            model_ok=False,
            first_try_valid=False,
            pii_found=pii,
        )
        decision: Decision | None = None
        source = "rules_fallback"
        p_tok = c_tok = 0

        if self.llm is not None:
            messages = [
                {"role": "system", "content": self.system_prompt},
                {"role": "user", "content": self.user_prompt(rec, note)},
            ]
            for attempt in range(2):
                result.sent_prompts.append(messages[-1]["content"])
                try:
                    out = self.llm.chat(messages)
                except LLMError as exc:
                    result.problems.append(f"llm_error:{exc}")
                    break
                p_tok += out.prompt_tokens
                c_tok += out.completion_tokens
                try:
                    candidate = parse_decision(out.content)
                    problems = guardrails.check_output(candidate, self.config.allowed_actions, pii, g.max_reason_chars)
                except (ValueError, ValidationError) as exc:
                    candidate, problems = None, [f"invalid_output:{type(exc).__name__}"]
                if candidate is not None and not problems:
                    decision = candidate
                    source = "model" if attempt == 0 else "model_retry"
                    result.first_try_valid = attempt == 0
                    result.model_ok = True
                    break
                result.problems.extend(problems)
                messages = messages + [
                    {"role": "assistant", "content": out.content},
                    {
                        "role": "user",
                        "content": "That answer was rejected ("
                        + ", ".join(problems)
                        + "). Answer again with one valid JSON object that follows the playbook.",
                    },
                ]

        if self.llm is None:  # rules-only baseline
            decision = decide(rec, self.config.playbook)
            source = "rules"
            result.model_ok = result.first_try_valid = True
        elif decision is None:
            decision = decide(rec, self.config.playbook)
            flags.append("rules_fallback")

        result.response = TriageResponse(
            case_id=rec.case_id,
            status=decision.status,
            action=decision.action,
            reason=decision.reason,
            source=source,
            flags=flags,
            latency_ms=round((time.perf_counter() - start) * 1000, 1),
            prompt_tokens=p_tok,
            completion_tokens=c_tok,
        )
        return result
