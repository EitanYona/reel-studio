# The learning loop

Every channel learns from its own results. Each day it reads the numbers of its published videos, rewrites a playbook its writer and reviewer follow, and keeps its topic bank full of topics that fit what works.

```
publish ──▶ metrics (1h, 24h, 72h, 7d) ──▶ learn ──▶ playbook.md ──▶ writer / reviewer / outline prompts
                                             │
                    trends (web, daily) ──▶ trends.md ──▶ topics_refill ──▶ topic bank ──▶ next stories
```

Nothing new runs for this. The orchestrator schedules the tasks, and the existing workers run them through the same Postgres queue as story jobs. A worker always takes a story job first, and takes a channel task only when no story job is waiting.

## Turn it on

New channels (`channel create`) start with `learn` and `topics_refill` on and `trends` off. To change a channel:

```bash
./studio.sh channel daily space --learn on --refill on --refill-below 10 --refill-to 30
./studio.sh channel daily space --trends on --max-searches 5     # needs the claude-code agent (web search)
./studio.sh channel daily space --at 06:00                       # local time in publish.timezone
./studio.sh channel daily space --trends off
```

This edits the `daily:` block of `channel.yaml`. Every other line of the file stays as it was, and no restart is needed. You can also write the block yourself:

```yaml
daily:
  at: "06:00"                     # the day's tasks start at this local time (publish.timezone)
  learn: true                     # or {min_new: 1}: skip the day unless this many new numbers came in
  trends: {max_searches: 5, promote: true}
  topics_refill: {below: 10, to: 30}
```

Each task is optional, and a task you leave out is off. The tasks run only for channels that are on.

## The tasks

| Task | Worker | When | What it does |
|---|---|---|---|
| `metrics` | publish | Each hour while a post is at a checkpoint | Reads the post's numbers 1 h, 24 h, 72 h and 7 days after its slot, through the publisher (`metrics.provider: auto`). The numbers go into `post_metrics`. A post that is not live yet is tried again every hour until its next checkpoint is due. |
| `learn` | llm | Once a day, after any open `metrics` fetch | Reads every published video's topic, format, posting time, title, hook, length, reviewer rewrites and numbers, then rewrites `playbook.md`. It appends clear failures to `failed-directions.md` and suggestions for the creative kit to `kit-notes.md`. With no new numbers since the last playbook, it skips the day and makes no LLM call. |
| `trends` | llm | Once a day | Runs an agent whose only tool is web search, capped at `max_searches` (enforced as `--max-turns`). It writes `trends.md` (what this niche cares about this week, with sources) and may move **one** topic to the front of the queue per day. It never promotes a topic a story already used. |
| `topics_refill` | llm | Once a day, after today's `learn` and `trends` | When fewer than `below` topics are unused, it writes enough new ones to reach `to`. It is guided by the playbook, `trends.md` and `failed-directions.md`, and never repeats a topic that is in the bank or was already used. |

A daily task still waiting from an earlier day is skipped. It never runs late next to today's.

The playbook keeps two rules:
- It compares videos only at the same age.
- A finding from fewer than two videos is written as a "hint".

Any section whose title starts with `OWNER` is kept word for word across rewrites, so you can write standing decisions into the playbook yourself.

## Quality and cost

The learner, the topic refill and the trend scout all run on `llm.models.learn`, the strongest model, which defaults to the same model as `write`. There is no cheaper fallback.

A budget never makes a daily task use a cheaper model, and never stops it: for these tasks a budget only raises an alert (`problem`). Story jobs keep their existing behaviour (they wait for the next day). A trends run that hits its search cap fails at once instead of retrying. Task costs count toward the channel's and the install's daily budget, in the `costs` table with `channel` and `task_id`.

## Where the results live

Workers cannot write `channels/`: it is mounted read-only and may be on another machine. So the learned documents are stored in Postgres, one row per version in `channel_docs`, with the newest version used:

| Document | Written by | Read by |
|---|---|---|
| `playbook.md` | learn (rewritten) | writer, reviewer, outline and serial director prompts as `{playbook}`; trends; topics_refill |
| `failed-directions.md` | learn (append-only) | learn, topics_refill |
| `kit-notes.md` | learn | you. These are suggestions for the creative kit (look, cast, rules). The learner never edits the kit itself. |
| `trends.md` | trends | topics_refill |

```bash
./studio.sh learn show space                     # all documents, unused topics, recent tasks
./studio.sh learn show space --doc playbook
./studio.sh learn export space                   # copies into channels/space/learning/
./studio.sh learn run space --task learn         # run one now (or --task all)
```

Topics the studio adds go to `channel_topics`, and your own stay in `topics.txt`. Stories start from this order:
1. Topics `trends` promoted.
2. `topics.txt`, in file order.
3. Topics the refill added, oldest first.

## The playbook in prompts

Prompt files can use `{playbook}`, which is empty while the channel has none. A prompt file without the placeholder gets the playbook added as a closing section, "What this channel has learned from its own numbers", so channels made before the learning loop use it too. The playbook is filled in last, so its text never expands another `{placeholder}`.

## Metrics sources

| `metrics.provider` | Numbers from |
|---|---|
| `auto` (default) | The publisher, when it can read numbers back, for the posts it published itself. Postiz can ([providers/postiz.md](providers/postiz.md#numbers-metrics)). With `PUBLISH_PROVIDER=none` there are no numbers, so no metrics tasks run and `learn` skips. |
| `fake` | Made-up, repeatable numbers (`metrics.fake.by_story` can set them per story), for tests and demos. |
| `none` | Off. |

A publisher reads numbers by implementing `fetch_metrics(PublishedPost) -> list[Metrics]` (see `studio/contracts.py`). Each `Metrics` is one platform's numbers at one moment:
- views, likes, comments, shares and saves;
- average watch time and retention, when the platform gives them;
- follower change, a public URL, and the raw provider numbers.

Any number may be `None`.
