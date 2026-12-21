"""assistant doctor against fake servers."""

import json
import unittest

from _fakes import FakeOpener

from assistant.config import Settings
from assistant.doctor import check_llm, check_stt


def server(models, reply='{"ok": true, "word": "pear"}'):
    def handler(req):
        if req.full_url.endswith("/models"):
            return 200, {"data": [{"id": m} for m in models]}
        return 200, {"choices": [{"message": {"content": reply}}]}
    return FakeOpener(handler)


class DoctorTests(unittest.TestCase):
    def test_all_good(self):
        s = Settings(llm_model="qwen4")
        checks = check_llm(s, server(["qwen4", "glimmer"]))
        self.assertTrue(all(c.ok for c in checks), checks)

    def test_unset_model_lists_choices(self):
        checks = check_llm(Settings(llm_model=None), server(["qwen4"]))
        self.assertFalse(checks[-1].ok)
        self.assertIn("qwen4", checks[-1].detail)

    def test_wrong_model_name(self):
        checks = check_llm(Settings(llm_model="qwen-4"), server(["qwen4"]))
        self.assertIn("isn't in the server's list", checks[-1].detail)

    def test_down(self):
        def down(req):
            raise OSError("connection refused")
        checks = check_llm(Settings(llm_model="x"), FakeOpener(down))
        self.assertFalse(checks[0].ok)
        self.assertIn("Is Ollama", checks[0].detail)

    def test_bad_json(self):
        checks = check_llm(Settings(llm_model="qwen4"), server(["qwen4"], reply="sure thing"))
        self.assertFalse(checks[-1].ok)
        self.assertIn("JSON", checks[-1].name)

    def test_stt(self):
        self.assertTrue(check_stt(Settings(stt_model="whisper-1"), server(["whisper-1"]))[0].ok)
        self.assertFalse(check_stt(Settings(stt_model="voxtral"), server(["whisper-1"]))[0].ok)


if __name__ == "__main__":
    unittest.main()
