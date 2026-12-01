# Running on several machines

Workers are stateless. Any number of them, on any number of machines, can share one install as long as they all reach the same two things:

| Shared | Holds | Set by |
|---|---|---|
| **One Postgres** | All state (`channels`, `stories`, `artifacts`, `costs`, `posts`) and the job queue (`jobs`) | `DATABASE_URL` |
| **One S3-compatible bucket** | Artifact files (script, audio, video, cover) | `STORAGE_PROVIDER=s3` and `S3_*` |

Nothing else is shared. Workers claim jobs with `FOR UPDATE SKIP LOCKED`, so two machines never run the same job, and they wake on `LISTEN/NOTIFY`, so a job queued on one machine starts on another at once.

**Why not local storage.** `local` writes to the `studio-data` volume, which is one machine's disk. A render worker on machine B looks for the voice file that a TTS worker on machine A wrote to A's disk, does not find it, and the job fails. With `s3` every machine reads and writes the same keys. Set up the bucket first: [providers/s3.md](providers/s3.md).

## Layout

```
          main machine                         other machines
  ┌────────────────────────────┐      ┌──────────────────────────────┐
  │ postgres (or none)         │      │ worker-render ×4             │
  │ migrate (once)             │◀────▶│ (only the workers you choose)│
  │ orchestrator (exactly one) │  DB  └──────────────────────────────┘
  │ any workers                │      ┌──────────────────────────────┐
  └────────────────────────────┘      │ kokoro + worker-tts          │
                 │                    └──────────────────────────────┘
                 └──────── S3 bucket ◀──── every machine ────┘
```

| Machine | Runs |
|---|---|
| Main | Postgres (the bundled one, or none when you use a hosted one), `migrate`, the orchestrator, any workers |
| Others | Only the workers you start there. No Postgres, no orchestrator. |

**Exactly one orchestrator in total.** A second one is safe (its updates are idempotent and claims are locked) but does nothing useful.

## Postgres

Every machine connects with the same `DATABASE_URL`.

### Connection mode

It must be a **direct or session-mode** connection. Workers hold a `LISTEN` session open and claim with `SELECT ... FOR UPDATE SKIP LOCKED`; a transaction-mode pooler can hand each transaction to a different server connection, so notifications are lost.

| Provider | Use | Not this |
|---|---|---|
| Supabase | Direct: `db.<ref>.supabase.co:5432` (IPv6 unless you have the IPv4 add-on), or the session pooler on port 5432, user `postgres.<ref>` (copy its host from Connect in the dashboard) | The transaction pooler on port **6543** |
| Neon | The endpoint host without `-pooler`: `ep-xxx.<region>.aws.neon.tech` | `ep-xxx-pooler.<region>.aws.neon.tech` |
| PgBouncer | `pool_mode = session` | `pool_mode = transaction` |
| Your own Postgres | Direct, port 5432 | |

Examples:

```
# Supabase, session pooler (host as shown in the dashboard)
DATABASE_URL=postgresql://postgres.<ref>:<password>@<pooler-host>.pooler.supabase.com:5432/postgres?sslmode=require

# Neon, direct
DATABASE_URL=postgresql://studio:<password>@ep-cool-name-123456.eu-central-1.aws.neon.tech/studio?sslmode=require

# Your own server
DATABASE_URL=postgresql://studio:<password>@db.example.com:5432/studio?sslmode=require
```

### Bundled Postgres on the main machine

The bundled `postgres` service publishes no port, so other machines cannot reach it as shipped. To share it, publish the port in a `compose.override.yaml` next to `compose.yaml` on the main machine:

```yaml
services:
  postgres:
    ports:
      - "5432:5432"     # or "10.0.0.5:5432:5432" to bind one private address only
```

| Machine | `DATABASE_URL` |
|---|---|
| Main | unchanged: `postgresql://studio:<POSTGRES_PASSWORD>@postgres:5432/studio` |
| Others | `postgresql://studio:<POSTGRES_PASSWORD>@<main-host>:5432/studio` |

The bundled Postgres has no TLS. Use it this way only over a private network or VPN (WireGuard, Tailscale), never open to the internet.

### Self-hosted Postgres

For a Postgres you run yourself outside Compose:

| Setting | Where | Value |
|---|---|---|
| `listen_addresses` | `postgresql.conf` | `'*'`, or the address other machines reach it on |
| `ssl` | `postgresql.conf` | `on`, with `ssl_cert_file` and `ssl_key_file` |
| Client rule | `pg_hba.conf` | `hostssl studio studio 203.0.113.0/24 scram-sha-256` (your workers' addresses only) |
| Firewall | host or cloud | Allow TCP 5432 from your workers' addresses only |

Reload Postgres after changing `pg_hba.conf` or `ssl`; restart it after `listen_addresses`. Add `?sslmode=require` to the URL (or `sslmode=verify-full` with `sslrootcert=` to also check the certificate).

### Connections per process

| Process | Connections |
|---|---|
| Worker (`studio worker`) | 2: one for claiming and running jobs, one listener |
| Orchestrator | 1 |
| `migrate`, `doctor`, `status`, `run-once` | 1 while they run |

So 1 orchestrator + 4 workers on the main machine + 4 render workers elsewhere is 1 + 8 + 8 = 17. Check that against your plan's connection limit (`max_connections`, or the pooler's session limit).

### Migrations

Run `migrate` on **one** machine, the main one, before workers start elsewhere and again after each update. It applies only missing files from `studio/migrations/`, so running it twice is harmless, but two machines migrating at the same moment can trip over each other.

## Main machine

Set up as usual with `./setup.sh`. For several machines:

- Database: either the bundled Postgres with its port published (see [above](#bundled-postgres-on-the-main-machine)), or **your own (2)** with the shared URL.
- Storage: answer **yes** to the S3 question and enter the bucket. The S3 endpoint must be reachable from every machine: a compose hostname such as `http://minio:9000` only works on the machine that runs it.

Then start everything as normal:

```sh
docker compose up -d --build
```

`migrate` runs first, then the orchestrator and the workers. To run fewer workers here, list the services, and include `postgres` when you use the bundled one (naming services does not pull it in):

```sh
docker compose up -d --build postgres orchestrator worker-llm worker-publish
```

## Other machines

1. Clone the repo, the same commit as the main machine.
2. Create `.env`, either way:
   - Run `./setup.sh`, choose **your own Postgres (2)** with the shared URL and **yes** to S3 with the same bucket. Answer **n** to "Start reel-studio now?". For Claude, pick the same option as the main machine if this machine runs `worker-llm`; otherwise `./setup.sh --llm fake` skips the key (only LLM workers use it).
   - Or copy the main machine's `.env` over a secure channel (`scp`), then set `COMPOSE_PROFILES=` (empty) in it and `chmod 600 .env`.
3. Check that `COMPOSE_PROFILES` is empty, so no local Postgres starts.
4. Build the image and start only the workers this machine should run:

```sh
docker compose build

# one render worker
docker compose up -d --no-deps worker-render

# four render workers
docker compose up -d --no-deps --scale worker-render=4 worker-render

# TTS: start kokoro first, wait until `docker compose ps kokoro` shows "healthy", then the worker
docker compose up -d kokoro
docker compose up -d --no-deps worker-tts
```

**Why `--no-deps`.** Every studio service `depends_on` `migrate`, so a plain `docker compose up -d worker-render` also runs `migrate` on this machine. `--no-deps` skips it: the worker starts at once and does not wait for a migration, so run `migrate` on the main machine first. `worker-tts` also depends on `kokoro` being healthy; with `--no-deps` start `kokoro` yourself first, as above (its model takes a minute or two to load).

**Kokoro** is only needed where `worker-tts` runs. A machine that runs only render or LLM workers needs no `kokoro` container. To use a Kokoro server on another host, set `KOKORO_URL=http://<host>:8880` on the TTS machine instead; that server must publish port 8880 (the bundled `kokoro` service publishes none).

For one-off commands on a worker machine, add `--no-deps` too:

```sh
docker compose run --rm --no-deps orchestrator doctor
```

## Which role where

| Role | Needs | Put it on |
|---|---|---|
| `render` | CPU (Pillow + ffmpeg); each container capped at 2 CPUs and 2 GB | Machines with spare cores. Scale this one. |
| `tts` | A Kokoro server (CPU, or GPU with `kokoro-fastapi-gpu`) | The machine that runs Kokoro, ideally one with a GPU |
| `llm` | `ANTHROPIC_API_KEY` or `CLAUDE_CODE_OAUTH_TOKEN` | Anywhere that has the key or token; light |
| `publish` | `POSTIZ_URL` reachable from this machine | Anywhere; light (network only) |

Each worker builds only the providers its role needs, so a render-only machine does not need the Claude key. Every worker does build storage and notify, so each machine needs the `S3_*` values, and the `TELEGRAM_*` / `SMTP_*` values if you want messages: the "video produced" message comes from whichever machine rendered it. `POSTIZ_URL=http://host.docker.internal:4007/api` only works on the machine where Postiz runs; a publish worker elsewhere needs Postiz's real address.

## Without Docker

Per machine: Python 3.12+, `ffmpeg` and a bold font.

```sh
git clone <this repo> reel-studio && cd reel-studio
python3 -m venv .venv && .venv/bin/pip install .
```

`studio` does not read `.env` itself; export the variables or let systemd load them. Set `RENDER_FONT` to a bold font on this machine (e.g. `/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf`), and `KOKORO_URL` where TTS runs.

```sh
set -a; . ./.env; set +a
.venv/bin/studio migrate          # main machine only
.venv/bin/studio worker --role render
```

systemd unit, one per role (`/etc/systemd/system/studio-render@.service`; the `@` lets you run several):

```ini
[Unit]
Description=reel-studio render worker %i
After=network-online.target
Wants=network-online.target

[Service]
User=studio
WorkingDirectory=/opt/reel-studio
EnvironmentFile=/opt/reel-studio/.env
ExecStart=/opt/reel-studio/.venv/bin/studio worker --role render
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
```

```sh
sudo systemctl daemon-reload
sudo systemctl enable --now studio-render@1 studio-render@2
```

`WorkingDirectory` matters: `studio.yaml` and `channels/` are found relative to it (or set `STUDIO_CONFIG`). Keep `.env` at mode 600, owned by the service user.

## Config on every machine

| File | Same everywhere? |
|---|---|
| `studio.yaml` | Yes |
| `channels/` (yaml, prompts, topics) | Yes |
| `.env` | Same `DATABASE_URL` and `S3_*`; `COMPOSE_PROFILES`, `KOKORO_URL`, `RENDER_FONT` and keys may differ per machine |

Keep `studio.yaml` and `channels/` in git and pull on every machine. Workers read them at start, so **restart workers after a change**: `docker compose restart` (or `sudo systemctl restart 'studio-render@*'`). A worker with an old copy runs stages with old prompts or settings.

## Checking it

Run doctor on each machine. It checks that machine's database connection, bucket, the providers, ffmpeg and the font:

```sh
docker compose run --rm --no-deps orchestrator doctor     # Docker
studio doctor                                               # without Docker
```

Doctor probes every provider, whatever this machine runs. What must say `OK` per machine:

| Machine runs | Must be OK | FAIL is expected and fine |
|---|---|---|
| any | `settings`, `database`, `channels`, `storage` (the bucket) | |
| `worker-render` | `ffmpeg`, `font` | `llm` without a key, `tts` without Kokoro |
| `worker-tts` | `tts` | `llm` without a key |
| `worker-llm` | `llm` | `tts` without Kokoro |
| `worker-publish` | `publish` | `llm`, `tts` |

`studio status` shows which machine runs each job (`on <hostname>:<pid>:<role>`). The same is in the database:

```sql
select id, story_id, stage, locked_by, locked_at from jobs where status = 'running';
```

In Docker the hostname is the container id. To see the machine name instead, set `hostname:` on the worker services in a `compose.override.yaml` on that machine.

## Security

- `DATABASE_URL` and the S3 keys are secrets: anyone with them can read and change every story and file. Keep them in `.env` (mode 600), never in `studio.yaml` or git. Move `.env` between machines with `scp` or a password manager, not chat or email.
- Across the internet, always use TLS to Postgres: `?sslmode=require` at least, `verify-full` when you can.
- Restrict Postgres by IP: `pg_hba.conf` rules and a firewall that allow only your workers' addresses. Hosted providers have an IP allow-list setting; use it. Better still, put the machines on a private network or VPN (WireGuard, Tailscale) and keep 5432 closed to the internet.
- Give the S3 key access to the one bucket only ([providers/s3.md](providers/s3.md#permissions)).
- Machines that only render don't need the Claude key or token; leave it out of their `.env`.
