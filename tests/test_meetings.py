"""Phases 1 and 5: Vexa client and the attend loop."""

import json
import tempfile
import unittest
from pathlib import Path

from _fakes import DEBRIEF, FakeModel, FakeNotifier, FakeOpener

from assistant.meetings.session import AttendOptions, attend, check_attend_policy, follow_transcript
from assistant.meetings.vexa import MeetingRef, NotSupported, VexaClient, parse_meeting, segments_from_vexa
from assistant.store import Store

VEXA_SEGMENTS = [
    {"speaker": "Priya Shah", "text": "Morning everyone.", "start": 1.0, "end": 3.0, "completed": True},
    {"speaker": "Utsab", "text": "Pricing fix is merged.", "start": 7.0, "end": 9.0, "completed": True},
    {"speaker": "Marco Diaz", "text": "Ship Thursday.", "start": 21.0, "end": 24.0, "completed": True},
    {"speaker": "Priya Shah", "text": "Decided.", "start": 29.0, "end": 30.0, "completed": True},
    {"speaker": "Priya Shah", "text": "Utsab, release notes by Wednesday?", "start": 33.0, "end": 36.0, "completed": True},
    {"speaker": "Utsab", "text": "Yes, by Wednesday.", "start": 41.0, "end": 43.0, "completed": True},
    {"speaker": "Marco Diaz", "text": "Who covers the 28th?", "start": 43.5, "end": 46.0, "completed": True},
    {"speaker": "Priya Shah", "text": "Later.", "start": 52.0, "end": 53.0, "completed": True},
    {"speaker": "Priya Shah", "text": "Legal sign-off?", "start": 54.0, "end": 56.0, "completed": True},
    {"speaker": "Marco Diaz", "text": "I'll ping them today.", "start": 58.0, "end": 60.0, "completed": True},
    {"speaker": "Priya Shah", "text": "still talk", "start": 61.0, "end": 62.0, "completed": False},
]


class ParseTests(unittest.TestCase):
    def test_links(self):
        self.assertEqual(parse_meeting("https://meet.google.com/abc-defg-hij?authuser=0").key, "google_meet:abc-defg-hij")
        z = parse_meeting("https://us02web.zoom.us/j/81234567890?pwd=XyZ")
        self.assertEqual((z.platform, z.native_id), ("zoom", "81234567890"))
        t = parse_meeting("https://teams.microsoft.com/meet/9876543210123?p=AbC123")
        self.assertEqual((t.platform, t.native_id, t.passcode), ("teams", "9876543210123", "AbC123"))
        self.assertEqual(parse_meeting("teams:123456789", passcode="pw").passcode, "pw")
        self.assertEqual(parse_meeting("123 456 789", platform="zoom").native_id, "123456789")
        with self.assertRaises(ValueError):
            parse_meeting("https://example.com/meeting")

    def test_segments_drop_drafts_and_sort(self):
        segs = segments_from_vexa(list(reversed(VEXA_SEGMENTS)))
        self.assertEqual(len(segs), 10)
        self.assertEqual(segs[0].text, "Morning everyone.")
        self.assertEqual([s.index for s in segs], list(range(10)))
        self.assertEqual(len(segments_from_vexa(VEXA_SEGMENTS, include_drafts=True)), 11)

    def test_iso_times(self):
        segs = segments_from_vexa([
            {"text": "b", "start": "2026-12-21T15:00:10Z", "end": "2026-12-21T15:00:12Z"},
            {"text": "a", "start": "2026-12-21T15:00:00Z", "end": "2026-12-21T15:00:02Z"},
        ])
        self.assertEqual([s.text for s in segs], ["a", "b"])


class FakeVexa:
    """Transcript grows over a few polls, then stops changing."""

    def __init__(self, can_speak=False):
        self.calls = []
        self.polls = 0
        self.can_speak = can_speak

    def send_bot(self, ref, bot_name, language=None):
        self.calls.append(("send", ref.key, bot_name))

    def transcript(self, ref, include_drafts=False):
        self.polls += 1
        upto = min(len(VEXA_SEGMENTS), 4 * self.polls)
        return segments_from_vexa(VEXA_SEGMENTS[:upto])

    def stop_bot(self, ref):
        self.calls.append(("stop", ref.key))

    def speak(self, ref, text):
        self.calls.append(("speak", text))
        if not self.can_speak:
            raise NotSupported(404, "no")


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


class AttendTests(unittest.TestCase):
    def run_attend(self, opts, client):
        clock = FakeClock()
        model = FakeModel([DEBRIEF, {"message": "Thanks all. I'll have the release notes by Wednesday."}])
        notifier = FakeNotifier()
        store = Store(":memory:")
        with tempfile.TemporaryDirectory() as tmp:
            opts.out_dir = Path(tmp)
            result = attend(MeetingRef("google_meet", "abc-defg-hij"), client=client, store=store, model=model,
                            notifier=notifier, opts=opts, sleep=clock.sleep, clock=clock)
            files = [p.name for p in result.files]
        return result, notifier, store, files, model

    def test_phase1_with_you(self):
        client = FakeVexa()
        opts = AttendOptions(me="Utsab", bot_name="Utsab's AI notetaker", poll_secs=30, idle_minutes=2)
        result, notifier, store, files, model = self.run_attend(opts, client)
        self.assertEqual(client.calls[0], ("send", "google_meet:abc-defg-hij", "Utsab's AI notetaker"))
        self.assertIn(("stop", "google_meet:abc-defg-hij"), client.calls)
        self.assertFalse(any(c[0] == "speak" for c in client.calls))
        self.assertEqual(len(result.segments), 10)
        self.assertIsNone(result.followup)
        self.assertEqual(files, ["debrief.md", "debrief.json", "transcript.md"])
        self.assertIn("For you:", notifier.messages[-1])
        self.assertEqual(len(store.open_items()), 2)
        self.assertEqual(len(model.calls), 1)

    def test_phase5_for_you_needs_host_agreement(self):
        opts = AttendOptions(me="Utsab", bot_name="Utsab's AI notetaker", for_you=True)
        with self.assertRaises(PermissionError):
            self.run_attend(opts, FakeVexa())
        self.assertTrue(check_attend_policy(AttendOptions(me="U", bot_name="Utsab")))

    def test_phase5_for_you(self):
        client = FakeVexa(can_speak=False)
        opts = AttendOptions(me="Utsab", bot_name="Utsab's AI notetaker", for_you=True, host_agreed=True,
                             idle_minutes=2)
        result, notifier, _store, _files, model = self.run_attend(opts, client)
        self.assertEqual(sum(1 for c in client.calls if c[0] == "speak"), 1)
        self.assertIn("can't speak", " ".join(result.notes))
        self.assertIn("release notes by Wednesday", result.followup)
        self.assertIn("Draft follow-up for you to send", notifier.messages[-1])
        self.assertEqual(len(model.calls), 2)

    def test_follow_stops_at_max_minutes(self):
        class Endless(FakeVexa):
            def transcript(self, ref, include_drafts=False):
                self.polls += 1
                return segments_from_vexa([{"text": f"line {i}", "start": i} for i in range(self.polls)])

        clock = FakeClock()
        opts = AttendOptions(me="U", bot_name="AI notetaker", poll_secs=60, idle_minutes=5, max_minutes=10)
        segs = follow_transcript(Endless(), MeetingRef("zoom", "1"), opts, clock.sleep, clock)
        self.assertLessEqual(clock.t, 11 * 60)
        self.assertGreater(len(segs), 5)


class VexaClientTests(unittest.TestCase):
    def test_requests(self):
        def handler(req):
            if req.get_method() == "POST" and req.full_url.endswith("/bots"):
                return 201, {"id": 1}
            if req.full_url.endswith("/speak"):
                return 404, "not found"
            if req.get_method() == "GET":
                return 200, {"segments": VEXA_SEGMENTS}
            return 204, ""

        opener = FakeOpener(handler)
        client = VexaClient("http://vexa:18056/", "k", opener=opener)
        ref = MeetingRef("teams", "123456789", "pw")
        client.send_bot(ref, "Utsab's AI notetaker", language="en")
        sent = json.loads(opener.requests[0].data)
        self.assertEqual(sent["passcode"], "pw")
        self.assertEqual(sent["automatic_leave"], {"max_time_left_alone": 300000})
        self.assertEqual(opener.requests[0].get_header("X-api-key"), "k")
        self.assertEqual(len(client.transcript(ref)), 10)
        self.assertEqual(opener.requests[1].full_url, "http://vexa:18056/transcripts/teams/123456789")
        client.stop_bot(ref)
        self.assertEqual(opener.requests[2].get_method(), "DELETE")
        with self.assertRaises(NotSupported):
            client.speak(ref, "hi")

    def test_missing_key(self):
        with self.assertRaises(SystemExit):
            VexaClient("http://x", None)


if __name__ == "__main__":
    unittest.main()
