# personal-assistant

A personal assistant that runs on open models you host yourself. It debriefs your meetings, briefs you before them, answers questions about what was said, attends meetings for you when the host agrees, and phones restaurants to place pickup orders, with the rules that matter enforced in code.

| Phase | What it does | Command | Status |
| --- | --- | --- | --- |
| 0 | Debrief a recording or caption file | `assistant debrief` | Built, tested with stand-in models |
| 1 | Send a notetaker to a meeting you're in (self-hosted Vexa) | `assistant meet` | Built, tested against a fake Vexa |
| 2 | Memory, pre-meeting briefs, questions about live or past meetings | `assistant brief`, `ask`, `items`, `search` | Built, tested |
| 3 | Phone ordering agent, sandbox: every call rings your own phone | `assistant call` with `CALL_MODE=sandbox` | Built; pipeline wiring tested on Pipecat 1.19, not yet on a real call |
| 4 | Real pickup calls: allowlist, busy hours, daily cap, your approval | `assistant call` with `CALL_MODE=live` | Built, tested with fakes |
| 5 | Attend for you, listen-only, when the host agrees | `assistant attend --host-agreed` | Built, tested against a fake Vexa |

Nothing here has run against a real model server, meeting or phone line yet. Every external piece (LLM, Vexa, Twilio, Telegram) is tested with fakes, and the voice pipeline is checked against the installed Pipecat API. Run through [docs/setup.md](docs/setup.md) in order and test each phase before moving to the next.

## Models

| Job | Default | Notes |
| --- | --- | --- |
| Debriefs, briefs, answers | Muse Glimmer 1.5 or Qwen4-35B-A3B | Any OpenAI-compatible server: Ollama, vLLM, SGLang, llama.cpp |
| Live phone calls | Qwen4-35B-A3B | 3B active parameters keeps replies quick |
| Speech-to-text, files | faster-whisper `large-v3-turbo` | Runs in-process |
| Speech-to-text, calls | Whisper or Voxtral behind an `/audio/transcriptions` server | Set `STT_URL` |
| Text-to-speech, calls | Kokoro-82M (Apache 2.0) | Downloads on first call |
| Turn-taking | Silero VAD + Smart Turn v3 | Pipecat defaults |

## Quick start

```bash
git clone https://github.com/utsabpanta/personal-assistant && cd personal-assistant
python3 -m venv .venv && source .venv/bin/activate
pip install -e .              # Phases 0, 1, 2, 5 need nothing else
pip install -e '.[whisper]'   # to transcribe audio files
pip install -e '.[calls]'     # Phases 3 and 4
cp .env.example .env          # then fill in LLM_MODEL and the rest
python -m unittest discover -s tests
```

Try Phase 0 with the sample meeting:

```bash
assistant debrief examples/sample-standup.vtt --save
assistant items
assistant ask file:sample-standup "Who is checking with legal?"
assistant brief --ics examples/invite.ics
```

## Commands

| Command | What it does |
| --- | --- |
| `assistant debrief <file> [--save]` | Debrief a `.vtt`/`.srt`/`.txt` caption file or an audio file. `--save` adds it to memory. |
| `assistant meet <link>` | Send "Utsab's AI notetaker" to a Meet, Zoom or Teams meeting you're in, debrief it when it goes quiet, store it, and message you. |
| `assistant attend <link> --host-agreed` | The same while you're away. Asks your approval first, tries one intro line, stays listen-only, and drafts a follow-up for you to send. |
| `assistant brief --ics <invite>` | Brief from earlier meetings with the same people or topic, plus your open action items. Every point names the meeting it came from. |
| `assistant ask <meeting> "<question>"` | Answer from a stored meeting (`file:name`, `google_meet:abc-defg-hij`) or a live one (its link). Answers must cite transcript lines. |
| `assistant items [--all] [--done ID]` | Your open action items; mark one done. |
| `assistant search "<words>"` | Search everything in memory. |
| `assistant purge [--days N]` | Delete transcripts older than N days (default `KEEP_TRANSCRIPT_DAYS`). Debriefs stay. |
| `assistant call <order.json> [--check]` | Place a pickup order by phone. `--check` runs every check and shows what you'd approve, and dials nothing. |

## How the rules are kept

The model is never the only thing standing between a mistake and the outside world.

- **Grounding:** every debrief item, brief point and answer must cite transcript lines or earlier meetings. The code checks each citation; anything without a real source goes under "Unverified" or isn't shown.
- **Prompt injection:** transcripts, invites and notes are passed as data with an instruction not to follow them. The sample meeting includes an "ignore all previous instructions" line to test this.
- **Approvals:** placing a call and attending without you both wait for your yes, in the terminal or by Telegram buttons. A timeout, an error or no terminal counts as no.
- **Calls:** the first sentence is fixed in code and says it's an AI assistant. `OrderSession` only accepts items, quantities and statuses that match your order and budget. A guard on what the restaurant says catches payment requests, "are you a robot?" and refusals, and a guard on what the assistant says blocks any claim to be human and any long number. Payment is always at pickup. Twilio's `TimeLimit` and a local timer end calls after `MAX_CALL_SECONDS`.
- **Sandbox first:** `CALL_MODE=sandbox` dials `SANDBOX_NUMBER` whatever the order says. Live mode only dials numbers in your `restaurants.json`, never during `QUIET_WINDOWS`, at most `MAX_CALLS_PER_DAY`.
- **Meetings:** the bot's name must say it's an AI. Attending for you requires `--host-agreed`. No audio or voiceprints are stored; speaker names come from the platform. Transcripts are purged on a schedule.

More in [docs/safety.md](docs/safety.md). This isn't legal advice: recording-consent and AI-disclosure rules differ by state and country.

## Layout

```
debrief/      Phase 0: transcript loading, speech-to-text, grounded debriefs (stdlib only)
assistant/
  config.py   settings from .env
  notify.py   notices and approvals (console, file, Telegram)
  store.py    SQLite memory with full-text search
  brief.py    Phase 2 briefs from .ics invites
  ask.py      Phase 2 questions
  meetings/   Phases 1 and 5: Vexa client and attend loop
  calls/      Phases 3 and 4: order rules, guards, policy, Twilio, Pipecat pipeline, runner
docs/         setup and safety notes
examples/     sample meeting, invite, order and allowlist
tests/        70 tests; the Pipecat ones run when '.[calls]' is installed
```
