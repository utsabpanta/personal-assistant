# Running it on open models

Everything here talks to models through OpenAI-compatible HTTP endpoints, so you can swap servers and models by changing `.env`. Nothing in the code is tied to one model.

Model facts below are as of December 21, 2026. New open models arrive monthly; re-check model cards before you download.

## What you need, by phase

| Phase | LLM | Speech to text | Text to speech | Other |
| --- | --- | --- | --- | --- |
| 0. Debrief files | yes | only for audio files (faster-whisper, in-process) | no | |
| 1, 2, 5. Meetings | yes | inside Vexa | no | Vexa (Docker) |
| 3, 4. Phone calls | yes, fast | yes, a server | yes (Kokoro, in-process) | Twilio, a public `wss://` address |

## Pick a model

| Model | Released | Size | License | Best for here |
| --- | --- | --- | --- | --- |
| **Qwen4-35B-A3B** (Alibaba) | Dec 3, 2026 | 35B total, 3B active; about 21 to 25 GB at 4-bit | Apache 2.0 | Phone calls: only 3B parameters run per token, so replies come quickly. Also good for debriefs. |
| **Muse Glimmer 1.5** (Meta) | Dec 18, 2026 | 30B dense; about 22 GB at INT4 | Apache 2.0 | Debriefs, briefs and multi-step work. Meta reports stronger agent scores than Qwen4-35B-A3B; those are Meta's numbers, so test it. |
| Qwen3.5-35B-A3B or 27B | Feb 2026 | 35B MoE or 27B dense | Apache 2.0 | A proven fallback if the newer ones give you trouble. |

Skip Meta's Muse Spark Open (816B) for this; it needs two 512 GB Mac Studios or a GPU server.

**My suggestion:** start with Qwen4-35B-A3B for everything. Once Phase 0 works, run Glimmer 1.5 on the same meetings and keep whichever writes debriefs you trust more. You can use different models for meetings and calls by changing `LLM_MODEL` per command.

### Hardware

| Machine | What runs well |
| --- | --- |
| Mac with 32 GB unified memory | One 4-bit model for debriefs and briefs. Calls work but leave little room for speech models. |
| Mac with 64 GB or more | Model plus Whisper together; comfortable for sandbox calls. |
| PC or server with one 24 GB GPU (RTX 4090, 3090) | One 4-bit model. Put speech-to-text on CPU or a second GPU. |
| One 48 GB GPU (L40S, RTX 6000 class), or two 24 GB | Model, speech-to-text and Kokoro on one machine: best for live calls. |
| Rented cloud GPU by the hour | Good for trying calls before buying hardware. |

These are estimates from published memory figures, not measurements on this code.

## Option A: Ollama (easiest, Mac or PC)

1. Install Ollama from ollama.com. Qwen4-35B-A3B needs **Ollama 0.40.21 or later**; check with `ollama --version`.
2. Find the model on Ollama's library page and pull it by the tag shown there:
   ```bash
   ollama pull <tag from the Qwen4-35B-A3B library page>
   ollama list            # the NAME column is what goes in LLM_MODEL
   ```
3. Ollama serves an OpenAI-compatible API at `http://localhost:11434/v1`. It ignores the API key but needs some value:
   ```bash
   LLM_URL=http://localhost:11434/v1
   LLM_MODEL=<name from ollama list>
   LLM_KEY=ollama
   ```
4. Check: `assistant doctor --no-stt`

Ollama supports JSON mode and tool calls on this endpoint, which the debriefs and the phone agent both use. Muse Glimmer 1.5 is newer than Ollama's launch coverage I could check; if it isn't in Ollama's library yet, use Option B or C for it.

## Option B: vLLM or SGLang (Linux with an NVIDIA GPU)

Best for throughput and for serving speech-to-text from the same tool.

```bash
python -m venv vllm && source vllm/bin/activate
pip install vllm
vllm serve <Hugging Face id from the model card> \
  --port 8000 \
  --max-model-len 65536 \
  --enable-auto-tool-choice --tool-call-parser <parser named on the model card>
```

- Use the Hugging Face id exactly as the model card gives it, for example the Qwen4-35B-A3B FP8 checkpoint, which fits on one H100.
- `--max-model-len 65536` keeps memory down; the models support far more, but debriefs here send about 12K tokens at a time.
- The tool-call flags matter for Phase 3. The model card names the parser to use.

Then:

```bash
LLM_URL=http://<server>:8000/v1
LLM_MODEL=<the same id you served>
```

SGLang works the same way from this project's side: point `LLM_URL` at its `/v1`.

## Option C: llama.cpp (any machine, GGUF files)

```bash
llama-server -m <Qwen4-35B-A3B Q4_K_M .gguf> --jinja --port 8080 -c 65536
```

- `--jinja` is required for tool calling, which the phone agent uses.
- llama.cpp added Qwen4-35B-A3B support in release b12969; use that or newer.
- `LLM_URL=http://localhost:8080/v1`; `LLM_MODEL` can be any name, llama-server serves the one model it loaded.

Meta's own `muse-inference` server also runs Glimmer 1.5 locally with tool calling; if it exposes an OpenAI-compatible `/v1`, point `LLM_URL` at it the same way.

## Speech to text

**For audio files (Phase 0):** `pip install -e '.[whisper]'` runs faster-whisper in-process. The default model is `large-v3-turbo`; on a laptop CPU use `--whisper-model small` or `medium`. Caption files from Zoom, Meet or Teams need no speech model at all, and keep real speaker names.

**For phone calls (Phases 3 and 4):** run a speech-to-text server with an OpenAI-compatible `/v1/audio/transcriptions` endpoint and set `STT_URL` and `STT_MODEL`.

- vLLM: `pip install "vllm[audio]"`, then `vllm serve openai/whisper-large-v3-turbo --port 8001`. Set `STT_URL=http://<server>:8001/v1` and `STT_MODEL=openai/whisper-large-v3-turbo`.
- Ollama also offers `/v1/audio/transcriptions` for models that accept audio.
- **Voxtral Mini 4B Realtime** (Apache 2.0) is the strongest open streaming option for live calls; vLLM supports Voxtral. **Parakeet TDT 0.6B v3** (CC-BY-4.0) is very fast for batch transcription.

Check: `assistant doctor` reports whether `STT_URL` answers and lists `STT_MODEL`.

## Text to speech and turn-taking (calls)

- **Kokoro-82M** (Apache 2.0) speaks for the agent. Pipecat downloads its model files the first time a call starts. Change the voice with `TTS_VOICE` (default `af_heart`).
- **Silero VAD** and **Smart Turn v3** (BSD-2, about 8 MB, runs on CPU) decide when the restaurant has finished talking. They're Pipecat's defaults, so there's nothing to configure.

## Check your setup

```bash
assistant doctor
```

It prints one line per check, for example:

```
ok   LLM server: http://localhost:11434/v1 lists 3 model(s)
ok   LLM_MODEL: <your model>
ok   JSON reply: 1.8s, got {"ok": true, "word": "mango"}
FIX  Speech-to-text server: no answer from http://localhost:8000/v1/models (...). Only needed for calls.
ok   faster_whisper installed: transcribing audio files
FIX  pipecat installed: pip install -e '.[calls]' for phone calls
```

Then run the sample: `assistant debrief examples/sample-standup.vtt`, and read `out/sample-standup/debrief.md`.

## Compare two models on your own meetings

```bash
for m in <qwen4 name> <glimmer name>; do
  LLM_MODEL=$m ASSISTANT_OUT=out/$m assistant debrief my-meeting.vtt
done
diff out/<qwen4 name>/my-meeting/debrief.md out/<glimmer name>/my-meeting/debrief.md
```

Look at three things: items under **Unverified** (the model cited lines that don't exist), action items with the wrong owner, and anything said to you that's missing from **For you**.

## Tuning

| Setting | When to change it |
| --- | --- |
| `DEBRIEF_MAX_CHARS` (default 48000, about 12K tokens) | Lower it if your server runs a small context window; long meetings are split and merged. |
| `--no-json-mode` on `debrief` | If your server rejects `response_format`. The reply is still parsed and retried once. |
| Thinking or reasoning mode | Leave it off for calls if your server lets you, because it adds delay before every reply. Debriefs strip `<think>` blocks either way. |
| `MAX_CALL_SECONDS` | Default 300. Twilio hangs up at this limit even if the assistant doesn't. |

## Troubleshooting

| What you see | Likely cause | Fix |
| --- | --- | --- |
| `Couldn't reach the LLM server` | Server not running, or wrong port | Start Ollama, vLLM or llama-server; check `LLM_URL` ends in `/v1` |
| `isn't in the server's list` | `LLM_MODEL` doesn't match the served name | Copy the name from `ollama list` or the id you passed to `vllm serve` |
| `The model didn't return valid JSON` | Server ignores JSON mode, or the model is too small | Try another server, or a larger quantization |
| Many items under Unverified | The model is citing lines loosely | Try the other model; lower `DEBRIEF_MAX_CHARS` |
| Calls feel slow | Model too big for the GPU, thinking mode on, or speech models on CPU | Use Qwen4-35B-A3B, turn thinking off, move STT to GPU |
| Agent never calls tools on a call | Tool calling not enabled on the server | vLLM: `--enable-auto-tool-choice --tool-call-parser ...`; llama.cpp: `--jinja` |

## Sources

- [Qwen4-35B-A3B: release, sizes, runtimes (Enjoy, Dec 4, 2026)](https://enjoy.dev/blog/qwen4-35b-a3b/)
- [Qwen 4 tiers and which are open (Yotta Labs)](https://www.yottalabs.ai/post/qwen-4-max-vs-plus-vs-flash-vs-27b-tiers-2026)
- [Muse Glimmer 1.5 summary (Dec 18, 2026)](https://explainx.ai/blog/meta-muse-glimmer-1-5-30b-open-weights-muse-inference-local-agents-apache-2-december-2026)
- [Muse Spark Open (Meta)](https://research.meta.ai/blog/muse-spark-open)
- [Ollama OpenAI compatibility](https://docs.ollama.com/api/openai-compatibility)
- [vLLM speech to text](https://docs.vllm.ai/en/latest/serving/online_serving/speech_to_text.html)
- [llama.cpp function calling](https://mintlify.com/ggml-org/llama.cpp/advanced/function-calling)
- [Open speech recognition models compared (July 2026)](https://www.marktechpost.com/2026/07/23/best-open-speech-recognition-asr-models-in-2026-wer-languages-latency-and-license-compared/)
- [Open text-to-speech for voice agents (Nov 2026)](https://www.cekura.ai/blogs/open-source-tts)
- [Smart Turn](https://github.com/pipecat-ai/smart-turn)
