import json
import pathlib
import socket
import subprocess
import sys
import time

import pytest

from app.db import Database
from app.ingest.validate import select_latest
from app.nlp.text import clean_body
from app.service import Service

ROOT = pathlib.Path(__file__).resolve().parent.parent

COMPANIES = [
    {"ticker": "ACME", "name": "Acme Motors", "aliases": ["Acme"]},
    {"ticker": "BLUP", "name": "Bluepeak Power", "aliases": ["Bluepeak"]},
    {"ticker": "BLUF", "name": "Bluepeak Finance", "aliases": ["Bluepeak"]},
    {"ticker": "CORA", "name": "Coral Labs", "aliases": ["Coral"]},
]


def article(id, body, headline="Headline", version=1, status="published", date="2026-11-01T10:00:00+05:30"):
    return {"id": id, "version": version, "status": status, "headline": headline, "body": body,
            "source": "Test Wire", "published_at": date}


def load(service: Service, companies, records):
    service.db.upsert_companies(companies)
    latest, rejected = select_latest(records)
    for a in latest.values():
        service.db.upsert_article(a, clean_body(a["body"]))
    service.rebuild()
    return rejected


@pytest.fixture
def service(monkeypatch):
    monkeypatch.setattr("app.llm.get_client", lambda: None)
    monkeypatch.setattr("app.llm.classify_message", lambda *a, **k: None)
    return Service(Database(":memory:"))


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="session")
def feed_server():
    """The real, unmodified feed server from feed/server.py on a free port."""
    port = free_port()
    proc = subprocess.Popen([sys.executable, str(ROOT / "feed" / "server.py"), "--port", str(port)],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(50):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
            break
        except OSError:
            time.sleep(0.1)
    yield f"http://127.0.0.1:{port}"
    proc.terminate()
