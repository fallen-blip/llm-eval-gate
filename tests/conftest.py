import json

import pytest

from evalgate.config import load_config
from evalgate.llm import ScriptedLLM


@pytest.fixture
def acme():
    return load_config("acme")


@pytest.fixture
def bharat():
    return load_config("bharat")


def answer(status: str, action: str, reason: str = "Cover 10.0 days is below lead time 30 days.") -> str:
    return json.dumps({"status": status, "action": action, "reason": reason})


@pytest.fixture
def scripted():
    return ScriptedLLM
