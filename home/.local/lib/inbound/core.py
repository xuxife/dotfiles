"""Inbound contract: the event bus format and the adapter registry.

An adapter is a plain module in adapters/ with NAME, LANE (the rate-limit group:
teams, ado, icm, local), CADENCE (seconds between reads) and up to three functions:

    claim(text)           -> [ref]   refs a person pasted; a ref is a dict with "key" and "url"
    discover(ctx, cursor) -> Batch   a standing query: what is new for me
    read(ref, ctx)        -> Batch   one known subject, read to its current state

Optional LABEL (Chinese noun for cards and pushes) and SOURCE (card source, default LANE).
A read returns Batch(events, facts, cursor, ended, more) or raises Unknown(reason): an empty or
failed read is never "quiet". facts["title"] names a subject that has no title yet. A cursor may be
any JSON value. more=True asks for the next pass right away (a backfill that did not finish); a
feed that made progress before it failed raises Unknown(reason, partial=Batch) so the progress is kept.
Optional CARDS (a feed's new subjects become cards; default: only logged), SLICE (seconds of the
tick one pass of this feed may use; default all of it).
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
import time

HERE = Path(__file__).resolve().parent
KINDS = ("message", "mention", "request", "state", "due")
ATTENTION = ("direct", "normal", "noise")
ADAPTERS = {}
FEEDS = []
CADENCE = {}


class Unknown(Exception):
    """A read that neither proves news nor its absence; `partial` is the progress made before it failed."""

    def __init__(self, reason, partial=None):
        super().__init__(reason)
        self.partial = partial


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
    more: bool = False


@dataclass
class Ctx:
    names: set = field(default_factory=set)
    aliases: set = field(default_factory=set)
    cursor: object = None
    title: str = ""
    deadline: float = None
    now: float = 0  # the tick's clock (tests set it); 0 means the real one

    def clock(self):
        return self.now or time.time()

    def expired(self):
        return self.deadline is not None and time.monotonic() >= self.deadline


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
    """Import every adapter named in sources.json. "feeds" are the standing subscriptions: an adapter name,
    or {"adapter": name, "cadence": seconds} to override its CADENCE."""
    settings = json.loads(Path(config).read_text())
    feeds = [{"adapter": f} if isinstance(f, str) else f for f in settings.get("feeds", [])]
    FEEDS[:] = [f["adapter"] for f in feeds]
    CADENCE.clear()
    CADENCE.update({f["adapter"]: f["cadence"] for f in feeds if "cadence" in f})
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
