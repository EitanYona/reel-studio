#!/usr/bin/env bash
# Run a `studio` command in the stack's image, from the repo folder:
#   ./studio.sh status
#   ./studio.sh channel new space-facts --from facts      (writes channels/space-facts on this machine)
# Same as `docker compose run --rm orchestrator ...`, except that `channel new` can write to ./channels
# (the stack itself mounts channels/ read-only).
set -euo pipefail
cd "$(dirname "$0")"
if [ "${1:-}" = channel ] && [ "${2:-}" = new ]; then
  exec docker compose run --rm --no-deps --user "$(id -u):$(id -g)" \
    -v "$PWD/channels:/app/channels" -v "$PWD/templates:/app/templates:ro" orchestrator "$@"
fi
exec docker compose run --rm orchestrator "$@"
