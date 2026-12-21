"""Client for a self-hosted Vexa meeting bot (Apache-2.0; Google Meet, Teams, Zoom).

Endpoints follow Vexa 0.12's docs: POST /bots, GET /transcripts/{platform}/{id},
DELETE /bots/{platform}/{id}, with an X-API-Key header.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from typing import Callable

from debrief.transcript import Segment

PLATFORMS = ("google_meet", "zoom", "teams")


class VexaError(RuntimeError):
    def __init__(self, status: int, detail: str):
        super().__init__(f"Vexa returned {status}: {detail}")
        self.status = status


class NotSupported(VexaError):
    pass


@dataclass(frozen=True)
class MeetingRef:
    platform: str
    native_id: str
    passcode: str | None = None
    url: str | None = None

    @property
    def key(self) -> str:
        return f"{self.platform}:{self.native_id}"


_MEET = re.compile(r"meet\.google\.com/([a-z]{3,4}-[a-z]{3,4}-[a-z]{3,4})", re.I)
_ZOOM = re.compile(r"zoom\.us/(?:j|wc/join|w)/(\d{9,12})", re.I)
_TEAMS_NEW = re.compile(r"teams\.(?:microsoft|live)\.com/meet/(\d{9,15})", re.I)


def parse_meeting(text: str, platform: str | None = None, passcode: str | None = None) -> MeetingRef:
    """Accept a join URL, or a platform:id pair, or (with platform=) a bare meeting id."""
    text = text.strip()
    if m := _MEET.search(text):
        return MeetingRef("google_meet", m.group(1).lower(), None, text)
    if m := _ZOOM.search(text):
        return MeetingRef("zoom", m.group(1), passcode, text)
    if m := _TEAMS_NEW.search(text):
        query = urllib.parse.parse_qs(urllib.parse.urlparse(text).query)
        return MeetingRef("teams", m.group(1), passcode or (query.get("p") or [None])[0], text)
    if ":" in text and text.split(":", 1)[0] in PLATFORMS:
        plat, mid = text.split(":", 1)
        return MeetingRef(plat, mid.strip(), passcode)
    if platform in PLATFORMS:
        return MeetingRef(platform, text.replace(" ", ""), passcode)
    raise ValueError(
        "Couldn't tell the meeting from that. Pass a Meet, Zoom or Teams join link, "
        "or platform:id such as teams:9876543210 with --passcode."
    )


def _raw_time(value) -> float | datetime | None:
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(value)
    except (TypeError, ValueError):
        pass
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def segments_from_vexa(raw: list[dict], include_drafts: bool = False) -> list[Segment]:
    """Turn Vexa transcript segments into numbered Segments, oldest first.

    Times may be seconds from the start or ISO timestamps; timestamps are made
    relative to the earliest one.
    """
    rows = []
    for seg in raw:
        if not include_drafts and seg.get("completed") is False:
            continue
        text = str(seg.get("text") or "").strip()
        if not text:
            continue
        start = _raw_time(seg.get("start", seg.get("absolute_start_time")))
        end = _raw_time(seg.get("end", seg.get("absolute_end_time")))
        speaker = (seg.get("speaker") or "").strip() or None
        rows.append([start, end if end is not None else start, speaker, text])
    stamps = [t for r in rows for t in r[:2] if isinstance(t, datetime)]
    origin = min(stamps) if stamps else None

    def secs(t) -> float:
        if isinstance(t, datetime):
            return max(0.0, (t - origin).total_seconds())
        return float(t or 0.0)

    rows = [(secs(s), secs(e), sp, t) for s, e, sp, t in rows]
    rows.sort(key=lambda r: r[0])
    return [Segment(i, s, e, t, sp) for i, (s, e, sp, t) in enumerate(rows)]


class VexaClient:
    def __init__(self, base_url: str, api_key: str | None,
                 opener: Callable = urllib.request.urlopen, timeout: float = 30):
        if not api_key:
            raise SystemExit("Set VEXA_API_KEY (self-hosted `make all` prints one).")
        self.base = base_url.rstrip("/")
        self.key = api_key
        self.opener = opener
        self.timeout = timeout

    def _request(self, method: str, path: str, body: dict | None = None) -> dict | list | None:
        data = json.dumps(body).encode() if body is not None else None
        headers = {"X-API-Key": self.key}
        if data is not None:
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        try:
            with self.opener(req, timeout=self.timeout) as resp:
                raw = resp.read().decode()
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode(errors="replace")[:300]
            if exc.code in (404, 405, 501) and "/speak" in path:
                raise NotSupported(exc.code, "this Vexa build can't speak in meetings") from exc
            raise VexaError(exc.code, detail) from exc
        except urllib.error.URLError as exc:
            raise VexaError(0, f"couldn't reach {self.base} ({exc.reason})") from exc
        return json.loads(raw) if raw.strip() else None

    def send_bot(self, ref: MeetingRef, bot_name: str, language: str | None = None,
                 max_alone_minutes: int = 5) -> dict:
        body: dict = {
            "platform": ref.platform,
            "native_meeting_id": ref.native_id,
            "bot_name": bot_name,
            "automatic_leave": {"max_time_left_alone": max_alone_minutes * 60_000},
        }
        if ref.passcode:
            body["passcode"] = ref.passcode
        if ref.url and ref.platform == "zoom":
            body["meeting_url"] = ref.url  # keeps a Zoom pwd= in the link
        if language:
            body["language"] = language
        return self._request("POST", "/bots", body) or {}

    def transcript(self, ref: MeetingRef, include_drafts: bool = False) -> list[Segment]:
        body = self._request("GET", f"/transcripts/{ref.platform}/{urllib.parse.quote(ref.native_id)}") or {}
        raw = body.get("segments", []) if isinstance(body, dict) else body
        return segments_from_vexa(raw or [], include_drafts)

    def stop_bot(self, ref: MeetingRef) -> None:
        try:
            self._request("DELETE", f"/bots/{ref.platform}/{urllib.parse.quote(ref.native_id)}")
        except VexaError as exc:
            if exc.status != 404:  # already gone is fine
                raise

    def speak(self, ref: MeetingRef, text: str) -> None:
        """Say a line in the meeting. Vexa 0.12's open build returns 404 here (NotSupported)."""
        self._request("POST", f"/bots/{ref.platform}/{urllib.parse.quote(ref.native_id)}/speak", {"text": text})
