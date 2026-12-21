"""Approvals default to no; config and CLI wiring."""

import io
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from assistant.cli import build_parser, main
from assistant.config import Settings, load_dotenv
from assistant.notify import ConsoleApprover, FileNotifier, TelegramApprover

ROOT = Path(__file__).resolve().parent.parent


class FakeTelegram:
    def __init__(self, updates):
        self.updates = list(updates)
        self.calls = []

    def call(self, method, params, timeout=40):
        self.calls.append((method, params))
        if method == "sendMessage":
            return {"message_id": 7}
        if method == "getUpdates":
            return self.updates.pop(0) if self.updates else []
        return True


def cb(update_id, data, chat="42"):
    return {"update_id": update_id,
            "callback_query": {"id": f"q{update_id}", "data": data, "message": {"chat": {"id": int(chat)}}}}


class ApproverTests(unittest.TestCase):
    def test_console(self):
        self.assertTrue(ConsoleApprover(lambda _: "yes", interactive=True).approve("x"))
        self.assertFalse(ConsoleApprover(lambda _: "sure", interactive=True).approve("x"))
        self.assertFalse(ConsoleApprover(lambda _: "yes", interactive=False).approve("x"))

    def test_telegram_ignores_other_chats_and_old_buttons(self):
        client = FakeTelegram([[cb(1, "yes:stale"), cb(2, "yes:NONCE", chat="99")], [cb(3, "yes:NONCE")]])
        approver = TelegramApprover(client, "42")
        with mock.patch("assistant.notify.secrets.token_hex", return_value="NONCE"):
            self.assertTrue(approver.approve("Call?"))
        methods = [m for m, _ in client.calls]
        self.assertEqual(methods.count("getUpdates"), 2)
        self.assertIn("answerCallbackQuery", methods)

    def test_telegram_decline_and_timeout(self):
        with mock.patch("assistant.notify.secrets.token_hex", return_value="N"):
            self.assertFalse(TelegramApprover(FakeTelegram([[cb(1, "no:N")]]), "42").approve("x"))
            t = [0.0]

            def clock():
                t[0] += 100
                return t[0]

            client = FakeTelegram([])
            self.assertFalse(TelegramApprover(client, "42", timeout_s=300, clock=clock).approve("x"))
            self.assertIn("didn't go ahead", client.calls[-1][1]["text"])


class ConfigTests(unittest.TestCase):
    def test_env_and_fallbacks(self):
        with mock.patch.dict(os.environ, {"DEBRIEF_LLM_MODEL": "glimmer", "ASSISTANT_ME": "Utsab",
                                          "QUIET_WINDOWS": "11:00-12:00"}, clear=True):
            s = Settings.from_env()
        self.assertEqual(s.llm_model, "glimmer")
        self.assertEqual(s.bot_name, "Utsab's AI notetaker")
        self.assertEqual(s.quiet_windows, ["11:00-12:00"])
        self.assertEqual(s.call_mode, "sandbox")

    def test_dotenv_does_not_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = Path(tmp) / ".env"
            env.write_text("# c\nLLM_MODEL='from-file'\nASSISTANT_ME=FileName\n")
            with mock.patch.dict(os.environ, {"ASSISTANT_ME": "Shell"}, clear=True):
                load_dotenv(env)
                self.assertEqual(os.environ["LLM_MODEL"], "from-file")
                self.assertEqual(os.environ["ASSISTANT_ME"], "Shell")

    def test_file_notifier(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "n" / "log.txt"
            FileNotifier(path).send("hello")
            self.assertIn("hello", path.read_text())


class CliTests(unittest.TestCase):
    def test_all_commands_parse(self):
        parser = build_parser()
        for argv in (["debrief", "x.vtt"], ["meet", "https://meet.google.com/abc-defg-hij"],
                     ["attend", "zoom:123456789", "--host-agreed"], ["brief", "--title", "x"],
                     ["ask", "file:x", "what?"], ["items"], ["search", "q"], ["purge"], ["call", "o.json", "--check"]):
            self.assertTrue(callable(parser.parse_args(argv).fn), argv)

    def test_call_check_dials_nothing(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {
                "ASSISTANT_DB": str(Path(tmp) / "a.db"), "CALL_MODE": "sandbox",
                "SANDBOX_NUMBER": "+13125550123"}, clear=True):
            out = io.StringIO()
            with redirect_stdout(out):
                code = main(["call", str(ROOT / "examples" / "order.json"), "--check"])
        self.assertEqual(code, 1)  # Twilio and model settings are missing
        self.assertIn("Sandbox: I'll call YOUR phone (+13125550123)", out.getvalue())
        self.assertIn("Missing settings", out.getvalue())


if __name__ == "__main__":
    unittest.main()
