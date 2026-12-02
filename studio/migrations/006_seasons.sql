-- Season bibles (studio/bible.py): a series channel with series.bible makes one approved season at a
-- time. Its stories carry meta.season; the bibles live in channels/<slug>/seasons (read-only in the
-- stack). This table only remembers which one-time notices were sent. Add-only.
create table if not exists season_notices (
  channel   text not null,
  season    int not null,
  kind      text not null,                   -- finished | awaiting_approval
  sent_at   timestamptz not null default now(),
  primary key (channel, season, kind)
);
