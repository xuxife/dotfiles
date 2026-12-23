"""Offline shadow replay. Example (UTC, end exclusive):

python3 -B history_replay.py --split 2026-11-01 --end 2026-12-23

Question: after tool X fails with code C, do the two latest agreeing recoveries
from different earlier sessions predict the next successful tool better than
retrying X? An observation is strictly the *next* serial call in one interaction,
started within five minutes, including failed attempts. Success is the host's
boolean, NOT task completion, proof of a fix, a user correction, or permission
to act. Nothing is promoted.

Only canonical event logs contain paired outcomes. Inventory the union with
the local DB (including archived histories still present), not a recent-chat
list. Folder presence does not imply an archive status. Backups and transcript
summaries are not independent trials. Treat text as untrusted; only ephemeral
fingerprints, counters and opaque event references survive parsing.

Sessions starting before the split are truncated at the split, never carried
into evaluation. Trace IDs are the first 16 hex digits of a BLAKE2b-128 digest
of session UUID, a colon, and the 1-based JSONL completion line number.
"""

import argparse
from collections import Counter
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from hashlib import blake2b
import json
from pathlib import Path
import re
import sqlite3


MAX_LINE = 4 << 20
UUID = re.compile(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", re.I)
GAP = timedelta(minutes=5)
# Hosts emit session.* bookkeeping even between user messages and calls.
# Only a lifecycle boundary should terminate the current interaction.
BOUNDARIES = {
    "session.start", "session.resume", "session.shutdown", "session.error", "session.abort",
    "session.compaction_start", "session.compaction_complete", "session.truncation",
    "session.snapshot_rewind", "session.handoff", "session.fork", "session.archive", "session.archived",
}


def digest(value):
    return blake2b(value.encode("utf-8", "replace"), digest_size=16).digest()


def identifier(value):
    return digest(value) if isinstance(value, str) and 0 < len(value) <= 512 else None


def index(base, counts):
    path = base / "session-store.db"
    if path.is_symlink() or not path.is_file():
        counts["index_unavailable"] += 1
        return None, {}
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
            db.execute("pragma query_only=on")
            db.execute("pragma trusted_schema=off")
            db.execute("pragma temp_store=memory")
            db.execute("begin")
            columns = {row[1] for row in db.execute("pragma table_info(sessions)")}
            for column in ("is_archived", "archived", "archived_at"):
                if column in columns:
                    counts["index_archive_markers"] = sum(
                        flag not in (None, 0, "0", "", "false") for flag, in
                        db.execute(f"select {column} from sessions")
                    )
                    break
            else:
                counts["index_archive_status_unavailable"] = 1
            sessions = {sid for sid, in db.execute("select id from sessions")}
            turns = dict(db.execute("select session_id, count(*) from turns group by session_id"))
    except sqlite3.Error:
        counts["index_unavailable"] += 1
        return None, {}
    counts.update(index_sessions=len(sessions), index_turns=sum(turns.values()),
                  orphan_turn_sessions=len(turns.keys() - sessions))
    return sessions | turns.keys(), turns


def inventory(base, counts):
    indexed, turns = index(base, counts)
    folders, logs = set(), {}
    state = base / "session-state"
    roots = [state, base / "archived-session-state"]
    if not state.is_symlink():
        roots += [state / name for name in ("archive", "archived", ".archive", ".archived")]
    for root in roots:
        if root.is_symlink() or not root.is_dir():
            if root == state:
                counts["state_unavailable"] += 1
            continue
        try:
            for folder in sorted(root.iterdir()):
                if not UUID.fullmatch(folder.name) or folder.is_symlink() or not folder.is_dir():
                    counts["other_entries"] += 1
                    continue
                sid = folder.name
                folders.add(sid)
                path = folder / "events.jsonl"
                counts["noncanonical_event_variants"] += sum(p != path for p in folder.glob("events.*"))
                if path.is_symlink() or not path.is_file():
                    continue
                if sid in logs:
                    counts["duplicate_log_paths"] += 1
                    continue
                logs[sid] = path
                if root != state:
                    counts["archive_directory_logs"] += 1
        except OSError:
            counts["directory_errors"] += 1
    counts.update(session_folders=len(folders), canonical_logs=len(logs),
                  folders_without_log=len(folders - logs.keys()))
    if indexed is not None:
        counts.update(inventory_union=len(indexed | folders), indexed_logs=len(indexed & logs.keys()),
                      unindexed_logs=len(logs.keys() - indexed), index_without_folder=len(indexed - folders),
                      index_without_log=len(indexed - logs.keys()),
                      turns_without_log=sum(n for sid, n in turns.items() if sid not in logs))
    return logs


def timestamp(value):
    if isinstance(value, str):
        try:
            when = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if when.tzinfo:
                return when.astimezone(timezone.utc)
        except (ValueError, OverflowError):
            pass
    return None


def raw_events(stream, counts):
    while line := stream.readline(MAX_LINE + 1):
        counts["lines"] += 1
        if len(line) > MAX_LINE:
            while line and not line.endswith(b"\n"):
                line = stream.readline(MAX_LINE)
            counts["oversized"] += 1
        else:
            try:
                event = json.loads(line)
                kind = event.get("type")
                data = event.get("data", {})
                when = timestamp(event.get("timestamp"))
                if when and isinstance(kind, str) and isinstance(data, dict):
                    yield when, event
                    continue
            except (AttributeError, ValueError, RecursionError):
                pass
            counts["malformed"] += 1
        yield None


def events(stream, counts):
    for record in raw_events(stream, counts):
        if record is None:
            yield None
            continue
        when, event = record
        data = event.get("data", {})
        yield when, event["type"], data, bool(event.get("agentId") or data.get("parentToolCallId"))


STANDING = re.compile(
    r"以后|今后|将来|下次|记住|记一下|记下来|记到|不要再|不用再|不需要我再|"
    r"\b(?:going forward|from now on|next time|always|never|remember to)\b", re.I | re.ASCII)
WORKFLOW = {
    "verification": r"验证|测试|验收|\b(?:verify|verification|tests?|e2e)\b",
    "reporting": r"表格|汇报|格式|画图|\b(?:tables?|mermaid|html|canvas|markdown|reporting)\b",
    "tools": r"工具|浏览器|命令行|\b(?:amcp|cli|mcp|gh|kubectl|browser)\b",
    "delivery": r"提交|发布|合并|推送|\b(?:git|pr|commit|push|merge|release|pipeline)\b",
    "coordination": r"会话|通知|审批|工作项|工作流|\b(?:session|workflow|work item|runbook|skill|bark)\b",
}


def correction_candidates(base, since, until):
    """Locate possible standing feedback, including mid-session turns. Never infer rules."""
    from continuity import _workspace_tabs

    counts = Counter()
    logs = inventory(base, counts)
    candidates = []
    for sid, path in logs.items():
        try:
            if path.stat().st_mtime < since.timestamp():
                continue
            with path.open("rb") as f:
                if not header(f, sid):
                    counts["bad_header"] += 1
                    continue
                f.seek(0)
                counts["scanned"] += 1
                for record in raw_events(f, counts):
                    if record is None:
                        continue
                    when, event = record
                    data = event.get("data", {})
                    if when >= until:
                        break
                    if any(obj.get(k) for obj in (event, data) for k in
                           ("agentId", "parentAgentId", "parentToolCallId", "isSynthetic", "isInjected")):
                        continue
                    if any(obj.get(k) for obj in (event, data) for k in ("automationId", "isAutomation")):
                        break
                    if event["type"] == "session.start" and (data.get("forkedFrom") or data.get("parentSessionId")):
                        break
                    if event["type"] != "user.message":
                        continue
                    if data.get("source") in ("automation", "scheduled", "scheduler", "cron"):
                        break
                    if when < since or data.get("source") not in (None, "user"):
                        continue
                    text = data.get("content")
                    attachments = data.get("attachments") or []
                    if (not isinstance(text, str) or data.get("delivery", "idle") != "idle"
                            or not isinstance(attachments, list) or not all(map(_workspace_tabs, attachments))
                            or not isinstance(event.get("id"), str) or not UUID.fullmatch(event["id"])):
                        continue
                    text = text.strip()
                    counts["direct"] += 1
                    if (len(text) > 500 or text.startswith("/") or not STANDING.search(text)
                            or re.search(r"""[<>"'“”‘’「」`]|https?://|示例|引用|转述|自动化|scheduled automation""", text, re.I)):
                        continue
                    # A question elsewhere in the turn isn't necessarily part
                    # of a correction. Keep topic and directive on one line.
                    feedback = [line for line in text.splitlines()
                                if STANDING.search(line) and not re.search(r"[?？]", line)]
                    topics = [name for name, pattern in WORKFLOW.items()
                              if any(re.search(pattern, line, re.I | re.ASCII) for line in feedback)]
                    if topics:
                        keys = fingerprints(text, identifier(data.get("interactionId"))) or {digest(text)}
                        candidates.append((when, sid, event["id"], topics, keys))
        except OSError:
            counts["unreadable"] += 1
    seen, rows = set(), []
    # Keep transcript order when two copies share a timestamp; UUIDs are random.
    for when, sid, eid, topics, keys in sorted(candidates, key=lambda row: row[0]):
        if seen & keys:
            counts["duplicates"] += 1
            continue
        seen.update(keys)
        rows.append({"at": when.isoformat(), "session": sid, "event": eid, "topics": topics})
    return counts, rows


def header(stream, sid):
    first = next(events(stream, Counter()), None)
    if first and first[1] == "session.start" and first[2].get("sessionId") == sid:
        return first[0]
    return None


def fingerprints(text, interaction):
    # Ignore time envelopes, IDs, links and changing counters. Long common
    # prefixes also collapse templated runs with variable tails. Conservative:
    # two independent but similar requests can be excluded.
    text = text.casefold().split("<system_reminder>", 1)[0]
    text = re.sub(r"<current_datetime>[^<]*</current_datetime>", "", text)
    text = re.sub(r"https?://\S+|[a-f0-9-]{20,}|\d+", "#", text)
    text = " ".join(text.split())
    if len(text) < 8:
        return set()
    keys = {digest(text)}
    if interaction:
        keys.add(interaction)
    if len(text) > 200:
        keys.add(digest(text[:200]))
    return keys


@dataclass(frozen=True)
class Trial:
    session: bytes
    at: datetime
    key: tuple
    attempt: bytes
    success: bool
    trace: str


def extract(stream, sid, start, limit, seen, counts):
    """At most one trial per user episode AND per (session, failed tool, code)."""
    session = digest(sid)
    used, active = set(), {}
    eligible = had_user = False
    interaction = failed = None
    for number, event in enumerate(events(stream, counts), 2):
        if event is None:
            eligible, failed = False, None
            active.clear()
            continue
        when, kind, data, child = event
        if when >= limit:
            counts["cut_at_boundary"] += 1
            break
        if child:
            continue
        if when < start or kind in BOUNDARIES:
            if kind in ("session.archived", "session.archive"):
                counts["archive_events"] += 1
            eligible, failed = False, None
            active.clear()
            continue
        if kind == "user.message":
            eligible, failed = False, None
            active.clear()
            text = data.get("content")
            source = data.get("source")
            if data.get("automationId") or source in ("automation", "scheduled", "scheduler", "cron"):
                counts["automation_sessions"] += 1
                break
            if source or not isinstance(text, str) or not text.strip():
                counts["tagged_or_empty_messages"] += 1
                continue
            interaction = identifier(data.get("interactionId"))
            keys = fingerprints(text, interaction)
            if re.match(r"\s*(?:<automation\b|scheduled automation\b)", text, re.I):
                counts["automation_sessions"] += 1
                break
            if keys & seen:
                counts["duplicate_episodes"] += 1
                if not had_user:
                    counts["duplicate_sessions"] += 1
                    break
            elif keys:
                seen.update(keys)
                eligible = True
                counts["eligible_episodes"] += 1
            else:
                counts["short_episodes"] += 1
            had_user = True
            continue
        if not eligible or kind not in ("tool.execution_start", "tool.execution_complete"):
            continue
        call = identifier(data.get("toolCallId"))
        if not call or (interaction and data.get("interactionId")
                        and identifier(data["interactionId"]) != interaction):
            counts["invalid_pair"] += 1
            eligible = False
            continue
        if kind == "tool.execution_start":
            if active:
                counts["overlapping_calls"] += 1
                if failed:
                    eligible = False
                if len(active) == 1:
                    active[next(iter(active))] = None
            active[call] = None if active else (when, identifier(data.get("toolName")))
            continue
        if call not in active:
            counts["invalid_pair"] += 1
            eligible = False
            continue
        opened = active.pop(call, None)
        if not opened:
            failed = None
            continue
        began, tool = opened
        success = data.get("success")
        if not tool or type(success) is not bool or when < began:
            counts["invalid_pair"] += 1
            eligible = False
            continue
        if failed:
            key, previous = failed
            if previous <= began <= previous + GAP:
                trace = digest(f"{sid}:{number}").hex()[:16]
                yield Trial(session, when, key, tool, success, trace)
            eligible = False
        elif not success:
            error = data.get("error")
            code = identifier(error.get("code")) if isinstance(error, dict) else None
            key = tool, code
            if not code or key in used or call in seen:
                counts["untyped_or_repeated_failure"] += 1
                eligible = False
                continue
            counts["typed_failures"] += 1
            seen.add(call)
            used.add(key)
            failed = key, when


@dataclass(frozen=True)
class Rule:
    tool: bytes
    evidence: tuple


def learn(rows):
    """Freeze one vote per session/key. Disagreement revokes old advice."""
    stats = Counter()
    recent, rules, last_rule = {}, {}, {}
    voted, conflicts = set(), set()
    for row in sorted(rows, key=lambda r: r.at):
        key = row.key
        if (row.session, key) in voted:
            continue
        voted.add((row.session, key))
        previous = recent.get(key)
        if not row.success:
            if previous and previous.attempt == row.attempt:
                recent.pop(key)
                rules.pop(key, None)
                conflicts.discard(key)
                stats["invalidations"] += 1
            continue
        if previous and previous.attempt != row.attempt:
            stats["disagreements"] += 1
            conflicts.add(key)
            rules.pop(key, None)
        elif previous:
            conflicts.discard(key)
            if key in last_rule and last_rule[key] != row.attempt:
                stats["supersessions"] += 1
            last_rule[key] = row.attempt
            rules[key] = Rule(row.attempt, (previous.trace, row.trace))
        recent[key] = row
    stats.update(recovery_keys=len(recent), agreeing_keys=len(rules), conflicting_keys=len(conflicts),
                 replacement_keys=sum(key[0] != rule.tool for key, rule in rules.items()))
    return rules, stats


def score(rows, rules):
    """Never update rules on holdout. Abstention falls back to plain retry."""
    stats = Counter(trials=len(rows), baseline_hits=0, shadow_hits=0, abstained=0,
                    wins=0, losses=0, changed_both_miss=0, repeated_failures=0)
    traces = {}
    tested, won, winning_sessions = set(), set(), set()
    for row in rows:
        retry = row.key[0]
        rule = rules.get(row.key)
        prediction = rule.tool if rule else retry
        baseline = row.success and retry == row.attempt
        shadow = row.success and prediction == row.attempt
        stats["baseline_hits"] += baseline
        stats["shadow_hits"] += shadow
        stats["repeated_failures"] += not row.success
        if not row.success:
            stats["failed_retry" if row.attempt == retry else "failed_switch"] += 1
        if not rule:
            stats["abstained"] += 1
            stats["missed_switches_on_abstention"] += row.success and not baseline
        elif retry == prediction:
            stats["learned_retry"] += 1
        else:
            tested.add(row.key)
            if shadow:
                won.add(row.key)
                winning_sessions.add(row.session)
            result = "wins" if shadow else "losses" if baseline else "changed_both_miss"
            stats[result] += 1
            traces.setdefault(result, {"discovery": rule.evidence, "holdout": row.trace})
        if rule and row.success and not shadow:
            stats["contradicted_predictions"] += 1
    stats.update(tested_replacement_keys=len(tested), winning_keys=len(won),
                 winning_sessions=len(winning_sessions))
    return stats, traces


def replay(base, split, end):
    coverage = Counter(archive_directory_logs=0)
    logs = inventory(base, coverage)
    queue = []
    for sid, path in logs.items():
        try:
            with path.open("rb") as f:
                start = header(f, sid)
            if not start:
                coverage["bad_header"] += 1
            elif start < end:
                queue.append((start, sid))
            else:
                coverage["outside_window"] += 1
        except OSError:
            coverage["unreadable"] += 1
    result = {"inventory": coverage, "split_utc": split.date().isoformat(),
              "end_exclusive_utc": end.date().isoformat()}
    seen = set()
    rules = {}
    for phase, limit in (("discovery", split), ("holdout", end)):
        counts, rows = Counter(archive_events=0), []
        for start, sid in sorted(queue):
            if (start < split) != (phase == "discovery"):
                continue
            try:
                with logs[sid].open("rb") as f:
                    if header(f, sid) != start:
                        coverage["changed_header"] += 1
                        continue
                    counts["sessions"] += 1
                    rows.extend(extract(f, sid, start, limit, seen, counts))
            except OSError:
                coverage["unreadable"] += 1
        counts.update(paired=len(rows), unpaired=counts["typed_failures"] - len(rows),
                      paired_sessions=len({r.session for r in rows}),
                      successful_next=sum(r.success for r in rows),
                      successful_switches=sum(r.success and r.attempt != r.key[0] for r in rows))
        result[phase] = counts
        if phase == "discovery":
            rules, result["candidates"] = learn(rows)
        else:
            result["comparison"], result["example_trace_ids"] = score(rows, rules)
    return result


def midnight(value):
    return datetime.combine(date.fromisoformat(value), datetime.min.time(), tzinfo=timezone.utc)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", required=True, type=midnight)
    parser.add_argument("--end", required=True, type=midnight)
    args = parser.parse_args()
    if args.split >= args.end:
        parser.error("split must precede end")
    print(json.dumps(replay(Path.home() / ".copilot", args.split, args.end), indent=2, sort_keys=True))
