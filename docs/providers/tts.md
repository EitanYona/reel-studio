# Text to speech

The `voice` stage turns a story's narration into `voice.mp3` plus word timings (`words.json`).
The renderer uses those timings to show captions in step with the voice and to cut scenes.
Pick the provider with `TTS_PROVIDER` in `.env`.

| Provider | What it is | Word timings |
|---|---|---|
| `kokoro` (default) | the bundled, self-hosted Kokoro server | built in |
| `openai` | any OpenAI-compatible speech endpoint: OpenAI itself or a self-hosted server | from an alignment step |
| `fake` | silent audio, for tests and dry runs | even spacing |

## kokoro

Nothing to set up: the stack runs a Kokoro server and `KOKORO_URL` points at it
(`http://kokoro:8880`). Kokoro returns word timestamps with the audio. If a Kokoro build lacks the
captioned endpoint, reel-studio falls back to plain speech with even timings and logs a warning.
The channel's `voice.name` is a Kokoro voice, e.g. `af_heart`.

## openai

Works with OpenAI and with any server that offers the OpenAI `/audio/speech` API.

| Variable | Meaning |
|---|---|
| `TTS_PROVIDER=openai` | turn it on |
| `OPENAI_API_KEY` | the key; leave empty for a self-hosted server that needs none |
| `OPENAI_BASE_URL` | default `https://api.openai.com/v1`; for a self-hosted server use its URL including `/v1` |
| `OPENAI_TTS_MODEL` | default `gpt-4o-mini-tts` (OpenAI also has `tts-1`, `tts-1-hd`) |
| `TTS_ALIGN` | how word timings are found: `auto` (default), `whisper`, `openai`, `even` |
| `WHISPER_MODEL` | model for alignment; default `base` for local Whisper, `whisper-1` for `TTS_ALIGN=openai` |

In each channel's `channel.yaml`, `voice.name` is the provider's voice name, e.g. `alloy`, `nova`,
`shimmer` on OpenAI (empty means `alloy`); `voice.speed` is passed through. Text longer than about
4000 characters is spoken in sentence-sized pieces and joined into one file.

`studio doctor` checks the endpoint by listing its models. A 401 means `OPENAI_API_KEY` is wrong;
a server without a models list is accepted.

### Alignment

The speech API returns audio only, so reel-studio works out when each word is spoken:

- `whisper` runs Whisper locally on the audio and reads its word timestamps. No API cost.
- `openai` sends the audio to `{OPENAI_BASE_URL}/audio/transcriptions` with word timestamps.
- The recognised words are matched to the script, so captions always show the script's own spelling and punctuation; words the recogniser missed are placed between their neighbours.
- `even` skips recognition and spreads words over the audio by length: fine for a steady voice, drifts on pauses.
- `auto` uses `whisper` when it is installed, else `even`.

### Local Whisper in the Docker image

The default image does not include Whisper. Build one that does:

```
docker build --build-arg WITH_WHISPER=1 -t reel-studio:local .
```

The model downloads on first use into the data volume (`/data/models/whisper`), so it is fetched
once and kept across restarts. `base` is about 150 MB and runs on CPU; `small` is more accurate
and slower. Outside Docker: `pip install 'reel-studio[whisper]'`.

## fake

`TTS_PROVIDER=fake` writes silent audio with evenly spaced words. Use it to try the pipeline
without a TTS server.
