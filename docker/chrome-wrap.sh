#!/bin/sh
# Chromium for headless WebGL renders in a container without a GPU: software GL (SwiftShader),
# no sandbox (the container is the sandbox). Drops macOS-only flags a channel's renderer may pass.
args=""
for a in "$@"; do
  case "$a" in --use-angle=metal|--enable-gpu) ;; *) args="$args
$a" ;; esac
done
IFS='
'
# shellcheck disable=SC2086
exec /usr/bin/chromium --no-sandbox --disable-dev-shm-usage --use-angle=swiftshader --enable-unsafe-swiftshader $args
