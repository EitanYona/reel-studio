# Providers

Every external service sits behind a provider interface (`studio/contracts.py`). Each kind of provider is picked by one setting, and `studio doctor` checks each one.

| Kind | Setting (`.env` / `studio.yaml`) | Options | Default | Guide |
|---|---|---|---|---|
| LLM | `LLM_PROVIDER` / `llm.provider` | `anthropic` (API key), `claude-code` (Claude subscription), `fake` (canned scripts) | `anthropic` | [llm.md](llm.md) |
| TTS | `TTS_PROVIDER` / `tts.provider` | `kokoro` (bundled), `openai` (OpenAI-compatible), `fake` (silent audio) | `kokoro` | [tts.md](tts.md) |
| Storage | `STORAGE_PROVIDER` / `storage.provider` | `local` (the `studio-data` volume), `s3` (any S3-compatible bucket) | `local` | [s3.md](s3.md) |
| Publish | `PUBLISH_PROVIDER` / `publish.provider` | `direct` (your own app per platform), `none` (videos stay in storage), `fake` (takes a slot, posts nothing) | `direct` | [direct.md](direct.md) |
| Notify | `NOTIFY_PROVIDERS` / `notify.providers` | Comma list: `telegram`, `email`. Empty sends nothing. | empty | [notifications.md](notifications.md) |

The keys and defaults for every setting are in [configuration.md](../configuration.md).

Adding a provider means writing one class that implements the protocol in `studio/contracts.py`, and adding a branch for it to the factory in `studio/providers/__init__.py`. An optional `check()` method makes it show up in `studio doctor`.
