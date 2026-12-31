"""ADO work item: Discussion comments, through wi-inbound's refresh and cache (its reader stays the
only code that talks to ADO for work items until stage 3)."""
import importlib.util
from pathlib import Path
import re
import subprocess
import time

from inbound.core import Batch, Event, Unknown, epoch, matches

NAME, LANE, CADENCE = "ado-wi", "ado", 1800
LABEL, SOURCE = "ADO 工作项", "ado"
URL = "https://msazure.visualstudio.com/CloudNativeCompute/_workitems/edit/"
HOOK = Path(__file__).resolve().parents[4] / ".copilot/hooks/wi-inbound.py"
LINK = r"https://[^\s<>()\[\]\"'`]*_workitems/edit/\d{6,}|\bwi:\d{6,}(?![A-Za-z0-9_+/=-])"


def claim(text):
    ids = dict.fromkeys(re.search(r"\d+$", hit)[0] for hit in matches(LINK, text))
    return [{"key": f"wi:{n}", "root": n, "url": URL + n} for n in ids]


def read(ref, ctx):
    spec = importlib.util.spec_from_file_location("wi_inbound", HOOK)
    hook = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(hook)
    try:
        hook.refresh(ref["root"])
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        raise Unknown("failed") from None
    cache = hook.read_json(hook.cache_path(ref["root"]), {})
    events = []
    for c in cache.get("comments", []):
        text, by = c.get("text", ""), c.get("by", "?")
        mentioned = any(f"@{n}" in text.casefold() for n in ctx.names)
        events.append(Event(id=int(c.get("id", 0)), subject=ref["key"], at=epoch(c["date"]) if c.get("date") else time.time(),
                            actor=by, mine=by.casefold() in ctx.names, kind="mention" if mentioned else "message",
                            attention="direct" if mentioned else "normal", text=text))
    events.sort(key=lambda e: int(e.id))
    return Batch(events, facts={"title": cache["title"]} if cache.get("title") else {})
