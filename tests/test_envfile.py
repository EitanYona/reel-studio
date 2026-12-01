import os

import pytest

from studio import envfile


def test_parse_ignores_comments_and_unquotes():
    env = envfile.parse("# A=1\nB=2\n  export C='x y'\nD=\"q\"\nE=v # note\nbad line\nB=3\n")
    assert env == {"B": "3", "C": "x y", "D": "q", "E": "v"}


def test_set_keys_keeps_other_lines_and_mode(tmp_path):
    p = tmp_path / ".env"
    p.write_text("# top comment\nA=1\n\n# B=commented\nC=3\nA=dup\n")
    os.chmod(p, 0o644)
    changed = envfile.set_keys(p, {"A": "new", "B": "2"})
    assert sorted(changed) == ["A", "B"]
    assert p.read_text() == "# top comment\nA=new\n\n# B=commented\nC=3\nB=2\n"
    assert (p.stat().st_mode & 0o777) == 0o600


def test_set_keys_only_missing_and_idempotent(tmp_path):
    p = tmp_path / ".env"
    p.write_text("A=keep\nEMPTY=\n")
    assert envfile.set_keys(p, {"A": "x", "EMPTY": "filled", "N": "n"}, only_missing=True) == ["EMPTY", "N"]
    assert envfile.read(p) == {"A": "keep", "EMPTY": "filled", "N": "n"}
    before = p.read_text()
    assert envfile.set_keys(p, {"A": "keep"}) == []
    assert p.read_text() == before


def test_new_file_is_private(tmp_path):
    p = tmp_path / "sub" / ".env"
    envfile.set_keys(p, {"K": "v"})
    assert p.read_text() == "K=v\n" and (p.stat().st_mode & 0o777) == 0o600


def test_rejects_multiline_values_without_echoing_them(tmp_path):
    p = tmp_path / ".env"
    with pytest.raises(ValueError) as e:
        envfile.set_keys(p, {"K": "secret\nvalue"})
    assert "secret" not in str(e.value)
    assert not p.exists()
