"""Turn segments into a checked debrief: chunk, ask the model, merge, verify evidence."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from . import prompts
from .llm import ChatModel, complete_json
from .transcript import Segment, render_for_llm

LIST_KEYS = ("decisions", "action_items", "open_questions", "for_me")
_TAGGED = re.compile(r"S(\d+)")
_BARE = re.compile(r"\s*\[?(\d+)\]?\s*")


@dataclass
class Debrief:
    title: str
    summary: str
    decisions: list[dict] = field(default_factory=list)
    action_items: list[dict] = field(default_factory=list)
    open_questions: list[dict] = field(default_factory=list)
    for_me: list[dict] = field(default_factory=list)
    # Items the model gave with no evidence that exists in the transcript. Kept, but flagged.
    unverified: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "title": self.title,
            "summary": self.summary,
            **{k: getattr(self, k) for k in LIST_KEYS},
            "unverified": self.unverified,
        }


def chunk_segments(segments: list[Segment], max_chars: int) -> list[list[Segment]]:
    """Split on segment boundaries so each chunk's rendered text stays under max_chars."""
    chunks: list[list[Segment]] = []
    current: list[Segment] = []
    size = 0
    for seg in segments:
        line = len(render_for_llm([seg])) + 1
        if current and size + line > max_chars:
            chunks.append(current)
            current, size = [], 0
        current.append(seg)
        size += line
    if current:
        chunks.append(current)
    return chunks


def _clean_evidence(raw, valid: set[int]) -> list[str]:
    ids = raw if isinstance(raw, list) else [raw]
    out = []
    for item in ids:
        text = str(item)
        m = _TAGGED.search(text) or _BARE.fullmatch(text)
        if m and int(m.group(1)) in valid:
            tag = f"S{int(m.group(1))}"
            if tag not in out:
                out.append(tag)
    return out


def verify(raw: dict, segments: list[Segment]) -> Debrief:
    """Normalize the model's JSON and check every evidence id against the transcript."""
    valid = {s.index for s in segments}
    result = Debrief(
        title=str(raw.get("title") or "Meeting debrief").strip(),
        summary=str(raw.get("summary") or "").strip(),
    )
    for key in LIST_KEYS:
        items = raw.get(key) or []
        if not isinstance(items, list):
            continue
        for item in items:
            if isinstance(item, str):
                item = {"text": item}
            if not isinstance(item, dict):
                continue
            item = dict(item)
            label = str(item.get("text") or item.get("task") or "").strip()
            if not label:
                continue
            item["evidence"] = _clean_evidence(item.get("evidence", []), valid)
            if item["evidence"]:
                getattr(result, key).append(item)
            else:
                result.unverified.append({"section": key, **item})
    return result


def build_debrief(segments: list[Segment], model: ChatModel, me: str, max_chars: int = 48_000) -> Debrief:
    if not segments:
        raise ValueError("The transcript is empty.")
    chunks = chunk_segments(segments, max_chars)
    partials = []
    for n, chunk in enumerate(chunks, start=1):
        user = prompts.chunk_prompt(me, render_for_llm(chunk), n, len(chunks))
        partials.append(complete_json(model, prompts.SYSTEM, user))

    if len(partials) == 1:
        merged = partials[0]
    else:
        merged = complete_json(
            model,
            prompts.MERGE_SYSTEM,
            prompts.merge_prompt(me, json.dumps(partials, ensure_ascii=False, indent=1)),
        )
    return verify(merged, segments)
