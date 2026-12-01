"""studio.sh routes each command the way `studio help --json` says it does."""
import re
from pathlib import Path

from studio import cli_help
from studio.cli import build_parser
from studio.cli_common import TRANSPORTS

ROOT = Path(__file__).resolve().parent.parent


def _lists() -> dict[str, set[str]]:
    text = (ROOT / "studio.sh").read_text()
    out = {}
    for var, name in (("PLAIN", "plain"), ("STACK_WRITE", "stack-write"), ("HOST", "host")):
        m = re.search(rf'^{var}="([^"]*)"$', text, re.MULTILINE)
        assert m, f"{var}= line missing in studio.sh"
        out[name] = {w.replace(":", " ") for w in m.group(1).split()}
    return out


def test_studio_sh_lists_match_the_transport_table():
    lists = _lists()
    for name, words in lists.items():
        assert words == {k for k, v in TRANSPORTS.items() if v == name}, name


def test_every_routed_word_is_a_real_command():
    commands = {c["command"] for c in cli_help.walk(build_parser())}
    groups = {c.split()[0] for c in commands}
    for words in _lists().values():
        for w in words:
            assert w in commands or w in groups, w


def test_help_markdown_is_docs_cli_md():
    doc = (ROOT / "docs" / "cli.md").read_text()
    assert doc == cli_help.markdown(cli_help.walk(build_parser())), \
        "docs/cli.md is stale: run `studio help --markdown > docs/cli.md`"
