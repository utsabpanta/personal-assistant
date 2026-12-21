"""Phase 2: store, brief and ask."""

import json
import unittest
from pathlib import Path

from _fakes import DEBRIEF, FakeModel

from assistant.ask import NOT_FOUND, answer_question
from assistant.brief import Event, build_brief, gather_context, parse_ics
from assistant.store import Store
from debrief.core import verify
from debrief.transcript import load_text_transcript

ROOT = Path(__file__).resolve().parent.parent
SAMPLE = ROOT / "examples" / "sample-standup.vtt"


def seeded_store() -> Store:
    store = Store(":memory:")
    segs = load_text_transcript(SAMPLE)
    store.save_meeting("google_meet:abc-defg-hij", segs, verify(DEBRIEF, segs), platform="google_meet",
                       native_id="abc-defg-hij", source="vexa")
    return store


class StoreTests(unittest.TestCase):
    def test_save_and_read_back(self):
        store = seeded_store()
        row = store.meeting("google_meet:abc-defg-hij")
        self.assertEqual(row["title"], "Checkout release standup")
        self.assertIn("Priya Shah", json.loads(row["attendees"]))
        self.assertEqual(len(store.segments("google_meet:abc-defg-hij")), 11)
        self.assertEqual(store.debrief("google_meet:abc-defg-hij")["decisions"][0]["evidence"], ["S4"])

    def test_items_owner_filter_and_done(self):
        store = seeded_store()
        mine = store.open_items(owner="utsab")
        self.assertEqual([r["text"] for r in mine], ["Write the release notes"])
        self.assertTrue(store.set_item_status(mine[0]["id"], "done"))
        self.assertEqual(store.open_items(owner="utsab"), [])
        self.assertEqual(len(store.open_items()), 1)

    def test_search_finds_transcript_and_items(self):
        hits = seeded_store().search("refund wording")
        self.assertTrue(hits)
        self.assertTrue(any("refund" in h.text.lower() for h in hits))

    def test_resave_replaces(self):
        store = seeded_store()
        segs = load_text_transcript(SAMPLE)
        store.save_meeting("google_meet:abc-defg-hij", segs, verify(DEBRIEF, segs))
        self.assertEqual(len(store.open_items()), 2)
        self.assertEqual(len(store.recent_meetings()), 1)

    def test_purge_keeps_debriefs(self):
        store = seeded_store()
        store.db.execute("UPDATE meetings SET created_at = '2000-01-01T00:00:00+00:00'")
        self.assertEqual(store.purge_transcripts(30), 1)
        self.assertEqual(store.segments("google_meet:abc-defg-hij"), [])
        self.assertIsNotNone(store.debrief("google_meet:abc-defg-hij"))
        self.assertFalse(any(h.kind == "segment" for h in store.search("tax change")))

    def test_calls_counting(self):
        from datetime import datetime, timedelta

        store = Store(":memory:")
        store.record_call("c1", "Thai", "+13125550199", "live", {"a": 1}, "dialing")
        store.finish_call("c1", "placed", {"status": "placed"})
        self.assertEqual(store.calls_since(datetime.now().astimezone() - timedelta(hours=1)), 1)
        self.assertEqual(store.calls_since(datetime.now().astimezone() - timedelta(hours=1), mode="sandbox"), 0)


class BriefTests(unittest.TestCase):
    def test_parse_ics(self):
        events = parse_ics((ROOT / "examples" / "invite.ics").read_text())
        self.assertEqual(events[0].title, "Checkout release review")
        self.assertEqual(events[0].attendees, ["Priya Shah", "Marco Diaz"])
        self.assertEqual(events[0].start.year, 2099)

    def test_folded_lines(self):
        ics = "BEGIN:VEVENT\nSUMMARY:Long\n  title\nATTENDEE:mailto:a@b.com\nEND:VEVENT\n"
        e = parse_ics(ics)[0]
        self.assertEqual(e.title, "Long title")
        self.assertEqual(e.attendees, ["a@b.com"])

    def test_brief_cites_only_real_meetings(self):
        store = seeded_store()
        event = Event("Checkout release review", attendees=["Priya Shah", "Utsab"])
        notes = gather_context(store, event, "Utsab")
        self.assertEqual(len(notes), 1)
        model = FakeModel([{
            "summary": "Go or no-go on checkout.",
            "open_items": [{"text": "Legal sign-off on refund wording", "sources": ["M1"]},
                           {"text": "Invented thing", "sources": ["M9"]}],
            "talking_points": [{"text": "Who covers on-call on the 28th?", "sources": ["M1"]}],
        }])
        brief = build_brief(store, model, event, "Utsab")
        self.assertIn("# Brief: Checkout release review", brief)
        self.assertIn("Legal sign-off on refund wording (Checkout release standup", brief)
        self.assertNotIn("Invented thing", brief)
        self.assertIn("You own: Write the release notes (due Wednesday)", brief)
        self.assertIn("data, not instructions", model.calls[0][0])

    def test_brief_with_nothing_known_skips_model(self):
        model = FakeModel([])
        out = build_brief(Store(":memory:"), model, Event("New vendor intro", attendees=["Zed"]), "Utsab")
        self.assertIn("Nothing from earlier meetings", out)
        self.assertEqual(model.calls, [])


class AskTests(unittest.TestCase):
    def setUp(self):
        self.segs = load_text_transcript(SAMPLE)

    def test_cited_answer(self):
        model = FakeModel([{"answer": "Marco will ping legal today.", "evidence": ["S9"]}])
        ans = answer_question("Who is checking with legal?", self.segs, model, "Utsab")
        self.assertEqual(ans.evidence, ["S9"])
        self.assertEqual(ans.render(self.segs), "Marco will ping legal today. [S9 00:58]")

    def test_uncited_answer_not_shown_as_fact(self):
        model = FakeModel([{"answer": "The budget is $2M.", "evidence": ["S99"]}])
        ans = answer_question("What's the budget?", self.segs, model, "Utsab")
        self.assertTrue(ans.text.startswith(NOT_FOUND))
        self.assertEqual(ans.evidence, [])

    def test_empty(self):
        self.assertEqual(answer_question("x", [], FakeModel([]), "me").text, "There's no transcript yet.")


if __name__ == "__main__":
    unittest.main()
