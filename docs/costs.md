# Costs

Every paid call is one row in the `costs` table, and `./studio.sh budget report` turns them into a
cost per finished video.

## What is recorded

| `kind` | Written by | Counts |
|---|---|---|
| `llm` | the script, review and outline stages; and outside the pipeline: topic ideas, research, samples, season bibles, idea chat, topic refills | tokens in (with the cache reads and writes split out), tokens out, dollars |
| `agent` | a render made by the channel's own skill, and the steps of a serial channel | the same, for a whole Claude Code run with tools |
| `tts` | the voice stage | characters sent, dollars from `tts.prices_usd_per_1k_chars` |

Each row has the `stage` (`script`, `review`, `voice`, `render`, `research`, `topics`, ...), the
story when there is one, and the `channel`. Every job also records `cpu_seconds`: the CPU time of
the worker and of the programs it ran (ffmpeg, the claude CLI). Work done in another container,
such as the Kokoro server, is not in it.

Dollars are list prices: `llm.prices_usd_per_mtok` for the API, the CLI's own `total_cost_usd` for
`claude-code`. On a Claude subscription that figure is what the same tokens would cost on the API,
not money charged. A provider with no price row counts 0.

## The report

```sh
./studio.sh budget report --days 7 [--channel slug] [--server-usd-per-day 3.5] [--json]
```

- **all in per video**: everything spent in the window (finished videos, failed and stopped ones,
  previews, and the calls with no story), plus the server, divided by the videos finished.
- **recorded on the video**: only what the finished videos themselves cost (mean, median, max).
- the spend by kind and stage, with tokens and characters, and the CPU and wall time per step.

## Budgets

Two kinds of limit, for the two ways of paying for Claude:

- **API key:** `limits.daily_budget_usd` and a channel's `budget.daily_usd` count the `llm` and
  `agent` rows paid by API key, including the calls with no story (a channel's research counts
  against that channel).
- **Claude subscription:** no dollar limit. `limits.plan_usage_percent` (off unless set) stops new
  Claude jobs once that much of the plan is used, until the window resets. The figure is the one the
  Claude Code CLI reports with each call, so it includes your own use of the account and is as fresh
  as the studio's last call.

Held work resumes within a minute of a limit being raised, removed or reset. Voice is reported, not
limited.
