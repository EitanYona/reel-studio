# Text to speech

The `voice` stage turns a story's narration into `voice.mp3` plus word timings (`words.json`).
The renderer uses those timings to show captions in step with the voice and to cut scenes.
Pick the provider with `TTS_PROVIDER` in `.env`.

| Provider | What it is | Word timings |
|---|---|---|
| `kokoro` (default) | the bundled, self-hosted Kokoro server | built in |
| `openai` | any OpenAI-compatible speech endpoint: OpenAI itself or a self-hosted server | from an alignment step |
| `elevenlabs` | ElevenLabs, for Hebrew and other languages Kokoro does not speak | built in (character timings) |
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

## elevenlabs

ElevenLabs speaks Hebrew and many other languages. You need your own ElevenLabs account and API
key; what you synthesize is billed by ElevenLabs to that account (reel-studio adds no cost and
does not track it).

```
./studio.sh init --tts elevenlabs          # or switch later:
./studio.sh auth elevenlabs                # hidden prompt; scripts: --from-env VAR
./studio.sh auth elevenlabs --language he  # optional: also send the language code
./studio.sh voices list                    # the account's voices, to pick voice.name
```

| Variable | Meaning |
|---|---|
| `TTS_PROVIDER=elevenlabs` | turn it on (`auth elevenlabs` sets it) |
| `ELEVENLABS_API_KEY` | the key, from https://elevenlabs.io/app/settings/api-keys; stored only in `.env` |
| `ELEVENLABS_MODEL` | default `eleven_v3`: the text-to-speech model whose language list includes Hebrew (`he`). `eleven_multilingual_v2` and `eleven_flash_v2_5` do not list Hebrew |
| `ELEVENLABS_LANGUAGE` | optional ISO 639-1 code (`he`) sent with each request; models that do not take it ignore it |
| `ELEVENLABS_VOICE` | voice id used when a channel has no `voice.name` |
| `ELEVENLABS_BASE_URL` | default `https://api.elevenlabs.io`; a regional host (e.g. `https://api.eu.residency.elevenlabs.io`) works too |

How it works: each request goes to `POST /v1/text-to-speech/{voice_id}/with-timestamps` with the
key in the `xi-api-key` header. The answer holds the MP3 and the time of every character; the
characters are grouped into words on spaces, so captions work in Hebrew and any other script and
keep their punctuation. No alignment step is needed. Text over 4500 characters (eleven_v3 takes
5000 a request) is spoken in sentence-sized pieces and joined.

Voices: in `channel.yaml`, `voice.name` is an ElevenLabs voice id (or the voice's exact name on
your account). `./studio.sh voices list` prints one line per voice, `id<TAB>name<TAB>description`
(gender, age, accent, language and use labels); `--json` gives
`{"provider": "elevenlabs", "voices": [{"id", "name", "description"}]}`. In a dialogue series the
bible writer picks cast voices from that same list. `voice.speed` is sent as the voice's speed,
kept within ElevenLabs' 0.7 to 1.2.

Errors: a wrong key, a used-up quota and an unknown voice stop the job with a message (running again
would fail the same way); `429`, "busy" and server errors are retried. `studio doctor` checks the
key by listing the models and says whether the chosen model speaks Hebrew.

## fake

`TTS_PROVIDER=fake` writes silent audio with evenly spaced words. Use it to try the pipeline
without a TTS server.
