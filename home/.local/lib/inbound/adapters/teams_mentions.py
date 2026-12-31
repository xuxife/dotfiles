"""Teams @-mentions (standing feed). Search finds messages that contain my name; only an <at> tag proves a
message is addressed to me, and a hit carries no parent id, so each hit is verified by reading the message
(a chat) or by scanning the channel's threads for it (a channel reply). Only ids are kept, never text.

Why a queue and not one scan per window: locating a reply's root costs one call per thread (5-20 s), which
does not fit a tick. A window is searched at once, its hits go into `pending`, and every tick resolves as many
as the SLICE allows, oldest first, remembering which threads it already scanned. The cursor advances on every
tick, so a slow backfill never blocks mail, the other subjects of the lane, or itself. A hit that cannot be
found (HORIZON, ROOTS or TRIES) is counted in `lost`, which `inbound status` shows.

The cursor is {"through", "span", "pending", "seen", "scanned", "lost"}."""
import html
import json
import re
import time

from inbound import graph
from inbound.core import Batch, Event, Unknown, utc

NAME, LANE, CADENCE = "teams-mentions", "teams", 240
LABEL, SOURCE, SLICE = "Teams @提及", "teams", 45
OVERLAP, SPAN, MIN_SPAN, FIRST = 900, 7200, 1200, 3600
CHAT_BATCH, ROOTS, TRIES, HORIZON, MAX_PENDING, DAY = 3, 150, 3, 6 * 3600, 200, 86400
FATAL = ("time-budget", "auth", "throttled")


def search(ctx, term, start, end):
    """Hits for `term` sent in [start, end) as {(space, id): resource}. A page that promises more but brings
    none splits the window by sent time (createdDateTime can round across a split)."""
    budget = 40

    def window(left, right):
        nonlocal budget
        query = f'"{term}" AND sent>={utc(left)} AND sent<{utc(right)}'
        offset = expected = 0
        rows = {}
        while budget:
            budget -= 1
            page = graph.check(graph.call("teams", "SearchTeamMessagesQueryParameters",
                                          {"queryString": query, "from": offset, "size": 25}, ctx))
            result, = graph.check(json.loads(page["rawResponse"]))["value"]
            container, = graph.check(result)["hitsContainers"]
            more, total = graph.check(container)["moreResultsAvailable"], container["total"]
            graph.require(type(total) is int and total >= 0)
            expected = max(expected, total)
            hits = container.get("hits", [] if offset or total == 0 else None)
            graph.require(type(more) is bool and isinstance(hits, list))
            previous = len(rows)
            for hit in hits:
                row = graph.check(graph.check(hit)["resource"])
                rows[row["chatId"], graph.identifier(row["id"], graph.MID)] = row
            offset += len(hits)
            if not more and expected <= len(rows):
                return rows
            if more and len(rows) > previous:
                continue
            graph.require(right - left > 1 and rows, "partial")
            middle = (left + right) // 2
            return rows | window(left, middle) | window(middle, right)
        raise Unknown("page-limit")

    return window(start, end)


def hits(ctx, term, start, end):
    found = []
    for row in search(ctx, term, start, end).values():
        if row["chatId"] == "48:notes":
            continue
        space = graph.identifier(row["chatId"], graph.SPACE)
        hit = {"space": space, "ref": row["id"], "at": graph.timestamp(row["createdDateTime"]), "team": ""}
        if space.endswith(("@thread.skype", "@thread.tacv2")):
            identity = row["channelIdentity"]
            graph.require(identity["channelId"] == space)
            hit["team"] = graph.identifier(identity["teamId"], graph.GUID)
        found.append(hit)
    return found


def mention(hit, root, row, names):
    """The mention Event for a verified message, or None when it is untagged or my own."""
    graph.require(graph.identifier(graph.check(row)["id"], graph.MID) == hit["ref"])
    tags = re.findall(r"<at\b[^>]*>(.*?)</at>", (row.get("body") or {}).get("content", ""), re.I | re.S)
    sender = row.get("from") or {}
    author = sender.get("displayName") or (sender.get("user") or {}).get("displayName") or ""
    if author.casefold() in names or not any(html.unescape(t).strip().casefold() in names for t in tags):
        return None
    subject = f"teams:{hit['space']}:{root}" if hit["team"] else f"chat:{hit['space']}"
    return Event(hit["ref"], subject, graph.timestamp(row["createdDateTime"]), "", False, "mention", "direct", "",
                 facts={"class": "mention", **({"team": hit["team"]} if hit["team"] else {})})


def resolve(ctx, state, names, events, now):
    """Verify pending hits oldest first until the slice is spent (Unknown time-budget). One bad hit or
    thread is retried TRIES times, then counted lost; auth and throttling stop the pass."""
    pending = state["pending"]
    pending.sort(key=lambda h: h["at"])

    def done(hit, event=None, lost=False):
        pending.remove(hit)
        events.extend([event] if event else [])
        state["lost"] += lost

    def bump(hit):
        hit["tries"] += 1
        if hit["tries"] >= TRIES:
            done(hit, lost=True)

    def chat(space, group):
        rows = {}
        if len(group) >= CHAT_BATCH:
            # One listing page verifies many hits of a busy chat; pages run newest first.
            want, floor = {h["ref"] for h in group}, min(h["at"] for h in group) - 60
            try:
                for page in graph.pages("teams", "ListChatMessages", {"chatId": space, "top": 20}, "messages", ctx):
                    rows.update({r["id"]: r for r in page if r.get("id") in want})
                    if want <= rows.keys() or any(graph.timestamp(r["createdDateTime"]) < floor for r in page):
                        break
            except Unknown as error:
                if str(error) in FATAL:
                    raise
        for hit in group:
            try:
                row = rows.get(hit["ref"]) or graph.check(
                    graph.call("teams", "GetChatMessage", {"chatId": space, "messageId": hit["ref"]}, ctx))
                done(hit, mention(hit, space, row, names))
            except Unknown as error:
                if str(error) in FATAL:
                    raise
                bump(hit)

    def channel(team, space, group):
        want = {h["ref"]: h for h in group}
        scanned = state["scanned"].setdefault(f"{team}|{space}", [])
        args = {"teamId": team, "channelId": space}

        def found(hit, root, row):
            del want[hit["ref"]]
            done(hit, mention(hit, root, row, names))

        for page in graph.pages("teams", "ListChannelMessages", dict(args, top=50), "messages", ctx):
            # A hit can be the root itself: check those before fetching replies of unrelated threads.
            for row in sorted(page, key=lambda r: r["id"] not in want):
                root = graph.identifier(row["id"], graph.MID)
                if root in want:
                    found(want[root], root, row)
                if not want or len(scanned) >= ROOTS:
                    break
                created = graph.timestamp(row["createdDateTime"])
                modified = graph.timestamp(row.get("lastModifiedDateTime", row["createdDateTime"]))
                if root in scanned or not any(created <= h["at"] and not (created < h["at"] - 7 * DAY and modified < h["at"])
                                              for h in want.values()):
                    continue
                for replies in graph.pages("teams", "ListChannelMessageReplies",
                                           dict(args, messageId=root, maxReplies=50), "replies", ctx):
                    for reply in replies:
                        if reply.get("id") in want:
                            found(want[reply["id"]], root, reply)
                scanned.append(root)
            else:
                continue
            break
        for hit in list(want.values()):
            done(hit, lost=True)

    for hit in [h for h in pending if now - h["first"] > HORIZON] + pending[:max(0, len(pending) - MAX_PENDING)]:
        if hit in pending:
            done(hit, lost=True)
    groups = {}
    for hit in pending:
        groups.setdefault((hit["team"], hit["space"]), []).append(hit)
    for (team, space), group in groups.items():
        if not team:
            chat(space, group)
            continue
        try:
            channel(team, space, group)
        except Unknown as error:
            if str(error) in FATAL:
                raise
            for hit in group:
                if hit in pending:
                    bump(hit)


def discover(ctx, cursor):
    now = ctx.clock()
    state = {"through": None, "span": SPAN, "pending": [], "seen": {}, "scanned": {}, "lost": 0, **(cursor or {})}
    term, events, end = min(ctx.names, key=lambda n: (len(n), n)), [], 0

    def batch(more):
        live = {f"{h['team']}|{h['space']}" for h in state["pending"]}
        state["scanned"] = {k: v for k, v in state["scanned"].items() if k in live}
        state["seen"] = {k: v for k, v in state["seen"].items() if v >= state["through"] - OVERLAP - 3600}
        return Batch(events, cursor=state, more=more)

    try:
        while True:
            start = now - FIRST if state["through"] is None else state["through"] - OVERLAP
            end = min(now, start + state["span"])
            try:
                found = hits(ctx, term, start, end)
            except Unknown as error:
                if str(error) != "time-budget" or state["span"] <= MIN_SPAN:
                    raise
                # Too slow for this window: try a narrower one next tick (the window can never go below MIN_SPAN).
                state["span"] = max(MIN_SPAN, state["span"] // 2)
                state["through"] = state["through"] or start
                return batch(True)
            for hit in found:
                key = f"{hit['space']}|{hit['ref']}"
                if key not in state["seen"]:
                    state["seen"][key] = hit["at"]
                    state["pending"].append({**hit, "first": now, "tries": 0})
            state.update(through=end, span=min(SPAN, state["span"] * 2))
            if end >= now or ctx.expired():
                break
        try:
            resolve(ctx, state, ctx.names, events, now)
        except Unknown as error:
            if str(error) != "time-budget":
                raise
        return batch(bool(state["pending"]) or end < now)
    except Unknown as error:
        state["through"] = state["through"] or now - FIRST
        raise Unknown(str(error), partial=batch(False)) from None
