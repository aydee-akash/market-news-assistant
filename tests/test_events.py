from tests.conftest import COMPANIES, article, load


def test_duplicates_corrections_withdrawals(service):
    load(service, COMPANIES, [
        article("a1", "Acme Motors recalls 5,800 scooters over brake faults.", date="2026-11-01T09:00:00+05:30"),
        article("a2", "(Syndicated) Acme Motors recalls 5,800 scooters over brake faults.", date="2026-11-01T11:00:00+05:30"),
        article("a3", "Correction: the Acme Motors recall covers 8,500 units, not 5,800 as reported.", date="2026-11-03T09:00:00+05:30"),
        article("a4", "Acme Motors won an order worth 90 crore.", date="2026-11-04T09:00:00+05:30"),
        article("a4", "Withdrawn.", version=2, status="withdrawn", date="2026-11-04T09:00:00+05:30"),
        article("a5", "Acme Motors is in talks to acquire a battery firm, sources said.", date="2026-11-05T09:00:00+05:30"),
        article("a6", "Acme Motors denied it will acquire any battery firm.", date="2026-11-07T09:00:00+05:30"),
    ])
    events = service.timeline("ACME")["events"]
    assert [e["event_type"] for e in events] == ["recall", "acquisition"]
    recall, acq = events
    assert recall["value"] == 8500 and recall["article_ids"] == ["a1", "a2", "a3"] and recall["status"] == "confirmed"
    assert acq["status"] == "denied" and acq["article_ids"] == ["a5", "a6"]
    assert all(a["article_id"] != "a4" for a in service.sentiment("ACME")["articles"])


def test_same_type_far_apart_stays_separate(service):
    load(service, COMPANIES, [
        article("r1", "Acme Motors reported a profit of 40 crore.", date="2026-08-01T09:00:00+05:30"),
        article("r2", "Acme Motors reported a profit of 55 crore.", date="2026-11-01T09:00:00+05:30"),
    ])
    assert len(service.timeline("ACME")["events"]) == 2


def test_delete_keeps_other_companies(service):
    load(service, COMPANIES, [article("m1", "Acme Motors won an order. Coral Labs lost a client.")])
    service.delete("ACME")
    assert service.timeline("ACME")["events"] == [] and service.sentiment("ACME")["articles"] == []
    assert service.sentiment("CORA")["articles"]
    service.rebuild()  # re-deriving (e.g. a new ingest) must not bring the company back
    assert service.sentiment("ACME")["articles"] == []
