import io
import json


class FakeModel:
    """Returns canned replies in order; a callable reply gets (system, user)."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def complete(self, system, user):
        self.calls.append((system, user))
        reply = self.replies.pop(0)
        return reply(system, user) if callable(reply) else (reply if isinstance(reply, str) else json.dumps(reply))


class FakeNotifier:
    def __init__(self):
        self.messages = []

    def send(self, text):
        self.messages.append(text)


class FakeApprover:
    def __init__(self, answer):
        self.answer = answer
        self.asked = []

    def approve(self, summary):
        self.asked.append(summary)
        return self.answer


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeOpener:
    """Stands in for urllib.request.urlopen. handler(req) returns (status, body) or raises."""

    def __init__(self, handler):
        self.handler = handler
        self.requests = []

    def __call__(self, req, timeout=None):
        self.requests.append(req)
        status, body = self.handler(req)
        if status >= 400:
            import urllib.error

            raise urllib.error.HTTPError(req.full_url, status, "error", {}, io.BytesIO(body.encode()))
        return FakeResponse(body.encode() if isinstance(body, str) else json.dumps(body).encode())


DEBRIEF = {
    "title": "Checkout release standup",
    "summary": "The team agreed to ship checkout Thursday without the tax change.",
    "decisions": [{"text": "Ship checkout Thursday without the tax change", "evidence": ["S4"]}],
    "action_items": [
        {"task": "Write the release notes", "owner": "Utsab", "due": "Wednesday", "evidence": ["S5", "S6"]},
        {"task": "Ping legal about refund wording", "owner": "Marco Diaz", "due": "today", "evidence": ["S9"]},
    ],
    "open_questions": [{"text": "Who covers on-call on the 28th?", "evidence": ["S7"]}],
    "for_me": [{"text": "You promised the release notes by Wednesday", "evidence": ["S6"]}],
}
