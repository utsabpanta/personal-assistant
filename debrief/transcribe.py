"""Speech-to-text backends. Both run on your own machine or server."""

from __future__ import annotations

import json
import mimetypes
import urllib.request
import uuid
from pathlib import Path

from .transcript import Segment


def transcribe_local(audio: Path, model_size: str = "large-v3-turbo", language: str | None = None) -> list[Segment]:
    """Transcribe with faster-whisper (open Whisper weights, runs on CPU or GPU)."""
    try:
        from faster_whisper import WhisperModel
    except ImportError as exc:  # pragma: no cover - depends on the optional extra
        raise SystemExit(
            "faster-whisper isn't installed. Run: pip install 'faster-whisper>=1.1'\n"
            "Or pass a .vtt/.srt transcript instead of audio."
        ) from exc

    model = WhisperModel(model_size, device="auto", compute_type="auto")
    # vad_filter skips long silences, which also cuts Whisper's made-up text on quiet audio.
    raw_segments, _info = model.transcribe(str(audio), language=language, vad_filter=True)
    out: list[Segment] = []
    for seg in raw_segments:
        text = seg.text.strip()
        if text:
            out.append(Segment(len(out), float(seg.start), float(seg.end), text))
    return out


def transcribe_endpoint(audio: Path, base_url: str, model: str, api_key: str = "none") -> list[Segment]:
    """Transcribe through any OpenAI-compatible /audio/transcriptions server.

    Use this for a self-hosted server running Parakeet, Voxtral or Whisper (for
    example vLLM or a speaches/faster-whisper-server container).
    """
    boundary = uuid.uuid4().hex
    mime = mimetypes.guess_type(audio.name)[0] or "application/octet-stream"
    parts = []
    for name, value in (("model", model), ("response_format", "verbose_json")):
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
        )
    parts.append(
        (
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{audio.name}"\r\n'
            f"Content-Type: {mime}\r\n\r\n"
        ).encode()
        + audio.read_bytes()
        + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode())
    req = urllib.request.Request(
        base_url.rstrip("/") + "/audio/transcriptions",
        data=b"".join(parts),
        headers={
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=3600) as resp:
        body = json.loads(resp.read().decode())

    raw = body.get("segments") or []
    if not raw and body.get("text"):
        raw = [{"start": 0.0, "end": 0.0, "text": body["text"]}]
    out: list[Segment] = []
    for seg in raw:
        text = str(seg.get("text", "")).strip()
        if text:
            out.append(Segment(len(out), float(seg.get("start", 0)), float(seg.get("end", 0)), text))
    return out
