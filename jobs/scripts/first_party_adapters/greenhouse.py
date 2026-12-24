"""First-party career adapter: greenhouse.

Moved unchanged from first_party_sources.py.
"""

from __future__ import annotations

from first_party_adapters.base import (
    FirstPartySource,
    FirstPartySourceError,
    _base_record,
    _enforce_record_cap,
    _iso_date,
)


def greenhouse_records(payload, source: FirstPartySource) -> list[dict]:
    if not isinstance(payload, dict) or not isinstance(payload.get("jobs"), list):
        raise FirstPartySourceError("Greenhouse payload requires a jobs array")
    _enforce_record_cap(payload["jobs"], source, "Greenhouse payload")
    records = []
    for item in payload["jobs"]:
        if not isinstance(item, dict):
            raise FirstPartySourceError("Greenhouse jobs must be objects")
        location = item.get("location", {}).get("name") if isinstance(item.get("location"), dict) else None
        records.append(_base_record(
            source,
            source_id=str(item.get("id") or ""),
            url=item.get("absolute_url") or "",
            title=item.get("title") or "",
            description=item.get("content") or "",
            location=location,
            # updated_at is deliberately not treated as a genuine posting date.
            date_posted=_iso_date(item.get("first_published")),
            remote="remote" in str(location or "").casefold(),
            workplace_mode=location,
            requisition_id=str(item.get("requisition_id") or "") or None,
        ))
    return records
