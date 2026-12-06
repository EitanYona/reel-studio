-- Every paid call in one table (docs/costs.md): the kind of spend, the stage or feature that made it,
-- the channel (also for calls that belong to no story: research, topic ideas, season bibles),
-- the cache split of the input tokens, and characters for text to speech.
alter table costs add column if not exists kind text not null default 'llm';    -- llm | agent | tts
alter table costs add column if not exists stage text;                          -- script, review, research, topics, ...
alter table costs add column if not exists channel text;
alter table costs add column if not exists cache_read_tokens int not null default 0;
alter table costs add column if not exists cache_write_tokens int not null default 0;
alter table costs add column if not exists units int not null default 0;        -- tts: characters sent
create index if not exists costs_day on costs (created_at);

-- CPU time the job's worker process and its children (ffmpeg, the claude CLI) used
alter table jobs add column if not exists cpu_seconds numeric(10, 2);
