"""Reply text built from stored data only. No model writes these sentences,
so a reply can never contain a fact that is not in the database."""
from collections import Counter

_EVENT_LABEL = {
    "results": "financial results", "recall": "product recall", "order_win": "order win",
    "regulatory": "regulatory news", "layoffs": "layoffs", "acquisition": "acquisition",
    "fire": "fire incident", "other": "other news",
}


def _fmt_value(event: dict) -> str:
    v = event.get("value")
    if v is None:
        return ""
    unit = {"results": " crore", "order_win": " crore", "acquisition": " crore", "layoffs": " people",
            "recall": " units"}.get(event["event_type"], "")
    return f", {v:,}{unit}" if isinstance(v, (int, float)) else ""


def company_label(company: dict) -> str:
    return f"{company['name']} ({company['ticker']})"


def timeline_text(company: dict, events: list[dict], deleted: bool) -> str:
    label = company_label(company)
    if deleted:
        return f"Data for {label} was deleted, so I have no events for it."
    if not events:
        return f"I found no news events for {label} in the feed."
    lines = [f"{label}: {len(events)} event{'s' if len(events) != 1 else ''}."]
    for e in events:
        status = "" if e["status"] == "confirmed" else f" [{e['status']}]"
        lines.append(f"- {e['date']}: {_EVENT_LABEL.get(e['event_type'], e['event_type'])}{_fmt_value(e)}{status}"
                     f" (articles {', '.join(e['article_ids'])})")
    return "\n".join(lines)


def overall_sentiment(articles: list[dict]) -> str:
    counts = Counter(a["sentiment"] for a in articles)
    pos, neg = counts["positive"], counts["negative"]
    if not articles:
        return "no data"
    if pos and neg:
        if pos >= 2 * neg:
            return "mostly positive"
        if neg >= 2 * pos:
            return "mostly negative"
        return "mixed"
    if counts["mixed"] and not (pos or neg):
        return "mixed"
    if pos:
        return "positive"
    if neg:
        return "negative"
    return "neutral"


def sentiment_text(company: dict, articles: list[dict], deleted: bool) -> str:
    label = company_label(company)
    if deleted:
        return f"Data for {label} was deleted, so I have no sentiment for it."
    if not articles:
        return f"I found no articles about {label}."
    counts = Counter(a["sentiment"] for a in articles)
    tally = ", ".join(f"{counts[k]} {k}" for k in ("positive", "negative", "mixed", "neutral") if counts[k])
    lines = [f"News for {label} is {overall_sentiment(articles)} ({tally})."]
    for a in articles:
        lines.append(f"- {a['article_id']} {a['sentiment']}: \"{a['quote']}\"")
    return "\n".join(lines)


def compare_text(rows: list[tuple[dict, list[dict], list[dict], bool]]) -> str:
    lines = ["Comparison:"]
    for company, events, articles, deleted in rows:
        label = company_label(company)
        if deleted:
            lines.append(f"- {label}: data deleted.")
            continue
        kinds = ", ".join(
            f"{_EVENT_LABEL.get(e['event_type'], e['event_type'])}{_fmt_value(e)}"
            + ("" if e["status"] == "confirmed" else f" [{e['status']}]")
            for e in events) or "no events"
        lines.append(f"- {label}: {len(events)} event(s) ({kinds}); sentiment {overall_sentiment(articles)}.")
    return "\n".join(lines)


REFUSE = ("I can't give investment advice, such as whether to buy, sell or hold a share. "
          "I can tell you what the news says about a company and whether it reads as good or bad.")
OUT_OF_SCOPE = ("That is outside what I do. I answer questions about company news in the feed: what happened, "
                "whether the news is good or bad, comparisons, and deleting a company's data.")
UNKNOWN_COMPANY = "I don't have any news about {name}. It is not one of the companies in the feed."
NEED_COMPANY = "Which company do you mean? I know about: {names}."
NEED_WHAT = "What would you like to know about {label}: what happened, or whether the news is good or bad?"
ASK_WHICH = "Which one do you mean: {options}?"
CONFIRM_DELETE = ("This will delete all stored data for {labels} ({n} article mention(s)). "
                  "Reply \"yes\" to confirm or \"no\" to cancel.")
DELETED = "Deleted the data for {labels}."
CANCELLED = "OK, I did not delete anything."
DELETE_WHICH = "Deleting needs one specific company. Which company's articles should I delete? Options: {names}."
