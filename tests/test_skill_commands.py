"""The /onboard skill and AGENTS.md may only name `./studio.sh` commands that exist (`studio help --json`)."""
import io
import json
import re
from contextlib import redirect_stdout
from pathlib import Path

from studio import cli

ROOT = Path(__file__).resolve().parent.parent
DOCS = [ROOT / ".claude" / "skills" / "onboard" / "SKILL.md", ROOT / "AGENTS.md"]
CALL = re.compile(r"\./studio\.sh\s+([a-z][a-z-]*(?:\s+[a-z][a-z-]*)?)")


def _commands() -> set[str]:
    out = io.StringIO()
    with redirect_stdout(out):
        assert cli.main(["help", "--json"]) == 0
    data = json.loads(out.getvalue())
    return {c["command"] for c in data["commands"]}


def test_docs_only_name_real_commands():
    known = _commands()
    groups = {c.split()[0] for c in known if " " in c}      # "channel", "auth", ...
    missing = []
    for doc in DOCS:
        assert doc.is_file(), f"{doc} is missing"
        for words in CALL.findall(doc.read_text()):
            parts = words.split()
            # a group needs its subcommand ("channel create"); a plain command may be followed by
            # an argument ("preview my-channel")
            # (a nested group such as "notify telegram" counts when it has a real subcommand)
            two = " ".join(parts)
            ok = (two in known or any(k.startswith(two + " ") for k in known)) if parts[0] in groups \
                else parts[0] in known
            if not ok:
                missing.append(f"{doc.name}: ./studio.sh {words}")
    assert not missing, "unknown commands:\n" + "\n".join(missing)


def test_cli_doc_is_generated():
    out = io.StringIO()
    with redirect_stdout(out):
        assert cli.main(["help", "--markdown"]) == 0
    doc = ROOT / "docs" / "cli.md"
    assert doc.read_text() == out.getvalue(), "docs/cli.md is stale: run `studio help --markdown > docs/cli.md`"
