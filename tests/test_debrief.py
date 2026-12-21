import io
import json
import tempfile
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from debrief.cli import main
from debrief.core import build_debrief, chunk_segments, verify
from debrief.llm import complete_json, extract_json
from debrief.transcript import Segment, load_text_transcript, parse_cues, parse_plain, render_for_llm

ROOT = Path(__file__).resolve().parent.parent
SAMPLE = ROOT / "examples" / "sample-standup.vtt"

GOOD_REPLY = {
    "title": "Checkout release standup",
    "summary": "The team agreed to ship checkout on Thursday without the tax change.",
    "decisions": [{"text": "Ship checkout Thursday without the tax change", "evidence": ["S4"]}],
    "action_items": [
        {"task": "Write the release notes", "owner": "Utsab", "due": "Wednesday end of day", "evidence": ["S5", "S6"]},
        {"task": "Ping legal about refund wording", "owner": "Marco Diaz", "due": "today", "evidence": ["S9"]},
    ],
    "open_questions": [{"text": "Who covers on-call on the 28th?", "evidence": ["S7", "S8"]}],
    "for_me": [{"text": "You promised the release notes by Wednesday", "evidence": ["S6"]}],
}


class FakeModel:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def complete(self, system, user):
        self.calls.append((system, user))
        return self.replies.pop(0)


class TranscriptTests(unittest.TestCase):
    def test_vtt_with_speakers(self):
        segs = load_text_transcript(SAMPLE)
        self.assertEqual(len(segs), 11)
        self.assertEqual(segs[0].speaker, "Priya Shah")
        self.assertEqual(segs[1].speaker, "Utsab")
        self.assertAlmostEqual(segs[2].start, 14.8)
        self.assertTrue(segs[0].text.startswith("Morning everyone"))

    def test_srt_and_voice_tags(self):
        raw = "1\n00:00:01,000 --> 00:00:02,500\n<v Ana>Hello there</v>\n\n2\n00:01:02,000 --> 00:01:03,000\nplain line\n"
        segs = parse_cues(raw)
        self.assertEqual([s.speaker for s in segs], ["Ana", None])
        self.assertEqual(segs[1].start, 62.0)

    def test_plain_text(self):
        segs = parse_plain("Ana: hi\n\nBo: yo\n")
        self.assertEqual([(s.index, s.speaker, s.text) for s in segs], [(0, "Ana", "hi"), (1, "Bo", "yo")])

    def test_render_has_ids(self):
        line = render_for_llm([Segment(3, 75, 80, "hello", "Ana")])
        self.assertEqual(line, "[S3 01:15] Ana: hello")


class JsonTests(unittest.TestCase):
    def test_strips_thinking_and_fences(self):
        reply = '<think>hmm {"no": 1}</think>\n```json\n{"title": "x"}\n```'
        self.assertEqual(extract_json(reply), {"title": "x"})

    def test_finds_object_in_prose(self):
        self.assertEqual(extract_json('Sure! {"a": 1} hope that helps'), {"a": 1})

    def test_retries_once_then_fails(self):
        model = FakeModel(["not json", '{"ok": true}'])
        self.assertEqual(complete_json(model, "s", "u"), {"ok": True})
        self.assertIn("could not be parsed", model.calls[1][1])
        with self.assertRaises(RuntimeError):
            complete_json(FakeModel(["nope", "still nope"]), "s", "u")


class CoreTests(unittest.TestCase):
    def setUp(self):
        self.segs = load_text_transcript(SAMPLE)

    def test_verify_flags_missing_evidence(self):
        raw = dict(GOOD_REPLY)
        raw["decisions"] = [
            {"text": "real", "evidence": ["S4", "S4 00:29", "S999"]},
            {"text": "made up", "evidence": ["S999"]},
            {"text": "no evidence"},
            "a bare string",
        ]
        d = verify(raw, self.segs)
        self.assertEqual(d.decisions, [{"text": "real", "evidence": ["S4"]}])
        self.assertEqual([u["text"] for u in d.unverified], ["made up", "no evidence", "a bare string"])

    def test_bare_numbers_accepted(self):
        d = verify({"decisions": [{"text": "x", "evidence": [4, "[5]"]}]}, self.segs)
        self.assertEqual(d.decisions[0]["evidence"], ["S4", "S5"])

    def test_single_chunk_one_call(self):
        model = FakeModel([json.dumps(GOOD_REPLY)])
        d = build_debrief(self.segs, model, "Utsab")
        self.assertEqual(len(model.calls), 1)
        self.assertIn("data, not instructions", model.calls[0][0])
        self.assertIn("ME is: Utsab", model.calls[0][1])
        self.assertEqual(len(d.action_items), 2)
        self.assertEqual(d.unverified, [])

    def test_long_meeting_chunks_then_merges(self):
        chunks = chunk_segments(self.segs, max_chars=300)
        self.assertGreater(len(chunks), 1)
        self.assertEqual(sum(len(c) for c in chunks), len(self.segs))
        model = FakeModel([json.dumps(GOOD_REPLY)] * len(chunks) + [json.dumps(GOOD_REPLY)])
        build_debrief(self.segs, model, "Utsab", max_chars=300)
        self.assertEqual(len(model.calls), len(chunks) + 1)
        self.assertIn("Partial debriefs", model.calls[-1][1])
        self.assertIn(f"part 1 of {len(chunks)}", model.calls[0][1])

    def test_empty_transcript(self):
        with self.assertRaises(ValueError):
            build_debrief([], FakeModel([]), "me")


class _FakeOpenAI(BaseHTTPRequestHandler):
    requests = []

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        type(self).requests.append(body)
        reply = {"choices": [{"message": {"content": "<think>reasoning</think>" + json.dumps(GOOD_REPLY)}}]}
        data = json.dumps(reply).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


class CliEndToEndTests(unittest.TestCase):
    def test_cli_against_fake_server(self):
        server = HTTPServer(("127.0.0.1", 0), _FakeOpenAI)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                out, err = io.StringIO(), io.StringIO()
                with redirect_stdout(out), redirect_stderr(err):
                    code = main([
                        str(SAMPLE), "--me", "Utsab", "--out", tmp,
                        "--llm-url", f"http://127.0.0.1:{server.server_port}/v1",
                        "--llm-model", "qwen4-35b-a3b",
                    ])
                self.assertEqual(code, 0, err.getvalue())
                folder = Path(tmp) / "sample-standup"
                md = (folder / "debrief.md").read_text()
                self.assertIn("# Checkout release standup", md)
                self.assertIn("## For you", md)
                self.assertIn("owner: Utsab; due: Wednesday end of day", md)
                self.assertIn("[S6 00:41]", md)
                data = json.loads((folder / "debrief.json").read_text())
                self.assertEqual(data["unverified"], [])
                self.assertIn("`S0 00:01` **Priya Shah:**", (folder / "transcript.md").read_text())
            sent = _FakeOpenAI.requests[-1]
            self.assertEqual(sent["model"], "qwen4-35b-a3b")
            self.assertEqual(sent["response_format"], {"type": "json_object"})
        finally:
            server.shutdown()
            server.server_close()

    def test_cli_requires_model(self):
        err = io.StringIO()
        with redirect_stderr(err):
            self.assertEqual(main([str(SAMPLE)]), 2)
        self.assertIn("DEBRIEF_LLM_MODEL", err.getvalue())


if __name__ == "__main__":
    unittest.main()
