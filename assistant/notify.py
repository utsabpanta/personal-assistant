"""How the assistant reaches you: plain notices, and approvals that wait for your yes.

Every outbound action (placing a call, sending a bot to a meeting you won't attend)
goes through an Approver. The default answer is no: a timeout, an error, or a
non-interactive terminal all count as declined.
"""

from __future__ import annotations

import json
import secrets
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Callable, Protocol

from .config import Settings


class Notifier(Protocol):
    def send(self, text: str) -> None: ...


class Approver(Protocol):
    def approve(self, summary: str) -> bool: ...


class ConsoleNotifier:
    def __init__(self, stream=None):
        self.stream = stream or sys.stdout

    def send(self, text: str) -> None:
        print(text, file=self.stream, flush=True)


class FileNotifier:
    def __init__(self, path: Path):
        self.path = path

    def send(self, text: str) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(f"--- {datetime.now().isoformat(timespec='seconds')}\n{text}\n")


class ConsoleApprover:
    """Asks in the terminal. Anything but an explicit yes is a no."""

    def __init__(self, input_fn: Callable[[str], str] = input, interactive: bool | None = None):
        self.input_fn = input_fn
        self.interactive = sys.stdin.isatty() if interactive is None else interactive

    def approve(self, summary: str) -> bool:
        if not self.interactive:
            print("Not approved: no terminal to ask in. Use NOTIFY=telegram for approvals.", file=sys.stderr)
            return False
        print(summary)
        try:
            answer = self.input_fn("Approve? Type yes to go ahead: ")
        except EOFError:
            return False
        return answer.strip().lower() in {"yes", "y"}


class TelegramClient:
    """Tiny Telegram Bot API client (urllib only)."""

    def __init__(self, token: str, opener: Callable = urllib.request.urlopen):
        self.base = f"https://api.telegram.org/bot{token}/"
        self.opener = opener

    def call(self, method: str, params: dict, timeout: float = 40) -> dict:
        data = urllib.parse.urlencode(
            {k: json.dumps(v) if isinstance(v, (dict, list)) else v for k, v in params.items()}
        ).encode()
        with self.opener(urllib.request.Request(self.base + method, data=data), timeout=timeout) as resp:
            body = json.loads(resp.read().decode())
        if not body.get("ok"):
            raise RuntimeError(f"Telegram {method} failed: {body.get('description')}")
        return body.get("result")


class TelegramNotifier:
    def __init__(self, client: TelegramClient, chat_id: str):
        self.client, self.chat_id = client, str(chat_id)

    def send(self, text: str) -> None:
        # Telegram caps a message at 4096 characters.
        for start in range(0, max(len(text), 1), 4000):
            self.client.call("sendMessage", {"chat_id": self.chat_id, "text": text[start : start + 4000]})


class TelegramApprover:
    """Sends Approve and Decline buttons and waits for your tap.

    Only a tap from the configured chat counts, and only on this request's buttons.
    """

    def __init__(self, client: TelegramClient, chat_id: str, timeout_s: float = 600,
                 clock: Callable[[], float] = time.monotonic):
        self.client, self.chat_id, self.timeout_s, self.clock = client, str(chat_id), timeout_s, clock

    def approve(self, summary: str) -> bool:
        nonce = secrets.token_hex(6)
        keyboard = {"inline_keyboard": [[
            {"text": "Approve", "callback_data": f"yes:{nonce}"},
            {"text": "Decline", "callback_data": f"no:{nonce}"},
        ]]}
        msg = self.client.call("sendMessage", {"chat_id": self.chat_id, "text": summary, "reply_markup": keyboard})
        offset = None
        deadline = self.clock() + self.timeout_s
        while self.clock() < deadline:
            params = {"timeout": 25, "allowed_updates": ["callback_query"]}
            if offset is not None:
                params["offset"] = offset
            for update in self.client.call("getUpdates", params) or []:
                offset = update["update_id"] + 1
                cq = update.get("callback_query") or {}
                data = str(cq.get("data", ""))
                chat = str(((cq.get("message") or {}).get("chat") or {}).get("id", ""))
                if chat != self.chat_id or not data.endswith(nonce):
                    continue
                approved = data.startswith("yes:")
                self.client.call("answerCallbackQuery", {"callback_query_id": cq["id"],
                                                         "text": "Approved" if approved else "Declined"})
                self.client.call("editMessageReplyMarkup", {"chat_id": self.chat_id,
                                                            "message_id": msg["message_id"],
                                                            "reply_markup": {"inline_keyboard": []}})
                return approved
        self.client.call("sendMessage", {"chat_id": self.chat_id, "text": "No answer, so I didn't go ahead."})
        return False


def make_notifier(settings: Settings) -> Notifier:
    if settings.notify == "telegram":
        if not (settings.telegram_token and settings.telegram_chat_id):
            raise SystemExit("NOTIFY=telegram needs TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID.")
        return TelegramNotifier(TelegramClient(settings.telegram_token), settings.telegram_chat_id)
    if settings.notify == "file":
        return FileNotifier(settings.notify_file)
    return ConsoleNotifier()


def make_approver(settings: Settings) -> Approver:
    if settings.notify == "telegram":
        if not (settings.telegram_token and settings.telegram_chat_id):
            raise SystemExit("NOTIFY=telegram needs TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID.")
        return TelegramApprover(TelegramClient(settings.telegram_token), settings.telegram_chat_id)
    return ConsoleApprover()
