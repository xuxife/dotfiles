#!/usr/bin/env python3
"""preToolUse hook: keep browser and web-fetch tools off corp-login pages.

The VS Code integrated browser and web_fetch cannot sign in to the
@microsoft.com account, so pages behind it only reach login.microsoftonline.com.
When a browser or fetch tool (name matched by `tool_patterns` in
browser-guard.json) targets a host in `corp_hosts` (the host or any subdomain;
`allow_hosts` wins), print {"permissionDecision": "deny",
"permissionDecisionReason": ...} pointing to the amcp/CLI route. Other tools,
including bash, are never inspected.

Fails open: any error -> no output, exit 0. COPILOT_BROWSER_GUARD=shadow logs
without denying; =off disables. Decisions (tool, host, decision; never full
URLs) go to ~/.local/state/copilot-browser-guard/decisions.jsonl.
"""
import json
import os
import re
import sys
import time
from urllib.parse import urlsplit

HERE = os.path.dirname(os.path.realpath(__file__))
CONFIG = os.path.join(HERE, "browser-guard.json")
STATE_DIR = os.path.join(
    os.environ.get("XDG_STATE_HOME", os.path.expanduser("~/.local/state")),
    "copilot-browser-guard",
)
URL_RE = re.compile(r"\b[a-zA-Z][a-zA-Z0-9+.-]*://[^\s'\"<>`)\]}]+")
URL_KEYS = {"url", "urls", "uri", "href", "link"}
REASON = (
    "Browser guard: {host} needs the @microsoft.com corporate sign-in, which the integrated "
    "browser and web_fetch on this devbox cannot complete. Use the CLI route instead: Teams -> "
    "`amcp teams`, ADO -> `amcp ado` or `az`, IcM -> `amcp icm`, Power BI -> `amcp powerbi`, "
    "Kusto -> `amcp kusto`, SharePoint/Office -> `amcp sharepoint|onedrive|word|m365-copilot` "
    "(see ~/.dotfiles/home/.copilot/instruction-references/tool-map.md)."
)


def load_config(path: str = CONFIG) -> dict:
    with open(path, encoding="utf-8") as fh:
        cfg = json.load(fh)
    norm = lambda hosts: [h.lower().lstrip("*").strip(".") for h in hosts if isinstance(h, str) and h.strip("*.")]
    return {
        "tool_patterns": [re.compile(p, re.I) for p in cfg.get("tool_patterns", [])],
        "corp_hosts": norm(cfg.get("corp_hosts", [])),
        "allow_hosts": norm(cfg.get("allow_hosts", [])),
    }


def host_in(host: str, suffixes: list) -> bool:
    return any(host == s or host.endswith("." + s) for s in suffixes)


def _strings(value, key="", depth=0):
    if depth > 6:
        return
    if isinstance(value, str):
        yield key, value
    elif isinstance(value, dict):
        for k, v in value.items():
            yield from _strings(v, str(k).lower(), depth + 1)
    elif isinstance(value, list):
        for v in value:
            yield from _strings(v, key, depth + 1)


def hosts_in_args(args) -> list:
    """Hosts of every URL in the tool arguments, in order, without duplicates."""
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except ValueError:
            pass
    hosts = []
    for key, text in _strings(args):
        urls = URL_RE.findall(text)
        if not urls and key in URL_KEYS and re.match(r"^[\w.-]+\.[a-z]{2,}(?::\d+)?(?:[/?#]|$)", text.strip(), re.I):
            urls = ["https://" + text.strip()]
        for url in urls:
            try:
                host = (urlsplit(url).hostname or "").rstrip(".").lower()
            except ValueError:
                continue
            if host and host not in hosts:
                hosts.append(host)
    return hosts


def decide(tool: str, args, cfg: dict) -> tuple:
    """Return (decision or None, hosts, blocked host). None means the tool is not inspected."""
    if not tool or not any(p.search(tool) for p in cfg["tool_patterns"]):
        return None, [], None
    hosts = hosts_in_args(args)
    for host in hosts:
        if host_in(host, cfg["corp_hosts"]) and not host_in(host, cfg["allow_hosts"]):
            return "deny", hosts, host
    return ("allow" if hosts else None), hosts, None


def main() -> None:
    mode = os.environ.get("COPILOT_BROWSER_GUARD", "enforce")
    if mode == "off":
        return
    payload = json.loads(sys.stdin.read() or "{}")
    if not isinstance(payload, dict):
        return
    tool = payload.get("toolName") or payload.get("tool_name") or ""
    args = payload.get("toolArgs", payload.get("tool_input"))
    decision, hosts, blocked = decide(str(tool), args, load_config())
    if decision is None:
        return
    try:
        os.makedirs(STATE_DIR, exist_ok=True)
        with open(os.path.join(STATE_DIR, "decisions.jsonl"), "a", encoding="utf-8") as fh:
            fh.write(json.dumps({
                "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "session": payload.get("sessionId") or payload.get("session_id"),
                "tool": tool, "hosts": hosts[:5], "decision": decision, "mode": mode,
            }) + "\n")
    except OSError:
        pass
    if decision == "deny" and mode != "shadow":
        print(json.dumps({"permissionDecision": "deny", "permissionDecisionReason": REASON.format(host=blocked)}))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
    sys.exit(0)
