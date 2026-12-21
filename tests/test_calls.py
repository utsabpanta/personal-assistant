"""Phases 3 and 4: order rules, guards, call policy, Twilio request, and the dial flow."""

import json
import tempfile
import unittest
import urllib.parse
from datetime import datetime
from pathlib import Path

from _fakes import FakeApprover, FakeNotifier, FakeOpener

from assistant.calls.guard import check_reply, check_utterance
from assistant.calls.order import Item, Order, OrderSession
from assistant.calls.policy import CallPolicy
from assistant.calls.prompt import opening_line, system_prompt
from assistant.calls.runner import place_order_call
from assistant.calls.twilio import create_call, stream_twiml
from assistant.config import Settings
from assistant.store import Store

ROOT = Path(__file__).resolve().parent.parent


def order(**kw) -> Order:
    base = dict(restaurant="Thai Kitchen", phone="+13125550199", customer_name="Utsab",
                items=[Item("Pad see ew", 1, "medium"), Item("Spring rolls", 2)], pickup_time="6:30 PM", budget=45.0)
    base.update(kw)
    return Order(**base)


class OrderTests(unittest.TestCase):
    def test_example_file_is_valid(self):
        self.assertEqual(Order.load(ROOT / "examples" / "order.json").validate(), [])

    def test_validation(self):
        bad = order(phone="3125550199", items=[Item("", 0)], customer_name=" ", budget=-1)
        problems = " ".join(bad.validate())
        for word in ("US number", "no name", "quantity", "name to put it under", "budget"):
            self.assertIn(word, problems)

    def test_happy_path(self):
        s = OrderSession(order())
        self.assertFalse(s.end_call("placed")["ok"])  # nothing confirmed yet
        self.assertTrue(s.confirm_item("pad see ew", 1)["ok"])
        self.assertEqual(s.confirm_item("Spring Rolls", 2)["remaining"], [])
        self.assertFalse(s.end_call("placed")["ok"])  # no pickup time
        s.set_pickup_time("6:30")
        self.assertTrue(s.set_total(38.50)["ok"])
        self.assertTrue(s.end_call("placed")["ok"])
        self.assertEqual(s.outcome.status, "placed")
        self.assertIn("Total they quoted: $38.50", s.outcome.report(s.order))

    def test_rules_enforced_in_code(self):
        s = OrderSession(order())
        self.assertFalse(s.confirm_item("Mango sticky rice", 1)["ok"])
        self.assertIn("2 of Spring rolls", s.confirm_item("spring rolls", 3)["say"])
        self.assertIn("Skip it", s.mark_unavailable("spring rolls", "egg rolls")["say"])
        over = s.set_total(80)
        self.assertTrue(over["over_budget"])
        s.confirm_item("pad see ew", 1)
        s.set_pickup_time("7")
        self.assertIn("over budget", s.end_call("placed")["say"])
        self.assertTrue(s.end_call("not_placed", "over budget")["ok"])
        self.assertIn("wasn't placed", s.outcome.report(s.order))

    def test_substitutions_when_allowed(self):
        s = OrderSession(order(allow_substitutions=True))
        self.assertIn("substitute", s.mark_unavailable("Spring rolls")["say"])

    def test_duplicate_confirm_counted_once(self):
        s = OrderSession(order())
        s.confirm_item("Spring rolls", 2)
        s.confirm_item("spring rolls", 2)
        self.assertEqual(len(s.outcome.confirmed), 1)


class GuardTests(unittest.TestCase):
    def test_payment(self):
        for text in ("Can I get a card number for that?", "We need you to pay now.", "What's the CVV?"):
            event = check_utterance(text, "Utsab", "+13125550123")
            self.assertEqual(event.kind, "payment", text)
            self.assertIn("Never give payment details", event.instruction)

    def test_identity(self):
        for text in ("Wait, are you a robot?", "Is this a real person?", "Am I talking to a machine?"):
            self.assertEqual(check_utterance(text, "Utsab", None).kind, "identity", text)

    def test_refusal_ends_call(self):
        event = check_utterance("Sorry, we don't take orders from robots.", "Utsab", None)
        self.assertEqual(event.kind, "refusal")
        self.assertTrue(event.end_call)

    def test_ordinary_speech(self):
        self.assertIsNone(check_utterance("Sure, what can I get you? Total is 38.50.", "Utsab", None))

    def test_reply_checks(self):
        self.assertEqual(check_reply("No, I'm a real person."), "claims to be human")
        self.assertEqual(check_reply("It's 4111 1111 1111 1111"), "contains a long number")
        self.assertIsNone(check_reply("I'm an AI assistant calling for Utsab. Pickup at 6:30, thanks!"))


class PromptTests(unittest.TestCase):
    def test_opening_discloses_ai(self):
        line = opening_line(order(), transcribed=False)
        self.assertTrue(line.startswith("Hi, this is an AI assistant calling on behalf of Utsab"))
        self.assertNotIn("transcribed", line)
        self.assertIn("This call is transcribed.", opening_line(order(), transcribed=True))

    def test_system_prompt(self):
        p = system_prompt(order())
        self.assertIn("Never claim or suggest you are human", p)
        self.assertIn("pays at pickup", p)
        self.assertIn("$45.00", p)
        self.assertIn("Don't accept substitutions", p)


class PolicyTests(unittest.TestCase):
    def test_sandbox_always_dials_you(self):
        policy = CallPolicy(mode="sandbox", sandbox_number="+13125550123")
        self.assertEqual(policy.dial_number(order()), "+13125550123")
        self.assertEqual(policy.check(order(), datetime(2026, 12, 21, 12, 0), 0), [])
        self.assertIn("SANDBOX_NUMBER", " ".join(CallPolicy(mode="sandbox").check(order(), datetime.now(), 0)))

    def test_live_needs_allowlist_and_avoids_rush(self):
        policy = CallPolicy(mode="live", quiet_windows=["11:45-13:15"])
        problems = " ".join(policy.check(order(), datetime(2026, 12, 21, 12, 0), 0))
        self.assertIn("allowlist", problems)
        self.assertIn("busy time", problems)
        policy.allowlist = {"+13125550199": "Thai Kitchen"}
        self.assertEqual(policy.check(order(), datetime(2026, 12, 21, 15, 0), 0), [])
        self.assertEqual(policy.dial_number(order()), "+13125550199")
        self.assertIn("limit", " ".join(policy.check(order(), datetime(2026, 12, 21, 15, 0), 3)))

    def test_load_allowlist(self):
        loaded = CallPolicy.load_allowlist(ROOT / "examples" / "restaurants.example.json")
        self.assertEqual(loaded, {"+13125550199": "Example Thai Kitchen"})
        self.assertEqual(CallPolicy.load_allowlist(ROOT / "missing.json"), {})


class TwilioTests(unittest.TestCase):
    def test_twiml_escapes(self):
        import xml.etree.ElementTree as ET

        xml = stream_twiml("wss://x.example/ws", {"token": 'a"b<c'})
        stream = ET.fromstring(xml).find("./Connect/Stream")
        self.assertEqual(stream.get("url"), "wss://x.example/ws")
        self.assertEqual(stream.find("Parameter").get("value"), 'a"b<c')

    def test_create_call(self):
        opener = FakeOpener(lambda req: (201, {"sid": "CA123"}))
        sid = create_call("AC1", "tok", "+13125550100", "+13125550123", "wss://x.example/ws",
                          {"token": "t"}, 300, opener=opener)
        self.assertEqual(sid, "CA123")
        req = opener.requests[0]
        self.assertTrue(req.full_url.endswith("/Accounts/AC1/Calls.json"))
        form = urllib.parse.parse_qs(req.data.decode())
        self.assertEqual(form["To"], ["+13125550123"])
        self.assertEqual(form["TimeLimit"], ["300"])
        self.assertIn("<Connect><Stream", form["Twiml"][0])
        with self.assertRaises(ValueError):
            create_call("AC1", "tok", "+1", "+1", "https://not-ws", {}, 60, opener=opener)


class DialFlowTests(unittest.TestCase):
    def settings(self, **kw) -> Settings:
        base = dict(me="Utsab", llm_model="qwen4", call_mode="sandbox", sandbox_number="+13125550123",
                    twilio_sid="AC1", twilio_token="t", twilio_from="+13125550100",
                    public_ws_url="wss://x.example/ws", restaurants_file=Path("/nonexistent.json"))
        base.update(kw)
        return Settings(**base)

    def test_declined_dials_nothing(self):
        dialed = []
        notifier = FakeNotifier()
        out = place_order_call(order(), self.settings(), Store(":memory:"), FakeApprover(False), notifier,
                               dial_fn=lambda *a: dialed.append(a), serve_fn=None)
        self.assertEqual(out["status"], "declined")
        self.assertEqual(dialed, [])
        self.assertIn("not approved", notifier.messages[-1])

    def test_preflight_problems_stop_before_asking(self):
        approver = FakeApprover(True)
        out = place_order_call(order(), self.settings(call_mode="live", twilio_sid=None), Store(":memory:"),
                               approver, FakeNotifier())
        self.assertEqual(out["status"], "not_started")
        self.assertEqual(approver.asked, [])
        self.assertTrue(any("TWILIO_ACCOUNT_SID" in p for p in out["problems"]))

    def test_approved_sandbox_call(self):
        store = Store(":memory:")
        approver = FakeApprover(True)
        notifier = FakeNotifier()
        seen = {}

        async def fake_serve(session, settings, token, dial):
            seen["sid"] = dial()
            session.confirm_item("Pad see ew", 1)
            session.confirm_item("Spring rolls", 2)
            session.set_pickup_time("6:30 PM")
            session.end_call("placed")

        def fake_dial(settings, to, token, call_id):
            seen["to"] = to
            return "CA1"

        out = place_order_call(order(), self.settings(), store, approver, notifier,
                               dial_fn=fake_dial, serve_fn=fake_serve)
        self.assertEqual(out["status"], "placed")
        self.assertEqual(seen["to"], "+13125550123")  # sandbox: your phone, not the restaurant
        self.assertIn("Sandbox", approver.asked[0])
        self.assertIn("Order placed at Thai Kitchen", notifier.messages[-1])
        row = store.db.execute("SELECT status, mode, outcome_json FROM calls").fetchone()
        self.assertEqual((row[0], row[1]), ("placed", "sandbox"))
        self.assertNotIn("transcript", json.loads(row[2]))

    def test_crash_is_reported(self):
        async def boom(session, settings, token, dial):
            raise RuntimeError("tunnel down")

        notifier = FakeNotifier()
        out = place_order_call(order(), self.settings(), Store(":memory:"), FakeApprover(True), notifier,
                               dial_fn=lambda *a: "CA1", serve_fn=boom)
        self.assertEqual(out["status"], "aborted")
        self.assertIn("tunnel down", notifier.messages[-1])

    def test_daily_cap(self):
        store = Store(":memory:")
        for i in range(3):
            store.record_call(f"c{i}", "x", "+1", "sandbox", {}, "placed")
        out = place_order_call(order(), self.settings(), store, FakeApprover(True), FakeNotifier())
        self.assertEqual(out["status"], "not_started")


if __name__ == "__main__":
    unittest.main()
