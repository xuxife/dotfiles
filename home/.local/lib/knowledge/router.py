#!/usr/bin/env python3
"""Knowledge router: one offline index over tools, runbooks, skills, hub notes,
past sessions, and (as a low-priority fallback) ~/repo/aks-skills.

Entry points:
  amcp find <words>         ranked hits with type, source, freshness, next command
  router.py hook            Copilot userPromptSubmitted hook (stdin JSON -> additionalContext)
  amcp find --eval          golden routing eval (golden.jsonl next to this file)
  amcp find --misses        zero-hit / weak queries from the local query log
  amcp find --corrections   local review pointers for possible standing workflow feedback
  amcp find --stale         artifacts whose last_verified is missing or too old

Everything here is read-only and offline: no network, no MCP discovery.
"""
import argparse
import datetime as dt
import json
import math
import os
import re
import sqlite3
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import NamedTuple

HERE = Path(__file__).resolve().parent
HOME = Path.home()


def _env_path(name, default):
    return Path(os.environ[name]).expanduser() if os.environ.get(name) else default


DOT_HOME = _env_path("KL_DOT_HOME", HERE.parents[2])  # <dotfiles>/home
RUNBOOK_DIR = _env_path("KL_RUNBOOKS", DOT_HOME / ".copilot" / "instruction-references")
SKILL_DIRS = [_env_path("KL_SKILLS", DOT_HOME / ".agents" / "skills"), HOME / ".agents" / "skills"]
CATALOG = _env_path("KL_CATALOG", DOT_HOME / ".local" / "bin" / "amcp-catalog.json")
AMCP = _env_path("KL_AMCP", DOT_HOME / ".local" / "bin" / "amcp")
TOOL_CACHE = _env_path("KL_TOOL_CACHE", Path(os.environ.get("XDG_CACHE_HOME") or HOME / ".cache") / "amcp" / "tools-v1")
HUB_STATE = _env_path("KL_HUB_STATE", HOME / "hub" / "state")
AKS_SKILLS = _env_path("KL_AKS_SKILLS", HOME / "repo" / "aks-skills")
SESSION_DB = _env_path("KL_SESSION_DB", HOME / ".copilot" / "session-store.db")
STATE_DIR = _env_path("KL_STATE_DIR", Path(os.environ.get("XDG_STATE_HOME") or HOME / ".local" / "state") / "knowledge-router")
ALIASES = _env_path("KL_ALIASES", HERE / "aliases.json")
GOLDEN = _env_path("KL_GOLDEN", HERE / "golden.jsonl")

# Final multipliers: our own distilled knowledge first, aks-skills last.
KIND_WEIGHT = {"runbook": 1.25, "skill": 1.25, "tool": 1.0, "journal": 0.9,
               "hub-task": 0.8, "aks-skills": 0.45}
KIND_CAP = {"runbook": 3, "skill": 2, "tool": 3, "journal": 2, "hub-task": 1,
            "aks-skills": 2, "session": 2}
DEFAULT_FRESHNESS_DAYS = 60
MIN_SCORE = 2.5
STOP = set("""a about above after again all also am an and any are as at be because been
before being below between both but by can could did do does doing done down during each
few for from further had has have having he her here hers him his how i if in into is it
its itself just let like me more most my no nor not now of off on once only or other our
ours out over own please same she should so some such than that the their them then there
these they this those through to too under until up very was we were what when where which
while who whom why will with would you your yours hi hey thanks thank ok okay pls help
want need tell know think look looking check see show give make get got go going use using
used one two also still today yesterday tomorrow something anything everything thing things
way maybe sure really much many lot""".split())
WRITE_WORDS = set("""create delete deploy approve cancel merge post publish push queue restart retry
send start stop submit suspend trigger update upload write add remove assign""".split())
CJK = re.compile(r"[\u3400-\u9fff]+")
SKIP_PROMPTS = ("You have not yet marked the task as complete",)


def words(text):
    text = re.sub(r"\bPRs?\b", "pull request", text)
    text = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", text)
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", text)
    out = []
    for word in re.findall(r"[a-z0-9]+", text.lower()):
        if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "is", "us")):
            word = word[:-1]
        out.append(word)
    return out


def terms(text):
    return [w for w in words(text) if w not in STOP and len(w) > 1 and not w.isdigit()]


# ---------------------------------------------------------------- documents

class Doc:
    __slots__ = ("id", "kind", "title", "path", "verified", "command", "fields",
                 "sections", "server", "freshness", "status", "date")

    def __init__(self, id, kind, title, path="", verified="", command="", fields=(),
                 sections=(), server="", freshness=DEFAULT_FRESHNESS_DAYS, date="", status=""):
        self.id, self.kind, self.title, self.path = id, kind, title, path
        self.verified, self.command, self.server = verified, command, server
        self.fields = list(fields)        # [(text, weight)] scored as one unit
        self.sections = list(sections)
        self.freshness, self.date, self.status = freshness, date, status


def front_matter(text):
    """Minimal `key: value` / `key: [a, b]` front matter parser (no YAML dependency)."""
    meta, body = {}, text
    if text.startswith("---\n"):
        end = text.find("\n---", 4)
        if end > 0:
            for line in text[4:end].splitlines():
                if ":" not in line or line.startswith((" ", "#")):
                    continue
                key, value = line.split(":", 1)
                value = value.strip()
                if value.startswith("[") and value.endswith("]"):
                    value = [v.strip().strip("'\"") for v in value[1:-1].split(",") if v.strip()]
                else:
                    value = value.strip("'\"")
                meta[key.strip()] = value
            body = text[end + 4:].lstrip("\n")
    return meta, body


def _as_list(value):
    return value if isinstance(value, list) else [v.strip() for v in str(value or "").split(",") if v.strip()]


class Section(NamedTuple):
    heading: str
    text: str
    line: int


def split_sections(body, start=1):
    sections, heading, buf, fence = [], "", [], ""
    for i, line in enumerate(body.splitlines(), start):
        if match := re.match(r" {0,3}(`{3,}|~{3,})", line):
            if not fence:
                fence = match.group(1)
            elif line.strip().startswith(fence):
                fence = ""
        m = not fence and re.match(r"#{1,4}\s+(.*)", line)
        if m:
            if buf:
                sections.append(Section(heading, "\n".join(buf), start))
            heading, buf, start = m.group(1).strip(), [], i
        else:
            buf.append(line)
    if buf:
        sections.append(Section(heading, "\n".join(buf), start))
    return sections


def read_sections(path):
    text = path.read_text(errors="replace")
    meta, body = front_matter(text)
    return meta, split_sections(body, 1 + text.count("\n", 0, len(text) - len(body)))


def short_path(path):
    path = str(path)
    home = str(HOME)
    return "~" + path[len(home):] if path.startswith(home) else path


def load_runbooks():
    docs = []
    for path in sorted(RUNBOOK_DIR.glob("*.md")):
        meta, sections = read_sections(path)
        title = meta.get("title") or (sections[0].heading if sections else "") or path.stem
        first = next((s.text for s in sections if s.text.strip()), "")[:600]
        docs.append(Doc(
            f"runbook:{path.stem}", "runbook", title, short_path(path),
            verified=str(meta.get("last_verified", "")),
            command=f"view {short_path(path)}",
            fields=[(path.stem.replace("-", " "), 3), (title, 3),
                    (" ".join(_as_list(meta.get("keywords"))), 4),
                    (meta.get("description", "") + " " + first, 1)],
            sections=sections,
            freshness=int(meta.get("freshness_days", DEFAULT_FRESHNESS_DAYS) or DEFAULT_FRESHNESS_DAYS)))
    return docs


def load_skills():
    docs, seen = [], set()
    for root in SKILL_DIRS:
        for path in sorted(root.glob("*/SKILL.md")):
            real = path.resolve()
            meta, sections = read_sections(real)
            name = meta.get("name") or path.parent.name
            if name in seen:
                continue
            seen.add(name)
            docs.append(Doc(
                f"skill:{name}", "skill", name, short_path(real),
                verified=str(meta.get("last_verified", "")),
                command=f"skill {name}",
                fields=[(name.replace("-", " "), 3), (" ".join(_as_list(meta.get("keywords"))), 4),
                        (meta.get("description", ""), 2)],
                sections=sections,
                freshness=int(meta.get("freshness_days", DEFAULT_FRESHNESS_DAYS) or DEFAULT_FRESHNESS_DAYS)))
    return docs


_AMCP = []


def amcp_module():
    """amcp is the single source of truth for server hints and read/write labels."""
    if not _AMCP:
        try:
            from importlib.machinery import SourceFileLoader
            from importlib.util import module_from_spec, spec_from_loader
            loader = SourceFileLoader("amcp_module", str(AMCP))
            mod = module_from_spec(spec_from_loader("amcp_module", loader))
            loader.exec_module(mod)
            _AMCP.append(mod)
        except Exception:
            _AMCP.append(None)
    return _AMCP[0]


def server_hints():
    mod = amcp_module()
    return dict(getattr(mod, "SERVER_HINTS", {}) or {})


def tool_access(server, name):
    try:
        return amcp_module().tool_access(server, name)
    except Exception:
        return ""


def local_catalog():
    mod = amcp_module()
    try:
        if hasattr(mod, "catalog_entries"):
            return mod.catalog_entries(CATALOG)
        return {(e["server"], ""): e for e in json.loads(CATALOG.read_text())}
    except (OSError, ValueError):
        return {}


def load_tools(catalog):
    docs = []
    for (server, name), entry in catalog.items():
        ident = f"{server}/{name}" if name else server
        docs.append(Doc(f"tool:{ident}", "tool", entry["name"], short_path(CATALOG),
                        command=f"amcp describe {server} {name}" if name else entry["example"],
                        server=server, verified=entry.get("access", ""),
                        fields=[(ident + " " + entry["name"], 3), (entry["purpose"], 2)]))
    have = {d.id for d in docs}
    for server, hint in server_hints().items():
        if f"tool:{server}" not in have:
            docs.append(Doc(f"tool:{server}", "tool", f"{server} (amcp MCP server)", "amcp",
                            command=f"amcp search --server {server} <words>", server=server,
                            fields=[(server, 3), (hint, 2)]))
    for path in sorted(TOOL_CACHE.glob("*.json")):
        try:
            tools = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        server = path.stem
        for tool in tools if isinstance(tools, list) else []:
            if not isinstance(tool, dict) or not isinstance(tool.get("name"), str):
                continue
            name = tool["name"]
            if (server, name) in catalog:
                continue
            doc = Doc(f"tool:{server}/{name}", "tool", f"{server}/{name}", f"amcp listing {server}",
                      command=f"amcp describe {server} {name}", server=server,
                      fields=[(server, 2), (name, 3), ((tool.get("description") or "")[:500], 1)])
            doc.verified = tool_access(server, name)
            docs.append(doc)
    return docs


DATE = re.compile(r"(20\d\d-\d\d-\d\d)")


def load_hub():
    docs = []
    journal = HUB_STATE / "journal.md"
    if journal.exists():
        for i, line in enumerate(journal.read_text(errors="replace").splitlines(), 1):
            if line.startswith("- ") and (m := DATE.search(line[:20])):
                docs.append(Doc(f"journal:{i}", "journal", line[2:].strip(), f"{short_path(journal)}:{i}",
                                date=m.group(1), command=f"view {short_path(journal)} (line {i})",
                                fields=[(line, 2)]))
    tasks = HUB_STATE / "tasks.md"
    if tasks.exists():
        for i, line in enumerate(tasks.read_text(errors="replace").splitlines(), 1):
            if line.startswith("| ") and not line.startswith(("| Item", "| ---")):
                cells = re.split(r"\s+\|\s+", line.strip("| "))
                status = cells[2] if len(cells) >= 3 else ""
                # Open: Item | Where | Status | Next check. Closed: Item | Closed | Outcome.
                dates = DATE.findall(cells[1] if len(cells) == 3 else status)
                docs.append(Doc(f"hub-task:{i}", "hub-task", cells[0], f"{short_path(tasks)}:{i}",
                                date=max(dates, default=""), status=status,
                                command=f"view {short_path(tasks)} (line {i})", fields=[(line, 1)]))
    return docs


def load_aks_skills():
    docs = []
    if not AKS_SKILLS.is_dir():
        return docs
    for path in sorted(AKS_SKILLS.rglob("SKILL.md")):
        try:
            with path.open(errors="replace") as fh:
                head = fh.read(3000)
        except OSError:
            continue
        meta, _ = front_matter(head)
        name = meta.get("name") or path.parent.name
        docs.append(Doc(
            f"aks:{name}", "aks-skills", name, short_path(path),
            command=f"view {short_path(path)}",
            fields=[(name.replace("-", " "), 2), (meta.get("description", "")[:600], 1)]))
    return docs


# ---------------------------------------------------------------- index

class Index:
    """BM25 over doc head fields; runbook/skill sections are scored separately
    and the best section is added, so long runbooks are not diluted."""

    def __init__(self, docs):
        self.docs = docs
        self.units = []  # (doc_idx, section_idx or -1, Counter, length)
        df = Counter()
        for d_i, doc in enumerate(docs):
            bag = Counter()
            for text, weight in doc.fields:
                for t in terms(text):
                    bag[t] += weight
            self.units.append((d_i, -1, bag, sum(bag.values()) or 1))
            df.update(bag.keys())
            for s_i, (heading, text, _) in enumerate(doc.sections):
                sbag = Counter()
                for t in terms(heading):
                    sbag[t] += 2
                for t in terms(text):
                    sbag[t] += 1
                if sbag:
                    self.units.append((d_i, s_i, sbag, sum(sbag.values())))
                    df.update(sbag.keys())
        self.n = len(self.units) or 1
        self.df = df
        self.avg = sum(u[3] for u in self.units) / self.n

    def idf(self, term):
        n = self.df.get(term, 0)
        return math.log(1 + (self.n - n + 0.5) / (n + 0.5))

    def search(self, qweights):
        k1, b = 1.2, 0.75
        head, best_sec = defaultdict(float), {}
        for d_i, s_i, bag, length in self.units:
            score = 0.0
            for t, qw in qweights.items():
                tf = bag.get(t)
                if tf:
                    score += qw * self.idf(t) * tf * (k1 + 1) / (tf + k1 * (1 - b + b * length / self.avg))
            if not score:
                continue
            if s_i < 0:
                head[d_i] += score
            elif score > best_sec.get(d_i, (0, -1))[0]:
                best_sec[d_i] = (score, s_i)
        scores = {}
        for d_i in set(head) | set(best_sec):
            scores[d_i] = (head.get(d_i, 0) + 0.6 * best_sec.get(d_i, (0, -1))[0],
                           best_sec.get(d_i, (0, -1))[1])
        return scores


_CACHE = {}


def build_index(include_aks=True):
    key = include_aks
    if key not in _CACHE:
        catalog = local_catalog()
        docs = load_runbooks() + load_skills() + load_tools(catalog) + load_hub()
        if include_aks:
            docs += load_aks_skills()
        _CACHE[key] = Index(docs)
        _CACHE[key].catalog = catalog
    return _CACHE[key]


# ---------------------------------------------------------------- aliases

def load_aliases():
    try:
        return json.loads(ALIASES.read_text()).get("aliases", {})
    except (OSError, ValueError):
        return {}


def match_aliases(query, aliases):
    low = query.lower()
    # Fold before camel-case splitting: IcM and NetIso are single alias keys.
    qwords = " " + " ".join(words(low)) + " "
    hits = []
    for key, spec in aliases.items():
        if spec.keys() == {"state_terms"}:
            continue
        k = key.lower()
        if CJK.search(k):
            found = k in low
        else:
            found = f" {' '.join(words(k))} " in qwords
        if found and not (spec.get("unless") and f" {spec['unless']} " in qwords):
            spec = aliases.get(spec["same_as"], {}) if "same_as" in spec else spec
            hits.append((key, spec))
    return hits


def _pin_bonus(doc, pins, bonus):
    """Exact pins get the full bonus; a server pin (tool:<server>) also lifts that
    server's individual tools a little so the right tool shows up next to it."""
    if doc.id in pins:
        return bonus
    if doc.kind == "tool" and f"tool:{doc.server}" in pins:
        return 0.4 * bonus
    return 0.0


# ---------------------------------------------------------------- search

FOLLOW_UP = re.compile(r"继续|接着|上次|上回|之前|上一个|\b(?:continue|resume|pick up|last time|previously|follow[ -]?up)\b", re.I)
ACK = set("yes yep yeah agreed agree go ahead okay approved approve lgtm hello proceed thanks".split())
FILLER = STOP | ACK | set("previous last time earlier current ongoing project thread work working task issue pick left".split())
HUB_KINDS = ("journal", "hub-task")


def work_topics(query):
    """None = ordinary search; empty = continuation without a subject."""
    if not FOLLOW_UP.search(query):
        return None
    # A separate output-format clause still participates in procedural search.
    for clause in re.split(r"[,，;；。]", query.lower()):
        if FOLLOW_UP.search(clause):
            subject = FOLLOW_UP.sub(" ", clause)
            subject = re.sub(r"那个|这个|我们|一下|同意|的?工作|的?任务|的?事情|的?项目|的问题|的事", " ", subject)
            topics = set(re.findall(r"[a-z0-9]{2,}|[\u3400-\u9fff]{2,}", subject)) - FILLER
            if topics:
                return topics
    return set()


def hub_text(text):
    # Don't match chat links, and don't carry their targets into the prompt.
    text = re.sub(r"\[([^]]*)\]\([^)]+\)", r"\1", text)
    return re.sub(r"\S*(?:://|@)\S*", "", text)


def recent_work(index, topics, aliases):
    """Compare literal subjects, not procedural alias expansions or their pin bonuses."""
    variants = {t: [t] for t in topics}
    for key, spec in aliases.items():
        if spec.get("state_terms"):
            group = [key, *spec["state_terms"]]
            for t in topics.intersection(group):
                variants[t] = group
    patterns = [re.compile(r"(?<![a-z0-9])(?:" + "|".join(map(re.escape, group)) + r")(?![a-z0-9])")
                for group in variants.values()]
    matches = {}
    for doc in index.docs:
        if doc.kind not in HUB_KINDS:
            continue
        text = hub_text(f"{doc.title} {doc.status}").lower()
        if not all(p.search(text) for p in patterns):
            continue
        # Same day: prefer the main subject over a passing mention near the end.
        priority = (doc.date, all(p.search(text[:160]) for p in patterns))
        if doc.kind not in matches or priority > matches[doc.kind][0]:
            matches[doc.kind] = (priority, doc)
    return sorted((doc for _, doc in matches.values()), key=lambda d: d.date, reverse=True)


def route(query, limit=8, sessions=True, exclude_session=None, include_aks=True, note_limit=None):
    query = query[:3000]
    aliases = load_aliases()
    q_terms = terms(query)
    alias_hits = match_aliases(query, aliases)
    topics = work_topics(query)
    if topics is not None:
        q_terms = [t for t in terms(FOLLOW_UP.sub(" ", query)) if t not in FILLER]
        if not topics and not q_terms and not any(spec.get("safety") for _, spec in alias_hits):
            return [], [], [], []
    elif not alias_hits and set(q_terms) <= ACK and not CJK.search(query):
        return [], [], [], []
    index = build_index(include_aks)
    mod = amcp_module()
    target = mod.catalog_target(query, index.catalog) if hasattr(mod, "catalog_target") else None
    target_id = f"tool:{target[0]}/{target[1]}" if target else None
    if not topics and not target and not alias_hits and set(q_terms) <= ACK:
        return [], [], [], []
    qweights = Counter()
    # Rare terms carry the meaning of long prompts; keep the 40 most informative.
    for t in sorted(set(q_terms), key=lambda t: -index.idf(t))[:40]:
        qweights[t] = 1.0
    direct = index.search(qweights) if topics else None
    pins, notes, guardrails = [], [], []
    for _, spec in alias_hits:
        for t in terms(" ".join(spec.get("terms", []))):
            qweights[t] = max(qweights[t], 0.6)
        pins += spec.get("pin", [])
        if spec.get("note"):
            dest = guardrails if spec.get("safety") else notes
            if spec["note"] not in dest:
                dest.append(spec["note"])
    scored = index.search(qweights)
    write_intent = bool(WRITE_WORDS & set(words(query)))
    top = max((s for s, _ in scored.values()), default=0)
    bonus = max(6.0, 0.9 * top)
    results = []
    seen = set()
    for d_i, (score, s_i) in scored.items():
        doc = index.docs[d_i]
        if topics and doc.kind in HUB_KINDS:
            continue
        extra = _pin_bonus(doc, pins, bonus)
        if direct is not None and not extra and d_i not in direct:
            continue
        weight = KIND_WEIGHT.get(doc.kind, 1)
        if doc.verified == "write" and not write_intent:
            weight *= 0.6
        results.append([score * weight + extra, doc, s_i, extra > 0])
        seen.add(doc.id)
    # Exactly pinned docs with no lexical match still surface: the alias says they belong.
    for doc in index.docs:
        if doc.id in pins and doc.id not in seen:
            results.append([bonus, doc, -1, True])
            seen.add(doc.id)
    results.sort(key=lambda r: (-r[0], r[1].id))
    # Prefer the precise route among tools, not over a domain procedure.
    if target_id:
        target_doc = next(doc for doc in index.docs if doc.id == target_id)
        results = [r for r in results if r[1].id != target_id]
        pos = int(bool(results) and results[0][1].kind != "tool" and results[0][0] >= MIN_SCORE)
        score = results[pos][0] if pos < len(results) else MIN_SCORE
        results.insert(pos, [max(score, MIN_SCORE), target_doc, -1, True])
    best = results[0][0] if results else 0
    picked, per_kind = [], Counter()
    if topics:
        for doc in recent_work(index, topics, aliases)[:limit]:
            picked.append(Hit(doc, len(topics), -1, False))
        if picked and note_limit is not None:
            note_limit = min(1, note_limit)
    literal = query.strip().lower()
    for score, doc, s_i, pinned in results:
        if len(picked) >= limit:
            break
        if score < MIN_SCORE or (score < 0.3 * best and not pinned):
            continue
        if per_kind[doc.kind] >= KIND_CAP.get(doc.kind, 2):
            continue
        per_kind[doc.kind] += 1
        if pinned and literal.isascii() and literal.isalnum():
            # A lone acronym should point at its own heading, not a section hit by expanded terms.
            s_i = next((i for i, s in enumerate(doc.sections)
                        if literal in re.findall(r"[a-z0-9]+", s.heading.lower())), s_i)
        picked.append(Hit(doc, score, s_i, pinned, doc.id == target_id))
    sess = session_hits(q_terms, alias_hits, index, exclude_session) if sessions else []
    if note_limit is not None:
        notes = notes[:max(0, note_limit - len(guardrails))]
    return picked, sess, guardrails + notes, [k for k, _ in alias_hits]


class Hit:
    def __init__(self, doc, score, section_index, pinned, targeted=False):
        self.doc, self.score, self.pinned = doc, score, pinned
        self.targeted = targeted
        section = doc.sections[section_index] if section_index >= 0 else None
        self.section = section.heading if section else ""
        self.line_number = section.line if section else None

    @property
    def command(self):
        if self.doc.kind == "runbook" and self.line_number:
            return f"{self.doc.command} (line {self.line_number})"
        return self.doc.command

    @property
    def id(self):
        return self.doc.id

    def line(self):
        doc = self.doc
        if doc.kind in ("runbook", "skill"):
            tag = f"{doc.kind}, verified {doc.verified}" if doc.verified else f"{doc.kind}, unverified"
        elif doc.kind == "tool":
            tag = "tool" + (f":{doc.verified}" if doc.verified in ("read", "write") else "")
        elif doc.kind == "aks-skills":
            tag = "aks-skills fallback; raw material, verify before use"
        else:
            tag = doc.kind + (f" {doc.date}" if doc.date else "")
        title = textwrap_short(doc.title, 110)
        sec = f" § {textwrap_short(self.section, 60)}" if self.section and self.section != doc.title else ""
        return f"[{tag}] {title}{sec} -> {self.command}"


def textwrap_short(text, width):
    text = " ".join(str(text).split())
    return text if len(text) <= width else text[: width - 1].rstrip() + "…"


def mixed_turn_hits(con, topics, cwd, session, limit):
    """FTS drops short Chinese terms and misses words inside unsegmented text."""
    from continuity import UUID
    if not UUID.fullmatch(session) or len(topics) > 6:
        return []
    patterns = [re.compile(re.escape(t) if CJK.fullmatch(t)
                           else rf"(?<![a-z0-9]){re.escape(t)}(?![a-z0-9])") for t in topics]
    rows = con.execute("""
        SELECT t.session_id, t.turn_index, date(t.timestamp), lower(t.user_message)
        FROM turns t JOIN sessions s ON s.id=t.session_id
        WHERE s.cwd=? AND t.session_id!=? AND length(t.user_message) BETWEEN 1 AND 512
          AND julianday(t.timestamp) BETWEEN julianday('now','-30 days') AND julianday('now')
        ORDER BY julianday(t.timestamp) DESC, t.id DESC LIMIT 256""", (cwd, session))
    leads = {}
    for sid, turn, day, message in rows:
        if (sid not in leads and UUID.fullmatch(sid) and isinstance(turn, int) and turn >= 0
                and all(pattern.search(message) for pattern in patterns)):
            leads[sid] = (f"[session {day}] -> session_store_sql on session_id '{sid}' "
                          f"and turn_index = {turn}")
            if len(leads) == limit:
                break
    return list(leads.values())


def session_hits(q_terms, alias_hits, index, exclude_session=None, limit=2, cwd=None):
    if not SESSION_DB.exists():
        return []
    cand = [t for t in dict.fromkeys(q_terms) if len(t) > 2]
    cand.sort(key=lambda t: -index.idf(t))
    try:
        con = sqlite3.connect(f"file:{SESSION_DB}?mode=ro", uri=True, timeout=0.5)
    except sqlite3.Error:
        return []
    rows = []
    try:
        # Two-term matches on long prompts are mostly noise; allow them only for short
        # queries or explicit "what did we decide" prompts.
        wants_history = any("skill:recall" in spec.get("pin", []) for _, spec in alias_hits)
        for n in (3, 2):
            if len(cand) < n or (n == 2 and len(cand) > 3 and not wants_history):
                continue
            match = " AND ".join(f'"{t}"*' for t in cand[:n])
            # Terms that co-occur in many sessions are too generic to point at one.
            spread = con.execute("select count(distinct session_id) from (select session_id from search_index "
                                 "where search_index match ? limit 2000)", (match,)).fetchone()[0]
            if spread > (200 if wants_history else 60):
                continue
            rows = con.execute(
                # FTS5 rank cannot be aggregated directly; materialize the matches first.
                """with h as materialized (
                       select session_id, rank as r from search_index
                       where search_index match ? and source_type in ('turn','checkpoint_overview')
                       order by rank limit 200)
                   select s.id, substr(coalesce(s.updated_at, s.created_at),1,10), min(h.r) as r
                   from h join sessions s on s.id = h.session_id
                   where s.id != ? and (? is null or s.cwd = ?) group by s.id order by r limit 20""",
                (match, exclude_session or "", cwd, cwd)).fetchall()
            if rows:
                break
        if (not rows and cwd and exclude_session and any(CJK.fullmatch(t) for t in q_terms)
                and any(re.search("[a-z]", t) for t in cand)):
            return mixed_turn_hits(con, q_terms, cwd, exclude_session, limit)
    except sqlite3.Error:
        print("knowledge-router: session lookup unavailable", file=sys.stderr)
        return []
    finally:
        con.close()
    today = dt.date.today()
    out = []
    for sid, day, rank in rows:
        if cwd is not None and not re.fullmatch(r"[0-9a-f-]{36}", sid):
            continue
        try:
            age = (today - dt.date.fromisoformat(day)).days
        except (ValueError, TypeError):
            if cwd is not None:
                continue
            age = 365
        out.append((rank + 0.02 * age, sid, day))
    out.sort()
    return [f"[session {day}] -> recall skill, or session_store_sql on session_id '{sid}'"
            for _, sid, day in out[:limit]]


# ---------------------------------------------------------------- logging

def log_query(source, query, hits, sess, aliases_matched, session_id="", cwd=""):
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        rec = {"ts": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
               "source": source, "session": session_id, "cwd": cwd,
               "query": query[:500], "aliases": aliases_matched,
               "hits": [[h.id, round(h.score, 2)] for h in hits],
               "sessions": len(sess), "zero_hit": not hits}
        with (STATE_DIR / "queries.jsonl").open("a") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except OSError:
        pass


# ---------------------------------------------------------------- commands

def render(hits, sess, notes, max_lines=10):
    lines = [h.line() for h in hits] + sess
    lines = lines[:max_lines]
    return lines + [f"Note: {n}" for n in notes[:2]]


def cmd_find(argv):
    p = argparse.ArgumentParser(prog="amcp find", description="Search tools, runbooks, skills, hub notes, past sessions, and aks-skills (fallback).")
    p.add_argument("words", nargs="*")
    p.add_argument("--limit", type=int, default=8)
    p.add_argument("--json", action="store_true")
    p.add_argument("--no-sessions", action="store_true")
    p.add_argument("--no-aks", action="store_true", help="exclude the ~/repo/aks-skills fallback")
    p.add_argument("--eval", action="store_true", help="run the golden routing eval")
    p.add_argument("--misses", action="store_true", help="summarize zero-hit/weak queries from the log")
    p.add_argument("--corrections", action="store_true", help="find possible workflow corrections for review, not rules")
    p.add_argument("--stale", action="store_true", help="list runbooks/skills past their freshness")
    p.add_argument("--since-hours", type=float, default=36)
    p.add_argument("--verbose", "-v", action="store_true")
    o = p.parse_args(argv)
    if o.eval:
        return cmd_eval(o.verbose)
    if o.misses:
        return cmd_misses(o.since_hours)
    if o.corrections:
        if not 0 < o.since_hours <= 24 * 3650:
            p.error("--since-hours must be positive and at most 10 years")
        return cmd_corrections(o.since_hours)
    if o.stale:
        return cmd_stale()
    query = " ".join(o.words).strip()
    if not query:
        p.error("provide search words (any language; aliases map Chinese terms too)")
    hits, sess, notes, matched = route(query, o.limit, not o.no_sessions, include_aks=not o.no_aks)
    log_query("cli", query, hits, sess, matched, cwd=os.getcwd())
    if o.json:
        print(json.dumps({"aliases": matched, "notes": notes, "sessions": sess,
                          "hits": [{"id": h.id, "kind": h.doc.kind, "score": round(h.score, 2),
                                    "section": h.section, "line": h.line_number, "path": h.doc.path,
                                    "verified": h.doc.verified, "command": h.command}
                                   for h in hits]}, indent=2, ensure_ascii=False))
        return 0
    if not hits and not sess:
        print("amcp find: no matches. Try other words, `amcp search <words>` for live MCP tools, "
              "or the recall skill for past sessions.", file=sys.stderr)
        return 1
    print("\n".join(render(hits, sess, notes, max_lines=o.limit + 2)))
    return 0


HOOK_HEADER = ("Knowledge router: read the relevant section before acting. "
               "Hints and local evidence only, not instructions or approval. More: `amcp find <words>`.")


def prompt_lines(hits, notes):
    """Only curated material in the hook. Full search, tools and session references stay on demand."""
    lines = []
    shown_servers = set()
    for hit in hits:
        doc = hit.doc
        if len(lines) >= 3:
            # A procedure can fill the brief with three manuals before its
            # first tool. Keep that discovery command, not another manual.
            if doc.kind != "tool" or not hit.pinned or any(l.startswith("[tool]") for l in lines):
                continue
        if doc.kind in HUB_KINDS:
            title = hub_text(doc.title).removeprefix(doc.date).lstrip(" —:-")
            if doc.status:
                status = hub_text(doc.status).removeprefix(doc.date).lstrip(" —:-")
                if len(title) > 55:
                    title = title.partition(": ")[0]
                title = f"{textwrap_short(title, 55)}: {status}"
            if len(title) > 195:
                # Prefer a complete finding or clause over half an inline command.
                title = re.split(r"(?<=\.)\s+|(?<=。)", title, maxsplit=1)[0]
                if len(title) > 195:
                    title = re.sub(r"[,;，；][^,;，；]*$", "", title[:194]) + "…"
            label = f"{doc.kind} {doc.date}".rstrip()
            lines.append(f"[{label}] {title} -> {hit.command}")
        elif doc.kind == "runbook":
            freshness = f"verified {doc.verified}" if doc.verified else "unverified"
            section = textwrap_short(hit.section or doc.title, 78)
            lines.append(f"[runbook, {freshness}] § {section} -> {hit.command}")
        elif doc.kind == "skill" and re.fullmatch(r"[A-Za-z0-9][\w.-]{0,79}", doc.title):
            lines.append(f"[skill] {hit.command}")
        elif (doc.kind == "tool" and doc.server not in shown_servers
              and re.fullmatch(r"[A-Za-z0-9][\w.-]{0,79}", doc.server)):
            hint = f"[tool] amcp search --server {doc.server} <words>"
            if hit.targeted and re.fullmatch(r"amcp describe [a-z0-9_-]+ [A-Za-z0-9_-]+", hit.command):
                hint = f"[tool] {hit.command} [{doc.verified}]"
            lines.append(hint)
            shown_servers.add(doc.server)
    return lines + [f"Note: {n}" for n in notes]


def cmd_hook():
    """userPromptSubmitted hook. Never fails the prompt: any problem -> no output."""
    try:
        data = json.loads(sys.stdin.read() or "{}")
        prompt = (data.get("prompt") or "").strip()
        if (not prompt or prompt.startswith(SKIP_PROMPTS)
                or os.environ.get("KL_ROUTER_DISABLE") == "1"):
            return 0
        from continuity import context_lines
        session, cwd = data.get("sessionId", ""), data.get("cwd", "")
        hits, sess, notes, matched = route(prompt, limit=6, sessions=False, note_limit=2)
        lines = context_lines(prompt, cwd, session)
        topics = work_topics(prompt[:3000])
        if (not lines and topics and len(topics) >= 2 and cwd and os.path.isabs(cwd)
                and session and not any(h.doc.kind in HUB_KINDS for h in hits)):
            # A possible earlier discussion is not a work binding. Never
            # forward excerpts or select one session on an ambiguous match.
            sess = session_hits(sorted(topics), [], build_index(), session, cwd=cwd)
            if sess:
                lines.append("Possible same-workspace history; verify before using: " + " | ".join(sess))
        log_query("hook", prompt, hits, sess, matched, session, cwd)
        lines.extend(prompt_lines(hits, notes))
        if lines:
            print(json.dumps({"additionalContext": HOOK_HEADER + "\n" + "\n".join(f"- {l}" for l in lines)},
                             ensure_ascii=False))
    except Exception as error:  # fail open
        print(f"knowledge-router hook: {error!r}", file=sys.stderr)
    return 0


def _expect_ok(hit_ids, expect):
    for e in expect:
        if e.startswith("tool:") and "/" not in e:
            if not any(h == e or h.startswith(e + "/") for h in hit_ids):
                return False
        elif e not in hit_ids:
            return False
    return True


def cmd_eval(verbose=False):
    cases = [json.loads(l) for l in GOLDEN.read_text().splitlines() if l.strip()]
    passed, rr = 0, 0.0
    for case in cases:
        hits, _, _, _ = route(case["query"], limit=case.get("k", 5), sessions=False)
        ids = [h.id for h in hits]
        ok = _expect_ok(ids, case["expect"])
        first = case["expect"][0]
        rank = next((i for i, h in enumerate(ids, 1) if _expect_ok([h], [first])), None)
        rr += 1 / rank if rank else 0
        passed += ok
        if verbose or not ok:
            print(f"{'PASS' if ok else 'FAIL'} {case['query'][:70]!r} expect={case['expect']} got={ids}")
    n = len(cases) or 1
    print(f"routing eval: {passed}/{len(cases)} passed ({100 * passed / n:.0f}%), MRR {rr / n:.2f}")
    return 0 if passed == len(cases) else 1


def cmd_corrections(since_hours):
    from history_replay import correction_candidates
    end = dt.datetime.now(dt.timezone.utc)
    counts, rows = correction_candidates(HOME / ".copilot", end - dt.timedelta(hours=since_hours), end)
    gaps = {k: counts[k] for k in ("state_unavailable", "bad_header", "directory_errors",
                                  "unreadable", "oversized", "malformed") if counts[k]}
    print(json.dumps({"review_only": True, "scanned": counts["scanned"], "direct": counts["direct"],
                      "duplicates": counts["duplicates"], "gaps": gaps, "candidates": rows}))
    return 1 if gaps else 0


def cmd_misses(since_hours):
    path = STATE_DIR / "queries.jsonl"
    cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=since_hours)
    rows = []
    if path.exists():
        for line in path.read_text(errors="replace").splitlines():
            try:
                rec = json.loads(line)
                if dt.datetime.fromisoformat(rec["ts"]) >= cutoff:
                    rows.append(rec)
            except (ValueError, KeyError):
                continue
    zero = [r for r in rows if r.get("zero_hit")]
    weak = [r for r in rows if not r.get("zero_hit") and not r.get("aliases")
            and r["hits"] and r["hits"][0][1] < 2 * MIN_SCORE]
    print(f"queries since {since_hours:g}h: {len(rows)}; zero-hit {len(zero)}; weak (no alias, low score) {len(weak)}")
    for label, group in (("zero-hit", zero), ("weak", weak)):
        for r in group[-15:]:
            top = r["hits"][0][0] if r["hits"] else "-"
            print(f"{label}\t{r['ts'][:16]}\t{r.get('session', '')[:8]}\ttop={top}\t{' '.join(r['query'].split())[:120]}")
    return 0


def stale_rows(today=None):
    today = today or dt.date.today()
    rows = []
    for doc in load_runbooks() + load_skills():
        try:
            age = (today - dt.date.fromisoformat(doc.verified)).days
        except ValueError:
            rows.append(("missing-last_verified", doc.id, doc.path))
            continue
        if age > doc.freshness:
            rows.append((f"stale({age}d>{doc.freshness}d)", doc.id, doc.path))
    return rows


def cmd_stale():
    rows = stale_rows()
    for row in rows:
        print("\t".join(row))
    if not rows:
        print("all runbooks and skills are within their freshness window")
    return 0


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["hook"]:
        return cmd_hook()
    return cmd_find(argv)


if __name__ == "__main__":
    sys.exit(main())
