"""Write the debrief and transcript as Markdown and JSON."""

from __future__ import annotations

import json
from pathlib import Path

from .core import Debrief
from .transcript import Segment, fmt_time

SECTIONS = (
    ("for_me", "For you"),
    ("decisions", "Decisions"),
    ("action_items", "Action items"),
    ("open_questions", "Open questions"),
)


def _cite(evidence: list[str], times: dict[str, str]) -> str:
    return ", ".join(f"{e} {times[e]}" for e in evidence if e in times)


def _line(key: str, item: dict, times: dict[str, str]) -> str:
    if key == "action_items":
        text = item.get("task") or item.get("text", "")
        extra = [f"owner: {item['owner']}" if item.get("owner") else "owner: not said"]
        if item.get("due"):
            extra.append(f"due: {item['due']}")
        text = f"{text} ({'; '.join(extra)})"
    else:
        text = item.get("text", "")
    cite = _cite(item.get("evidence", []), times)
    return f"- {text}" + (f" [{cite}]" if cite else "")


def debrief_markdown(debrief: Debrief, segments: list[Segment]) -> str:
    times = {f"S{s.index}": fmt_time(s.start) for s in segments}
    out = [f"# {debrief.title}", "", debrief.summary or "_No summary returned._", ""]
    for key, heading in SECTIONS:
        items = getattr(debrief, key)
        out += [f"## {heading}", ""]
        out += [_line(key, it, times) for it in items] or ["- Nothing."]
        out.append("")
    if debrief.unverified:
        out += ["## Unverified", "", "The model gave these without evidence that exists in the transcript. Check before relying on them.", ""]
        out += [_line(it.get("section", ""), it, times) for it in debrief.unverified]
        out.append("")
    out.append("Evidence ids like S12 point to lines in transcript.md.")
    return "\n".join(out) + "\n"


def transcript_markdown(segments: list[Segment]) -> str:
    lines = ["# Transcript", ""]
    for s in segments:
        who = f" **{s.speaker}:**" if s.speaker else ""
        lines.append(f"- `S{s.index} {fmt_time(s.start)}`{who} {s.text}")
    return "\n".join(lines) + "\n"


def write_outputs(out_dir: Path, debrief: Debrief, segments: list[Segment]) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    files = {
        "debrief.md": debrief_markdown(debrief, segments),
        "debrief.json": json.dumps(debrief.to_dict(), ensure_ascii=False, indent=2) + "\n",
        "transcript.md": transcript_markdown(segments),
    }
    written = []
    for name, content in files.items():
        path = out_dir / name
        path.write_text(content, encoding="utf-8")
        written.append(path)
    return written
