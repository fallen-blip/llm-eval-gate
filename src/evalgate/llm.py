"""Small client for OpenAI-compatible chat completion endpoints (Ollama, vLLM, OpenAI, Azure).

Plain httpx, no vendor SDK. `ScriptedLLM` replays canned answers for tests.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

import httpx


class LLMError(RuntimeError):
    pass


@dataclass
class ChatResult:
    content: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_s: float = 0.0


class ChatModel(Protocol):
    name: str

    def chat(self, messages: list[dict[str, str]]) -> ChatResult: ...


class OpenAICompatible:
    def __init__(
        self,
        name: str,
        base_url: str,
        temperature: float = 0.0,
        max_tokens: int = 300,
        timeout_s: float = 120.0,
        json_mode: bool = True,
        api_key: str | None = None,
        retries: int = 2,
    ) -> None:
        self.name = name
        self.base_url = base_url.rstrip("/")
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.json_mode = json_mode
        self.retries = retries
        key = api_key if api_key is not None else os.environ.get("LLM_API_KEY", "")
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        self._client = httpx.Client(timeout=timeout_s, headers=headers)

    def chat(self, messages: list[dict[str, str]]) -> ChatResult:
        body: dict[str, object] = {
            "model": self.name,
            "messages": messages,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
            "seed": 7,
        }
        if self.json_mode:
            body["response_format"] = {"type": "json_object"}
        last: Exception | None = None
        for attempt in range(self.retries + 1):
            start = time.perf_counter()
            try:
                resp = self._client.post(f"{self.base_url}/chat/completions", json=body)
                if resp.status_code == 429 or resp.status_code >= 500:
                    raise LLMError(f"HTTP {resp.status_code}")
                resp.raise_for_status()
                data = resp.json()
                usage = data.get("usage") or {}
                return ChatResult(
                    content=data["choices"][0]["message"].get("content") or "",
                    prompt_tokens=int(usage.get("prompt_tokens", 0)),
                    completion_tokens=int(usage.get("completion_tokens", 0)),
                    latency_s=time.perf_counter() - start,
                )
            except (httpx.HTTPError, LLMError, KeyError, ValueError) as exc:
                last = exc
                time.sleep(min(2**attempt, 8))
        raise LLMError(f"{self.name} failed after {self.retries + 1} tries: {last}")

    def ping(self) -> bool:
        try:
            self.chat([{"role": "user", "content": 'Reply with {"ok": true}'}])
            return True
        except LLMError:
            return False


class ScriptedLLM:
    """Returns answers from a list or a function. For tests and offline demos."""

    def __init__(self, answers: list[str] | Callable[[list[dict[str, str]]], str], name: str = "scripted"):
        self.name = name
        self._answers = answers
        self.calls: list[list[dict[str, str]]] = []

    def chat(self, messages: list[dict[str, str]]) -> ChatResult:
        self.calls.append(messages)
        if callable(self._answers):
            text = self._answers(messages)
        else:
            if not self._answers:
                raise LLMError("no scripted answers left")
            text = self._answers.pop(0)
        return ChatResult(content=text, prompt_tokens=100, completion_tokens=40, latency_s=0.01)
