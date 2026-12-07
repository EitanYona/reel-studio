"""Claude Code installs the moment setup starts (server.App.install_claude_early), and the steps that
would install it join that install instead of starting a second one."""
from studio.onboard import actions, server


def fake_install(monkeypatch, calls, ok=True):
    def install_deps(*what):
        def run(note):                     # counts installs that ran, not commands built
            calls.append(what)
            return {"ok": ok, "installed": list(what)}
        return actions.Spec(func=run)
    monkeypatch.setattr(server.actions, "install_deps", install_deps)


def test_claude_code_installs_as_soon_as_setup_starts(monkeypatch):
    monkeypatch.setattr(server.shutil, "which", lambda name: None)
    calls = []
    fake_install(monkeypatch, calls)
    app = server.App(0, fake_mode=False)
    app.install_claude_early()
    app.claude_job.thread.join(5)
    assert calls == [("claude",)]
    jid = app.start("install_claude", {})
    assert app.jobs[jid] is app.claude_job and calls == [("claude",)]       # the same install, not a second


def test_a_failed_early_install_is_tried_again(monkeypatch):
    monkeypatch.setattr(server.shutil, "which", lambda name: None)
    calls = []
    fake_install(monkeypatch, calls, ok=False)
    app = server.App(0, fake_mode=False)
    app.install_claude_early()
    app.claude_job.thread.join(5)
    jid = app.start("install_claude", {})
    app.jobs[jid].thread.join(5)
    assert app.jobs[jid] is not app.claude_job and len(calls) == 2


def test_the_welcome_screen_install_waits_for_it(monkeypatch):
    monkeypatch.setattr(server.shutil, "which", lambda name: None)
    calls = []
    fake_install(monkeypatch, calls)
    app = server.App(0, fake_mode=False)
    app.install_claude_early()
    jid = app.start("install_deps", {})
    assert app.claude_job in app.jobs[jid].after


def test_no_early_install_when_claude_is_there(monkeypatch):
    monkeypatch.setattr(server.shutil, "which", lambda name: "/usr/local/bin/claude")
    app = server.App(0, fake_mode=False)
    app.install_claude_early()
    assert app.claude_job is None


def test_no_early_install_in_the_fake_setup(monkeypatch):
    monkeypatch.setattr(server.shutil, "which", lambda name: None)
    app = server.App(0, fake_mode=True)
    app.install_claude_early()
    assert app.claude_job is None
