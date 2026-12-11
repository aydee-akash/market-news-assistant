"""Use cases behind the HTTP API: ingest, timeline, sentiment, delete."""
import logging
from concurrent.futures import ThreadPoolExecutor

from app import llm
from app.db import Database
from app.ingest.feed_client import FeedClient, resolve_base_url
from app.ingest.validate import select_latest
from app.nlp.entities import CompanyIndex
from app.nlp.events import build_events
from app.nlp.extract import analyse_article
from app.nlp.text import clean_body

log = logging.getLogger("service")


class Service:
    def __init__(self, db: Database):
        self.db = db
        self._index: CompanyIndex | None = None

    # ---- ingest ----------------------------------------------------------------
    def ingest(self, feed_url: str) -> dict:
        client = FeedClient(resolve_base_url(feed_url))
        try:
            companies = client.companies()
            records = client.all_articles()
        finally:
            client.close()
        self.db.upsert_companies(companies)
        latest, rejected = select_latest(records)
        stored = 0
        for article in latest.values():
            if self.db.upsert_article(article, clean_body(article["body"])):
                stored += 1
        self.rebuild()
        log.info("ingest: %d raw records, %d unique, %d new/updated, rejected %s, feed stats %s",
                 len(records), len(latest), stored, rejected, client.stats)
        return {"stored": len(latest), "rejected": rejected}

    def rebuild(self) -> None:
        """Re-derive all mentions from stored articles. Cheap for rules; LLM answers are cached."""
        companies = self.db.companies()
        self._index = CompanyIndex.build(companies)
        articles = self.db.articles(include_withdrawn=False)
        llm_client = llm.get_client()

        def analyse(article: dict) -> list[dict]:
            rule_mentions = [m.as_dict() for m in analyse_article(article, self._index)]
            if llm_client is None:
                return rule_mentions
            return llm.refine_article(llm_client, self.db, article, companies, rule_mentions)

        mentions: list[dict] = []
        workers = 4 if llm_client is not None else 1  # free LLM tiers rate-limit bursts
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for result in pool.map(analyse, articles):
                mentions.extend(result)
        self.db.replace_mentions(mentions)

    def index(self) -> CompanyIndex:
        if self._index is None:
            self._index = CompanyIndex.build(self.db.companies())
        return self._index

    # ---- queries -------------------------------------------------------------------
    def known_ticker(self, ticker: str) -> bool:
        return self.db.company(ticker) is not None

    def timeline(self, ticker: str) -> dict:
        if self.db.is_deleted(ticker):
            return {"ticker": ticker, "events": []}
        return {"ticker": ticker, "events": build_events(self.db.mentions_for(ticker))}

    def sentiment(self, ticker: str) -> dict:
        if self.db.is_deleted(ticker):
            return {"ticker": ticker, "articles": []}
        rows = self.db.mentions_for(ticker)
        return {"ticker": ticker, "articles": [
            {"article_id": r["article_id"], "sentiment": r["sentiment"], "quote": r["quote"]} for r in rows
        ]}

    def delete(self, ticker: str) -> int:
        return self.db.delete_ticker(ticker)

    def reset(self) -> None:
        self.db.reset()
        self._index = None
