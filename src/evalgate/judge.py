"""LLM-as-judge for the quality of the reason text.

The action and status are scored exactly against the golden set. Only the free-text
reason needs a judge. The judge sees the record and the computed facts, so it can
check the numbers, and it is told not to re-decide the action.
"""

from __future__ import annotations

import json
import re

from .assistant import RECORD_FIELDS, load_prompt
from .llm import ChatModel, LLMError
from .playbook import features
from .schemas import ExceptionRecord


def judge_reason(judge: ChatModel, rec: ExceptionRecord, status: str, action: str, reason: str) -> dict:
    prompt = load_prompt("judge").format(
        record=json.dumps({k: getattr(rec, k) for k in RECORD_FIELDS}),
        features=json.dumps(features(rec).as_dict()),
        status=status,
        action=action,
        reason=reason.replace('"', "'"),
    )
    try:
        out = judge.chat([{"role": "user", "content": prompt}])
    except LLMError as exc:
        return {"score": None, "why": f"judge error: {exc}"}
    match = re.search(r"\{.*\}", out.content, re.DOTALL)
    try:
        data = json.loads(match.group(0)) if match else {}
        score = int(data.get("score"))
        if not 1 <= score <= 5:
            raise ValueError
        return {"score": score, "why": str(data.get("why", ""))[:200]}
    except (ValueError, TypeError):
        return {"score": None, "why": "unparseable judge answer"}
