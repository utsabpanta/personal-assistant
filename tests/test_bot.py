"""Phase 3 voice pipeline wiring. Skipped when pipecat isn't installed (pip install -e '.[calls]')."""

import asyncio
import unittest

try:
    import pipecat  # noqa: F401

    HAVE_PIPECAT = True
except ImportError:
    HAVE_PIPECAT = False

from assistant.calls.order import Item, Order, OrderSession


def order():
    return Order(restaurant="Thai Kitchen", phone="+13125550199", customer_name="Utsab",
                 items=[Item("Spring rolls", 2)], pickup_time="6:30 PM")


class FakeParams:
    def __init__(self, arguments):
        self.arguments = arguments
        self.results = []

    async def result_callback(self, result, **kwargs):
        self.results.append(result)


@unittest.skipUnless(HAVE_PIPECAT, "pipecat-ai not installed")
class BotTests(unittest.TestCase):
    def test_tools_route_to_session_and_end_call(self):
        from assistant.calls.bot import build_tools

        session = OrderSession(order())
        ended = []

        async def on_end(params):
            ended.append(True)

        tools = {t.name: t for t in build_tools(session, on_end).standard_tools}
        self.assertEqual(set(tools), {"confirm_item", "mark_unavailable", "set_pickup_time", "set_total", "end_call"})

        async def go():
            p = FakeParams({"name": "spring rolls", "quantity": 2})
            await tools["confirm_item"].handler(p)
            self.assertTrue(p.results[0]["ok"])
            bad = FakeParams({"nonsense": 1})
            await tools["set_total"].handler(bad)
            self.assertFalse(bad.results[0]["ok"])
            await tools["set_pickup_time"].handler(FakeParams({"time": "6:30"}))
            done = FakeParams({"status": "placed"})
            await tools["end_call"].handler(done)
            self.assertTrue(done.results[0]["ok"])

        asyncio.run(go())
        self.assertEqual(ended, [True])
        self.assertEqual(session.outcome.status, "placed")

    def test_reply_guard_replaces_human_claim(self):
        from assistant.calls.bot import ReplyGuard

        session = OrderSession(order())
        guard = ReplyGuard(session)
        self.assertEqual(guard._safe("Sure, the name is Utsab."), "Sure, the name is Utsab.")
        self.assertIn("AI assistant", guard._safe("Yes, I'm a real person."))
        self.assertIsNone(guard._safe("Card 4111 1111 1111 1111."))
        self.assertEqual(len([e for e in session.outcome.events if e.startswith("blocked")]), 2)

    def test_pipeline_builds_with_real_services(self):
        from pipecat.processors.frame_processor import FrameProcessor
        from pipecat.services.openai.llm import OpenAILLMService
        from pipecat.services.openai.stt import OpenAISTTService

        from assistant.calls.bot import VoiceConfig, build_pipeline

        class StubTransport:
            def input(self):
                return FrameProcessor(name="in")

            def output(self):
                return FrameProcessor(name="out")

        cfg = VoiceConfig("http://localhost:11434/v1", "qwen4", "none", "http://localhost:8000/v1",
                          "whisper-1", "none", "af_heart")
        stt = OpenAISTTService(base_url=cfg.stt_url, api_key="none",
                               settings=OpenAISTTService.Settings(model=cfg.stt_model))
        llm = OpenAILLMService(base_url=cfg.llm_url, api_key="none",
                               settings=OpenAILLMService.Settings(model=cfg.llm_model, temperature=0.3))
        tts = FrameProcessor(name="tts")
        session = OrderSession(order())

        async def on_end(_):
            pass

        pipeline, context = build_pipeline(StubTransport(), stt, llm, tts, session, cfg, on_end)
        self.assertEqual(context.get_messages()[0]["role"], "system")
        self.assertIn("Never claim or suggest you are human", context.get_messages()[0]["content"])
        self.assertEqual(len(context.tools.standard_tools), 5)
        self.assertIsNotNone(pipeline)


if __name__ == "__main__":
    unittest.main()
