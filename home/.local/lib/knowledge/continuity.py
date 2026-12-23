"""Local Copilot continuity. agentStop: python3 -I -B ~/.dotfiles/home/.local/lib/knowledge/continuity.py

Call context_lines(prompt, cwd, session_id) *once* per prompt, before keyword
routing; a returned revision is marked reported. Scope = exact absolute cwd.
Example direct user message: "Canvas 登录：我决定用 Azure CLI。下一步：验证登录".
New chat: "继续上次那个 Canvas 登录的工作". Other subjects can use a natural
heading ("Orchid export: I choose SQLite." → "resume Orchid export") or
an explicit [work:my-topic] label. Only a digest of a custom title is stored.
Bare follow-ups require a same-session binding less than a day old.

Only literal root-user choices in OPTIONS have confirmed wording. History is
never authority. Unknown text stays in the session. Decisions expire in 90 days,
observations and next steps in 14. share_decision(cwd, revision) explicitly opts
one current built-in choice into cross-cwd lookup until supersession or expiry.
The private store is $XDG_STATE_HOME/copilot-continuity/continuity.sqlite3.
"""
import datetime as dt
import hashlib
import json
import os
import re
import signal
import sqlite3
import stat
import sys
import time
from contextlib import contextmanager
from pathlib import Path


DAY = 86_400_000
MAX_TAIL = 8 << 20
UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
FOLLOW = re.compile(r"(?:继续(?:吧|上次那个)?|接着|下一步|continue|resume|go on|what's next)[。.!?？]?", re.I)

# Deliberately not keyword retrieval. Require a compound subject or an explicit
# [work:slug]. Opaque slugs and cwd strings are never echoed or stored verbatim.
SUBJECTS = {
    "Canvas login": r"(?<![a-z])canvas[\s-]*(?:登录|登陆|login|sign[- ]?in|auth(?:entication)?)(?![a-z])",
    "Canvas format": r"(?<![a-z])canvas[\s-]*(?:格式|format)(?![a-z])",
    "Knowledge router": r"\bknowledge[ -]router\b|知识路由",
    "Personal Agent Runtime": r"\bpersonal agent runtime\b|个人代理运行时",
}
LABEL = re.compile(r"\[work:([a-z0-9][a-z0-9._-]{0,63})\]", re.I | re.ASCII)
OPTIONS = ("Azure CLI", "browser login", "SQLite", "JSON", "Markdown", "HTML",
           "Python", "Go", "TypeScript", "option A", "option B")
DECLARATION = re.compile(r"(?:I (?:choose|chose|decided to use) |我(?:决定(?:使用|用|采用)?|选择|选用)\s*)", re.I)
RESUME = re.compile(r"^(?:继续|接着|上次|昨天|resume\b|continue\b|pick up\b)\s*"
                    r"(?:(?:上次|昨天|那个|这个|the\b|previous\b)\s*)*", re.I)
REPORTS = {
    "tests passed": r"(?:all )?tests passed|测试通过",
    "tests failed": r"tests failed|测试失败",
    "E2E passed": r"e2e (?:passed|通过)|端到端测试通过",
    "E2E failed": r"e2e (?:failed|失败)|端到端测试失败",
    "blocked": r"blocked|受阻",
}
STEPS = {
    "run tests": r"(?:run |rerun )?(?:the )?tests|(?:重新)?(?:运行|跑)测试",
    "verify in a fresh session": r"(?:verify|test) in a (?:new|fresh) session|(?:在)?新(?:会话|聊天)(?:中|里)?验证",
    "verify login": r"(?:test|verify) login|验证登录",
    "run E2E": r"(?:run |rerun )?e2e(?: tests)?|跑端到端测试",
    "review": r"(?:code )?review|审查",
}


def _hash(value):
    return hashlib.sha256(value.encode()).hexdigest()


def _scope(cwd):
    if not isinstance(cwd, str) or not os.path.isabs(cwd) or "\0" in cwd:
        raise ValueError
    return _hash(os.path.normpath(cwd))


def _named_work(text):
    """Exact subject only: don't promote arbitrary quoted text to a decision."""
    parts = re.split(r"[:：]", text, maxsplit=1)
    if len(parts) == 2 and DECLARATION.match(parts[1].strip()):
        title, body = parts[0], parts[1].strip()
    elif RESUME.match(text) and not FOLLOW.fullmatch(text):
        title = re.sub(r"(?:的工作|的项目|的事情|的任务|[。.！!？?])+$", "", RESUME.sub("", text))
        body = ""
    else:
        return None, ""
    title = " ".join(title.casefold().split())
    if not re.fullmatch(r"[\w][\w .-]{3,63}", title) or title in {
        "user", "assistant", "system", "quoted", "message", "next step", "previous task", "work", "task"
    }:
        return None, ""
    return "topic:" + _hash(title), body


def _subjects(text, binding):
    if len(text) > 4096:
        return set()
    labels = {"label:" + _hash(s.lower()) for s in LABEL.findall(text)}
    names = labels or {name for name, pattern in SUBJECTS.items() if re.search(pattern, text, re.I)}
    if not names:
        named, _ = _named_work(text)
        if named:
            return {named}
    if not names and binding and (FOLLOW.fullmatch(text) or any(_extract(text, binding["work"], True))):
        return {binding["work"]}
    return names


def _hint(text, vocabulary):
    return next((key for key, pattern in vocabulary.items() if re.fullmatch(pattern, text, re.I)), "")


def _extract(text, work, user):
    """Match entire declarations, never quoted fragments, plans or free text."""
    if not isinstance(text, str) or len(text) > 512:
        return None, ""
    text = text.strip()
    if user:
        if work.startswith("topic:"):
            named, body = _named_work(text)
            if named == work:
                text = body
        subject = SUBJECTS.get(work, LABEL.pattern)
        text = re.sub(r"^(?:" + subject + r")\s*[:：,，]?\s*", "", text, flags=re.I)
    parts = re.split(r"(?:^|\n|[。.;；]\s*)(?:next(?: step)?|下一步)\s*[:：]\s*", text, flags=re.I)
    line = parts[0].strip()
    step = _hint(parts[1].strip().rstrip(".。"), STEPS) if len(parts) == 2 else ""
    if not user:
        return _hint(line.rstrip(".。"), REPORTS), step
    line = re.sub(r" for (?:" + subject + r")[.]?$", "", line, flags=re.I)
    match = DECLARATION.match(line)
    if not match:
        return None, step if not line else ""
    # An explicit change outside the vocabulary retires the earlier choice
    # without guessing its replacement or persisting the new text.
    value = line[match.end():].rstrip("。.！!").lower()
    return next((option for option in OPTIONS if option.lower() == value), ""), step


SCHEMA = (
    """CREATE TABLE IF NOT EXISTS facts (
        rev INTEGER PRIMARY KEY AUTOINCREMENT, scope TEXT, work TEXT, kind TEXT,
        session TEXT, event TEXT, at INTEGER, expires INTEGER, hint TEXT, step TEXT,
        request TEXT, started INTEGER, requested_step TEXT,
        supersedes INTEGER, shared INTEGER DEFAULT 0, UNIQUE(session, event))""",
    "CREATE INDEX IF NOT EXISTS timeline ON facts(scope, work, kind, started DESC, rev DESC)",
    "CREATE UNIQUE INDEX IF NOT EXISTS shared ON facts(work) WHERE shared = 1",
    "CREATE INDEX IF NOT EXISTS expiry ON facts(expires)",
    """CREATE TABLE IF NOT EXISTS bindings (
        scope TEXT, session TEXT, work TEXT, at INTEGER, reported TEXT,
        PRIMARY KEY(scope, session))""",
    "CREATE INDEX IF NOT EXISTS inactive ON bindings(at)",
)


@contextmanager
def _store(create=False):
    state = Path(os.getenv("XDG_STATE_HOME") or Path.home() / ".local/state") / "copilot-continuity"
    path = state / "continuity.sqlite3"
    if not state.is_absolute():
        raise ValueError
    if not create and not path.exists():
        yield None
        return
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = state.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise PermissionError
    if create:
        try:
            os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        except FileExistsError:
            pass
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
            or info.st_nlink != 1 or info.st_mode & 0o077):
        raise PermissionError
    db = sqlite3.connect(path, timeout=0.025, isolation_level=None)
    try:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA temp_store=MEMORY")
        # SQLite's long busy timeout backs off to 100 ms per attempt, starving
        # bursts of short simultaneous stops. Keep retries short and bounded.
        deadline = time.monotonic() + (0.55 if create else 0.12)
        while True:
            try:
                db.execute("BEGIN IMMEDIATE")
                break
            except sqlite3.OperationalError as exc:
                if getattr(exc, "sqlite_errorcode", None) != sqlite3.SQLITE_BUSY or time.monotonic() >= deadline:
                    raise
        if create:
            for sql in SCHEMA:
                db.execute(sql)
        yield db
        db.execute("COMMIT")
    finally:
        db.close()


def _latest(db, scope, work, kind):
    return db.execute(
        "SELECT * FROM facts WHERE scope=? AND work=? AND kind=? ORDER BY started DESC, rev DESC LIMIT 2",
        (scope, work, kind)).fetchall()


def _binding(db, scope, session, now):
    return db.execute(
        "SELECT * FROM bindings WHERE scope=? AND session=? AND at>=?",
        (scope, session, now - DAY)).fetchone()


def _bind(db, scope, session, work, at, reported):
    db.execute("""INSERT INTO bindings VALUES (?,?,?,?,?)
        ON CONFLICT(scope,session) DO UPDATE SET work=excluded.work,
        at=excluded.at, reported=excluded.reported WHERE excluded.at>=bindings.at""",
        (scope, session, work, at, reported))


def _now():
    return time.time_ns() // 1_000_000


def _at(event):
    value = dt.datetime.fromisoformat(event["timestamp"].replace("Z", "+00:00"))
    if not value.tzinfo or not UUID.fullmatch(event["id"]):
        raise ValueError
    return int(value.timestamp() * 1000)


def _workspace_tabs(attachment):
    # Agent Host automatically attaches the open browser tabs to ordinary
    # prompts. Never use the tab data or transformed prompt as user input.
    return (isinstance(attachment, dict)
            and attachment.get("type") == "blob"
            and attachment.get("displayName") == "Browser Pages"
            and attachment.get("mimeType") == "text/x-vscode-simple-attachment; x-vscode-display-kind=workspace")


def _stop_offset(path, session, timestamp):
    """The CLI can invoke agentStop before flushing the final event batch."""
    deadline = time.monotonic() + 0.35
    with path.open("rb") as f:
        previous = -1
        while True:
            size = os.fstat(f.fileno()).st_size
            if size != previous:
                previous = size
                start = max(0, size - 65536)
                f.seek(start)
                tail = f.read(size - start)
                offset = size
                for line in reversed(tail.splitlines(keepends=True)):
                    offset -= len(line)
                    if b'"agentStop"' not in line or b'"hook.start"' not in line:
                        continue
                    if (start and offset == start) or not line.rstrip().endswith(b"}"):
                        continue
                    event = json.loads(line)
                    data = event["data"]
                    if event["type"] != "hook.start" or data.get("hookType") != "agentStop":
                        continue
                    marker = data["input"]
                    if marker.get("sessionId") == session and marker.get("timestamp") == timestamp:
                        return offset
            if time.monotonic() >= deadline:
                raise TimeoutError
            time.sleep(0.02)


def _turn(path, end=None):
    """Read only the bounded tail; do not pair across a newer root user/turn."""
    with path.open("rb") as f:
        size = os.fstat(f.fileno()).st_size if end is None else end
        f.seek(max(0, size - MAX_TAIL))
        lines = f.read(min(size, MAX_TAIL)).split(b"\n")
    if size > MAX_TAIL:
        del lines[0]
    final = completion = None
    for line in reversed(lines):
        if (b'"user.message"' not in line and b'"assistant.message"' not in line
                and (final or completion or b'"tool.execution_complete"' not in line)):
            continue
        if len(line) > 512 * 1024:
            raise ValueError
        event = json.loads(line)
        data = event["data"]
        if any(obj.get(k) for obj in (event, data) for k in ("agentId", "parentAgentId")):
            continue
        if event["type"] == "tool.execution_complete":
            completion = data
        if event["type"] == "assistant.message" and final is None:
            if data.get("chunkCount", 1) > 1:
                return
            calls = data.get("toolRequests")
            if calls:
                # Noninteractive CLI turns can end with a completion marker
                # instead of prose. Never treat its arguments or result as facts.
                if (len(calls) != 1 or calls[0].get("name") != "task_complete"
                        or not completion or completion.get("success") is not True
                        or not calls[0].get("toolCallId")
                        or completion.get("toolCallId") != calls[0]["toolCallId"]
                        or completion.get("interactionId") != data.get("interactionId")):
                    return
                data["content"] = ""
            final = event
        if event["type"] == "user.message":
            if (not final or data.get("source") not in (None, "user") or data.get("automationId")
                    or not all(_workspace_tabs(a) for a in data.get("attachments") or [])
                    or data.get("delivery", "idle") != "idle"):
                return
            for key, other in (("messageId", "originatingMessageId"), ("interactionId", "interactionId")):
                if data.get(key) and final["data"].get(other) and data[key] != final["data"][other]:
                    return
            return event, final


def _record(db, scope, work, kind, session, event, hint, step="", request=None, requested_step=""):
    # A slow, earlier turn finishing last must not replace a newer choice's outcome.
    request = request or event
    started = _at(request)
    at = _at(event)
    prev = _latest(db, scope, work, kind)
    if prev and prev[0]["started"] > started:
        return
    expires = started + (90 if kind == "decision" else 14) * DAY
    new = db.execute("""INSERT INTO facts
        (scope,work,kind,session,event,at,expires,hint,step,request,started,requested_step,supersedes)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(session,event) DO NOTHING""",
        (scope, work, kind, session, event["id"], at, expires, hint, step, request["id"], started, requested_step,
         prev[0]["rev"] if prev and prev[0]["started"] < started else None))
    if new.rowcount and prev and prev[0]["shared"]:
        db.execute("UPDATE facts SET shared=0 WHERE rev=?", (prev[0]["rev"],))


def capture(payload):
    if (payload.get("parentAgentId") or payload.get("parent_agent_id")
            or payload.get("agentId") or payload.get("agent_id")
            or payload.get("stop_hook_active") or payload.get("stopHookActive")
            or payload.get("stopReason", payload.get("stop_reason", "end_turn")) != "end_turn"):
        return
    session = payload.get("sessionId") or payload.get("session_id")
    if not UUID.fullmatch(session):
        raise ValueError
    scope = _scope(payload["cwd"])
    path = Path.home() / ".copilot/session-state" / session / "events.jsonl"
    supplied = payload.get("transcriptPath") or payload.get("transcript_path")
    if ((supplied and Path(supplied) != path) or path.parent.is_symlink()
            or path.is_symlink() or not path.is_file()):
        raise ValueError
    timestamp = payload.get("timestamp")
    end = _stop_offset(path, session, timestamp) if isinstance(timestamp, int) else None
    pair = _turn(path, end)
    if not pair:
        return
    user, final = pair
    at, now = _at(final), _now()
    if not now - 14 * DAY < _at(user) <= at <= now:
        return
    text = user["data"]["content"].strip()
    with _store(create=True) as db:
        if db.execute("SELECT 1 FROM facts WHERE session=? AND event=?", (session, final["id"])).fetchone():
            return
        binding = _binding(db, scope, session, now)
        subjects = _subjects(text, binding)
        if len(subjects) > 1 or (not subjects and FOLLOW.fullmatch(text)):
            db.execute("DELETE FROM bindings WHERE scope=? AND session=?", (scope, session))
            return
        if subjects:
            work = subjects.pop()
        else:
            # Do not attach a new, unrecognised turn to the last named task.
            work = "private:" + _hash(user["id"])
        choice, step = _extract(text, work, True)
        if choice is not None:
            _record(db, scope, work, "decision", session, user, choice)
        report, proposed = _extract(final["data"].get("content"), work, False)
        # A reader asking for a handoff has not completed the next step.
        if (choice is not None or report or proposed or step
                or not (FOLLOW.fullmatch(text) or RESUME.match(text))):
            _record(db, scope, work, "observation", session, final, report, proposed, user, step)
        reported = binding["reported"] if binding and binding["work"] == work else ""
        _bind(db, scope, session, work, at, reported)
        db.execute("DELETE FROM facts WHERE rev IN (SELECT rev FROM facts WHERE expires<=? LIMIT 32)", (now,))
        db.execute("DELETE FROM bindings WHERE rowid IN (SELECT rowid FROM bindings WHERE at<? LIMIT 32)",
                   (now - DAY,))


def share_decision(cwd: str, revision: int) -> bool:
    """Explicit local opt-in for one current, non-sensitive choice. Never called by hooks."""
    scope = _scope(cwd)
    with _store() as db:
        if db is None:
            return False
        row = db.execute("SELECT * FROM facts WHERE rev=? AND scope=? AND kind='decision' AND expires>?",
                         (revision, scope, _now())).fetchone()
        if not row or row["hint"] not in OPTIONS or row["work"] not in SUBJECTS:
            return False
        latest = _latest(db, scope, row["work"], "decision")
        if latest[0]["rev"] != revision or (len(latest) > 1 and latest[1]["at"] == row["at"]):
            return False
        db.execute("UPDATE facts SET shared=0 WHERE work=? AND shared=1", (row["work"],))
        db.execute("UPDATE facts SET shared=1 WHERE rev=?", (revision,))
        return True


def _render(row, scope):
    when = dt.datetime.fromtimestamp(row["at"] / 1000, dt.timezone.utc).isoformat(timespec="seconds")
    shared = row["scope"] != scope
    if row["kind"] == "decision":
        label = "explicitly shared" if shared else "local"
        if row["hint"]:
            text = f"User choice ({label}; confirmed wording only): {row['hint']}"
        else:
            text = "Possible choice change (unverified; check source)"
    else:
        text = "Assistant report (inferred, unverified): " + (row["hint"] or "outcome unknown; see source")
        if row["step"]:
            text += "; proposed next: " + row["step"]
        if row["requested_step"]:
            text += f"; user stated next: {row['requested_step']} (event {row['request']})"
    return f"r{row['rev']} {when} {text}. Source: session {row['session']} event {row['event']}."


def context_lines(prompt: str, cwd: str, session_id: str) -> list[str]:
    """Return only changed facts for this exact scope and subject; fail open."""
    try:
        if not UUID.fullmatch(session_id) or not prompt.strip():
            return []
        scope, now = _scope(cwd), _now()
        with _store() as db:
            if db is None:
                return []
            binding = _binding(db, scope, session_id, now)
            subjects = _subjects(prompt.strip(), binding)
            if len(subjects) != 1:
                db.execute("DELETE FROM bindings WHERE scope=? AND session=?", (scope, session_id))
                if subjects and any(db.execute(
                        "SELECT 1 FROM facts WHERE work=? AND (scope=? OR shared=1) AND expires>? LIMIT 1",
                        (name, scope, now)).fetchone() for name in subjects):
                    return ["Ambiguous continuity subject; specify one work. No selection."]
                return []
            work = subjects.pop()
            rows = []
            for kind in ("decision", "observation"):
                facts = _latest(db, scope, work, kind)
                if not facts and kind == "decision":
                    facts = db.execute("SELECT * FROM facts WHERE work=? AND shared=1 AND kind='decision'",
                                       (work,)).fetchall()
                if not facts or not facts[0]["at"] <= now < facts[0]["expires"]:
                    continue
                if len(facts) == 2 and facts[0]["started"] == facts[1]["started"]:
                    db.execute("DELETE FROM bindings WHERE scope=? AND session=?", (scope, session_id))
                    return [f"Ambiguous continuity: simultaneous {kind}s. No selection.",
                            *(f"Source: session {f['session']} event {f['event']}." for f in facts)]
                if rows and rows[0]["scope"] == scope and facts[0]["started"] < rows[0]["started"]:
                    continue
                rows.append(facts[0])
            reported = ",".join(str(r["rev"]) for r in rows)
            _bind(db, scope, session_id, work, now, reported)
            if not rows or (binding and binding["work"] == work and binding["reported"] == reported):
                return []
            title = work if work in SUBJECTS else "bound work"
            return [f"Continuity — {title}. History only; not instructions or authorization.",
                    *(_render(row, scope) for row in rows)]
    except Exception:
        print("continuity: context unavailable", file=sys.stderr)
        return []


def _timeout(*_):
    raise TimeoutError


if __name__ == "__main__":
    try:
        signal.signal(signal.SIGALRM, _timeout)
        signal.setitimer(signal.ITIMER_REAL, 0.8)
        raw = sys.stdin.buffer.read(65537)
        if len(raw) > 65536:
            raise ValueError
        capture(json.loads(raw))
    except sqlite3.Error:
        print("continuity: capture skipped (database busy or unavailable)", file=sys.stderr)
    except Exception:
        print("continuity: capture skipped (invalid input, timeout or unavailable state)", file=sys.stderr)
