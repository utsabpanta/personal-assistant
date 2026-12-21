"""A scripted stand-in for an OpenAI-compatible model server, used only to record the README demos.

It returns fixed JSON for the sample standup, so the recordings are reproducible
without a GPU. Real use points LLM_URL at Ollama, vLLM, SGLang or llama.cpp instead.

    python scripts/demo_model.py 18999
"""

import json
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

DEBRIEF = {
    "title": "Checkout release standup",
    "summary": ("The team agreed to ship checkout on Thursday without the tax change, which isn't ready. "
                "On-call cover for the 28th and legal's sign-off on the refund wording are still open."),
    "decisions": [{"text": "Ship checkout Thursday without the tax change", "evidence": ["S3", "S4"]}],
    "action_items": [
        {"task": "Write the release notes", "owner": "Utsab", "due": "Wednesday end of day", "evidence": ["S5", "S6"]},
        {"task": "Ping legal about the refund wording", "owner": "Marco Diaz", "due": "today", "evidence": ["S9"]},
    ],
    "open_questions": [
        {"text": "Who covers on-call on the 28th?", "evidence": ["S7", "S8"]},
        {"text": "Has legal signed off on the refund wording?", "evidence": ["S8"]},
    ],
    "for_me": [{"text": "You said you'd have the release notes by Wednesday", "evidence": ["S6"]}],
}
ANSWER = {"answer": "Marco Diaz said he'd ping legal about the refund wording today.", "evidence": ["S9"]}
BRIEF = {
    "summary": "Likely a go or no-go on Thursday's checkout release. Two items from Monday's standup are still open.",
    "open_items": [{"text": "Legal sign-off on the refund wording", "sources": ["M1"]},
                   {"text": "On-call cover for the 28th", "sources": ["M1"]}],
    "talking_points": [{"text": "Confirm the tax change stays out of Thursday's release", "sources": ["M1"]}],
}


class Handler(BaseHTTPRequestHandler):
    def _send(self, payload: dict) -> None:
        data = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self._send({"object": "list", "data": [{"id": "demo-stand-in", "object": "model"}]})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        system = body["messages"][0]["content"]
        if "question about a meeting" in system:
            out = ANSWER
        elif "pre-meeting brief" in system:
            out = BRIEF
        elif '"ok": true' in system:
            out = {"ok": True, "word": "mango"}
        else:
            out = DEBRIEF
        self._send({"choices": [{"message": {"content": json.dumps(out)}}]})

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    HTTPServer(("127.0.0.1", int(sys.argv[1]) if len(sys.argv) > 1 else 18999), Handler).serve_forever()
