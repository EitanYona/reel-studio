-- Dashboard login (docs/dashboard.md#on-your-own-domain): the people who may open the dashboard on its
-- public address, and their signed-in sessions. localhost stays open without a login.
create table if not exists dashboard_users (
  email         text primary key,                    -- lower case
  password_hash text not null,                       -- scrypt$n$r$p$salt$hash (studio/dashboard/auth.py)
  created_at    timestamptz not null default now(),
  last_login_at timestamptz
);

create table if not exists dashboard_sessions (
  token_hash  text primary key,                      -- sha256 of the cookie value; the value is never stored
  email       text not null references dashboard_users (email) on delete cascade,
  created_at  timestamptz not null default now(),
  expires_at  timestamptz not null
);
create index if not exists dashboard_sessions_expires on dashboard_sessions (expires_at);
