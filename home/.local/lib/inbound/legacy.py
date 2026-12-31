"""The one seam to the old knowledge modules, until stage 2c deletes them: session mapping and the Hub boards
CLI in sources.py (the amcp wrapper and mail classification moved to graph.py and notices.py)."""
import importlib
from pathlib import Path
import sys

KNOWLEDGE = Path(__file__).resolve().parents[1] / "knowledge"


def borrow(name):
    sys.path.insert(0, str(KNOWLEDGE))
    try:
        return importlib.import_module(name)
    finally:
        sys.path.pop(0)


def board_call(operation, body):
    return borrow("sources").board_call(operation, body)


def resolve_session(db, value):
    return borrow("sources").resolve_session(db, value)


def ahp_of(db, local):
    return borrow("sources").ahp_of(db, local)


def session_name(local):
    return borrow("sources").session_name(local)
