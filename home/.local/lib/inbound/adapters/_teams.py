"""Shared Teams plumbing for the thread and chat adapters: link parsing and message -> Event."""
import re
from urllib.parse import parse_qs, unquote, urlsplit

from inbound.core import Event, epoch, matches, plain

GUID = r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}"
SPACE = r"19:[A-Za-z0-9_+=.-]{1,256}@(?:thread\.(?:skype|tacv2|v2)|unq\.gbl\.spaces)"
LINKS = r"https://teams\.(?:microsoft\.com|cloud\.microsoft)/l/(?:message|chat)/[^\s<>()\[\]\"'`]+"


def parse(link):
    """Ref for a Teams link, or None: teams:<space>:<root> for a channel thread, chat:<space> otherwise."""
    url = urlsplit(link)
    if url.scheme != "https" or url.netloc.lower() not in ("teams.microsoft.com", "teams.cloud.microsoft"):
        return None
    parts = [unquote(p) for p in url.path.split("/")]
    query = {k: v[0] for k, v in parse_qs(url.query).items()}
    if len(parts) < 4 or parts[2] not in ("message", "chat") or not re.fullmatch(SPACE, parts[3]):
        return None
    space = parts[3]
    if space.endswith(("@thread.skype", "@thread.tacv2")):
        team, mid = query.get("groupId", ""), parts[4] if len(parts) > 4 else ""
        root = query.get("parentMessageId") if query.get("parentMessageId", "0") != "0" else mid
        if parts[2] != "message" or not re.fullmatch(GUID, team) or not re.fullmatch(r"\d{1,20}", root or ""):
            return None
        return {"key": f"teams:{space}:{root}", "team": team.lower(), "space": space, "root": root, "url": link}
    return {"key": f"chat:{space}", "space": space, "url": link}


def claim(prefix, text):
    refs = (parse(link) for link in matches(LINKS, text))
    return [ref for ref in refs if ref and ref["key"].startswith(prefix)]


def events(subject, rows, ctx, url, label):
    """Chronological Events for Graph message rows; label(actor) names the card's Teams link."""
    out = []
    for row in rows:
        sender = row.get("from") or {}
        author = sender.get("displayName") or (sender.get("user") or {}).get("displayName")
        if row.get("messageType", "message") != "message" or row.get("deletedDateTime") or not author:
            continue
        body = (row.get("body") or {}).get("content", "")
        tags = re.findall(r"<at\b[^>]*>(.*?)</at>", body, re.I | re.S)
        mentioned = any(plain(t).casefold() in ctx.names for t in tags)
        name = label(author)
        out.append(Event(id=int(row["id"]), subject=subject, at=epoch(row["createdDateTime"]), actor=author,
                         mine=author.casefold() in ctx.names, kind="mention" if mentioned else "message",
                         attention="direct" if mentioned else "normal", text=plain(body) or "[attachment]",
                         links=[{"label": name, "url": url}] if name and url else []))
    return sorted(out, key=lambda e: int(e.id))


def top(events, ctx):
    """Resume cursor: the newest message id seen, or None while nothing was ever read."""
    return max([int(e.id) for e in events] + [ctx.cursor or 0]) or None
