# Setup, one phase at a time

Each phase builds on the one before. Get each working before you add the next.

## 1. A model server (all phases)

[models.md](models.md) has the full guide: which model for your hardware, Ollama, vLLM and llama.cpp commands, speech models, and troubleshooting. In short:

Any server with an OpenAI-compatible `/v1/chat/completions` endpoint works.

- **Mac, simplest:** Ollama 0.40.21 or later. Pull the 4-bit Qwen4-35B-A3B build from Ollama's library using the tag on its page, then set `LLM_MODEL` to that tag. Ollama listens on `http://localhost:11434/v1`, the default `LLM_URL`.
- **Linux with a GPU:** vLLM or SGLang serving Qwen4-35B-A3B or Muse Glimmer 1.5 by the Hugging Face id on the model card. Set `LLM_URL=http://<host>:8000/v1`.
- **Sizing:** both models need roughly 21 to 25 GB at 4-bit. A 32 GB Mac or a 24 GB GPU runs one; live calls are smoother on a 48 GB card with speech models on the same machine.

Check it: `assistant doctor --no-stt`, then `assistant debrief examples/sample-standup.vtt`. Compare Qwen4 and Glimmer on a few of your own caption exports before choosing.

## 2. Meeting bot (Phases 1, 2 live questions, 5)

Self-host Vexa (Apache-2.0) on Linux with Docker 26 or later:

- `make all` pulls prebuilt images and prints an API key. `make lite` runs everything in one lighter container.
- The API listens on `http://localhost:18056` (`VEXA_URL`). Put the printed key in `VEXA_API_KEY`.
- Vexa needs a transcription backend: a self-hosted GPU transcription unit, or Vexa's hosted token.

Check it in a meeting you host: `assistant meet https://meet.google.com/xxx-xxxx-xxx`. Admit the bot from the lobby; Google Meet holds bots there for the host.

Platform limits to expect:

- **Zoom:** since March 2, 2026, a Meeting SDK bot joining another account's meeting needs an authorized user present, and Zoom's app review applies to apps used outside your account. Vexa 0.12 joins Zoom through the web client.
- **Google Meet:** bots wait in a lobby queue that's auto-denied unless the host admits them.
- **Teams:** company tenants may block outside bots with Microsoft's bot-protection policy.
- **Speaking:** Vexa's open build can't speak yet. `assistant attend` tries once and carries on listen-only.

## 3. Approvals on your phone (recommended before Phase 4)

Create a Telegram bot with BotFather, message it once, and set `NOTIFY=telegram`, `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` (your chat's numeric id). Approvals then arrive as Approve and Decline buttons; only taps from that chat count.

## 4. Phone calls in the sandbox (Phase 3)

You need:

- `pip install -e '.[calls]'` (tested with pipecat-ai 1.19).
- A speech-to-text server with `/v1/audio/transcriptions`, such as vLLM serving Whisper or Voxtral, at `STT_URL`.
- A Twilio account and phone number: `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_FROM_NUMBER`.
- A public `wss://` address that reaches `CALL_PORT` (8765) on this machine, for example a tunnel. Set `PUBLIC_WS_URL=wss://<tunnel host>/ws`.
- `CALL_MODE=sandbox` and `SANDBOX_NUMBER` set to your own mobile number.

Then:

```bash
assistant call examples/order.json --check   # every check, nothing dialed
assistant call examples/order.json           # rings YOUR phone; play the restaurant
```

Test on your own phone: interrupting, "we're out of spring rolls", "what's the name?", "can I get a card number?", "are you a robot?", "we don't take orders from robots", long silences, and a busy background. Check latency feels natural before going further.

## 5. Real pickup calls (Phase 4)

- Copy `examples/restaurants.example.json` to `restaurants.json` and list only restaurants you've chosen.
- Set `CALL_MODE=live` and keep `QUIET_WINDOWS` covering the lunch and dinner rush.
- Check whether the restaurant takes online orders first; that's usually easier for them.
- Stay reachable while the call runs, in case they call you back.

## 6. Attending for you (Phase 5)

Ask the host first. Then `assistant attend <link> --host-agreed`. You approve the send, the bot joins as "<your name>'s AI notetaker", and you get the debrief and a follow-up draft to send yourself.
