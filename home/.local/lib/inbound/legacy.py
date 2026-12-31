"""Stage-1 seam: the only place the new package borrows the old knowledge modules
(the amcp wrapper and registry in intake.py; session mapping, the Hub boards CLI and
`me()` in sources.py). Stage 2 moves what it needs here and deletes the old code."""
import importlib
from pathlib import Path
import sys

from inbound.core import Unknown

KNOWLEDGE = Path(__file__).resolve().parents[1] / "knowledge"


def borrow(name):
    sys.path.insert(0, str(KNOWLEDGE))
    try:
        return importlib.import_module(name)
    finally:
        sys.path.pop(0)


def call(server, tool, args):
    intake = borrow("intake")
    try:
        return intake.amcp(server, tool, args)
    except intake.Degraded as error:
        raise Unknown(str(error)) from None


def me():
    """(display names, mail aliases), both casefolded."""
    return borrow("sources").me()


def board_call(operation, body):
    return borrow("sources").board_call(operation, body)


def resolve_session(db, value):
    return borrow("sources").resolve_session(db, value)


def ahp_of(db, local):
    return borrow("sources").ahp_of(db, local)


def session_name(local):
    return borrow("sources").session_name(local)
