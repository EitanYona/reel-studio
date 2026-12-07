"""The cost ledger: every paid call is one row in `costs` (docs/costs.md).

Pipeline stages record through StageContext.add_cost (the worker fills in the job, story, stage and
channel). Claude calls made outside the pipeline (topic ideas, research, season bibles, idea chat)
go through `recorded()`, which writes the same row with no story. Recording never fails the work:
a ledger that cannot be written is logged and skipped.

`kind`: llm (one structured call), agent (a Claude Code run with tools), tts (characters spoken).
Dollar budgets (pipeline.cost_today) count llm and agent rows paid by API key; rows of provider
claude-code ran on a subscription (their usd is an estimate, never limited) and carry `plan`, the
usage the CLI reported, which limits.plan_usage_percent acts on. tts rows are not limited.
"""
from __future__ import annotations

import inspect
import logging
from typing import Any

from psycopg.types.json import Jsonb

from studio.contracts import AgentResult, LLMResult, TTSUsage

log = logging.getLogger("studio.ledger")

BUDGET_KINDS = ("llm", "agent")


def kind_of(result: Any) -> str:
    if isinstance(result, TTSUsage):
        return "tts"
    if isinstance(result, AgentResult):
        return "agent"
    return "llm"


def insert(conn: Any, result: LLMResult | AgentResult | TTSUsage, *, provider: str, stage: str | None = None,
           channel: str | None = None, story_id: int | None = None, job_id: int | None = None) -> None:
    """One row in costs for this result."""
    if isinstance(result, TTSUsage):
        values = (job_id, story_id, result.provider or provider, result.model, 0, 0, result.usd, "tts", stage,
                  channel, 0, 0, int(result.characters))
    else:
        values = (job_id, story_id, provider, result.model, int(result.input_tokens or 0),
                  int(result.output_tokens or 0), result.usd, kind_of(result), stage, channel,
                  int(getattr(result, "cache_read_tokens", 0) or 0),
                  int(getattr(result, "cache_write_tokens", 0) or 0), 0)
    plan = getattr(result, "plan", None)
    conn.execute("insert into costs (job_id, story_id, provider, model, input_tokens, output_tokens, usd,"
                 " kind, stage, channel, cache_read_tokens, cache_write_tokens, units, plan)"
                 " values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                 values + (Jsonb(plan) if plan else None,))


def tts_usage(settings: dict[str, Any], characters: int) -> TTSUsage:
    """What `characters` of speech cost on the configured TTS provider (tts.prices_usd_per_1k_chars,
    keyed by provider; a provider with no price counts 0, like a self-hosted Kokoro)."""
    conf = settings.get("tts") or {}
    name = str(conf.get("provider") or "")
    model = str(((conf.get(name) or {}) if isinstance(conf.get(name), dict) else {}).get("model") or "")
    price = float((conf.get("prices_usd_per_1k_chars") or {}).get(name) or 0)
    return TTSUsage(provider=name, model=model, characters=int(characters),
                    usd=round(characters * price / 1000, 6))


class Recorded:
    """An LLM whose every result is written to the ledger as `stage` of `channel` (no story).
    Everything else is the wrapped LLM's own."""

    def __init__(self, llm: Any, settings: dict[str, Any], stage: str, channel: str | None = None):
        self._llm, self._settings, self._stage, self._channel = llm, settings, stage, channel
        if hasattr(llm, "research_json"):           # only when the wrapped LLM can search the web
            self.research_json = self._research_json

    def __getattr__(self, name: str) -> Any:
        return getattr(self._llm, name)

    def complete_json(self, **kw: Any) -> LLMResult:
        result = self._llm.complete_json(**kw)
        self._record(result)
        return result

    def _research_json(self, *, progress: Any = None, **kw: Any) -> LLMResult:
        fn = self._llm.research_json
        if progress is not None and "progress" in inspect.signature(fn).parameters:
            kw["progress"] = progress
        result = fn(**kw)
        self._record(result)
        return result

    def _record(self, result: Any) -> None:
        url = self._settings.get("database_url")
        if not url or not isinstance(result, (LLMResult, AgentResult)):
            return
        try:
            from studio import db
            with db.connect(self._settings, autocommit=True) as conn:
                insert(conn, result, provider=str((self._settings.get("llm") or {}).get("provider") or "llm"),
                       stage=self._stage, channel=self._channel)
        except Exception as exc:  # noqa: BLE001 - the ledger never fails the work
            log.warning("could not record the cost of %s: %s", self._stage, exc)


def recorded(llm: Any, settings: dict[str, Any], stage: str, channel: dict[str, Any] | str | None = None) -> Any:
    """`llm` wrapped so its calls land in the ledger (already wrapped: unchanged)."""
    if isinstance(llm, Recorded):
        return llm
    slug = channel.get("slug") if isinstance(channel, dict) else channel
    return Recorded(llm, settings, stage, slug)


# ---------- the report (./studio.sh budget report) ----------

def report(conn: Any, days: int = 7, channel: str | None = None, server_usd_per_day: float = 0.0) -> dict[str, Any]:
    """What the last `days` days cost, and what that comes to per finished video.

    all_in_per_video = everything spent in the window (every story, finished or not, previews, and
    the calls with no story: research, topic ideas, bibles) plus the server's cost for the window,
    divided by the videos finished in the window. `per_finished_video` is only the spend recorded on
    the finished videos themselves."""
    days = max(1, int(days))
    where = "c.created_at >= now() - make_interval(days => %s)"
    args: list[Any] = [days]
    if channel:
        where += " and coalesce(s.channel, c.channel) = %s"
        args.append(channel)
    base = f"from costs c left join stories s on s.id = c.story_id where {where}"
    by = [dict(r) for r in conn.execute(
        "select c.kind, coalesce(c.stage, '?') as stage, count(*) as calls, sum(c.usd) as usd,"
        " sum(c.input_tokens) as input_tokens, sum(c.cache_read_tokens) as cache_read_tokens,"
        " sum(c.cache_write_tokens) as cache_write_tokens, sum(c.output_tokens) as output_tokens,"
        f" sum(c.units) as characters {base} group by 1, 2 order by sum(c.usd) desc", args)]
    for r in by:
        r["usd"] = round(float(r["usd"] or 0), 4)
    total = round(sum(r["usd"] for r in by), 4)
    no_story = round(float(conn.execute(f"select coalesce(sum(c.usd), 0) as usd {base} and c.story_id is null",
                                        args).fetchone()["usd"]), 4)

    swhere = "s.updated_at >= now() - make_interval(days => %s)"      # a done story is last updated when it finishes
    sargs: list[Any] = [days]
    if channel:
        swhere += " and s.channel = %s"
        sargs.append(channel)
    done = [dict(r) for r in conn.execute(
        "select s.id, s.channel, s.format,"
        " (select coalesce(sum(usd), 0) from costs c where c.story_id = s.id) as usd,"
        " (select coalesce(sum(cpu_seconds), 0) from jobs j where j.story_id = s.id) as cpu_seconds"
        f" from stories s where s.status = 'done' and not coalesce((s.meta->>'preview')::boolean, false)"
        f" and {swhere}", sargs)]
    made = len(done)
    per = sorted(float(d["usd"]) for d in done)
    cpu = conn.execute(
        "select j.role, count(*) as jobs, sum(j.cpu_seconds) as cpu_seconds,"
        " sum(extract(epoch from (j.finished_at - j.locked_at))) as wall_seconds from jobs j"
        " join stories s on s.id = j.story_id where j.status = 'done' and j.finished_at >= now() - make_interval(days => %s)"
        + (" and s.channel = %s" if channel else "") + " group by 1 order by 1", sargs).fetchall()
    server = round(float(server_usd_per_day or 0) * days, 2)
    return {
        "days": days, "channel": channel, "total_usd": total, "no_story_usd": no_story, "server_usd": server,
        "videos_finished": made,
        "per_finished_video": {"mean": round(sum(per) / made, 4) if made else None,
                               "median": round(per[made // 2], 4) if made else None,
                               "max": round(per[-1], 4) if made else None},
        "all_in_per_video": round((total + server) / made, 4) if made else None,
        "by_stage": by,
        "compute": [{"role": r["role"], "jobs": r["jobs"],
                     "cpu_seconds": round(float(r["cpu_seconds"] or 0), 1),
                     "wall_seconds": round(float(r["wall_seconds"] or 0), 1)} for r in cpu],
    }

