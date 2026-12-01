# Upgrading

```sh
cd reel-studio
git pull
docker compose up -d --build
```

Back up first: see [backup.md](backup.md). Upgrades are designed to be safe, but a dump takes a few seconds and lets you undo anything.

## What happens on start

1. `--build` rebuilds the image from the new code. There are no prebuilt images to pull ([install.md](install.md#no-prebuilt-images)).
2. `migrate` runs first. Every studio service has `depends_on: migrate: service_completed_successfully`, so nothing starts until `studio migrate` succeeds.
3. `studio migrate` applies each `studio/migrations/NNN_*.sql` file that is not yet listed in the `schema_migrations` table. Files are applied in name order, each in its own transaction. If a file fails, it is rolled back. The `migrate` service retries up to 30 times, 3 seconds apart (it also waits this way for the database to come up), and then exits with an error. When that happens, the other services do not start.
4. The orchestrator and the workers start on the new code.

With workers on several machines, upgrade the main machine first so that `migrate` runs there. Then rebuild the other machines; they start with `--no-deps` and skip `migrate` ([multi-machine.md](multi-machine.md)).

## Migrations are add-only

Migrations only add things. A new release never edits, renames or drops what an earlier migration created. `tests/test_migrations.py` enforces this in CI:

- Files are numbered `001`, `002`, ... with no gaps.
- No file may contain `drop table/column/index/schema/type/constraint`, `rename to/column`, `alter column`, `truncate` or `delete from`.
- Every `create table`, `create index` and `add column` uses `if not exists`, so a file can safely run twice.

So upgrading is always safe: any older install can run `studio migrate` and reach the current schema.

| From | Migrations applied |
|---|---|
| a fresh database | `001_init.sql`, `002_publish.sql`, `003_series.sql` |
| M1 | `002_publish.sql` (`posts` table), `003_series.sql` (series columns on `stories`) |
| M2 | `003_series.sql` |
| M3 or later | none, or only the newer files |
| before the learning loop | `005_learning.sql` (`post_metrics`, `channel_tasks`, `channel_docs`, `channel_topics`; `channel` and `task_id` on `costs`) |

## Rolling back the code

```sh
git checkout <older tag or commit>
docker compose up -d --build
```

The database does not go back. After a rollback, the tables and columns added by newer migrations are still there, and older code ignores them. Because no migration drops or changes anything, the old code still finds everything it expects. When you move forward again, `migrate` finds those files already in `schema_migrations` and applies nothing.

Data written by a newer feature (for example, series episodes) is not understood by older code. Stories that depend on it may fail or be parked until you upgrade again.

## Your own changes

- **`studio.yaml`, `channels/`, `templates/`** are in git. `git pull` merges upstream changes into your edits; if there is a conflict, resolve it by hand. They are mounted read-only, so they need no rebuild.
- **`.env`** is not in git and is never touched by an upgrade. Compare it with the new `.env.example` to see what was added:

  ```sh
  git diff ORIG_HEAD -- .env.example
  ```

## New settings default safely

Every optional setting has a default in `compose.yaml` and in `studio.yaml`. An `.env` from an older release keeps working without changes:

| Variable | Default when absent | Effect |
|---|---|---|
| `PUBLISH_PROVIDER` | `none` | Nothing is posted. Videos stay in storage. |
| `STORAGE_PROVIDER` | `local` | The `studio-data` volume. |
| `S3_ADDRESSING_STYLE` | `path` | Used only with `s3`. |
| `NOTIFY_PROVIDERS` | empty | No messages are sent. |
| `METRICS_PROVIDER` | `auto` | Post numbers come from the publisher when it can read them (Postiz). With no publisher, nothing is fetched. |
| `SMTP_PORT` / `SMTP_TLS` | `587` / `starttls` | Used only with `email`. |
| `TTS_PROVIDER` | `kokoro` | The bundled voice server. |
| `KOKORO_URL` | `http://kokoro:8880` | The bundled `kokoro` service. |
| `STORAGE_PATH` | `/data` | The `studio-data` volume. |
| `STUDIO_CONFIG` | `studio.yaml` | Read from `/app`. |
| `RENDER_FONT` | Inter Bold | Ships in the image. |

An empty value counts as absent, so the default applies. A missing `studio.yaml` section (`publish`, `metrics`, `notify`, `workers`, `orchestrator`, `limits`) falls back to the defaults in the code. Only `database_url`, `storage`, `llm` and `tts` are required.

## Image pins

Every base image is pinned to a version, and most are also pinned by digest. A rebuild therefore gets the same bits until you choose to bump a pin.

| Image | Where | Pin |
|---|---|---|
| `postgres:16.6-alpine` | `compose.yaml` | tag and digest |
| `ghcr.io/remsky/kokoro-fastapi-cpu:v0.10.0` | `compose.yaml` | tag and digest |
| `python:3.12-slim-bookworm` (builder and runtime) | `Dockerfile` | tag and digest |
| `node:22.12-bookworm-slim` (installs the Claude Code CLI) | `Dockerfile` | tag and digest |
| `@anthropic-ai/claude-code` | `Dockerfile`, `ARG CLAUDE_CODE_VERSION=2.1.323` | npm version |
| Postiz and its databases | `compose.postiz.yml` | tag only |

### Bumping a digest

Change the tag and the digest together. To get the digest of the multi-arch index for a tag, run the command below and copy the `Digest:` line:

```sh
docker buildx imagetools inspect python:3.12-slim-bookworm
```

Then edit the `image:` or `FROM` line to `name:tag@sha256:<digest>`, and run `docker compose up -d --build`.

Do not change the major version of `postgres` (for example, from 16 to 17) by editing the pin. A new major version cannot read the old data folder. Dump the database first, start the new version on a fresh volume, then restore ([backup.md](backup.md)).

### Bumping the Claude Code CLI

`CLAUDE_CODE_VERSION` is a build argument, not an `.env` variable. Compose does not pass build arguments from `.env`.

- **To keep it:** edit the `ARG CLAUDE_CODE_VERSION=` line in the `Dockerfile`, then run `docker compose up -d --build`.
- **To try a version once:**

  ```sh
  docker compose build --build-arg CLAUDE_CODE_VERSION=<version>
  docker compose up -d
  ```

  The next `docker compose up -d --build` goes back to the version in the `Dockerfile`.

## The learning loop (migration 005)

Existing channels have no `daily:` block, so no daily task runs until you switch them on with `./studio.sh channel daily <slug> --learn on --refill on`. If Postiz is your publisher, metrics fetching starts on its own for posts published after the upgrade (and older ones still inside their 7-day window). See [learning.md](learning.md).
