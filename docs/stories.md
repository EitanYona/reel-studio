# Serial stories

A channel with `planner: serial` tells one story as several episodes, and does the work with agents (Claude Code with tools) or single prepared calls (`run: llm`), the channel's own scripts and the TTS voice. The `pipeline:` list is not used; the channel has `stages:` instead. An example is a serial true-history channel: research, an outline, one script per episode, a copy gate, hooks, voice, direction, pre-production, then each episode animated, reviewed and finished.

Code: `studio/serial.py` (planner), `studio/serial_run.py` (runs a job), `studio/workspace.py` (the job's folder).

Agent workers also run one stage of ordinary pipeline channels: the `render` of a channel whose videos
the user's own Claude Code skill makes (`channel create --skill`; [configuration](configuration.md#videos-made-by-your-own-skill)).
That job is one `claude -p` run in a fresh folder with the skill copied to `.claude/skills/<name>/`, checked
with ffprobe and resumed once on a failed check (`studio/stages.py` `render_with_skill`).

## A story is a folder of files

| Key | Default | Meaning |
|---|---|---|
| `story.folder` | `stories/{slug}` | The story's folder. `{slug}` is the topic line. |
| `story.unit` | `ep{n:02d}` | Name of one episode folder inside it (a **unit**). |
| `story.ledger` | `story.json` | Its `episodes` list sets the number of units. Before it exists: `rules.units_default`. |

Every job saves the files it changed (and the ones it deleted) as a new artifact row. The story's state is the overlay of those rows, oldest first: the latest version of each path wins, and the row's time is the file's mtime. Workers rebuild the folder from that overlay; nothing depends on a shared disk.

The planner reads only that view: which files exist, how new they are, and the content of small JSON files (up to 256 KB, kept in the artifact's meta). It never opens a video or reads a script's text.

## Stage order and gates

Stages run in this fixed order. A stage the channel leaves out of `stages:` is skipped, except `scripts` and `voice`, which every story needs.

| Stage | Runs when |
|---|---|
| `research` | `research.md` is missing. |
| `outline` | `story.json` is missing. |
| `scripts` | Some `<unit>/vo/script.json` is missing. |
| `gate` | `gate.json` is missing or older than the newest script. |
| `fix` | `gate.json` has `pass: false` and fewer than `gate_rounds_hard` rounds. |
| `rescue` | Hard blocks left after `gate_rounds_hard` rounds and no `gate.rescue.json` yet. After a rescue the story is **blocked** (parked for the owner). |
| `hooks` | `hooks.json` has no `done: true`. |
| `voice` | Some `<unit>/timing.json` is missing or older than its script. |
| `trim` | Some unit's `timing.json` `duration` + `tail` is over `max_seconds`. |
| `direct` | `look.json` is missing, or some `<unit>/shots.json` is missing or older than its `timing.json`. |
| `preprod` | `locked.json` is missing. If a prop it lists has no `props/<name>.png`, the story is blocked. |
| `episode` | A unit is not finished (see below). One unit at a time, in order. |

`schedule.json` in the story folder means done. A gate block whose `from` is not `cold` is a hard (fact or continuity) block. After `gate_rounds` rounds with only cold-reader blocks left, the gate is a soft pass.

`rules:` holds the numbers. Every rule is also passed to steps, so a channel can add its own.

| Rule | Default | Meaning |
|---|---|---|
| `units_default` | `4` | Units before the ledger exists. |
| `max_seconds` | `60` | Longest episode, tail included. |
| `tail` | `0.7` | Seconds added after the voice. |
| `gate_rounds` | `3` | Rounds after which cold-only blocks stop blocking. |
| `gate_rounds_hard` | `5` | Rounds after which hard blocks go to `rescue`. |
| `finished` | `[out/final.mp4]` | Files (in the unit folder) that make an episode finished. |

## Stages and steps

```yaml
stages:
  outline:
    role: agent                 # agent, llm, tts or render: which worker pool runs it
    steps:
      - {run: agent, prompt: agents/writer.md, model: opus, tools: [files], session: writer,
         brief: "Mode: outline. Story folder `{folder}/`."}
      - {run: script, cmd: "test -s {folder}/story.json"}
```

Steps run in order in the job's workspace. Four kinds:

- **`run: agent`**: a Claude Code agent with tools. It is told to read `prompt` (a file in the workspace) first, then gets `brief`. `model` is a key of the channel's `models:` map (or a model id). `effort`, `timeout_minutes` (60). `tools`: `files` (Read, Write, Edit, Glob, Grep, Bash), `read` (Read, Glob, Grep), `web` (WebSearch, WebFetch), `none`, or tool names. `strict: true` tells it to read nothing beyond what it was given. `reply_json: <path>` saves the first JSON in its reply to that file; `reply_text: <path>` saves the whole reply. The channel's `agents.system` is appended to every agent's system prompt.
- **`run: llm`**: one structured call with no tools; code, not the model, reads the files (see [Prepared context](#prepared-context-instead-of-agents)).
- **`run: script`**: `cmd` runs in bash at the workspace root. `stdout: <path>` saves its output. `expect: <regex>` must match the output. `allow_fail: true` lets a failure pass. `fix: {resume: <session>, brief: "... {output} ..."}` sends a failure back to that agent once, then runs the command again. `fix: {run: llm, ..., tries: N}` instead runs that call (with `{output}` filled in) and the command again, up to `tries` times (1).
- **`run: voice`**: voices every unit whose `timing.json` is missing or older than its script, line by line, into `vo/full.mp3`, `vo/lines/lNN.mp3` and `timing.json`. Uses the channel's `voice.name`, `voice.speed` and `voice.gap`; a script line may set its own `voice`, `speed` and `gap`. Put it in a stage with `role: tts`.

Any step can have:

- `when: "exists:<path>"` or `"json:<path>:<key>"` (true when the key is truthy). Prefix `!` to negate.
- `session: <name>` names the agent's session; a later step with `resume: <name>` continues that same agent with only its `brief`. Sessions last for one job.
- `checkpoint: true` saves the files changed so far as an artifact, so a later failure does not lose them.

A stage's `on_error: [steps]` runs instead of failing the job (for example, skip an optional step and mark it done). A non-retryable provider error still fails.

If the planner moved on while a job waited in the queue, the job logs "stale job" and does nothing.

### Fan-out: `parts`

A stage with `parts` runs them as separate jobs, in parallel on as many agent workers as there are, then its own `steps` as the merge:

```yaml
  gate:
    role: agent
    parts:
      - part: fact
        steps: [{run: agent, prompt: agents/gate-fact.md, tools: [files, web], reply_json: "{folder}/gate.parts/fact.json", ...}]
      - part: cold
        per: unit                                   # one job per unit: gate.cold@ep01, gate.cold@ep02...
        files: ["agents/gate-cold.md", "{folder}/{unit}/vo/script.json", "{prev_script}"]
        steps: [{run: agent, prompt: agents/gate-cold.md, tools: [read], strict: true, ...}]
    steps:                                          # the merge, after every part
      - {run: script, cmd: "python3 bin/gate_merge.py {slug}"}
```

A part job is queued while it is missing or older than the newest script. When every part is newer, the stage's `steps` run once (the merge), which writes the stage's output (`gate.json`).

`files:` gives the part a **minimal workspace**: only those paths (from the source checkout and the story), no links to anything else. A fresh reader that sees one episode and the one before it cannot read the rest of the story by accident.

### The `episode` stage

One job takes one unit from wherever it stands to finished. It has `produce`, `qa`, `review`, `fix` and `finish` instead of `steps`. Each of `produce`, `review`, `fix` and `finish` is one agent step (below) or a list of steps, `{steps: [...]}` (`review` keeps `rounds` next to them; `fix` steps get `{left}`); a `produce` list is not resent.

```yaml
  episode:
    role: agent
    produce: {run: agent, prompt: agents/animator.md, model: opus, timeout_minutes: 240, brief: "Episode folder `{unit_dir}/`."}
    qa:      {cmd: "sh qa/qa.sh {unit_dir}/out/final.mp4 {unit_dir}/qa"}
    review:  {run: agent, prompt: agents/director-qa.md, model: sonnet, rounds: 2, brief: "Episode `{unit_dir}/`, round {round}."}
    fix:     {brief: "Review round {round} is BLOCKED. Fix exactly these: {left}"}
    finish:  {run: agent, prompt: agents/finisher.md, model: sonnet, brief: "Make `cover.jpg` and `post.txt` in `{unit_dir}/`."}
```

1. **Produce** until `out/final.mp4` exists and `qa.json` has `block: 0`. If not, the same agent is sent back once (`resend_brief`; `resend: 0` turns it off). Still missing: the job fails.
2. **Review rounds**, up to `review.rounds` (2): run `qa.cmd` (allowed to fail), then the review agent, which must write `review.json` with `verdict` (`CLEAN` or not), `round` and `left` (the open items). Not clean and rounds left: `fix.brief` goes back to the produce agent, with `{left}` filled in. Not clean after the last round: an `ALARM` line in the job log, and the episode moves on.
3. **Finish**: the finish agent runs once; the job fails if a `rules.finished` file is still missing.

Each step is a checkpoint, so a crash in round 2 keeps the render from round 1.

## Prepared context instead of agents

An agent reads its own files, runs tools and checks its work over many turns, and every turn sends the
whole conversation again; most of what it costs is that rereading. A `run: llm` step does the reading in
code: the files the step needs go into one prompt, the model answers once with JSON, and the channel's
scripts do the building, rendering and checking.

```yaml
      - {run: llm, model: opus, effort: medium,
         system: agents/animator-rules.md,               # the rules (a file)
         cached: [engine/film.js, {path: engine/sets.js, lines: "1-26,2401-2445"}, "{folder}/locked.json"],
         context: ["{unit_dir}/shots.json", "{unit_dir}/timing.json"],
         brief: "Write episode {n}.",
         schema: {type: object, required: [shots_js, notes],
                  properties: {shots_js: {type: string}, notes: {type: string}}},
         write: {shots_js: "{unit_dir}/shots.js"}}
      - {run: script, cmd: "python3 tools/build.py {unit_dir}",
         fix: {run: llm, model: opus, system: agents/animator-rules.md, cached: [...the same list...],
               edits: "{unit_dir}/shots.js", brief: "The build failed: {output}", tries: 2}}
```

| Key | Meaning |
|---|---|
| `system` | A file whose text is the system prompt. |
| `cached` | Files added to the system prompt: the part every call of the story shares. Keep it the same across steps so repeat calls read it from the prompt cache (`claude -p` caches it; on the API a system prompt of 16,000 characters or more is cached for 5 minutes, written at 1.25x and read at 0.1x the input price). |
| `prompt`, `context`, `brief` | The user prompt: the `prompt` file, the `context` files, then `brief`. |
| items of `cached`, `context` | A path (globs allowed) or `{path, lines: "1-26,40-50", title}`. Each file is put in a fenced block under its path. A missing file fails the step. |
| `schema` | The JSON schema of the answer. |
| `write` | `{field: path}`: each answer field to a file (a string as is, anything else as JSON). An empty field leaves the file alone. |
| `reply_json` | The whole answer to a file. |
| `edits` | A file to change: it is shown in the prompt and the answer is search-and-replace `edits` on it, not a new copy. An edit whose text is not found exactly once is sent back once; still wrong, the step fails and the file is unchanged. |
| `model`, `effort` | As for agents (`effort` defaults to `medium`). |

Fixes are where edits matter: a fix that writes the whole file again pays for all of it every round.
`--tools`, MCP servers and the user's own Claude Code settings are never loaded for these calls.

## Template variables

`brief`, `cmd`, `prompt`, `when`, `reply_json`, `stdout`, `files` and the workspace paths are filled with:

| Variable | Value |
|---|---|
| `{slug}` | The story's topic. |
| `{folder}` | The story folder (`story.folder`). |
| `{root}` | The workspace root as the agent sees it (the alias, if any). |
| `{unit}`, `{unit_dir}`, `{n}` | The unit (`ep02`), its folder, its number. |
| `{prev_unit}`, `{prev_script}` | The unit before and its `vo/script.json` (or a "first episode" note). |
| `{units}` | Number of units. |
| `{detail}` | The planner's note, e.g. the units `trim` must shorten. |
| `{round}` | The review round (episode stage). |
| `{rule_<name>}` | Each rule; lists joined with spaces. |

Scripts also get each one as an environment variable, `STUDIO_<NAME>` (`STUDIO_SLUG`, `STUDIO_RULE_MAX_SECONDS`...).

## The workspace

A job runs in a folder laid out like the channel's own project, so its prompts, agents and scripts work unchanged.

```yaml
workspace:
  source: ..                          # the channel's project checkout, relative to the channel folder
  copy: [tools/check.py]              # real copies (a script that finds its root from its own path)
  writable: ["stories/{slug}", state] # real folders, seeded from the source; only these are saved
  exclude: ["*/node_modules", "*.pyc"]
  alias: /fixed/path/to/project       # optional: the workspace is also reachable here
  links: {"~/.claude/skills/x": skills/x}
```

- Every top-level entry of `source` is symlinked in, read-only (no `.git`).
- `writable` areas are real folders. At each checkpoint and at the end of the job, what changed in them (minus `exclude`) is saved; nothing outside them is.
- The story's files are written on top, with their artifact times as mtime.
- `alias` and `links` exist for projects with absolute paths baked into prompts and scripts. They are made only when the settings say `agent.aliases: true`, which you set only inside a container: the alias is a symlink at that path, and it refuses to replace a real folder.

## Settings: `agent`

In `studio.yaml`:

| Key | Default | Meaning |
|---|---|---|
| `agent.provider` | `claude-code` | `claude-code` (`claude -p` with tools, on the Claude token or API key) or `fake`. |
| `agent.claude_binary` | `claude` | Path to the CLI. |
| `agent.aliases` | off | Make `workspace.alias` and `links`. Containers only. |

Jobs with `role: agent` go to `studio worker --role agent`. Agents run with permissions bypassed: the workspace and the container are the boundary. Run agent workers in the agent image, never on a laptop as is. Agent jobs count against `limits.daily_budget_usd` like LLM jobs.

## Running it

`compose.agent.yaml` adds a `worker-agent` service; `Dockerfile.agent` is the base image plus Node 22, headless Chromium, git, fontconfig and numpy, for channels whose tools render in a browser.

`./studio.sh up` adds it by itself only when a channel uses a skill (see above); for serial channels add it yourself:

```bash
docker build -t reel-studio:local . && docker build -f Dockerfile.agent -t reel-studio-agent:local .
docker compose -f compose.yaml -f compose.agent.yaml up -d
docker compose -f compose.yaml -f compose.agent.yaml up -d --scale worker-agent=3
```

More agent workers run more gate parts and episodes at once. The `voice` stage still needs a `worker-tts`. A channel that needs its source checkout, fonts or a fixed alias path mounts them in its own override file (a third `-f`), with `agent.aliases: true` in that container's settings.

## Long jobs and the heartbeat

An episode can take hours, longer than `workers.job_timeout_minutes`. While a job runs, its worker updates the job's `locked_at` every minute on a separate connection. The orchestrator reclaims only jobs whose `locked_at` is old, so only a dead worker's job is retried. `timeout_minutes` on each step is the real limit for a stuck agent.
