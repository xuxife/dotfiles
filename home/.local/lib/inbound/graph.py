"""Graph plumbing for the mail and Teams adapters: the amcp call, response checks, id and time
validators, paging. Every failure is Unknown(reason): auth, throttled, timeout, failed, malformed, ...
(moved from knowledge/intake.py; stage 2c deletes the original)."""
import datetime as dt
import json
from pathlib import Path
import re
import subprocess
import time
from urllib.parse import unquote, urlsplit

from inbound.core import Unknown

AMCP = Path.home() / ".local/bin/amcp"
GUID = r"[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}"
SPACE = r"19:[a-zA-Z0-9_+=.-]{1,256}@(?:thread\.(?:skype|tacv2|v2)|unq\.gbl\.spaces)"
MID = r"[0-9]{1,20}"
MAIL_ID = r"[A-Za-z0-9_+/=-]{16,512}"
RETRY = {"failed": (2,), "timeout": (2, 5)}


def require(condition, reason="malformed"):
    if not condition:
        raise Unknown(reason)


def identifier(value, pattern):
    require(isinstance(value, str) and re.fullmatch(pattern, value))
    return value


def timestamp(value):
    require(isinstance(value, str) and re.fullmatch(
        r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)", value))
    date = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    require(date.tzinfo is not None)
    return date.timestamp()


def check(data):
    require(isinstance(data, dict))
    for key in ("error", "errors", "isError", "partial", "isPartial", "skipped",
                "failed", "truncated", "incomplete", "warnings", "partialResults",
                "isTruncated", "skippedCount", "failedCount"):
        require(not data.get(key), "partial")
    require(data.get("success", True) is True, "partial")
    require(data.get("status", "ok") in ("ok", "success", 200), "partial")
    return data


def amcp(server, tool, args):
    try:
        result = subprocess.run([str(AMCP), "call", server, tool, json.dumps(args)],
                                stdin=subprocess.DEVNULL, capture_output=True, timeout=45)
    except subprocess.TimeoutExpired:
        raise Unknown("timeout") from None
    except OSError:
        raise Unknown("unavailable") from None
    try:
        require(not result.returncode, "failed")
        outer = check(json.loads(result.stdout))
        first, *extra = outer["content"]
        require(first["type"] == "text")
        # amcp appends a diagnostic text block, never a second result page.
        require(len(extra) <= 1 and all("correlation" in x["text"].lower()
                                        and "time" in x["text"].lower() for x in extra))
        return check(json.loads(first["text"]))
    except (Unknown, ValueError, KeyError, TypeError) as error:
        text = result.stderr + result.stdout
        if result.returncode == 3 or re.search(
                rb"\b(?:401|403)\b|aadsts|authenticat|consent|sign.in|access token|unauthorized", text, re.I):
            raise Unknown("auth") from None
        if re.search(rb"\b429\b|throttl|too many requests|rate.limit", text, re.I):
            raise Unknown("throttled") from None
        if result.returncode and re.search(rb"timeout|timed out|\b504\b", text, re.I):
            raise Unknown("timeout") from None
        if isinstance(error, Unknown):
            raise
        raise Unknown("malformed") from None


def call(server, tool, args, ctx=None):
    """One amcp call. With a ctx (a feed) it stops at the ctx deadline and retries a failure or timeout
    after a short pause; a throttle is never slept out, the lane backs off instead."""
    for attempt in range(3):
        if ctx is not None and ctx.expired():
            raise Unknown("time-budget")
        try:
            return amcp(server, tool, args)
        except Unknown as error:
            pauses = RETRY.get(str(error), ()) if ctx is not None else ()
            if attempt >= len(pauses):
                raise
            time.sleep(pauses[attempt])


def pages(server, tool, args, field, ctx=None):
    """Yield each page's rows. A nextLink must stay on the same Graph collection; a page that says
    more is coming but brings none is a partial read."""
    seen = set()
    for _ in range(40):
        page = check(call(server, tool, args, ctx))
        if server == "mail":
            raw = check(json.loads(page["rawResponse"]))
            rows = raw["value"]
            require(raw.get("@odata.nextLink") == page.get("nextLink"))
        else:
            rows = page[field]
        link = page.get("nextLink")
        require(isinstance(rows, list) and page["hasMoreResults"] is bool(link))
        require(link is None or isinstance(link, str))
        if link:
            require(rows and link not in seen and len(link) < 65536, "partial")
            url = urlsplit(link)
            if server == "mail":
                path = rf"(?:me|users/{GUID})/messages"
            elif "chatId" in args:
                path = re.escape(f"chats/{args['chatId']}/messages")
            else:
                endpoint = f"teams/{args['teamId']}/channels/{args['channelId']}/messages"
                if "messageId" in args:
                    endpoint += f"/{args['messageId']}/replies"
                path = re.escape(endpoint)
            require(url.scheme == "https" and url.netloc == "graph.microsoft.com"
                    and re.fullmatch(r"/(?:v1\.0|beta)/" + path, unquote(url.path), re.I)
                    and not url.fragment)
        yield rows
        if not link:
            return
        seen.add(link)
        args = {k: v for k, v in args.items() if k in ("teamId", "channelId", "messageId", "chatId")}
        args["nextLink"] = link
    raise Unknown("page-limit")
