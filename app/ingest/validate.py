"""Record validation, following API_CONTRACT.md.

Reject a record that lacks id, headline or body (or has them empty), or whose
published_at is not ISO 8601. The highest version of an id wins.
"""
import re
from datetime import datetime

# ISO 8601 date-time: 2026-11-02T09:30:00+05:30, ...Z, fractional seconds, or a bare date.
_ISO_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}"
    r"([T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?)?$"
)


def is_iso8601(value) -> bool:
    if not isinstance(value, str) or not _ISO_RE.match(value.strip()):
        return False
    try:
        datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return False
    return True


def _non_empty_str(value) -> bool:
    return isinstance(value, str) and value.strip() != ""


def validate_record(record) -> tuple[dict | None, str | None]:
    """Return (clean_record, None) when valid, else (None, reason)."""
    if not isinstance(record, dict):
        return None, "not an object"
    for field in ("id", "headline", "body"):
        if not _non_empty_str(record.get(field)):
            return None, f"missing or empty {field}"
    if not is_iso8601(record.get("published_at")):
        return None, "published_at is not ISO 8601"
    version = record.get("version", 1)
    try:
        version = int(version)
    except (TypeError, ValueError):
        return None, "bad version"
    status = str(record.get("status") or "published").strip().lower()
    if status not in ("published", "withdrawn"):
        return None, "bad status"
    return {
        "id": record["id"].strip(),
        "version": version,
        "status": status,
        "headline": record["headline"].strip(),
        "body": record["body"],
        "source": record.get("source") if isinstance(record.get("source"), str) else None,
        "published_at": record["published_at"].strip(),
    }, None


def record_id(record) -> str | None:
    if isinstance(record, dict) and isinstance(record.get("id"), str) and record["id"].strip():
        return record["id"].strip()
    return None


def select_latest(records: list) -> tuple[dict[str, dict], list[str]]:
    """Validate every record and keep the highest valid version of each id.

    Returns (latest_by_id, rejected_ids). An id is reported as rejected only if
    none of its records were valid, so a bad duplicate of a good article does
    not make the good article look rejected.
    """
    latest: dict[str, dict] = {}
    bad_ids: set[str] = set()
    for raw in records:
        clean, _reason = validate_record(raw)
        if clean is None:
            rid = record_id(raw)
            if rid:
                bad_ids.add(rid)
            continue
        current = latest.get(clean["id"])
        if current is None or clean["version"] > current["version"]:
            latest[clean["id"]] = clean
    rejected = sorted(bad_ids - set(latest))
    return latest, rejected
