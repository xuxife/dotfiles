"""Inbound contract: the event bus format and the adapter registry.

An adapter is a plain module in adapters/ with NAME, LANE (the rate-limit group:
teams, ado, icm, local), CADENCE (seconds between reads) and up to three functions:

    claim(text)           -> [ref]   refs a person pasted; a ref is a dict with "key" and "url"
    discover(ctx, cursor) -> Batch   a standing query: what is new for me
    read(ref, ctx)        -> Batch   one known subject, read to its current state

Optional LABEL (Chinese noun for cards and pushes) and SOURCE (card source, default LANE).
A read returns Batch(events, facts, cursor, ended) or raises Unknown(reason): an empty or
failed read is never "quiet". facts["title"] names a subject that has no title yet.
Adding an adapter is one file in adapters/ plus its name in sources.json.
"""
from dataclasses import dataclass, field
import datetime as dt
import html
import importlib.util
import json
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
KINDS = ("message", "mention", "request", "state", "due")
ATTENTION = ("direct", "normal", "noise")
ADAPTERS = {}
FEEDS = []


class Unknown(Exception):
    """A read that neither proves news nor its absence."""


@dataclass
class Event:
    id: str
    subject: str
    at: float
    actor: str
    mine: bool
    kind: str = "message"
    attention: str = "normal"
    text: str = ""
    links: list = field(default_factory=list)
    facts: dict = field(default_factory=dict)

    def __post_init__(self):
        if self.kind not in KINDS or self.attention not in ATTENTION:
            raise ValueError("event kind or attention")
        self.id, self.mine = str(self.id), bool(self.mine)
        if len(self.text) > 300:
            self.text = self.text[:299] + "…"


@dataclass
class Batch:
    events: list
    facts: dict = field(default_factory=dict)
    cursor: object = None
    ended: bool = False


@dataclass
class Ctx:
    names: set = field(default_factory=set)
    aliases: set = field(default_factory=set)
    cursor: object = None
    title: str = ""


def utc(seconds):
    return dt.datetime.fromtimestamp(seconds, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def epoch(value):
    return dt.datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()


def plain(text, limit=300):
    text = re.sub(r"<br\s*/?>|</p>|</li>|</div>", " ", text or "", flags=re.I)
    text = html.unescape(re.sub(r"<[^>]+>", "", text))
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


def matches(pattern, text):
    """Regex hits in prose without the punctuation that ends a sentence or a link."""
    for hit in re.finditer(pattern, text or "", re.I):
        yield hit[0].rstrip(".,;:!?)>]}'\"")


def register(module):
    for name in ("NAME", "LANE", "CADENCE"):
        if not hasattr(module, name):
            raise ValueError(f"adapter {getattr(module, 'NAME', module)} lacks {name}")
    ADAPTERS[module.NAME] = module
    return module


def load(config=HERE / "sources.json", folder=HERE / "adapters"):
    """Import every adapter named in sources.json; its "feeds" (adapters whose discover always runs) go to FEEDS."""
    settings = json.loads(Path(config).read_text())
    FEEDS[:] = settings.get("feeds", [])
    for name in settings["adapters"]:
        stem = name.replace("-", "_")
        full = f"inbound.adapters.{stem}"
        module = sys.modules.get(full)
        if module is None:
            spec = importlib.util.spec_from_file_location(full, Path(folder) / f"{stem}.py")
            module = sys.modules[full] = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
        register(module)
    return ADAPTERS


def adapters():
    return ADAPTERS or load()


def claims(text):
    """[(adapter name, ref)] for everything pasted in text, once per subject key."""
    found = {}
    for name, module in adapters().items():
        for ref in getattr(module, "claim", lambda _: [])(text):
            found.setdefault(ref["key"], (name, ref))
    return list(found.values())
