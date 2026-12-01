# Backup and restore

| What | Holds | How to back it up |
|---|---|---|
| Postgres | Stories, jobs, artifacts index, posts (slots), costs, channel on/off | `pg_dump` (below) |
| `studio-data` volume | Scripts, audio, videos, covers (`local` storage) | `tar` of the volume (below) |
| S3 bucket | The same files (`s3` storage) | The bucket's own versioning or replication |
| `.env`, `postiz.env` | Secrets | A password manager |
| `studio.yaml`, `channels/`, `templates/` | Config | git |

Kokoro keeps no state; its model is part of its image. Back up the database and the files together: the database only indexes the files, so a database without them points at videos that no longer exist.

## Postgres

Back up:

```sh
docker compose exec -T postgres pg_dump -U studio -Fc studio > backup.dump
```

`-Fc` writes Postgres's compressed custom format, which `pg_restore` reads. The dump is consistent even while workers are running.

### Restore

Restore into a fresh volume, with the workers stopped so that nothing writes while the restore runs:

```sh
docker compose down                         # stops everything; volumes are kept
docker volume rm <project>_postgres-data    # only for a fresh volume; this deletes the current database
docker compose up -d postgres               # creates an empty "studio" database with POSTGRES_PASSWORD from .env
docker compose exec -T postgres sh -c 'until pg_isready -h 127.0.0.1 -U studio -d studio; do sleep 1; done'
docker compose exec -T postgres pg_restore -U studio -d studio --clean --if-exists < backup.dump
docker compose up -d                        # migrate finds the schema up to date, then everything starts
```

To restore over an existing database instead, skip the `volume rm` step, and stop only the studio services:

```sh
docker compose stop orchestrator worker-llm worker-tts worker-render worker-publish
docker compose exec -T postgres pg_restore -U studio -d studio --clean --if-exists < backup.dump
docker compose up -d
```

`--clean --if-exists` drops each object before recreating it, and does not complain about objects that are missing.

If the dump came from an older release, `migrate` brings it up to date when the stack starts ([upgrading.md](upgrading.md)).

## `studio-data` volume

Back up:

```sh
docker run --rm -v <project>_studio-data:/data -v "$PWD":/b alpine tar czf /b/studio-data.tgz -C /data .
```

Restore:

```sh
docker run --rm -v <project>_studio-data:/data -v "$PWD":/b alpine \
  sh -c 'tar xzf /b/studio-data.tgz -C /data && chown -R 10001:10001 /data'
```

The `chown` gives the files back to the `studio` user (uid 10001) that the image runs as.

`<project>` is the Compose project name. By default it is the name of the repo folder, lowercased (`reel-studio` gives `reel-studio_studio-data`). `COMPOSE_PROJECT_NAME` or `-p` override it. To check the name:

```sh
docker volume ls | grep studio-data
```

With `STORAGE_PROVIDER=s3`, the files are in the bucket instead. Turn on the bucket's versioning or replication (R2, S3 and MinIO all offer them), or copy the bucket with your provider's tools.

## Secrets: `.env` and `postiz.env`

These files hold the database password, your Claude token or API key, and the S3, Postiz, Telegram and SMTP credentials. Keep a copy in a password manager. Do not store them next to the dumps: anyone who has both has your data and your keys.

If you lose `.env`, run `./setup.sh` again and paste the tokens again. The bundled Postgres keeps the password it was created with, so either put the old `POSTGRES_PASSWORD` back, or restore the dump into a fresh volume.

## Config

`studio.yaml`, `channels/` and `templates/` are plain files in git. Commit your channels to your own fork or a private remote. Do not commit `.env`.

## External Postgres

If `DATABASE_URL` points at a managed Postgres (Supabase, Neon, RDS, ...), use the provider's backups and point-in-time recovery. For your own extra copy, run `pg_dump` from a Postgres client whose major version is at least the server's:

```sh
docker run --rm postgres:16-alpine pg_dump -Fc "postgresql://user:pass@host:5432/db" > backup.dump
```

## Postiz

If you run `compose.postiz.yml`, it is a separate project (`-p postiz`) with its own data. Its Postgres and uploads are in the `postiz_postgres-volume` and `postiz_postiz-uploads` volumes:

```sh
docker compose -f compose.postiz.yml -p postiz --env-file postiz.env exec -T postiz-postgres \
  pg_dump -U postiz-user -Fc postiz-db-local > postiz.dump
```

## Nightly with cron

```cron
# crontab -e   (% must be escaped as \% in crontab)
15 3 * * *  cd /path/to/reel-studio && mkdir -p backups && docker compose exec -T postgres pg_dump -U studio -Fc studio > backups/studio-$(date +\%F).dump
30 3 * * 0  cd /path/to/reel-studio && docker run --rm -v reel-studio_studio-data:/data -v "$PWD/backups":/b alpine tar czf /b/studio-data-$(date +\%F).tgz -C /data .
45 3 * * *  find /path/to/reel-studio/backups -name 'studio-*' -mtime +14 -delete
```

This dumps the database every night, archives the videos every Sunday, and keeps 14 days of both. Copy `backups/` off the machine as well, for example with `rclone` or `restic`.

## Test your restores

A backup you have never restored is a guess. Once in a while, restore the latest dump into a throwaway container and look at it:

```sh
docker run -d --name restore-test -e POSTGRES_PASSWORD=test postgres:16.6-alpine
docker exec restore-test sh -c 'until pg_isready -h 127.0.0.1 -U postgres; do sleep 1; done'
docker exec restore-test createdb -U postgres studio
docker exec -i restore-test pg_restore -U postgres -d studio --no-owner < backup.dump
docker exec restore-test psql -U postgres -d studio -c 'select status, count(*) from stories group by 1'
docker rm -f restore-test
```

For the files, list the archive with `tar tzf studio-data.tgz | head`. Check that `stories/<id>/video/<version>/final.mp4` is there for your recent stories.
