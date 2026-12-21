"""assistant doctor: check that your open-model servers answer the way this project needs."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Callable

from .config import Settings


@dataclass
class Check:
    name: str
    ok: bool
    detail: str


def _get(url: str, key: str, opener: Callable, timeout: float = 10) -> dict:
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {key}"})
    with opener(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode() or "{}")


def _model_ids(body: dict) -> list[str]:
    return [str(m.get("id")) for m in body.get("data", []) if isinstance(m, dict)]


def check_llm(settings: Settings, opener: Callable = urllib.request.urlopen) -> list[Check]:
    from debrief.llm import OpenAICompatible, complete_json

    base = settings.llm_url.rstrip("/")
    checks: list[Check] = []
    try:
        ids = _model_ids(_get(base + "/models", settings.llm_key, opener))
        checks.append(Check("LLM server", True, f"{base} lists {len(ids)} model(s)"))
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return [Check("LLM server", False, f"no answer from {base}/models ({exc}). Is Ollama, vLLM or llama-server running?")]

    if not settings.llm_model:
        checks.append(Check("LLM_MODEL", False, "not set. Pick one of: " + (", ".join(ids[:8]) or "(none listed)")))
        return checks
    if ids and settings.llm_model not in ids:
        checks.append(Check("LLM_MODEL", False, f"{settings.llm_model} isn't in the server's list: {', '.join(ids[:8])}"))
        return checks
    checks.append(Check("LLM_MODEL", True, settings.llm_model))

    model = OpenAICompatible(settings.llm_url, settings.llm_model, settings.llm_key, timeout=300, opener=opener)
    start = time.monotonic()
    try:
        reply = complete_json(model, 'Reply with ONE JSON object: {"ok": true, "word": "<any fruit>"}',
                              "Say ok.")
        took = time.monotonic() - start
        good = reply.get("ok") is True
        checks.append(Check("JSON reply", good, f"{took:.1f}s, got {json.dumps(reply)[:80]}"))
        if good and took > 20:
            checks.append(Check("Speed", False, "over 20s for a tiny reply: fine for debriefs, too slow for calls"))
    except RuntimeError as exc:
        hint = "" if "Couldn't reach" in str(exc) or "returned" in str(exc) else (
            " The model must reply with JSON; check the server supports response_format json_object.")
        checks.append(Check("JSON reply", False, f"{exc}{hint}"))
    return checks


def check_stt(settings: Settings, opener: Callable = urllib.request.urlopen) -> list[Check]:
    base = settings.stt_url.rstrip("/")
    try:
        ids = _model_ids(_get(base + "/models", settings.stt_key, opener))
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return [Check("Speech-to-text server", False, f"no answer from {base}/models ({exc}). Only needed for calls.")]
    if ids and settings.stt_model not in ids:
        return [Check("Speech-to-text server", False, f"STT_MODEL {settings.stt_model} not listed: {', '.join(ids[:5])}")]
    return [Check("Speech-to-text server", True, f"{base}, model {settings.stt_model}")]


def check_optional_packages() -> list[Check]:
    out = []
    for module, extra, why in (("faster_whisper", "whisper", "transcribing audio files"),
                               ("pipecat", "calls", "phone calls")):
        try:
            __import__(module)
            out.append(Check(f"{module} installed", True, why))
        except ImportError:
            out.append(Check(f"{module} installed", False, f"pip install -e '.[{extra}]' for {why}"))
    return out


def run_doctor(settings: Settings, include_stt: bool = True, opener: Callable = urllib.request.urlopen) -> list[Check]:
    checks = check_llm(settings, opener)
    if include_stt:
        checks += check_stt(settings, opener)
    return checks + check_optional_packages()
