"""Record a terminal-style GIF by really running commands and drawing their output.

    python scripts/record_gif.py demo        # docs/images/demo-meetings.gif
    python scripts/record_gif.py call-check  # docs/images/demo-call-check.gif

Needs Pillow (pip install -e '.[docs]'). Each tape runs its commands for real in a
temporary workspace; "demo" points LLM_URL at scripts/demo_model.py so it needs no GPU.
To record your own model instead, set LLM_URL and LLM_MODEL and pass --real-model.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
FONT_PATHS = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
    "/System/Library/Fonts/Menlo.ttc",
    "/Library/Fonts/Menlo.ttc",
    "C:/Windows/Fonts/consola.ttf",
]

BG, BAR, FG, DIM, PROMPT, CMD, NOTE = "#0f1115", "#1c1f26", "#d7dae0", "#8b93a1", "#7ee787", "#ffffff", "#79c0ff"
COLS, ROWS, SIZE, PAD = 96, 30, 15, 16


def font(size: int = SIZE):
    for path in FONT_PATHS:
        if Path(path).exists():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


class Screen:
    def __init__(self, title: str):
        self.font = font()
        self.cw = int(self.font.getlength("M"))
        self.lh = SIZE + 6
        self.w = PAD * 2 + COLS * self.cw
        self.h = 34 + PAD * 2 + ROWS * self.lh
        self.title = title
        self.lines: list[tuple[str, str]] = []  # (color, text)
        self.frames: list[Image.Image] = []
        self.durations: list[int] = []

    def add(self, text: str, color: str = FG) -> None:
        for raw in text.splitlines() or [""]:
            for chunk in textwrap.wrap(raw, COLS, replace_whitespace=False, drop_whitespace=False) or [""]:
                self.lines.append((color, chunk))

    def snap(self, ms: int, cursor: bool = False) -> None:
        img = Image.new("RGB", (self.w, self.h), BG)
        d = ImageDraw.Draw(img)
        d.rectangle([0, 0, self.w, 34], fill=BAR)
        for i, c in enumerate(("#ff5f56", "#ffbd2e", "#27c93f")):
            d.ellipse([14 + i * 20, 11, 26 + i * 20, 23], fill=c)
        d.text((self.w // 2, 17), self.title, fill=DIM, font=self.font, anchor="mm")
        visible = self.lines[-ROWS:]
        y = 34 + PAD
        for color, text in visible:
            if color == PROMPT:  # "$ command": prompt green, command white
                d.text((PAD, y), "$", fill=PROMPT, font=self.font)
                d.text((PAD + 2 * self.cw, y), text[2:], fill=CMD, font=self.font)
            else:
                d.text((PAD, y), text, fill=color, font=self.font)
            y += self.lh
        if cursor and visible:
            color, text = visible[-1]
            x = PAD + len(text) * self.cw
            d.rectangle([x, y - self.lh + 2, x + self.cw - 2, y - 4], fill=FG)
        self.frames.append(img)
        self.durations.append(ms)

    def type_command(self, cmd: str) -> None:
        self.lines.append((PROMPT, "$ "))
        step = max(2, len(cmd) // 18)
        for i in range(0, len(cmd) + 1, step):
            self.lines[-1] = (PROMPT, "$ " + cmd[:i])
            self.snap(45, cursor=True)
        self.lines[-1] = (PROMPT, "$ " + cmd)
        self.snap(350)

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        palette = [f.convert("P", palette=Image.ADAPTIVE, colors=32) for f in self.frames]
        palette[0].save(path, save_all=True, append_images=palette[1:], duration=self.durations, loop=0,
                        optimize=True, disposal=1)


def run(cmd: str, env: dict, cwd: Path) -> str:
    proc = subprocess.run(cmd, shell=True, cwd=cwd, env=env, capture_output=True, text=True, timeout=600)
    out = (proc.stdout + proc.stderr).rstrip()
    return out.replace(str(cwd) + "/", "")


TAPES = {
    "demo": {
        "title": "assistant: debrief, memory, ask, brief",
        "out": "demo-meetings.gif",
        "steps": [
            ("note", "# Demo: LLM_URL points at scripts/demo_model.py, a scripted stand-in."),
            ("note", "# With Ollama or vLLM, your open model writes this text instead."),
            ("cmd", "assistant doctor --no-stt"),
            ("cmd", "assistant debrief examples/sample-standup.vtt --save"),
            ("cmd", "sed -n '1,22p' out/sample-standup/debrief.md"),
            ("cmd", "assistant items"),
            ("cmd", "assistant ask file:sample-standup \"Who is checking with legal?\""),
            ("cmd", "assistant brief --ics examples/invite.ics"),
        ],
    },
    "call-check": {
        "title": "assistant: phone order checks (nothing is dialed)",
        "out": "demo-call-check.gif",
        "steps": [
            ("note", "# --check runs every rule and shows what you'd approve. It dials nothing."),
            ("cmd", "cat examples/order.json"),
            ("cmd", "CALL_MODE=sandbox SANDBOX_NUMBER=+13125550123 assistant call examples/order.json --check"),
            ("note", "# Live mode refuses numbers that aren't in your restaurants.json allowlist:"),
            ("cmd", "CALL_MODE=live assistant call examples/order.json --check"),
        ],
    },
}


def record(name: str, real_model: bool) -> Path:
    tape = TAPES[name]
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp) / "personal-assistant"
        shutil.copytree(ROOT, work, ignore=shutil.ignore_patterns(".git", "out", "*.db", ".venv", "__pycache__"))
        bindir = Path(tmp) / "bin"
        bindir.mkdir()
        shim = bindir / "assistant"
        shim.write_text(f'#!/bin/sh\nexec "{sys.executable}" -m assistant.cli "$@"\n')
        shim.chmod(0o755)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("TWILIO_", "TELEGRAM_", "VEXA_"))}
        env.update(PATH=f"{bindir}:{env.get('PATH', '')}", PYTHONPATH=str(work), ASSISTANT_ME="Utsab",
                   ASSISTANT_DB=str(Path(tmp) / "assistant.db"), ASSISTANT_OUT="out", NOTIFY="console",
                   COLUMNS=str(COLS))
        server = None
        if not real_model:
            server = subprocess.Popen([sys.executable, str(work / "scripts" / "demo_model.py"), "18999"])
            time.sleep(0.8)
            env.update(LLM_URL="http://127.0.0.1:18999/v1", LLM_MODEL="demo-stand-in")
        try:
            screen = Screen(tape["title"])
            screen.snap(500)
            for kind, text in tape["steps"]:
                if kind == "note":
                    screen.add(text, NOTE)
                    screen.snap(1600)
                    continue
                screen.type_command(text)
                screen.add(run(text, env, work), FG)
                screen.add("")
                screen.snap(2600)
            screen.snap(2500)
        finally:
            if server:
                server.terminate()
        out = ROOT / "docs" / "images" / tape["out"]
        screen.save(out)
        return out


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("tape", choices=sorted(TAPES))
    p.add_argument("--real-model", action="store_true", help="use LLM_URL/LLM_MODEL from your environment")
    args = p.parse_args()
    print(record(args.tape, args.real_model))
