"""Command line: python -m debrief <recording or transcript> [options]"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from .core import build_debrief
from .llm import OpenAICompatible
from .render import write_outputs
from .transcribe import transcribe_endpoint, transcribe_local
from .transcript import TEXT_SUFFIXES, load_text_transcript


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    env = os.environ.get
    p = argparse.ArgumentParser(
        prog="debrief",
        description="Turn a meeting recording or transcript into a checked debrief, using open models you run yourself.",
    )
    p.add_argument("input", type=Path, help="audio/video file, or a .vtt/.srt/.txt transcript")
    p.add_argument("--me", default=env("DEBRIEF_ME", "me"), help="your name as people say it in meetings")
    p.add_argument("--out", type=Path, default=Path("out"), help="output folder (a subfolder per input is made)")

    llm = p.add_argument_group("LLM (any OpenAI-compatible server)")
    llm.add_argument("--llm-url", default=env("DEBRIEF_LLM_URL", "http://localhost:11434/v1"))
    llm.add_argument("--llm-model", default=env("DEBRIEF_LLM_MODEL"), help="model name on that server (required)")
    llm.add_argument("--llm-key", default=env("DEBRIEF_LLM_KEY", "none"))
    llm.add_argument("--no-json-mode", action="store_true", help="for servers that reject response_format")
    llm.add_argument("--max-chars", type=int, default=int(env("DEBRIEF_MAX_CHARS", "48000")),
                     help="transcript characters per model call; lower it for small context windows")

    stt = p.add_argument_group("speech-to-text (only used for audio input)")
    stt.add_argument("--stt", choices=["local", "endpoint"], default=env("DEBRIEF_STT", "local"),
                     help="local = faster-whisper in this process; endpoint = an OpenAI-compatible transcription server")
    stt.add_argument("--whisper-model", default=env("DEBRIEF_WHISPER_MODEL", "large-v3-turbo"))
    stt.add_argument("--language", default=env("DEBRIEF_LANGUAGE"), help="e.g. en; leave unset to auto-detect")
    stt.add_argument("--stt-url", default=env("DEBRIEF_STT_URL", "http://localhost:8000/v1"))
    stt.add_argument("--stt-model", default=env("DEBRIEF_STT_MODEL", "whisper-1"))
    stt.add_argument("--stt-key", default=env("DEBRIEF_STT_KEY", "none"))
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if not args.input.is_file():
        print(f"No such file: {args.input}", file=sys.stderr)
        return 2
    if not args.llm_model:
        print("Set the model with --llm-model or DEBRIEF_LLM_MODEL (see README).", file=sys.stderr)
        return 2

    if args.input.suffix.lower() in TEXT_SUFFIXES:
        print(f"Reading transcript {args.input.name}", file=sys.stderr)
        segments = load_text_transcript(args.input)
    elif args.stt == "endpoint":
        print(f"Transcribing {args.input.name} via {args.stt_url}", file=sys.stderr)
        segments = transcribe_endpoint(args.input, args.stt_url, args.stt_model, args.stt_key)
    else:
        print(f"Transcribing {args.input.name} with faster-whisper {args.whisper_model}", file=sys.stderr)
        segments = transcribe_local(args.input, args.whisper_model, args.language)

    if not segments:
        print("The transcript came out empty, so there's nothing to debrief.", file=sys.stderr)
        return 1
    print(f"{len(segments)} segments. Writing the debrief with {args.llm_model}", file=sys.stderr)

    model = OpenAICompatible(args.llm_url, args.llm_model, args.llm_key, json_mode=not args.no_json_mode)
    try:
        debrief = build_debrief(segments, model, args.me, args.max_chars)
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    out_dir = args.out / args.input.stem
    for path in write_outputs(out_dir, debrief, segments):
        print(path)
    if debrief.unverified:
        print(f"{len(debrief.unverified)} item(s) had no valid evidence; see 'Unverified' in debrief.md",
              file=sys.stderr)
    return 0
