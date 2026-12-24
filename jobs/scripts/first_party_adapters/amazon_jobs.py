"""First-party career adapter: amazon_jobs.

Moved unchanged from first_party_sources.py.
"""

from __future__ import annotations

import re

from first_party_adapters.base import (
    AMAZON_JOBS_ADAPTER,
    FirstPartySource,
    FirstPartySourceError,
    _base_record,
    _enforce_record_cap,
    _english_month_date,
    _strip_html,
)


def amazon_jobs_records(payload, source: FirstPartySource) -> list[dict]:
    if source.adapter != AMAZON_JOBS_ADAPTER or not isinstance(payload, dict):
        raise FirstPartySourceError("Amazon Jobs payload requires its reviewed adapter")
    pages = payload.get("listingPages")
    if not isinstance(pages, list) or not pages:
        raise FirstPartySourceError("Amazon Jobs payload requires listing pages")
    if len(pages) > source.max_requests_per_run:
        raise FirstPartySourceError("Amazon Jobs payload exceeds its request cap")
    total = None
    jobs = {}
    for page in pages:
        if not isinstance(page, dict) or not isinstance(page.get("jobs"), list):
            raise FirstPartySourceError("Amazon Jobs listing page is malformed")
        hits = page.get("hits")
        if not isinstance(hits, int) or hits < 0:
            raise FirstPartySourceError("Amazon Jobs total is malformed")
        if total is None:
            total = hits
        elif hits != total:
            raise FirstPartySourceError("Amazon Jobs total changed during pagination")
        for item in page["jobs"]:
            source_id = str(item.get("id_icims") or "") if isinstance(item, dict) else ""
            if not re.fullmatch(r"[1-9]\d*", source_id) or source_id in jobs:
                raise FirstPartySourceError("Amazon Jobs record ID is invalid or duplicated")
            jobs[source_id] = item
    if total != len(jobs):
        raise FirstPartySourceError(f"Amazon Jobs listing is partial ({len(jobs)} of {total})")
    _enforce_record_cap(list(jobs), source, "Amazon Jobs listing")
    records = []
    for source_id in sorted(jobs, key=int):
        item = jobs[source_id]
        path = str(item.get("job_path") or "")
        if not re.fullmatch(rf"/en/jobs/{re.escape(source_id)}/[a-z0-9-]+", path):
            raise FirstPartySourceError("Amazon Jobs record has an invalid canonical path")
        description = "\n\n".join(
            str(item.get(field) or "")
            for field in ("description", "basic_qualifications", "preferred_qualifications")
            if item.get(field)
        )
        if len(_strip_html(description)) < 80:
            raise FirstPartySourceError("Amazon Jobs record lacks a full description")
        location = str(item.get("location") or "") or None
        records.append(_base_record(
            source, source_id=source_id,
            url=f"https://{source.allowed_host}{path}",
            title=str(item.get("title") or ""), description=description,
            location=location, date_posted=_english_month_date(item.get("posted_date")),
            remote="remote" in str(location or "").casefold(),
            employment_type=str(item.get("job_schedule_type") or "") or None,
            requisition_id=source_id,
        ))
    return records
