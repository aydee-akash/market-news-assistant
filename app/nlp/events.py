"""Turn per-article mentions into real-world events.

One real-world event appears once, however many articles report it:
- syndicated copies, follow-ups, corrections and denials of the same event are
  merged: same company + same event type + close in time;
- two reports of the same type with *different* numbers stay separate unless the
  later one is a correction (or the texts are near-duplicates);
- the event value is the latest corrected figure;
- status: any denial -> denied; all reports are rumours -> rumour; else confirmed.
"""
from datetime import datetime
from difflib import SequenceMatcher

from app.nlp.text import normalise

MERGE_WINDOW_DAYS = 7
FOLLOWUP_WINDOW_DAYS = 30  # corrections and denials may come later


def _date(published_at: str) -> datetime:
    return datetime.fromisoformat(published_at.replace("Z", "+00:00"))


def _similar(a: str, b: str) -> bool:
    a, b = normalise(a), normalise(b)
    if not a or not b:
        return False
    return SequenceMatcher(None, a, b).ratio() >= 0.8


def build_events(mentions: list[dict]) -> list[dict]:
    """mentions: rows for one ticker with published_at, already filtered to live articles."""
    groups: list[dict] = []
    for m in sorted(mentions, key=lambda r: (r["published_at"], r["article_id"])):
        when = _date(m["published_at"])
        target = None
        for g in reversed(groups):
            if g["event_type"] != m["event_type"]:
                continue
            gap = abs((when - g["last"]).days)
            is_followup = bool(m["is_correction"]) or m["status"] == "denied"
            near_dup = any(_similar(m["quote"], q) for q in g["quotes"])
            if near_dup and gap <= FOLLOWUP_WINDOW_DAYS:
                target = g
                break
            if m["event_type"] == "other":
                continue  # "other" is too broad to merge on type alone
            if is_followup and gap <= FOLLOWUP_WINDOW_DAYS:
                target = g
                break
            if gap <= MERGE_WINDOW_DAYS:
                values = {v for v in g["values"] if v is not None}
                if m["value"] is None or not values or m["value"] in values:
                    target = g
                    break
        if target is None:
            target = {"event_type": m["event_type"], "first": when, "last": when, "members": [],
                      "values": [], "quotes": []}
            groups.append(target)
        target["members"].append(m)
        target["values"].append(m["value"])
        target["quotes"].append(m["quote"])
        target["last"] = max(target["last"], when)

    events = []
    for g in groups:
        members = g["members"]
        statuses = {m["status"] for m in members}
        if "denied" in statuses:
            status = "denied"
        elif statuses == {"rumour"}:
            status = "rumour"
        else:
            status = "confirmed"
        value = None
        # Latest figure wins; a correction beats a plain report on the same day.
        for m in sorted(members, key=lambda r: (r["published_at"], bool(r["is_correction"]))):
            if m["value"] is not None:
                value = m["value"]
        if isinstance(value, float) and value.is_integer():
            value = int(value)
        ids = []
        for m in members:
            if m["article_id"] not in ids:
                ids.append(m["article_id"])
        events.append({
            "event_type": g["event_type"],
            "status": status,
            "value": value,
            "date": members[0]["published_at"][:10],
            "article_ids": ids,
        })
    events.sort(key=lambda e: (e["date"], e["article_ids"][0]))
    return events
