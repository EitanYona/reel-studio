from studio.safe_env import safe_env


def test_safe_env_drops_secrets_keeps_claude(monkeypatch):
    for k in ("DATABASE_URL", "POSTGRES_PASSWORD", "S3_SECRET_ACCESS_KEY", "POSTIZ_API_KEY",
              "TELEGRAM_BOT_TOKEN", "SMTP_PASSWORD", "OPENAI_API_KEY", "PGPASSWORD"):
        monkeypatch.setenv(k, "x")
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "y")
    env = safe_env({"STUDIO_SLUG": "s"})
    assert not {"DATABASE_URL", "POSTGRES_PASSWORD", "S3_SECRET_ACCESS_KEY", "POSTIZ_API_KEY",
                "TELEGRAM_BOT_TOKEN", "SMTP_PASSWORD", "OPENAI_API_KEY", "PGPASSWORD"} & env.keys()
    assert env["CLAUDE_CODE_OAUTH_TOKEN"] == "y" and env["STUDIO_SLUG"] == "s"
