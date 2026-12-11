"""Client for the news feed. The feed is unreliable on purpose:
rate limits (429 + Retry-After), 5xx errors, slow responses, truncated JSON,
overlapping pages. Every request goes through `_get_json`, which retries.
"""
import logging
import time
from urllib.parse import urlsplit, urlunsplit

import httpx

from app import config

log = logging.getLogger("feed")


class FeedError(RuntimeError):
    pass


def resolve_base_url(feed_url: str) -> str:
    """Apply FEED_URL_OVERRIDE (used in Docker, where localhost is the container)."""
    if config.FEED_URL_OVERRIDE:
        return config.FEED_URL_OVERRIDE.rstrip("/")
    parts = urlsplit(feed_url.strip())
    if not parts.scheme or not parts.netloc:
        raise FeedError(f"invalid feed_url: {feed_url!r}")
    return urlunsplit((parts.scheme, parts.netloc, parts.path.rstrip("/"), "", ""))


class FeedClient:
    def __init__(self, base_url: str, api_key: str | None = None, sleep=time.sleep):
        self.base_url = base_url.rstrip("/")
        self.sleep = sleep  # injectable so tests can run fast
        self.http = httpx.Client(
            headers={"X-Api-Key": api_key or config.FEED_API_KEY},
            timeout=httpx.Timeout(config.FEED_TIMEOUT_S, connect=3.0),
        )
        self.stats = {"requests": 0, "retries": 0}

    def close(self):
        self.http.close()

    def _get_json(self, path: str, params: dict | None = None) -> dict:
        last_error = "unknown"
        for attempt in range(1, config.FEED_MAX_ATTEMPTS + 1):
            self.stats["requests"] += 1
            wait = min(0.5 * 2 ** (attempt - 1), 8.0)  # exponential backoff
            try:
                resp = self.http.get(self.base_url + path, params=params)
            except httpx.TimeoutException:
                last_error = "timeout"
            except httpx.TransportError as exc:
                last_error = f"transport error: {exc}"
            else:
                if resp.status_code == 200:
                    try:
                        data = resp.json()
                    except ValueError:
                        last_error = "invalid JSON (truncated response?)"
                    else:
                        if isinstance(data, dict):
                            return data
                        last_error = "JSON is not an object"
                elif resp.status_code == 429:
                    last_error = "rate limited"
                    wait = _retry_after(resp, default=wait)
                elif resp.status_code >= 500:
                    last_error = f"server error {resp.status_code}"
                else:
                    # 4xx other than 429 will not get better by retrying.
                    raise FeedError(f"GET {path} -> {resp.status_code}: {resp.text[:200]}")
            if attempt < config.FEED_MAX_ATTEMPTS:
                self.stats["retries"] += 1
                log.info("GET %s %s failed (%s), retry %d in %.1fs", path, params or "", last_error, attempt, wait)
                self.sleep(wait)
        raise FeedError(f"GET {path} {params or ''} failed after {config.FEED_MAX_ATTEMPTS} attempts: {last_error}")

    def companies(self) -> list:
        data = self._get_json("/v1/companies")
        companies = data.get("companies")
        if not isinstance(companies, list):
            raise FeedError("companies response has no list")
        out = []
        for c in companies:
            if isinstance(c, dict) and isinstance(c.get("ticker"), str) and isinstance(c.get("name"), str):
                aliases = [a for a in (c.get("aliases") or []) if isinstance(a, str) and a.strip()]
                out.append({"ticker": c["ticker"].strip().upper(), "name": c["name"].strip(), "aliases": aliases})
        return out

    def all_articles(self) -> list:
        """Follow next_cursor until it is null. Returns raw records (may contain repeats)."""
        records: list = []
        cursor = None
        seen_cursors = set()
        for _ in range(config.FEED_MAX_PAGES):
            data = self._get_json("/v1/news", {"cursor": cursor} if cursor is not None else None)
            page = data.get("articles")
            if isinstance(page, list):
                records.extend(page)
            nxt = data.get("next_cursor")
            if nxt is None or nxt == "":
                return records
            nxt = str(nxt)
            if nxt in seen_cursors:  # guard against a cursor loop
                raise FeedError(f"cursor loop at {nxt}")
            seen_cursors.add(nxt)
            cursor = nxt
        raise FeedError("too many pages")


def _retry_after(resp: httpx.Response, default: float) -> float:
    value = resp.headers.get("Retry-After", "")
    try:
        return max(0.0, min(float(value), 60.0))
    except ValueError:
        return default
