"""First-party career adapter: ashby.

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


def ashby_records(payload, source: FirstPartySource) -> list[dict]:
    """Normalize Ashby's documented public Job Postings API response."""
    if not isinstance(payload, dict) or not isinstance(payload.get("jobs"), list):
        raise FirstPartySourceError("Ashby payload requires a jobs array")
    _enforce_record_cap(payload["jobs"], source, "Ashby payload")
    records = []
    for item in payload["jobs"]:
        if not isinstance(item, dict):
            raise FirstPartySourceError("Ashby jobs must be objects")
        if item.get("isListed") is False:
            continue
        job_url = str(item.get("jobUrl") or "")
        source_id = job_url.rstrip("/").rsplit("/", 1)[-1]
        raw_address = item.get("address")
        address = raw_address.get("postalAddress", {}) if isinstance(raw_address, dict) else {}
        location = item.get("location")
        if not location and isinstance(address, dict):
            location = ", ".join(
                str(address.get(key)) for key in (
                    "addressLocality", "addressRegion", "addressCountry"
                ) if address.get(key)
            )
        records.append(_base_record(
            source,
            source_id=source_id,
            url=item.get("applyUrl") or job_url,
            title=item.get("title") or "",
            description=item.get("descriptionPlain") or item.get("descriptionHtml") or "",
            location=location,
            date_posted=_iso_date(item.get("publishedAt")),
            remote=bool(item.get("isRemote")),
            workplace_mode=item.get("workplaceType"),
            employment_type=str(item.get("employmentType") or "") or None,
            requisition_id=source_id or None,
        ))
    return records
