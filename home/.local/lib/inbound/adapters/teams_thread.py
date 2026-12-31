"""Teams channel thread: replies under one root post (ListChannelMessageReplies)."""
from inbound import legacy
from inbound.adapters import _teams
from inbound.core import Batch, Unknown

NAME, LANE, CADENCE = "teams-thread", "teams", 300
LABEL, SOURCE = "Teams 帖子", "teams"


def claim(text):
    return _teams.claim("teams:", text)


def read(ref, ctx):
    data = legacy.call("teams", "ListChannelMessageReplies",
                       {"teamId": ref["team"], "channelId": ref["space"], "messageId": ref["root"], "maxReplies": 50})
    if not isinstance(data.get("replies"), list):
        raise Unknown("malformed")
    events = _teams.events(ref["key"], data["replies"], ctx, ref["url"], lambda actor: ctx.title)
    if not events and ctx.cursor:
        raise Unknown("empty")
    return Batch(events, cursor=_teams.top(events, ctx))
