"""Minimal client for any OpenAI-compatible chat endpoint (Ollama, vLLM, SGLang, llama.cpp, muse-inference)."""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Callable, Protocol


class ChatModel(Protocol):
    def complete(self, system: str, user: str) -> str: ...


@dataclass
class OpenAICompatible:
    base_url: str
    model: str
    api_key: str = "none"
    temperature: float = 0.2
    timeout: float = 600
    json_mode: bool = True
    opener: Callable = field(default=urllib.request.urlopen, repr=False)

    def complete(self, system: str, user: str) -> str:
        payload = {
            "model": self.model,
            "temperature": self.temperature,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        if self.json_mode:
            payload["response_format"] = {"type": "json_object"}
        req = urllib.request.Request(
            self.base_url.rstrip("/") + "/chat/completions",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.api_key}"},
            method="POST",
        )
        try:
            with self.opener(req, timeout=self.timeout) as resp:
                body = json.loads(resp.read().decode())
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode(errors="replace")[:500]
            raise RuntimeError(f"LLM server returned {exc.code}: {detail}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(
                f"Couldn't reach the LLM server at {self.base_url} ({exc.reason}). Is Ollama or vLLM running?"
            ) from exc
        return body["choices"][0]["message"]["content"] or ""


_THINK = re.compile(r"<think>.*?</think>", re.DOTALL)
_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)


def extract_json(text: str) -> dict:
    """Pull one JSON object out of a model reply that may carry reasoning or code fences."""
    text = _THINK.sub("", text).strip()
    fenced = _FENCE.search(text)
    if fenced:
        text = fenced.group(1).strip()
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start == -1 or end <= start:
            raise ValueError("no JSON object in the model's reply") from None
        value = json.loads(text[start : end + 1])
    if not isinstance(value, dict):
        raise ValueError("the model's reply is JSON but not an object")
    return value


def complete_json(model: ChatModel, system: str, user: str, retries: int = 1) -> dict:
    """Ask for JSON; on a bad reply, tell the model what went wrong and ask once more."""
    reply = model.complete(system, user)
    for attempt in range(retries + 1):
        try:
            return extract_json(reply)
        except (ValueError, json.JSONDecodeError) as exc:
            if attempt == retries:
                raise RuntimeError(f"The model didn't return valid JSON: {exc}") from exc
            reply = model.complete(
                system,
                user + f"\n\nYour last reply could not be parsed ({exc}). Reply with one JSON object only.",
            )
    raise AssertionError("unreachable")
