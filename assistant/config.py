"""Settings, read from environment variables (a .env file works too; see .env.example)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def load_dotenv(path: Path = Path(".env")) -> None:
    """Load KEY=VALUE lines into os.environ without overriding variables already set."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


def _env(name: str, default: str | None = None, *fallbacks: str) -> str | None:
    for key in (name, *fallbacks):
        value = os.environ.get(key)
        if value:
            return value
    return default


def _list(value: str | None) -> list[str]:
    return [v.strip() for v in (value or "").split(",") if v.strip()]


@dataclass
class Settings:
    me: str = "me"
    # LLM: any OpenAI-compatible server (Ollama, vLLM, SGLang, llama.cpp)
    llm_url: str = "http://localhost:11434/v1"
    llm_model: str | None = None
    llm_key: str = "none"
    # Speech-to-text server for live calls (OpenAI-compatible /audio/transcriptions)
    stt_url: str = "http://localhost:8000/v1"
    stt_model: str = "whisper-1"
    stt_key: str = "none"
    tts_voice: str = "af_heart"
    # Meeting bot
    vexa_url: str = "http://localhost:18056"
    vexa_key: str | None = None
    bot_name: str = ""
    # Storage
    db_path: Path = field(default_factory=lambda: Path.home() / ".personal-assistant" / "assistant.db")
    out_dir: Path = Path("out")
    keep_transcript_days: int = 30
    # Where messages to you go
    notify: str = "console"  # console | file | telegram
    notify_file: Path = Path("out/notifications.log")
    telegram_token: str | None = None
    telegram_chat_id: str | None = None
    # Phone calls
    call_mode: str = "sandbox"  # sandbox | live
    sandbox_number: str | None = None
    callback_number: str | None = None
    restaurants_file: Path = Path("restaurants.json")
    twilio_sid: str | None = None
    twilio_token: str | None = None
    twilio_from: str | None = None
    public_ws_url: str | None = None  # wss://<your tunnel>/ws
    call_port: int = 8765
    max_call_seconds: int = 300
    max_calls_per_day: int = 3
    quiet_windows: list[str] = field(default_factory=lambda: ["11:45-13:15", "17:45-19:15"])

    @classmethod
    def from_env(cls) -> "Settings":
        me = _env("ASSISTANT_ME", "me", "DEBRIEF_ME") or "me"
        return cls(
            me=me,
            llm_url=_env("LLM_URL", "http://localhost:11434/v1", "DEBRIEF_LLM_URL"),
            llm_model=_env("LLM_MODEL", None, "DEBRIEF_LLM_MODEL"),
            llm_key=_env("LLM_KEY", "none", "DEBRIEF_LLM_KEY"),
            stt_url=_env("STT_URL", "http://localhost:8000/v1", "DEBRIEF_STT_URL"),
            stt_model=_env("STT_MODEL", "whisper-1", "DEBRIEF_STT_MODEL"),
            stt_key=_env("STT_KEY", "none", "DEBRIEF_STT_KEY"),
            tts_voice=_env("TTS_VOICE", "af_heart"),
            vexa_url=_env("VEXA_URL", "http://localhost:18056"),
            vexa_key=_env("VEXA_API_KEY"),
            bot_name=_env("BOT_NAME", f"{me}'s AI notetaker" if me != "me" else "AI notetaker"),
            db_path=Path(_env("ASSISTANT_DB", str(Path.home() / ".personal-assistant" / "assistant.db"))),
            out_dir=Path(_env("ASSISTANT_OUT", "out")),
            keep_transcript_days=int(_env("KEEP_TRANSCRIPT_DAYS", "30")),
            notify=_env("NOTIFY", "console"),
            notify_file=Path(_env("NOTIFY_FILE", "out/notifications.log")),
            telegram_token=_env("TELEGRAM_BOT_TOKEN"),
            telegram_chat_id=_env("TELEGRAM_CHAT_ID"),
            call_mode=_env("CALL_MODE", "sandbox"),
            sandbox_number=_env("SANDBOX_NUMBER"),
            callback_number=_env("CALLBACK_NUMBER"),
            restaurants_file=Path(_env("RESTAURANTS_FILE", "restaurants.json")),
            twilio_sid=_env("TWILIO_ACCOUNT_SID"),
            twilio_token=_env("TWILIO_AUTH_TOKEN"),
            twilio_from=_env("TWILIO_FROM_NUMBER"),
            public_ws_url=_env("PUBLIC_WS_URL"),
            call_port=int(_env("CALL_PORT", "8765")),
            max_call_seconds=int(_env("MAX_CALL_SECONDS", "300")),
            max_calls_per_day=int(_env("MAX_CALLS_PER_DAY", "3")),
            quiet_windows=_list(_env("QUIET_WINDOWS", "11:45-13:15,17:45-19:15")),
        )

    def require_llm(self) -> None:
        if not self.llm_model:
            raise SystemExit("Set LLM_MODEL to the model name your server lists (see README).")
