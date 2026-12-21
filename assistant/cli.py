"""assistant: one command for every phase.

  assistant debrief <file>            Phase 0: debrief a recording or caption file
  assistant meet <link>               Phase 1: send the notetaker to a meeting you're in
  assistant brief --ics <file>        Phase 2: brief before a meeting
  assistant ask <meeting> "question"  Phase 2: ask about a live or stored meeting
  assistant items | search | purge    Phase 2: your memory
  assistant call <order.json>         Phase 3 (sandbox) and 4 (live): place a pickup order by phone
  assistant attend <link> --host-agreed  Phase 5: attend for you, listen-only
  assistant doctor                    check your model servers
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from debrief.llm import OpenAICompatible

from .config import Settings, load_dotenv


def _model(settings: Settings) -> OpenAICompatible:
    settings.require_llm()
    return OpenAICompatible(settings.llm_url, settings.llm_model, settings.llm_key)


def _store(settings: Settings):
    from .store import Store

    return Store(settings.db_path)


def cmd_debrief(args, settings: Settings) -> int:
    from debrief.cli import main as debrief_main

    argv = [str(args.input), "--me", settings.me, "--out", str(settings.out_dir)]
    if settings.llm_model:
        argv += ["--llm-model", settings.llm_model]
    argv += ["--llm-url", settings.llm_url, "--llm-key", settings.llm_key]
    code = debrief_main(argv)
    if code == 0 and args.save:
        import json

        from debrief.core import verify
        from debrief.transcript import TEXT_SUFFIXES, load_text_transcript

        folder = settings.out_dir / args.input.stem
        raw = json.loads((folder / "debrief.json").read_text())
        segments = (load_text_transcript(args.input) if args.input.suffix.lower() in TEXT_SUFFIXES else None)
        if segments is None:
            print("Saved only text transcripts to memory; audio needs `assistant meet` or a caption file.",
                  file=sys.stderr)
            return 0
        _store(settings).save_meeting(f"file:{args.input.stem}", segments, verify(raw, segments),
                                      source=str(args.input.name))
        print(f"Saved to memory as file:{args.input.stem}", file=sys.stderr)
    return code


def _attend(args, settings: Settings, for_you: bool) -> int:
    from .meetings.session import AttendOptions, attend
    from .meetings.vexa import VexaClient, parse_meeting
    from .notify import make_approver, make_notifier

    ref = parse_meeting(args.meeting, args.platform, args.passcode)
    opts = AttendOptions(me=settings.me, bot_name=args.bot_name or settings.bot_name, for_you=for_you,
                         host_agreed=getattr(args, "host_agreed", False), language=args.language,
                         idle_minutes=args.idle_minutes, max_minutes=args.max_minutes, out_dir=settings.out_dir)
    notifier = make_notifier(settings)
    if for_you:
        approver = make_approver(settings)
        if not approver.approve(f"Send {opts.bot_name} to {ref.platform} meeting {ref.native_id} without you? "
                                "It joins listen-only under its AI name and you get a debrief and a follow-up draft."):
            notifier.send("Not sending the notetaker: not approved.")
            return 1
    try:
        result = attend(ref, client=VexaClient(settings.vexa_url, settings.vexa_key), store=_store(settings),
                        model=_model(settings), notifier=notifier, opts=opts)
    except PermissionError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    return 0 if result.debrief else 1


def cmd_meet(args, settings):
    return _attend(args, settings, for_you=False)


def cmd_attend(args, settings):
    return _attend(args, settings, for_you=True)


def cmd_brief(args, settings: Settings) -> int:
    from .brief import Event, build_brief, load_event

    if args.ics:
        event = load_event(args.ics)
    elif args.title:
        event = Event(title=args.title, attendees=args.attendees or [])
    else:
        print("Give --ics <file> or --title.", file=sys.stderr)
        return 2
    print(build_brief(_store(settings), _model(settings), event, settings.me))
    return 0


def cmd_ask(args, settings: Settings) -> int:
    from .ask import answer_question

    store = _store(settings)
    segments = store.segments(args.meeting) if store.meeting(args.meeting) else None
    if segments is None:
        from .meetings.vexa import VexaClient, parse_meeting

        ref = parse_meeting(args.meeting, args.platform, args.passcode)
        segments = VexaClient(settings.vexa_url, settings.vexa_key).transcript(ref, include_drafts=True)
    print(answer_question(args.question, segments, _model(settings), settings.me).render(segments))
    return 0


def cmd_items(args, settings: Settings) -> int:
    store = _store(settings)
    if args.done is not None:
        ok = store.set_item_status(args.done, "done")
        print("Marked done." if ok else "No item with that number.")
        return 0 if ok else 1
    rows = store.open_items(owner=None if args.all else settings.me)
    if not rows:
        print("No open action items.")
    for r in rows:
        due = f" (due {r['due']})" if r["due"] else ""
        print(f"#{r['id']} {r['text']}{due} - {r['owner'] or 'owner not said'} - {r['meeting_title']}")
    return 0


def cmd_search(args, settings: Settings) -> int:
    hits = _store(settings).search(args.query, limit=args.limit)
    if not hits:
        print("Nothing found.")
    for h in hits:
        print(f"[{h.meeting_title or h.meeting_id} {h.ref}] {h.text}")
    return 0


def cmd_purge(args, settings: Settings) -> int:
    n = _store(settings).purge_transcripts(args.days if args.days is not None else settings.keep_transcript_days)
    print(f"Removed transcripts from {n} meeting(s). Debriefs and action items were kept.")
    return 0


def cmd_call(args, settings: Settings) -> int:
    from .calls.order import Order
    from .calls.runner import place_order_call
    from .notify import make_approver, make_notifier

    order = Order.load(args.order)
    if args.check:
        from .calls.runner import approval_text, preflight

        policy, problems = preflight(order, settings, _store(settings))
        print(approval_text(order, policy, policy.dial_number(order) or "(no number)"))
        print("Ready to call." if not problems else "Not ready:\n- " + "\n- ".join(problems))
        return 0 if not problems else 1
    outcome = place_order_call(order, settings, _store(settings), make_approver(settings), make_notifier(settings))
    return 0 if outcome.get("status") == "placed" else 1


def cmd_doctor(args, settings: Settings) -> int:
    from .doctor import run_doctor

    checks = run_doctor(settings, include_stt=not args.no_stt)
    for c in checks:
        print(f"{'ok  ' if c.ok else 'FIX '} {c.name}: {c.detail}")
    required = [c for c in checks if c.name in ("LLM server", "LLM_MODEL", "JSON reply")]
    return 0 if all(c.ok for c in required) else 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="assistant", description="Personal assistant on open models.")
    sub = p.add_subparsers(dest="cmd", required=True)

    d = sub.add_parser("debrief", help="Phase 0: debrief a recording or caption file")
    d.add_argument("input", type=Path)
    d.add_argument("--save", action="store_true", help="also save it to memory")
    d.set_defaults(fn=cmd_debrief)

    for name, fn, help_text in (("meet", cmd_meet, "Phase 1: send the notetaker to a meeting you're in"),
                                ("attend", cmd_attend, "Phase 5: attend for you, listen-only")):
        m = sub.add_parser(name, help=help_text)
        m.add_argument("meeting", help="join link, or platform:id")
        m.add_argument("--platform", choices=["google_meet", "zoom", "teams"])
        m.add_argument("--passcode")
        m.add_argument("--language")
        m.add_argument("--bot-name")
        m.add_argument("--idle-minutes", type=float, default=10)
        m.add_argument("--max-minutes", type=float, default=180)
        if name == "attend":
            m.add_argument("--host-agreed", action="store_true", help="the host has said the notetaker may attend")
        m.set_defaults(fn=fn)

    b = sub.add_parser("brief", help="Phase 2: brief before a meeting")
    b.add_argument("--ics", type=Path, help="calendar invite file")
    b.add_argument("--title")
    b.add_argument("--attendees", nargs="*")
    b.set_defaults(fn=cmd_brief)

    a = sub.add_parser("ask", help="Phase 2: ask about a stored meeting id or a live meeting link")
    a.add_argument("meeting")
    a.add_argument("question")
    a.add_argument("--platform", choices=["google_meet", "zoom", "teams"])
    a.add_argument("--passcode")
    a.set_defaults(fn=cmd_ask)

    i = sub.add_parser("items", help="your open action items")
    i.add_argument("--all", action="store_true", help="everyone's, not just yours")
    i.add_argument("--done", type=int, metavar="ID", help="mark an item done")
    i.set_defaults(fn=cmd_items)

    s = sub.add_parser("search", help="search meetings in memory")
    s.add_argument("query")
    s.add_argument("--limit", type=int, default=20)
    s.set_defaults(fn=cmd_search)

    g = sub.add_parser("purge", help="delete old transcripts, keep debriefs")
    g.add_argument("--days", type=int)
    g.set_defaults(fn=cmd_purge)

    c = sub.add_parser("call", help="Phases 3-4: place a pickup order by phone")
    c.add_argument("order", type=Path)
    c.add_argument("--check", action="store_true", help="run every check and show the approval text; dial nothing")
    c.set_defaults(fn=cmd_call)

    dr = sub.add_parser("doctor", help="check your model servers")
    dr.add_argument("--no-stt", action="store_true", help="skip the speech-to-text server check")
    dr.set_defaults(fn=cmd_doctor)
    return p


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    args = build_parser().parse_args(argv)
    return args.fn(args, Settings.from_env())


if __name__ == "__main__":
    sys.exit(main())
