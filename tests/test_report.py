from studio import claudehost, report

FAKE = {"signed_in": False, "installed": True, "detail": "claude did not answer in time", "fix": "run claude"}


def test_report_hides_secrets_in_logs(tmp_path, monkeypatch):
    monkeypatch.setattr(report, "ROOT", tmp_path)
    logs = tmp_path / ".setup-logs"
    logs.mkdir()
    planted = ["sk-ant-oat01-AbCdEf123456", "sk-proj-abcdefghijklmnopqrstu", "123456789:AAH" + "x" * 32,
               "ya29.a0AfH6SMBsecret", "GOCSPX-secretvalue", "postgres://studio:hunter2pass@db:5432/studio",
               "https://x/cb?code=4/0AbCsecret&state=s3cr3tstate", "Bearer abc.def.ghi",
               "CLAUDE_CODE_OAUTH_TOKEN=sometokenvalue", "EAAGm0PX4ZCpsBAMetaToken123456",
               "AKIAIOSFODNN7EXAMPLE", "sk_0123456789abcdef0123456789abcdef", "eyJhIjoiY2xvdWRmbGFyZXR1bm5lbCJ9",
               "ngrok " + "2abcDEF" * 7]
    (logs / "chat.log").write_text("\n".join(planted) + "\nnormal line stays\n")
    text = report.build(claude_check=lambda timeout: FAKE)
    for secret in ("AbCdEf123456", "abcdefghijklmnopqrstu", "x" * 32, "SMBsecret", "secretvalue", "hunter2pass",
                   "4/0AbCsecret", "s3cr3tstate", "abc.def.ghi", "sometokenvalue", "MetaToken123456",
                   "IOSFODNN7EXAMPLE", "0123456789abcdef0123", "Y2xvdWRmbGFyZXR1bm5lbCJ9", "2abcDEF" * 7):
        assert secret not in text, secret
    assert "normal line stays" in text
    assert "claude did not answer in time" in text


def test_report_runs_without_env_and_saves_a_file(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(report, "ROOT", tmp_path)
    monkeypatch.setattr(report, "LOG_DIR", tmp_path / ".setup-logs")
    monkeypatch.setattr(claudehost, "check", lambda timeout: FAKE)
    assert report.main([]) == 0
    files = list((tmp_path / ".setup-logs").glob("report-*.txt"))
    assert len(files) == 1 and ".env present: False" in files[0].read_text()


def test_setup_chat_log_is_written_and_redacted(tmp_path, monkeypatch):
    from studio.onboard import server
    monkeypatch.setenv("STUDIO_LOG_DIR", str(tmp_path))
    server.chat_log("FAILED install_deps: token sk-ant-oat01-SECRETSECRET")
    text = (tmp_path / "chat.log").read_text()
    assert "FAILED install_deps" in text and "SECRETSECRET" not in text
