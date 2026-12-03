"""GPU render helper: draws a skill's browser frames on this computer's graphics chip.

The agent workers run in Docker, which on a Mac (and on Windows) cannot reach the graphics chip, so a
skill that draws its film with WebGL in a browser draws in software there (about 14 minutes for a 50 s
video). `./studio.sh up` starts this helper on the host instead (python3 -m studio.gpuhost serve, the
standard library only, Python 3.8 or newer). Claude stays in the container: it writes the film (web
pages) and calls `gpu-render`, which sends the film folder here; the helper runs that skill's own
renderer, from its own checkout, on it and sends the video back. Nothing the agent writes runs on the
host except inside the browser, which keeps its own sandbox.

  renderers.py  the skills it can render for (a fixed list: repo, renderer command, GPU probe)
  server.py     the HTTP server (127.0.0.1 only, a token on every request) and the command line
  client.py     the `gpu-render` command in the agent image, and `available()` for the prompt

If the helper is missing, has no hardware GPU (the probe sees SwiftShader / llvmpipe) or can't be
reached from the container, nothing changes: the agent is told to render on the CPU."""
