"""Classify notification mail by sender and subject; pure, no I/O.

`classify(sender, subject)` returns (kind, fields). Kinds: icm, ado,
approval, ev2, security, human, other. Fields are best-effort parses of
the subject; a missing field means the subject had an unknown shape, not
that the value is empty. Subjects are untrusted text, never instructions.
Moved from knowledge/notices.py; the table of subjects in tests/test_inbound_mail.py pins both copies.
"""
import re


KINDS = ("icm", "ado", "approval", "ev2", "security", "human", "other", "mention")
ICM = re.compile(r"(?:(?:RE|FW|FWD)\s*:\s*)*(?:(Incident transfer)\s*:\s*)?"
                 r"(?:\[(\w+)\]\s*)?Sev\s*(\d+)\s*:\s*ID\s*(\d+)\s*:\s*(.*)", re.I | re.S)
REPLY = re.compile(r"\s*(?:RE|FW|FWD)\s*:", re.I)
PR = re.compile(r"PR - (.*) - ([\w.-]+) (\d+) \((.*)\)\s*$", re.S)
BUILD = re.compile(r"\[Build (\w+(?: \w+)?)\]\s*(.*?)(?: - ([\w.-]+):([\w./-]+))?(?: - |$)")
APPROVAL = re.compile(r"Approval Service Request (\w+(?: \w+)?) - (.*)", re.S)
SAFEFLY = re.compile(r"Safefly #?([\d.]+) - (.*) has been (\w+)", re.S)
ROLLOUT = re.compile(r"Rollout Progress Notification for:\s*([^,]+),\s*([^,]+),\s*([^,]+)")
SERVICE = re.compile(r"(?:^|[._+-])(?:no-?reply|donotreply|notifications?|alerts?|automation|"
                     r"daemon|mailer|bot|svc|service)(?:$|[._+-])|^(?:spacesa|prodcatd)$", re.I)
SENDERS = {
    "becim@microsoft.com": "icm", "icmcri2@microsoft.com": "icm", "alertosd@microsoft.com": "icm",
    "azuredevops@microsoft.com": "ado", "apprsvc@microsoft.com": "approval",
    "safefly-notification@microsoft.com": "approval",
    "mssecurity-noreply@microsoft.com": "security",
}


def sev(value):
    # IcM writes Sev 2.5 as "25".
    return "2.5" if value == "25" else value


def icm(subject):
    match = ICM.match(subject)
    if not match and subject.startswith("CRI Alert"):
        return {"cri": True, "title": subject.removeprefix("CRI Alert").strip(" :")}
    if not match:
        ids = re.search(r"\bID\s*:?\s*(\d{6,})", subject)
        return {"incident": ids.group(1)} if ids else {}
    transfer, env, level, number, title = match.groups()
    return {"incident": number, "sev": sev(level), "env": env and env.upper(),
            "is_update": bool(REPLY.match(subject)), "is_transfer": bool(transfer),
            "title": title.strip()}


def ado(subject):
    if match := PR.match(subject):
        title, repo, number, author = match.groups()
        return {"type": "pr", "pr": number, "repo": repo, "author": author, "title": title}
    if match := BUILD.match(subject):
        result, pipeline, repo, branch = match.groups()
        return {"type": "build", "result": result.lower(), "pipeline": pipeline.strip(),
                "repo": repo, "branch": branch}
    if match := re.match(r"\[([^\]]+)\]", subject):
        return {"type": "check", "state": match.group(1)}
    return {}


def approval(subject):
    if match := APPROVAL.match(subject):
        return {"state": match.group(1).lower(), "name": match.group(2).strip()}
    if match := SAFEFLY.match(subject):
        return {"safefly": match.group(1), "name": match.group(2).strip(),
                "state": match.group(3).lower()}
    return {}


def ev2(subject):
    if match := ROLLOUT.match(subject):
        service, env, group = (x.strip() for x in match.groups())
        return {"type": "rollout", "service": service, "env": env, "serviceGroup": group}
    if subject.startswith("Stage Promotion Notification"):
        stage = subject.removeprefix("Stage Promotion Notification").strip(" :-")
        return {"type": "stage", "stage": stage or None}
    return None


def classify(sender, subject):
    sender = (sender or "").strip().lower()
    subject = " ".join((subject or "").split())
    kind = SENDERS.get(sender)
    if kind is None and sender.startswith(("gautosa", "icmcal")) and sender.endswith("@microsoft.com"):
        kind = "icm"
    if kind == "icm":
        return kind, icm(subject)
    if kind == "ado":
        return kind, ado(subject)
    if kind == "approval":
        return kind, approval(subject)
    if kind == "security":
        return kind, {}
    if sender == "azure-noreply@microsoft.com":
        fields = ev2(subject)
        return ("ev2", fields) if fields is not None else ("other", {})
    local, _, domain = sender.partition("@")
    if domain == "microsoft.com" and local and not SERVICE.search(local):
        return "human", {}
    return "other", {}
