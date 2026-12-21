"""Phase 3 and 4 limits on who gets called, when, and how often.

sandbox (Phase 3): every call goes to SANDBOX_NUMBER, your own phone, whatever the order says.
live (Phase 4): only restaurants in your allowlist file, outside busy hours, a few calls a day,
and only after you approve the exact order.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, time
from pathlib import Path

from .order import E164_US, Order


@dataclass
class CallPolicy:
    mode: str = "sandbox"
    sandbox_number: str | None = None
    allowlist: dict[str, str] = field(default_factory=dict)  # phone -> restaurant name
    quiet_windows: list[str] = field(default_factory=list)  # "HH:MM-HH:MM", local time
    max_calls_per_day: int = 3
    max_call_seconds: int = 300

    @staticmethod
    def load_allowlist(path: Path) -> dict[str, str]:
        if not path.is_file():
            return {}
        data = json.loads(path.read_text(encoding="utf-8"))
        entries = data.get("restaurants", data) if isinstance(data, dict) else data
        out = {}
        for entry in entries:
            if isinstance(entry, dict) and E164_US.match(str(entry.get("phone", ""))):
                out[entry["phone"]] = entry.get("name", entry["phone"])
        return out

    def _in_quiet_window(self, now: datetime) -> str | None:
        for window in self.quiet_windows:
            try:
                start_s, end_s = window.split("-")
                start, end = time.fromisoformat(start_s.strip()), time.fromisoformat(end_s.strip())
            except ValueError:
                continue
            if start <= now.time() <= end:
                return window
        return None

    def dial_number(self, order: Order) -> str:
        return self.sandbox_number if self.mode == "sandbox" else order.phone

    def check(self, order: Order, now: datetime, calls_today: int) -> list[str]:
        problems = list(order.validate())
        if self.mode not in {"sandbox", "live"}:
            problems.append("CALL_MODE must be sandbox or live.")
        elif self.mode == "sandbox":
            if not self.sandbox_number or not E164_US.match(self.sandbox_number):
                problems.append("Sandbox mode needs SANDBOX_NUMBER set to your own phone, like +13125550123.")
        else:
            if order.phone not in self.allowlist:
                problems.append(f"{order.phone} isn't in your restaurants allowlist, so I won't call it.")
            window = self._in_quiet_window(now)
            if window:
                problems.append(f"It's a busy time for restaurants ({window}); try outside that window.")
        if calls_today >= self.max_calls_per_day:
            problems.append(f"Today's limit of {self.max_calls_per_day} calls is reached.")
        return problems
