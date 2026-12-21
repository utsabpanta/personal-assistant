"""Local memory: meetings, transcripts, debriefs, action items and calls, in one SQLite file.

Transcripts are the sensitive part, so they're purged after KEEP_TRANSCRIPT_DAYS
while debriefs and action items stay. No audio and no voice data is ever stored.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from debrief.core import Debrief
from debrief.transcript import Segment

SCHEMA = """
CREATE TABLE IF NOT EXISTS meetings (
    id TEXT PRIMARY KEY,
    title TEXT,
    platform TEXT,
    native_id TEXT,
    source TEXT,
    attendees TEXT DEFAULT '[]',
    started_at TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS segments (
    meeting_id TEXT NOT NULL REFERENCES meetings(id) ON DELETE CASCADE,
    idx INTEGER NOT NULL,
    start REAL, "end" REAL, speaker TEXT, text TEXT NOT NULL,
    PRIMARY KEY (meeting_id, idx)
);
CREATE TABLE IF NOT EXISTS debriefs (
    meeting_id TEXT PRIMARY KEY REFERENCES meetings(id) ON DELETE CASCADE,
    title TEXT, summary TEXT, body TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    meeting_id TEXT NOT NULL REFERENCES meetings(id) ON DELETE CASCADE,
    kind TEXT NOT NULL, text TEXT NOT NULL, owner TEXT, due TEXT,
    status TEXT NOT NULL DEFAULT 'open', evidence TEXT DEFAULT '[]'
);
CREATE TABLE IF NOT EXISTS calls (
    id TEXT PRIMARY KEY,
    restaurant TEXT, phone TEXT, mode TEXT, order_json TEXT NOT NULL,
    status TEXT NOT NULL, outcome_json TEXT, created_at TEXT NOT NULL
);
"""

FTS = """
CREATE VIRTUAL TABLE IF NOT EXISTS search USING fts5(kind, ref, meeting_id UNINDEXED, text);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class Hit:
    kind: str  # "segment" | "debrief" | "item"
    meeting_id: str
    ref: str
    text: str
    meeting_title: str | None = None


class Store:
    def __init__(self, path: Path | str):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path))
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys = ON")
        self.db.executescript(SCHEMA)
        try:
            self.db.executescript(FTS)
            self.fts = True
        except sqlite3.OperationalError:  # SQLite built without FTS5
            self.fts = False
        self.db.commit()

    # ---- meetings -----------------------------------------------------------------
    def save_meeting(self, meeting_id: str, segments: list[Segment], debrief: Debrief, *, title: str | None = None,
                     platform: str | None = None, native_id: str | None = None, source: str = "",
                     attendees: list[str] | None = None, started_at: str | None = None) -> None:
        attendees = attendees or sorted({s.speaker for s in segments if s.speaker})
        with self.db:
            self.delete_meeting(meeting_id, commit=False)
            self.db.execute(
                "INSERT INTO meetings (id, title, platform, native_id, source, attendees, started_at, created_at)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (meeting_id, title or debrief.title, platform, native_id, source,
                 json.dumps(attendees), started_at or _now(), _now()),
            )
            self.db.executemany(
                'INSERT INTO segments (meeting_id, idx, start, "end", speaker, text) VALUES (?,?,?,?,?,?)',
                [(meeting_id, s.index, s.start, s.end, s.speaker, s.text) for s in segments],
            )
            self.db.execute(
                "INSERT INTO debriefs (meeting_id, title, summary, body, created_at) VALUES (?,?,?,?,?)",
                (meeting_id, debrief.title, debrief.summary, json.dumps(debrief.to_dict()), _now()),
            )
            for kind in ("decisions", "action_items", "open_questions", "for_me"):
                for item in getattr(debrief, kind):
                    text = item.get("task") or item.get("text", "")
                    self.db.execute(
                        "INSERT INTO items (meeting_id, kind, text, owner, due, evidence) VALUES (?,?,?,?,?,?)",
                        (meeting_id, kind, text, item.get("owner"), item.get("due"),
                         json.dumps(item.get("evidence", []))),
                    )
                    self._index("item", f"{kind}", meeting_id, f"{text} {item.get('owner') or ''}")
            self._index("debrief", "summary", meeting_id, f"{debrief.title}. {debrief.summary}")
            for s in segments:
                self._index("segment", f"S{s.index}", meeting_id, f"{s.speaker or ''}: {s.text}")

    def _index(self, kind: str, ref: str, meeting_id: str, text: str) -> None:
        if self.fts:
            self.db.execute("INSERT INTO search (kind, ref, meeting_id, text) VALUES (?,?,?,?)",
                            (kind, ref, meeting_id, text))

    def delete_meeting(self, meeting_id: str, commit: bool = True) -> None:
        self.db.execute("DELETE FROM meetings WHERE id = ?", (meeting_id,))
        if self.fts:
            self.db.execute("DELETE FROM search WHERE meeting_id = ?", (meeting_id,))
        if commit:
            self.db.commit()

    def meeting(self, meeting_id: str) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM meetings WHERE id = ?", (meeting_id,)).fetchone()

    def segments(self, meeting_id: str) -> list[Segment]:
        rows = self.db.execute(
            'SELECT idx, start, "end", speaker, text FROM segments WHERE meeting_id = ? ORDER BY idx', (meeting_id,)
        ).fetchall()
        return [Segment(r["idx"], r["start"], r["end"], r["text"], r["speaker"]) for r in rows]

    def debrief(self, meeting_id: str) -> dict | None:
        row = self.db.execute("SELECT body FROM debriefs WHERE meeting_id = ?", (meeting_id,)).fetchone()
        return json.loads(row["body"]) if row else None

    def recent_meetings(self, limit: int = 10) -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM meetings ORDER BY started_at DESC LIMIT ?", (limit,)).fetchall()

    # ---- action items -------------------------------------------------------------
    def open_items(self, owner: str | None = None, kind: str = "action_items") -> list[sqlite3.Row]:
        sql = ("SELECT items.*, meetings.title AS meeting_title, meetings.started_at FROM items "
               "JOIN meetings ON meetings.id = items.meeting_id WHERE items.status = 'open' AND kind = ?")
        args: list = [kind]
        if owner:
            sql += " AND lower(coalesce(owner, '')) LIKE ?"
            args.append(f"%{owner.lower()}%")
        return self.db.execute(sql + " ORDER BY meetings.started_at DESC", args).fetchall()

    def set_item_status(self, item_id: int, status: str) -> bool:
        with self.db:
            cur = self.db.execute("UPDATE items SET status = ? WHERE id = ?", (status, item_id))
        return cur.rowcount == 1

    # ---- search -------------------------------------------------------------------
    def search(self, query: str, limit: int = 20) -> list[Hit]:
        words = [w for w in "".join(c if c.isalnum() else " " for c in query).split() if len(w) > 1]
        if not words:
            return []
        if self.fts:
            match = " OR ".join(f'"{w}"' for w in words)
            rows = self.db.execute(
                "SELECT search.kind, search.ref, search.meeting_id, search.text, meetings.title FROM search "
                "LEFT JOIN meetings ON meetings.id = search.meeting_id WHERE search MATCH ? "
                "ORDER BY bm25(search) LIMIT ?", (match, limit)).fetchall()
            return [Hit(r[0], r[2], r[1], r[3], r[4]) for r in rows]
        like = " OR ".join("lower(text) LIKE ?" for _ in words)
        rows = self.db.execute(
            f"SELECT segments.meeting_id, idx, speaker, text, meetings.title FROM segments "
            f"JOIN meetings ON meetings.id = segments.meeting_id WHERE {like} LIMIT ?",
            [f"%{w.lower()}%" for w in words] + [limit]).fetchall()
        return [Hit("segment", r[0], f"S{r[1]}", f"{r[2] or ''}: {r[3]}", r[4]) for r in rows]

    def meetings_with(self, name: str, limit: int = 5) -> list[sqlite3.Row]:
        return self.db.execute(
            "SELECT * FROM meetings WHERE lower(attendees) LIKE ? ORDER BY started_at DESC LIMIT ?",
            (f"%{name.lower()}%", limit)).fetchall()

    # ---- retention ----------------------------------------------------------------
    def purge_transcripts(self, older_than_days: int) -> int:
        """Delete transcript lines older than N days. Debriefs and items stay."""
        cutoff = (datetime.now(timezone.utc) - timedelta(days=older_than_days)).isoformat(timespec="seconds")
        with self.db:
            ids = [r[0] for r in self.db.execute("SELECT id FROM meetings WHERE created_at < ?", (cutoff,))]
            for mid in ids:
                self.db.execute("DELETE FROM segments WHERE meeting_id = ?", (mid,))
                if self.fts:
                    self.db.execute("DELETE FROM search WHERE meeting_id = ? AND kind = 'segment'", (mid,))
        return len(ids)

    # ---- calls --------------------------------------------------------------------
    def record_call(self, call_id: str, restaurant: str, phone: str, mode: str, order: dict, status: str) -> None:
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO calls (id, restaurant, phone, mode, order_json, status, created_at)"
                " VALUES (?,?,?,?,?,?,?)", (call_id, restaurant, phone, mode, json.dumps(order), status, _now()))

    def finish_call(self, call_id: str, status: str, outcome: dict) -> None:
        with self.db:
            self.db.execute("UPDATE calls SET status = ?, outcome_json = ? WHERE id = ?",
                            (status, json.dumps(outcome), call_id))

    def calls_since(self, since: datetime, mode: str | None = None) -> int:
        sql, args = "SELECT count(*) FROM calls WHERE created_at >= ?", [since.astimezone(timezone.utc).isoformat()]
        if mode:
            sql += " AND mode = ?"
            args.append(mode)
        return self.db.execute(sql, args).fetchone()[0]

    def close(self) -> None:
        self.db.close()
