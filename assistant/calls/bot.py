"""The voice pipeline for one phone call, built on Pipecat (BSD-2).

Twilio audio -> speech-to-text -> restaurant guard -> LLM with order tools -> reply guard
-> text-to-speech -> Twilio. Silero VAD and Smart Turn v3 decide when the restaurant has
finished talking (Pipecat's defaults). Written against pipecat-ai 1.19.
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass

from pipecat.adapters.llm.schemas.function_schema import FunctionSchema
from pipecat.adapters.llm.schemas.tools_schema import ToolsSchema
from pipecat.frames.frames import (
    EndFrame,
    Frame,
    InterruptionFrame,
    LLMFullResponseEndFrame,
    LLMMessagesAppendFrame,
    LLMTextFrame,
    TranscriptionFrame,
    TTSSpeakFrame,
)
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.runner import PipelineRunner
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import LLMContextAggregatorPair
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.serializers.twilio import TwilioFrameSerializer
from pipecat.services.llm_service import FunctionCallParams
from pipecat.services.openai.llm import OpenAILLMService
from pipecat.services.openai.stt import OpenAISTTService
from pipecat.transports.websocket.fastapi import FastAPIWebsocketParams, FastAPIWebsocketTransport

from .guard import check_reply, check_utterance
from .order import OrderSession
from .prompt import opening_line, system_prompt

GOODBYE_GRACE_S = 6.0


@dataclass
class VoiceConfig:
    llm_url: str
    llm_model: str
    llm_key: str
    stt_url: str
    stt_model: str
    stt_key: str
    tts_voice: str
    max_call_seconds: int = 300
    keep_transcript: bool = False


class RestaurantGuard(FrameProcessor):
    """Sits after speech-to-text. Logs what the restaurant says and adds rule reminders in code."""

    def __init__(self, session: OrderSession):
        super().__init__()
        self.session = session

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, TranscriptionFrame) and frame.text.strip():
            order = self.session.order
            self.session.outcome.transcript.append(f"Restaurant: {frame.text}")
            event = check_utterance(frame.text, order.customer_name, order.callback_number)
            await self.push_frame(frame, direction)
            if event:
                self.session.outcome.events.append(f"guard: {event.kind}")
                await self.push_frame(LLMMessagesAppendFrame(
                    messages=[{"role": "system", "content": f"Rule reminder: {event.instruction}"}],
                    run_llm=False), direction)
            return
        await self.push_frame(frame, direction)


_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")


class ReplyGuard(FrameProcessor):
    """Sits between the LLM and text-to-speech. Holds each sentence until it passes check_reply."""

    def __init__(self, session: OrderSession):
        super().__init__()
        self.session = session
        self.buffer = ""

    def _safe(self, sentence: str) -> str | None:
        reason = check_reply(sentence)
        if reason is None:
            return sentence
        self.session.outcome.events.append(f"blocked reply: {reason}")
        if reason == "claims to be human":
            return f"I'm an AI assistant calling for {self.session.order.customer_name}. "
        return None

    async def _emit(self, text: str, direction: FrameDirection):
        safe = self._safe(text)
        if safe:
            self.session.outcome.transcript.append(f"Assistant: {safe.strip()}")
            await self.push_frame(LLMTextFrame(safe), direction)

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, LLMTextFrame) and direction == FrameDirection.DOWNSTREAM:
            self.buffer += frame.text
            parts = _SENTENCE_END.split(self.buffer)
            for sentence in parts[:-1]:
                await self._emit(sentence + " ", direction)
            self.buffer = parts[-1]
            return
        if isinstance(frame, LLMFullResponseEndFrame) and self.buffer.strip():
            await self._emit(self.buffer, FrameDirection.DOWNSTREAM)
            self.buffer = ""
        elif isinstance(frame, InterruptionFrame):
            self.buffer = ""
        await self.push_frame(frame, direction)


def build_tools(session: OrderSession, on_end) -> ToolsSchema:
    def handler(method):
        async def run(params: FunctionCallParams):
            try:
                result = method(**dict(params.arguments))
            except TypeError as exc:
                result = {"ok": False, "say": f"Bad arguments: {exc}"}
            await params.result_callback(result)
            if session.ended:
                await on_end(params)
        return run

    return ToolsSchema(standard_tools=[
        FunctionSchema("confirm_item", "The restaurant confirmed an item and quantity.",
                       {"name": {"type": "string"}, "quantity": {"type": "integer"}},
                       ["name", "quantity"], handler=handler(session.confirm_item)),
        FunctionSchema("mark_unavailable", "The restaurant said an item isn't available.",
                       {"name": {"type": "string"}, "offered_alternative": {"type": "string"}},
                       ["name"], handler=handler(session.mark_unavailable)),
        FunctionSchema("set_pickup_time", "The restaurant gave a pickup time.",
                       {"time": {"type": "string"}}, ["time"], handler=handler(session.set_pickup_time)),
        FunctionSchema("set_total", "The restaurant said the order total in dollars.",
                       {"amount": {"type": "number"}}, ["amount"], handler=handler(session.set_total)),
        FunctionSchema("end_call", "End the call with a status: placed, not_placed, handed_off or aborted.",
                       {"status": {"type": "string", "enum": ["placed", "not_placed", "handed_off", "aborted"]},
                        "reason": {"type": "string"}},
                       ["status"], handler=handler(session.end_call)),
    ])


async def run_call(websocket, session: OrderSession, cfg: VoiceConfig, stream_sid: str, call_sid: str,
                   account_sid: str, auth_token: str) -> None:
    """Run one call over an accepted Twilio Media Streams websocket until it ends."""
    serializer = TwilioFrameSerializer(stream_sid=stream_sid, call_sid=call_sid,
                                       account_sid=account_sid, auth_token=auth_token)
    transport = FastAPIWebsocketTransport(websocket=websocket, params=FastAPIWebsocketParams(
        audio_in_enabled=True, audio_out_enabled=True, add_wav_header=False, serializer=serializer))

    stt = OpenAISTTService(base_url=cfg.stt_url, api_key=cfg.stt_key,
                           settings=OpenAISTTService.Settings(model=cfg.stt_model))
    llm = OpenAILLMService(base_url=cfg.llm_url, api_key=cfg.llm_key,
                           settings=OpenAILLMService.Settings(model=cfg.llm_model, temperature=0.3))
    tts = make_tts(cfg)

    worker_ref: dict = {}

    async def end_soon(_params=None):
        await asyncio.sleep(GOODBYE_GRACE_S)  # let the goodbye play
        if "worker" in worker_ref:
            await worker_ref["worker"].queue_frame(EndFrame())

    pipeline, context = build_pipeline(transport, stt, llm, tts, session, cfg, end_soon)
    worker = PipelineWorker(pipeline, params=PipelineParams(audio_in_sample_rate=8000, audio_out_sample_rate=8000))
    worker_ref["worker"] = worker

    @transport.event_handler("on_client_connected")
    async def on_connected(_transport, _ws):
        line = opening_line(session.order, cfg.keep_transcript)
        session.outcome.transcript.append(f"Assistant: {line}")
        await worker.queue_frame(TTSSpeakFrame(line))

    @transport.event_handler("on_client_disconnected")
    async def on_disconnected(_transport, _ws):
        await worker.cancel()

    async def time_limit():
        await asyncio.sleep(max(30, cfg.max_call_seconds - 30))
        session.outcome.events.append("time limit reached")
        await worker.queue_frame(LLMMessagesAppendFrame(messages=[{"role": "system", "content": (
            "The call has run long. Wrap up now: read back what's confirmed, then call end_call.")}], run_llm=True))
        await asyncio.sleep(30)
        if not session.ended:
            session.end_call("aborted", "the call ran past the time limit")
        await worker.queue_frame(EndFrame())

    limiter = asyncio.create_task(time_limit())
    try:
        await PipelineRunner(handle_sigint=False).run(worker)
    finally:
        limiter.cancel()


def make_tts(cfg: VoiceConfig):
    # Imported here: Kokoro downloads its model files the first time it's created.
    from pipecat.services.kokoro.tts import KokoroTTSService

    return KokoroTTSService(settings=KokoroTTSService.Settings(voice=cfg.tts_voice))


def build_pipeline(transport, stt, llm, tts, session: OrderSession, cfg: VoiceConfig, on_end):
    context = LLMContext(
        messages=[
            {"role": "system", "content": system_prompt(session.order)},
        ],
        tools=build_tools(session, on_end),
    )
    aggregators = LLMContextAggregatorPair(context)
    pipeline = Pipeline([
        transport.input(),
        stt,
        RestaurantGuard(session),
        aggregators.user(),
        llm,
        ReplyGuard(session),
        tts,
        transport.output(),
        aggregators.assistant(),
    ])
    return pipeline, context
