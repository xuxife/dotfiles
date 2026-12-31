"""Who I am: display names (Teams author and @-tag match, mention search term) and mail aliases.
Read from <state>/me.json, else from the triage skill's channels.json so retiring the skill later
changes nothing; both files keep the same {"me": {"displayNames": [...], "aliases": [...]}} shape.
`inbound me --init` copies the second into the first and never overwrites."""
import json
import os
from pathlib import Path
import re

from inbound import store
from inbound.core import Unknown

REGISTRY = Path.home() / ".agents/skills/teams-channel-triage/scripts/channels.json"


def path():
    return store.state_dir() / "me.json"


def load():
    """(display names, mail aliases), casefolded; Unknown("me") when no file names me."""
    try:
        me = json.loads((path() if path().exists() else REGISTRY).read_text())["me"]
        names = {n.casefold() for n in me["displayNames"] if re.fullmatch(r"[a-zA-Z ]{2,64}", n)}
        aliases = {a.casefold() for a in me.get("aliases", [])}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        raise Unknown("me") from None
    if not names:
        raise Unknown("me")
    return names, aliases


def init():
    """Seed me.json from channels.json: (written, path). An existing file is left alone."""
    if path().exists():
        return False, path()
    me = json.loads(REGISTRY.read_text())["me"]
    path().parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with os.fdopen(os.open(path(), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as fh:
        json.dump({"me": {"displayNames": me["displayNames"], "aliases": me.get("aliases", [])}}, fh, indent=1)
    return True, path()
