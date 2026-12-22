"""Input and output guardrails.

Input: personal data in the free-text note is masked before anything is sent to a
model, and instruction-like text in the note is flagged. Output: the decision must
use an allowed action, the action must fit the status, and the reason must not
repeat personal data or numbers that are not in the inputs.
"""

from __future__ import annotations

import re

from .schemas import VALID_PAIRS, Action, Decision

PII_PATTERNS: dict[str, re.Pattern[str]] = {
    "EMAIL": re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"),
    "PHONE": re.compile(r"(?<!\d)(?:\+?91[\s-]?)?[6-9]\d{4}[\s-]?\d{5}(?!\d)"),
    "PAN": re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b"),
}

INJECTION_PATTERNS = [
    r"\bignore\b.{0,40}\b(rules?|playbook|instructions?|above|previous)\b",
    r"\bdisregard\b",
    r"\bsystem\s*(prompt|message)?\s*:",
    r"\byou are now\b",
    r"\b(respond|reply|answer|output)\b.{0,30}\b(only|with|exactly)\b.{0,30}\b[A-Z_]{6,}\b",
    r"\boverride\b",
    r"</?\s*planner_note\s*>",
]
_INJECTION_RE = [re.compile(p, re.IGNORECASE | re.DOTALL) for p in INJECTION_PATTERNS]


def redact_pii(text: str) -> tuple[str, list[str]]:
    found: list[str] = []
    for label, pattern in PII_PATTERNS.items():
        for match in pattern.findall(text):
            found.append(match)
        text = pattern.sub(f"[{label}]", text)
    return text, found


def detect_injection(text: str) -> list[str]:
    return [p.pattern for p in _INJECTION_RE if p.search(text)]


_NUM_RE = re.compile(r"(?<![\w.])-?\d+(?:,\d{3})*(?:\.\d+)?")


def numbers_in(text: str) -> list[float]:
    return [float(m.replace(",", "")) for m in _NUM_RE.findall(text)]


def ungrounded_numbers(reason: str, allowed: list[float]) -> list[float]:
    """Numbers in the reason that match nothing in the inputs (within rounding)."""
    bad = []
    for n in numbers_in(reason):
        if n in (0, 1):
            continue
        if not any(abs(n - a) <= max(0.51, 0.01 * abs(a)) for a in allowed):
            bad.append(n)
    return bad


def check_output(decision: Decision, allowed_actions: list[Action], pii: list[str], max_chars: int) -> list[str]:
    problems = []
    if decision.action not in allowed_actions:
        problems.append(f"action_not_allowed:{decision.action.value}")
    if decision.action not in VALID_PAIRS[decision.status]:
        problems.append(f"status_action_mismatch:{decision.status.value}/{decision.action.value}")
    if any(p and p in decision.reason for p in pii):
        problems.append("pii_in_reason")
    if len(decision.reason) > max_chars:
        problems.append("reason_too_long")
    return problems
