"""Transcript model and loaders for text transcripts (VTT, SRT, plain text)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Segment:
    index: int
    start: float  # seconds from the start of the recording
    end: float
    text: str
    speaker: str | None = None  # name from the platform's own captions, never a voiceprint


def fmt_time(seconds: float) -> str:
    seconds = max(0, int(seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def render_for_llm(segments: list[Segment]) -> str:
    """One line per segment, tagged with an id the model must cite as evidence."""
    lines = []
    for seg in segments:
        who = f" {seg.speaker}:" if seg.speaker else ""
        lines.append(f"[S{seg.index} {fmt_time(seg.start)}]{who} {seg.text}")
    return "\n".join(lines)


_TS = r"(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{1,3})"
_CUE = re.compile(rf"{_TS}\s*-->\s*{_TS}")
# Zoom and Teams VTT exports put the speaker first: "Jane Doe: text" or "<v Jane Doe>text"
_VOICE_TAG = re.compile(r"^<v\s+([^>]+)>(.*?)(?:</v>)?$")
_NAME_PREFIX = re.compile(r"^([A-Z][\w.'\- ]{0,60}?):\s+(.+)$")


def _secs(h: str | None, m: str, s: str, ms: str) -> float:
    return int(h or 0) * 3600 + int(m) * 60 + int(s) + int(ms.ljust(3, "0")) / 1000


def _split_speaker(text: str) -> tuple[str | None, str]:
    m = _VOICE_TAG.match(text)
    if m:
        return m.group(1).strip(), m.group(2).strip()
    m = _NAME_PREFIX.match(text)
    if m:
        return m.group(1).strip(), m.group(2).strip()
    return None, text


def parse_cues(raw: str) -> list[Segment]:
    """Parse WebVTT or SRT text into segments."""
    segments: list[Segment] = []
    lines = raw.replace("\r\n", "\n").split("\n")
    i = 0
    while i < len(lines):
        m = _CUE.search(lines[i])
        if not m:
            i += 1
            continue
        start = _secs(*m.group(1, 2, 3, 4))
        end = _secs(*m.group(5, 6, 7, 8))
        i += 1
        body = []
        while i < len(lines) and lines[i].strip():
            body.append(lines[i].strip())
            i += 1
        text = " ".join(body).strip()
        if not text:
            continue
        speaker, text = _split_speaker(text)
        segments.append(Segment(len(segments), start, end, text, speaker))
    return segments


def parse_plain(raw: str) -> list[Segment]:
    """Plain text: one segment per non-empty line, with no real timestamps."""
    segments = []
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        speaker, text = _split_speaker(line)
        n = len(segments)
        segments.append(Segment(n, float(n), float(n + 1), text, speaker))
    return segments


TEXT_SUFFIXES = {".vtt", ".srt", ".txt"}


def load_text_transcript(path: Path) -> list[Segment]:
    raw = path.read_text(encoding="utf-8", errors="replace")
    if path.suffix.lower() in {".vtt", ".srt"}:
        return parse_cues(raw)
    return parse_plain(raw)
