"""Teams chat, DM or group: the newest messages (ListChatMessages). Read only; the
chat list (ListChats discovery) arrives in stage 3."""
from inbound import legacy
from inbound.adapters import _teams
from inbound.core import Batch, Unknown

NAME, LANE, CADENCE = "teams-chat", "teams", 300
LABEL, SOURCE = "Teams 聊天", "teams"


def claim(text):
    return _teams.claim("chat:", text)


def read(ref, ctx):
    data = legacy.call("teams", "ListChatMessages", {"chatId": ref["space"], "top": 20})
    dm = ref["space"].endswith("@unq.gbl.spaces")
    events = _teams.events(ref["key"], data.get("messages") or [], ctx, ref["url"],
                           lambda actor: actor if dm else ctx.title)
    if not events:
        raise Unknown("empty")
    return Batch(events, cursor=_teams.top(events, ctx))
