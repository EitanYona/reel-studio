-- Direct Connect (docs/providers/direct.md): the accounts we post to ourselves, which channel posts
-- where, sign-ins in progress, and one row per platform each post goes to. Tokens never live here:
-- accounts.token_ref points into the encrypted token store (studio/connect/store.py).

create table if not exists accounts (
  id            bigserial primary key,
  platform      text not null,                       -- youtube | facebook | instagram | tiktok
  remote_id     text not null,                       -- YouTube channel id, FB Page id, IG user id, TikTok open_id
  handle        text not null,                       -- @spacefacts, channel or Page name
  avatar_url    text,
  kind          text,                                -- channel | page | business | creator
  status        text not null default 'connected',   -- connected | expired | paused | disconnected
  scopes        text[] not null default '{}',
  token_ref     text not null,                       -- key into the token store, never the token
  expires_at    timestamptz,                         -- when the user must sign in again (null = no known end)
  connected_at  timestamptz not null default now(),
  last_error    text,                                -- the platform's words, verbatim
  unique (platform, remote_id)
);

create table if not exists channel_accounts (        -- which channel posts where ("Posts for")
  channel     text not null references channels(slug),
  account_id  bigint not null references accounts(id) on delete cascade,
  enabled     boolean not null default true,
  primary key (channel, account_id)
);
alter table channel_accounts add column if not exists since timestamptz not null default now();
    -- posts booked before this only go here when `account assign --include-booked` added them

create table if not exists oauth_pending (           -- one sign-in in progress
  state       text primary key,
  platform    text not null,
  channel     text,
  verifier    text not null,                         -- PKCE code_verifier; blanked once used
  created_at  timestamptz not null default now()
);
alter table oauth_pending add column if not exists status text not null default 'waiting';
    -- waiting | candidates (pick one: account pick) | done | failed
alter table oauth_pending add column if not exists redirect_uri text;
alter table oauth_pending add column if not exists reconnect_account bigint;   -- account reconnect <id>
alter table oauth_pending add column if not exists result jsonb not null default '{}';
    -- {candidates: [...]} | {account: id} | {kind, error, hint}; never a token
alter table oauth_pending add column if not exists updated_at timestamptz not null default now();

create table if not exists post_targets (            -- one row per platform a post goes to
  id          bigserial primary key,
  post_id     bigint not null references posts(id) on delete cascade,
  account_id  bigint not null references accounts(id) on delete cascade,
  platform    text not null,
  status      text not null default 'queued',
      -- queued | uploading | processing | ready (Instagram container waiting for its time)
      -- | scheduled (the platform publishes it itself at publish_at) | sent (handed over, result not seen)
      -- | live | waiting_account | failed | skipped
  remote_id   text,                                  -- video id / container or media id / publish_id
  url         text,                                  -- public link
  settings    jsonb not null default '{}',           -- per-platform options and upload progress
  error       text,                                  -- the platform's words, verbatim
  retryable   boolean,
  attempts    int not null default 0,
  run_after   timestamptz,                           -- the next step is due then
  posted_at   timestamptz,
  updated_at  timestamptz not null default now(),
  unique (post_id, account_id)
);
create index if not exists post_targets_account on post_targets (account_id, status);
create index if not exists post_targets_due on post_targets (run_after)
  where status in ('queued', 'uploading', 'processing', 'ready');
