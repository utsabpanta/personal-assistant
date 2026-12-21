"""Phase 3 and 4: check, approve, dial, run the call, then report and store the outcome.

One call at a time: this starts a small websocket server for Twilio's audio stream,
places the call, waits for it to end and shuts the server down.
"""

from __future__ import annotations

import asyncio
import hmac
import secrets
import uuid
from datetime import datetime, timedelta
from typing import Callable

from ..config import Settings
from ..notify import Approver, Notifier
from ..store import Store
from .order import Order, OrderSession
from .policy import CallPolicy

CONNECT_TIMEOUT_S = 90


def policy_from_settings(settings: Settings) -> CallPolicy:
    return CallPolicy(
        mode=settings.call_mode,
        sandbox_number=settings.sandbox_number,
        allowlist=CallPolicy.load_allowlist(settings.restaurants_file),
        quiet_windows=settings.quiet_windows,
        max_calls_per_day=settings.max_calls_per_day,
        max_call_seconds=settings.max_call_seconds,
    )


def approval_text(order: Order, policy: CallPolicy, dial: str) -> str:
    where = (f"Sandbox: I'll call YOUR phone ({dial}) and act out the order, not the restaurant."
             if policy.mode == "sandbox" else f"LIVE: I'll call {order.restaurant} at {dial}.")
    return "\n".join([
        "Place this pickup order by phone?",
        order.describe(),
        where,
        "I'll say I'm an AI assistant in the first sentence, pay nothing by phone, "
        f"and hang up after {policy.max_call_seconds // 60} minutes at most.",
    ])


def preflight(order: Order, settings: Settings, store: Store, now: datetime | None = None) -> tuple[CallPolicy, list[str]]:
    policy = policy_from_settings(settings)
    now = now or datetime.now()
    start_of_day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    problems = policy.check(order, now, store.calls_since(start_of_day.astimezone()))
    missing = [name for name, value in (
        ("TWILIO_ACCOUNT_SID", settings.twilio_sid), ("TWILIO_AUTH_TOKEN", settings.twilio_token),
        ("TWILIO_FROM_NUMBER", settings.twilio_from), ("PUBLIC_WS_URL", settings.public_ws_url),
        ("LLM_MODEL", settings.llm_model)) if not value]
    if missing:
        problems.append("Missing settings: " + ", ".join(missing) + ".")
    return policy, problems


def place_order_call(order: Order, settings: Settings, store: Store, approver: Approver, notifier: Notifier,
                     dial_fn: Callable[..., str] | None = None, serve_fn: Callable | None = None) -> dict:
    """Returns the outcome dict. Nothing is dialed unless every check passes and you approve."""
    policy, problems = preflight(order, settings, store)
    if problems:
        notifier.send("I didn't place the call:\n- " + "\n- ".join(problems))
        return {"status": "not_started", "problems": problems}

    dial = policy.dial_number(order)
    if not approver.approve(approval_text(order, policy, dial)):
        notifier.send(f"Call to {order.restaurant} not placed: not approved.")
        return {"status": "declined"}

    call_id = uuid.uuid4().hex[:12]
    token = secrets.token_urlsafe(24)
    session = OrderSession(order)
    store.record_call(call_id, order.restaurant, dial, policy.mode, order.to_dict(), "dialing")

    serve = serve_fn or serve_one_call
    dial_call = dial_fn or _twilio_dial
    try:
        asyncio.run(serve(session, settings, token, lambda: dial_call(settings, dial, token, call_id)))
    except Exception as exc:  # report every failure; never leave you guessing
        session.outcome.status = session.outcome.status if session.ended else "aborted"
        session.outcome.reason = session.outcome.reason or f"error: {exc}"

    outcome = session.outcome.to_dict(include_transcript=False)
    store.finish_call(call_id, session.outcome.status, outcome)
    notifier.send(session.outcome.report(order))
    return outcome


def _twilio_dial(settings: Settings, to: str, token: str, call_id: str) -> str:
    from .twilio import create_call

    return create_call(settings.twilio_sid, settings.twilio_token, settings.twilio_from, to,
                       settings.public_ws_url, {"token": token, "call_id": call_id},
                       time_limit_s=settings.max_call_seconds)


async def serve_one_call(session: OrderSession, settings: Settings, token: str, dial: Callable[[], str]) -> None:
    import uvicorn
    from fastapi import FastAPI, WebSocket
    from pipecat.runner.utils import parse_telephony_websocket

    from .bot import VoiceConfig, run_call

    done = asyncio.Event()
    app = FastAPI()
    cfg = VoiceConfig(settings.llm_url, settings.llm_model, settings.llm_key, settings.stt_url,
                      settings.stt_model, settings.stt_key, settings.tts_voice, settings.max_call_seconds)

    @app.websocket("/ws")
    async def ws(websocket: WebSocket):
        await websocket.accept()
        try:
            transport_type, call_data = await parse_telephony_websocket(websocket)
            sent = str((call_data.get("body") or {}).get("token", ""))
            if transport_type != "twilio" or not hmac.compare_digest(sent, token) or done.is_set():
                await websocket.close(code=1008)
                return
            await run_call(websocket, session, cfg, call_data["stream_id"], call_data["call_id"],
                           settings.twilio_sid, settings.twilio_token)
        finally:
            done.set()

    server = uvicorn.Server(uvicorn.Config(app, host="0.0.0.0", port=settings.call_port, log_level="warning"))
    server_task = asyncio.create_task(server.serve())
    try:
        while not server.started:
            await asyncio.sleep(0.1)
        dial()
        deadline = timedelta(seconds=CONNECT_TIMEOUT_S + settings.max_call_seconds + 30).total_seconds()
        try:
            await asyncio.wait_for(done.wait(), timeout=deadline)
        except asyncio.TimeoutError:
            session.outcome.reason = "no answer, or the call never connected"
            session.outcome.status = "not_placed"
    finally:
        server.should_exit = True
        await server_task
