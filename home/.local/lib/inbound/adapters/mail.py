"""Outlook mail, read from the Graph `mail` server (standing feed). Each message becomes an Event on its
conversation (`mail:<conversationId>`); notices.classify gives the kind and fields (icm, ado, approval,
ev2, security, human, other). Only sender and subject are read, never the body.

The window overlaps the last 15 minutes of the previous one so a late-indexed message is still found; the
store keeps its first arrival order. Conversations someone pinned (`inbound add mail:<id>`) follow the usual
rules; everything else is only logged for `inbound read`."""
from inbound import graph, notices
from inbound.core import Batch, Event, matches, utc

NAME, LANE, CADENCE = "mail", "mail", 240
LABEL, SOURCE, SLICE = "邮件", "outlook", 90
OVERLAP, SPAN, FIRST = 900, 7200, 3600
ATTENTION = {"human": "direct", "security": "noise", "ev2": "noise"}


def claim(text):
    return [{"key": "mail:" + hit[5:], "root": hit[5:], "url": ""}
            for hit in dict.fromkeys(matches(r"\bmail:[A-Za-z0-9_+/=-]{16,512}", text))]


def attention(kind, fields):
    return "direct" if fields.get("is_transfer") else ATTENTION.get(kind, "normal")


def discover(ctx, cursor):
    now = ctx.clock()
    through = (cursor or {}).get("through")
    start = now - FIRST if through is None else through - OVERLAP
    end = min(now, start + SPAN)
    # Pages over ~51 KB fail in amcp; 30 rows of this projection stay well below.
    query = ("?$select=id,conversationId,receivedDateTime,from,subject"
             f"&$filter=receivedDateTime ge {utc(start)} and receivedDateTime lt {utc(end)}"
             " and isDraft eq false&$top=30")
    events = []
    for rows in graph.pages("mail", "SearchMessagesQueryParameters", {"queryParameters": query}, "value", ctx):
        for row in rows:
            when = graph.timestamp(graph.check(row)["receivedDateTime"])
            graph.require(start <= when < end)
            sender = ((row.get("from") or {}).get("emailAddress") or {}).get("address")
            sender = sender.strip().lower() if isinstance(sender, str) else ""
            subject = row.get("subject") if isinstance(row.get("subject"), str) else ""
            kind, fields = notices.classify(sender, subject)
            conversation = graph.identifier(row["conversationId"], graph.MAIL_ID)
            events.append(Event(
                id=graph.identifier(row["id"], graph.MAIL_ID), subject="mail:" + conversation, at=when,
                actor=sender, mine=sender.split("@")[0] in ctx.aliases, attention=attention(kind, fields),
                text=subject[:512], facts={"class": kind, **fields}))
    events.sort(key=lambda e: e.at)
    return Batch(events, cursor={"through": end}, more=end < now)
