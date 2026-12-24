"""First-party career adapter: lever.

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


def lever_records(payload, source: FirstPartySource) -> list[dict]:
    if not isinstance(payload, list):
        raise FirstPartySourceError("Lever payload requires an array")
    _enforce_record_cap(payload, source, "Lever payload")
    records = []
    for item in payload:
        if not isinstance(item, dict):
            raise FirstPartySourceError("Lever postings must be objects")
        categories = item.get("categories") if isinstance(item.get("categories"), dict) else {}
        location = categories.get("location")
        description = " ".join(
            str(item.get(key) or "") for key in ("descriptionPlain", "additionalPlain")
        )
        records.append(_base_record(
            source,
            source_id=str(item.get("id") or ""),
            url=item.get("applyUrl") or item.get("hostedUrl") or "",
            title=item.get("text") or "",
            description=description,
            location=location,
            date_posted=_iso_date(item.get("createdAt")),
            remote=str(item.get("workplaceType") or "").casefold() == "remote",
            workplace_mode=item.get("workplaceType"),
            employment_type=categories.get("commitment"),
            requisition_id=str(item.get("id") or "") or None,
        ))
    return records
