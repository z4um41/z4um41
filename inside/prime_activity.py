"""Prime's read-only answers about this installation, with live evidence references."""
from __future__ import annotations

import re

from outsides.common.activity import ANSWER, REPORTS, report


def answer(question, inbox, sides, settings):
    """Answer in the Prime loop. Never pass report text into a command or a prompt."""
    body = question["body"]
    text = body.get("question")
    if not isinstance(text, str) or not text.strip() or len(text) > settings["question_chars"]:
        return None
    names = {side["being"] for side in sides}
    scope = body.get("being")
    if scope is not None and (not isinstance(scope, str) or scope not in names):
        return None
    words = set(re.findall(r"[a-z0-9_-]+", text.lower()))
    selected = {scope} if scope else names & words
    if not scope and "prime" in selected and (len(selected) > 1 or text.lower().startswith(("prime,", "hey prime"))):
        selected.remove("prime")
    if not selected:
        selected = names
    records = [row for row in sides if row["being"] in selected]
    available = [r for r in records if r["state"] == "current"]
    errors = [r for r in records if r["state"] == "error"]
    late = [r for r in records if r["state"] == "overdue"]
    gaps = [r for r in records if r["state"] not in ("error", "current", "overdue")]
    issues = words & {"failed", "failures", "error", "errors", "broken", "wrong", "stuck", "problems", "late", "stopped", "failing", "attention", "needs", "issues", "overdue"}
    asks_reports = words & {"talking", "reports", "reported", "report", "said", "say", "topics", "sent", "heard", "mail", "email", "calendar", "triage"}
    evidence = []
    for item in reversed(inbox):
        if item["kind"] not in REPORTS:
            continue
        row = report(item, selected, settings["excerpt_chars"])
        if row is None or (issues and row["topic"] != "Finding"):
            continue
        if words & {"mail", "email"} and row["topic"] != "Mail":
            continue
        if "calendar" in words and row["topic"] != "Calendar":
            continue
        if "triage" in words and row["topic"] != "Issue triage":
            continue
        evidence.append(row)

    def labels(rows):
        return ", ".join(r["being"].capitalize() + " " + r["side"] for r in rows)

    lines = []
    if not asks_reports or issues:
        if errors:
            lines.append(f"{labels(errors)} reported an error.")
        if late:
            lines.append(f"I’m missing an expected check-in from {labels(late)}.")
        if gaps:
            lines.append(f"I can’t confirm activity for {labels(gaps)}.")
        if available and (not issues or not (errors or late or gaps)):
            if len(available) > 2:
                lines.append(f"{len(available)} of {len(records)} check-ins are current.")
            else:
                lines.append(f"I have current check-ins for {labels(available)}.")
        historical = [r for r in available if r["reported_error"]]
        if historical:
            lines.append(f"{labels(historical)} also recorded an earlier error.")
    if evidence:
        latest = evidence[0]
        topic = {"Mail": "mail", "Calendar": "a calendar event", "Issue triage": "issue triage",
                 "Finding": "a potential problem", "Report": "an unspecified event"}[latest["topic"]]
        stamp = latest["at"][:16].replace("T", " ")
        if len(evidence) > 1:
            lines.append(f"I found {len(evidence)} matching reports in my recent messages.")
        lines.append(f"{latest['being'].capitalize()} reported {topic} at {stamp} UTC.")
        if len(evidence) > settings["references"]:
            lines.append(f"I’ve linked the latest {settings['references']}.")
    elif issues:
        lines.append("I found no matching failure report in my recent messages.")
    else:
        lines.append("I found no matching report in the recent messages.")
    if words & {"why", "cause", "caused"}:
        lines.append("These records alone don’t establish a cause.")
    if words & {"send", "call", "stop", "restart", "delete", "change", "deploy", "pause"}:
        lines.append("This conversation is read-only. I took no action.")
    return {"kind": ANSWER, "reply_to": question["id"], "text": " ".join(lines),
            "sources": [row["id"] for row in evidence[:settings["references"]]],
            "checks": [{"being": r["being"], "side": r["side"], "state": r["state"],
                        "at": r.get("last_tick_at")} for r in records] if not asks_reports or issues else []}
