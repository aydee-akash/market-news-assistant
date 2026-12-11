from app.ingest.validate import is_iso8601, select_latest
from tests.conftest import article


def test_iso8601():
    assert is_iso8601("2026-11-02T09:30:00+05:30")
    assert is_iso8601("2026-11-02T09:30:00Z")
    assert is_iso8601("2026-11-02")
    assert not is_iso8601("05/11/2026")
    assert not is_iso8601("")
    assert not is_iso8601(None)


def test_rejects_invalid_and_keeps_highest_version():
    records = [
        article("a1", "body v1"),
        article("a1", "body v2", version=2),
        article("a1", "body v1 again"),               # repeat of an old version
        {"id": "bad1", "headline": "", "body": "x", "published_at": "2026-11-01"},
        {"id": "bad2", "headline": "h", "published_at": "2026-11-01"},
        {"id": "bad3", "headline": "h", "body": "x", "published_at": "1/2/2026"},
        {"headline": "no id", "body": "x", "published_at": "2026-11-01"},
        "not even an object",
    ]
    latest, rejected = select_latest(records)
    assert latest["a1"]["version"] == 2 and latest["a1"]["body"] == "body v2"
    assert rejected == ["bad1", "bad2", "bad3"]


def test_invalid_newer_version_does_not_reject_valid_id():
    latest, rejected = select_latest([article("a1", "ok"), {"id": "a1", "version": 2, "headline": "", "body": "x",
                                                             "published_at": "2026-11-01"}])
    assert "a1" in latest and rejected == []
