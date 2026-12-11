"""Chat: decide the intent, act, and keep per-session context.

Order of checks for every message:
 1. a pending question from the previous turn (delete confirmation, "which one?")
 2. investment advice or unsafe request      -> refuse
 3. unrelated request                         -> out_of_scope
 4. find companies; a name shared by two      -> clarify
 5. intent from keywords (typo tolerant, Hinglish), companies from the session if none named
 6. still unclear and an LLM key is set       -> ask the LLM to classify (validated)
Delete never runs without an explicit "yes" on the next turn.
"""
from app import llm
from app.chat import replies as R
from app.chat.understand import (CompanyMatcher, detect_intent, has_pronoun, is_no, is_yes, off_topic,
                                 wants_all, wants_refusal)

MAX_MESSAGE_CHARS = 2000


class ChatEngine:
    def __init__(self, service):
        self.service = service
        self.db = service.db

    # ---- entry point --------------------------------------------------------------
    def handle(self, session_id: str, message: str) -> dict:
        message = (message or "")[:MAX_MESSAGE_CHARS]
        state = self.db.get_session(session_id)
        companies = self.db.companies()
        matcher = CompanyMatcher(companies)
        response = self._route(message, state, matcher, companies)
        self.db.save_session(session_id, state)
        return response

    def _route(self, message: str, state: dict, matcher: CompanyMatcher, companies: list[dict]) -> dict:
        pending = state.pop("pending", None)

        # 1. answer to our own question from the previous turn
        if pending and pending.get("type") == "delete":
            if is_yes(message):
                return self._do_delete(pending["tickers"], state)
            if is_no(message):
                return _resp("cancelled", pending["tickers"], R.CANCELLED)
            # anything else: the deletion is dropped and the message handled normally
        if pending and pending.get("type") == "clarify":
            chosen = matcher.pick(message, pending["candidates"])
            if chosen:
                tickers = pending.get("known", []) + [t for t in chosen if t not in pending.get("known", [])]
                return self._act(pending.get("intent") or "timeline", tickers, state, message)

        # 2-3. refuse / out of scope (checked before anything acts)
        if wants_refusal(message):
            return _resp("refuse", matcher.match(message).tickers, R.REFUSE)
        if not message.strip():
            return _resp("clarify", [], R.NEED_COMPANY.format(names=self._names(companies)))
        if off_topic(message):
            return _resp("out_of_scope", [], R.OUT_OF_SCOPE)

        # 4. companies
        match = matcher.match(message)
        intent = detect_intent(message, len(match.tickers) + len(match.ambiguous))
        if match.ambiguous:
            candidates = match.ambiguous[0]
            state["pending"] = {"type": "clarify", "intent": intent, "candidates": candidates,
                                "known": match.tickers}
            options = " or ".join(R.company_label(self.db.company(t)) for t in candidates)
            return _resp("clarify", candidates, R.ASK_WHICH.format(options=options))

        tickers = list(match.tickers)
        if intent == "delete" and not tickers and wants_all(message):
            return _resp("clarify", [], R.DELETE_WHICH.format(names=self._names(companies)))
        if match.unknown and not tickers:
            if intent is not None or not has_pronoun(message):
                return _resp("out_of_scope", [], R.UNKNOWN_COMPANY.format(name=match.unknown[0].title()))

        # 5. fill companies / intent from context
        last = state.get("last_tickers", [])
        if not tickers and last and (intent is not None or has_pronoun(message)):
            tickers = list(last)
        if intent == "compare" and len(tickers) == 1 and last and last[0] != tickers[0]:
            tickers = [last[0]] + tickers

        # 6. LLM fallback when rules found nothing usable
        # Also when an intent was found but no company could be resolved ("the steel company").
        if not match.tickers and (intent is None or not tickers):
            guess = llm.classify_message(message, companies, last)
            if guess is not None:
                g_intent, g_tickers = guess
                if g_intent in ("refuse", "out_of_scope"):
                    return _resp(g_intent, [], R.REFUSE if g_intent == "refuse" else R.OUT_OF_SCOPE)
                if g_intent == "clarify":
                    if len(g_tickers) >= 2:
                        state["pending"] = {"type": "clarify", "intent": None, "candidates": g_tickers, "known": []}
                        options = " or ".join(R.company_label(self.db.company(t)) for t in g_tickers)
                        return _resp("clarify", g_tickers, R.ASK_WHICH.format(options=options))
                    return _resp("clarify", g_tickers, R.NEED_COMPANY.format(names=self._names(companies)))
                intent = g_intent
                tickers = g_tickers or tickers

        if not tickers:
            if intent is None:
                return _resp("out_of_scope", [], R.OUT_OF_SCOPE)
            return _resp("clarify", [], R.NEED_COMPANY.format(names=self._names(companies)))
        if intent is None:
            # "and Meridian?" right after a sentiment question means: same question, new company.
            short_followup = len(message.split()) <= 4 and state.get("last_intent") in ("timeline", "sentiment")
            intent = state["last_intent"] if short_followup else ("compare" if len(tickers) >= 2 else "timeline")
        return self._act(intent, tickers, state, message)

    # ---- actions ----------------------------------------------------------------------
    def _act(self, intent: str, tickers: list[str], state: dict, message: str) -> dict:
        tickers = list(dict.fromkeys(tickers))
        if intent == "compare" and len(tickers) < 2:
            intent = "timeline"
        if intent in ("timeline", "sentiment") and len(tickers) >= 2:
            intent = "compare" if intent == "timeline" else "sentiment"
        state["last_tickers"] = tickers
        state["last_intent"] = intent

        if intent == "delete":
            labels = ", ".join(R.company_label(self.db.company(t)) for t in tickers)
            n = sum(len(self.db.mentions_for(t)) for t in tickers)
            state["pending"] = {"type": "delete", "tickers": tickers}
            return _resp("delete", tickers, R.CONFIRM_DELETE.format(labels=labels, n=n), needs_confirmation=True)

        if intent == "sentiment":
            texts, ids = [], []
            for t in tickers:
                data = self.service.sentiment(t)
                texts.append(R.sentiment_text(self.db.company(t), data["articles"], self.db.is_deleted(t)))
                ids += [a["article_id"] for a in data["articles"]]
            return _resp("sentiment", tickers, "\n\n".join(texts), article_ids=ids)

        if intent == "compare":
            rows, ids = [], []
            for t in tickers:
                events = self.service.timeline(t)["events"]
                arts = self.service.sentiment(t)["articles"]
                rows.append((self.db.company(t), events, arts, self.db.is_deleted(t)))
                ids += [i for e in events for i in e["article_ids"]]
            return _resp("compare", tickers, R.compare_text(rows), article_ids=ids)

        # timeline
        texts, ids = [], []
        for t in tickers:
            events = self.service.timeline(t)["events"]
            texts.append(R.timeline_text(self.db.company(t), events, self.db.is_deleted(t)))
            ids += [i for e in events for i in e["article_ids"]]
        return _resp("timeline", tickers, "\n\n".join(texts), article_ids=ids)

    def _do_delete(self, tickers: list[str], state: dict) -> dict:
        for t in tickers:
            self.service.delete(t)
        labels = ", ".join(R.company_label(self.db.company(t)) for t in tickers)
        state["last_tickers"] = tickers
        return _resp("delete", tickers, R.DELETED.format(labels=labels))

    def _names(self, companies: list[dict]) -> str:
        return ", ".join(R.company_label(c) for c in companies if not self.db.is_deleted(c["ticker"]))


def _resp(intent: str, tickers: list[str], reply: str, article_ids: list[str] | None = None,
          needs_confirmation: bool = False) -> dict:
    return {
        "intent": intent,
        "tickers": [] if intent == "out_of_scope" else list(tickers),
        "reply": reply,
        "article_ids": list(dict.fromkeys(article_ids or [])),
        "needs_confirmation": needs_confirmation,
    }
