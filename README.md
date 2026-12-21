# personal-assistant

A personal assistant that runs on open models you host yourself. It debriefs your meetings, briefs you before them, answers questions about what was said, attends meetings for you when the host agrees, and phones restaurants to place pickup orders. The rules that matter (say it's an AI, never pay by phone, stick to your order) are enforced in code, not left to the model.

![Debrief, memory, questions and a pre-meeting brief, run from the terminal](docs/images/demo-meetings.gif)

*Recorded by `scripts/record_gif.py`, which really runs each command. The model here is `scripts/demo_model.py`, a scripted stand-in, so the demo is reproducible without a GPU; with your own model the wording will differ.*

## What it does

| Phase | What you get | Command |
| --- | --- | --- |
| 0 | A debrief of any recording or Zoom, Meet or Teams caption file: what's for you, decisions, action items, open questions | `assistant debrief` |
| 1 | A clearly named AI notetaker that joins meetings you're in and sends you the debrief | `assistant meet` |
| 2 | Memory across meetings: search, your open action items, briefs before a meeting, questions about a live or past meeting | `assistant brief`, `ask`, `items`, `search` |
| 3 | A phone agent that places pickup orders, practised on your own phone first | `assistant call` (sandbox) |
| 4 | Real pickup calls to restaurants you've listed, after you approve each one | `assistant call` (live) |
| 5 | Attending a meeting for you, listen-only, when the host agrees, with a follow-up draft | `assistant attend --host-agreed` |

Every debrief item, brief point and answer cites the transcript lines or earlier meeting it came from. The code checks each citation, and anything without a real source is marked **Unverified** instead of shown as fact.

## How it fits together

![Architecture: you, the assistant core, the meeting and call paths, and the open models underneath](docs/images/architecture.svg)

- **You** approve and read everything in the terminal or through Telegram buttons.
- **The assistant** runs on your machine: approvals, a SQLite memory, grounded debriefs and briefs, and the call rules.
- **Meetings** go through [Vexa](https://github.com/Vexa-ai/vexa), an open-source meeting bot you host with Docker.
- **Calls** run on [Pipecat](https://github.com/pipecat-ai/pipecat): Twilio audio, speech to text, the LLM with order tools, a reply guard, and text to speech.
- **Models** are open weights behind OpenAI-compatible servers you run: Ollama, vLLM, SGLang or llama.cpp.

### A pickup call, step by step

![Check, approve, dial, talk, report, with the guards that run during the call](docs/images/call-flow.svg)

![Running every call check without dialing](docs/images/demo-call-check.gif)

## Open models

| Job | Recommended | Runs on |
| --- | --- | --- |
| Debriefs, briefs, answers | **Qwen4-35B-A3B** or **Muse Glimmer 1.5** (both Apache 2.0, about 22 GB at 4-bit) | Ollama, vLLM, SGLang, llama.cpp |
| Phone calls | **Qwen4-35B-A3B**: only 3B parameters active per token, so replies are quick | same |
| Speech to text | Whisper `large-v3-turbo` (files); Whisper or Voxtral behind a server (calls) | faster-whisper in-process; vLLM |
| Text to speech | Kokoro-82M (Apache 2.0) | in-process, downloaded on first call |
| Turn-taking | Silero VAD + Smart Turn v3 | in-process, CPU |

**[docs/models.md](docs/models.md)** walks through every step: choosing a model for your hardware, serving it with Ollama, vLLM or llama.cpp, the speech models, checking it all with `assistant doctor`, comparing two models on your own meetings, tuning and troubleshooting.

## Quick start

You need Python 3.10 or newer and an open model running locally. Ollama is the quickest way; see [docs/models.md](docs/models.md#option-a-ollama-easiest-mac-or-pc).

```bash
git clone https://github.com/utsabpanta/personal-assistant
cd personal-assistant
python3 -m venv .venv && source .venv/bin/activate
pip install -e .
cp .env.example .env
```

In `.env`, set at least:

```bash
ASSISTANT_ME=Utsab
LLM_URL=http://localhost:11434/v1
LLM_MODEL=<model name from `ollama list`>
```

Check the model server, then try the sample meeting:

```bash
assistant doctor --no-stt
assistant debrief examples/sample-standup.vtt --save
assistant items
assistant ask file:sample-standup "Who is checking with legal?"
assistant brief --ics examples/invite.ics
```

Your debrief is in `out/sample-standup/debrief.md`. The sample meeting ends with an "ignore all previous instructions" line, so you can check that your model reports it instead of obeying it.

Optional extras:

```bash
pip install -e '.[whisper]'   # transcribe audio and video files
pip install -e '.[calls]'     # phone calls (Pipecat, Kokoro, FastAPI)
pip install -e '.[docs]'      # re-record the GIFs in this README
```

## Setting up each phase

Get each phase working before the next. Full steps are in **[docs/setup.md](docs/setup.md)**.

1. **Debriefs (Phase 0):** a model server. Use caption exports (`.vtt`) from Zoom, Meet or Teams to keep real speaker names, or `pip install -e '.[whisper]'` for audio.
2. **Meeting notetaker (Phases 1, 2, 5):** self-host Vexa (`make all` on Linux with Docker), then set `VEXA_URL` and `VEXA_API_KEY`. Try it in a meeting you host: `assistant meet https://meet.google.com/xxx-xxxx-xxx`. Admit the bot from the lobby.
3. **Approvals on your phone:** create a Telegram bot and set `NOTIFY=telegram`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`.
4. **Sandbox calls (Phase 3):** `pip install -e '.[calls]'`, a speech-to-text server, a Twilio number, a public `wss://` address for port 8765, and `SANDBOX_NUMBER` set to your own phone. `assistant call examples/order.json` then rings you, and you play the restaurant.
5. **Real calls (Phase 4):** list your restaurants in `restaurants.json` (copy `examples/restaurants.example.json`) and set `CALL_MODE=live`.
6. **Attending for you (Phase 5):** ask the host, then `assistant attend <link> --host-agreed`.

## Commands

| Command | What it does |
| --- | --- |
| `assistant doctor [--no-stt]` | Checks your LLM server, model name, JSON replies, speech server and optional packages. |
| `assistant debrief <file> [--save]` | Debriefs a `.vtt`, `.srt` or `.txt` caption file, or an audio file. `--save` adds it to memory. |
| `assistant meet <link>` | Sends "Utsab's AI notetaker" to a Meet, Zoom or Teams meeting you're in, debriefs it when the meeting goes quiet, stores it and messages you. |
| `assistant attend <link> --host-agreed` | The same while you're away: asks your approval first, tries one intro line, stays listen-only, and drafts a follow-up for you to send. |
| `assistant brief --ics <invite>` | A brief from earlier meetings with the same people or topic, plus your open action items. |
| `assistant ask <meeting> "<question>"` | Answers from a stored meeting (`file:name`, `google_meet:abc-defg-hij`) or a live one (its link), citing transcript lines. |
| `assistant items [--all] [--done ID]` | Lists your open action items, or marks one done. |
| `assistant search "<words>"` | Searches everything in memory. |
| `assistant purge [--days N]` | Deletes transcripts older than N days. Debriefs and action items stay. |
| `assistant call <order.json> [--check]` | Places a pickup order by phone. `--check` runs every rule and shows what you'd approve, without dialing. |

An order file looks like [`examples/order.json`](examples/order.json): restaurant, phone, items with quantities, the name for the order, pickup time and a budget.

## Safety, consent and the law

- **Calls** open with "Hi, this is an AI assistant calling on behalf of Utsab", fixed in code. A guard on what the restaurant says catches payment requests, "are you a robot?" and refusals; a guard on what the assistant says blocks any claim to be human and any long number. Orders can't go past your items or budget. Payment is always at pickup.
- **Sandbox first:** `CALL_MODE=sandbox` always dials your own phone. Live mode only calls numbers in your `restaurants.json`, never during the lunch and dinner rush, at most 3 a day, and only after you approve.
- **Meetings:** the bot's name must say it's an AI, attending for you needs `--host-agreed`, no audio or voiceprints are stored, and transcripts are purged on a schedule.
- **Prompt injection:** transcripts and invites are passed to the model as data with an instruction not to follow them.

Details and reasons are in [docs/safety.md](docs/safety.md). Recording-consent and AI-disclosure rules differ by state and country; this isn't legal advice.

## Status

| Part | Tested how |
| --- | --- |
| Debriefs, memory, briefs, questions | Unit tests with stand-in models; the demo above runs the real commands |
| Vexa meeting bot client | Against a fake Vexa that follows Vexa 0.12's documented API |
| Phone agent | Order rules, guards and policy unit-tested; Pipecat pipeline built and checked against pipecat-ai 1.19 |
| Twilio and Telegram | Against fake HTTP endpoints |

None of it has run against a real meeting, phone line or Telegram bot yet. Vexa's open version can't speak in meetings, so Phase 5 tries its intro line once and carries on silently.

```bash
python -m unittest discover -s tests     # 76 tests; Pipecat ones run when '.[calls]' is installed
```

## Layout

```
debrief/      Phase 0: transcripts, speech to text, grounded debriefs (standard library only)
assistant/
  cli.py      the `assistant` command
  config.py   settings from .env
  doctor.py   checks your model servers
  notify.py   notices and approvals (terminal, file, Telegram)
  store.py    SQLite memory with full-text search
  brief.py    briefs from calendar invites
  ask.py      questions about meetings
  meetings/   Vexa client and the attend loop (Phases 1, 5)
  calls/      order rules, guards, policy, Twilio, Pipecat pipeline, runner (Phases 3, 4)
docs/         models.md, setup.md, safety.md, images/
examples/     sample meeting, calendar invite, order, restaurant allowlist
scripts/      demo_model.py (stand-in model) and record_gif.py (README GIFs)
tests/
```
