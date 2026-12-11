"""End to end against the real feed server (unmodified feed/server.py and data.json)."""
from fastapi.testclient import TestClient


def test_ingest_from_flaky_feed(feed_server, tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "e2e.db"))
    monkeypatch.setattr("app.llm.get_client", lambda: None)
    import importlib

    import app.config
    import app.main
    importlib.reload(app.config)
    importlib.reload(app.main)
    client = TestClient(app.main.app)
    client.post("/reset")
    first = client.post("/ingest", json={"feed_url": feed_server}).json()
    second = client.post("/ingest", json={"feed_url": feed_server}).json()
    assert first == second                     # idempotent
    assert first["rejected"] == ["n011", "n017", "n023"]
    events = client.get("/companies/KOVM/timeline").json()["events"]
    recalls = [e for e in events if e["event_type"] == "recall"]
    assert len(recalls) == 1 and recalls[0]["value"] == 21000
    assert client.get("/companies/NOPE/timeline").status_code == 404
