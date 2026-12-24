"""First-party career adapter: rippling.

Moved unchanged from first_party_sources.py.
"""

from __future__ import annotations

import re
from urllib.parse import urlparse, urlunparse

from first_party_adapters.base import (
    FirstPartySource,
    FirstPartySourceError,
    RIPPLING_ADAPTER,
    RIPPLING_LIST_ENDPOINT,
    _base_record,
    _enforce_record_cap,
    _iso_date,
    _strip_html,
)


_UUID = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
)


def _rippling_job_url(value: str) -> tuple[str, str]:
    parsed = urlparse(value)
    match = re.fullmatch(rf"/topquadrant/jobs/({_UUID.pattern})", parsed.path)
    if (
        parsed.scheme != "https"
        or parsed.hostname != "ats.rippling.com"
        or not match
        or parsed.params
        or parsed.query
        or parsed.fragment
    ):
        raise FirstPartySourceError("TopQuadrant job URL violates the exact Rippling host/path contract")
    return urlunparse(parsed), match.group(1)


def rippling_discovery(payload, source: FirstPartySource) -> list[dict]:
    if (
        source.adapter != RIPPLING_ADAPTER
        or source.key != "first-party-topquadrant"
        or source.endpoint != RIPPLING_LIST_ENDPOINT
        or source.allowed_host != "ats.rippling.com"
    ):
        raise FirstPartySourceError("TopQuadrant discovery source contract changed")
    if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
        raise FirstPartySourceError("TopQuadrant Rippling payload requires an items array")
    items = payload["items"]
    total = payload.get("totalItems")
    total_pages = payload.get("totalPages")
    if (
        isinstance(total, bool)
        or not isinstance(total, int)
        or total < 0
        or total != len(items)
        or total_pages != (1 if total else 0)
    ):
        raise FirstPartySourceError("TopQuadrant Rippling payload is partial or inconsistent")
    _enforce_record_cap(items, source, "Rippling discovery")
    output = []
    seen = set()
    for item in items:
        if not isinstance(item, dict):
            raise FirstPartySourceError("TopQuadrant Rippling jobs must be objects")
        url, job_id = _rippling_job_url(str(item.get("url") or ""))
        if str(item.get("id") or "") != job_id or job_id in seen:
            raise FirstPartySourceError("TopQuadrant Rippling job has an invalid or duplicate ID")
        if not _strip_html(item.get("name")):
            raise FirstPartySourceError("TopQuadrant Rippling job lacks a title")
        seen.add(job_id)
        output.append({**item, "id": job_id, "url": url})
    return sorted(output, key=lambda row: row["id"])


def rippling_records(payload, source: FirstPartySource) -> list[dict]:
    if not isinstance(payload, dict):
        raise FirstPartySourceError("TopQuadrant payload requires discovery and detail records")
    discovered = rippling_discovery(payload.get("listing"), source)
    details = payload.get("details")
    if not isinstance(details, list):
        raise FirstPartySourceError("TopQuadrant Rippling detail payload requires an array")
    _enforce_record_cap(details, source, "Rippling detail payload")
    by_id = {}
    for detail in details:
        if not isinstance(detail, dict):
            raise FirstPartySourceError("TopQuadrant Rippling details must be objects")
        url, url_id = _rippling_job_url(str(detail.get("url") or ""))
        job_id = str(detail.get("uuid") or "")
        if job_id != url_id or job_id in by_id:
            raise FirstPartySourceError("TopQuadrant Rippling detail has an invalid or duplicate ID")
        if detail.get("unlistedFromSearch") is True:
            raise FirstPartySourceError("TopQuadrant Rippling detail is not publicly listed")
        by_id[job_id] = {**detail, "url": url}
    expected = {item["id"] for item in discovered}
    if set(by_id) != expected:
        raise FirstPartySourceError("TopQuadrant Rippling details do not exactly match discovery")
    records = []
    for item in discovered:
        detail = by_id[item["id"]]
        if _strip_html(detail.get("name")) != _strip_html(item.get("name")):
            raise FirstPartySourceError("TopQuadrant Rippling detail title changed after discovery")
        description = detail.get("description")
        if not isinstance(description, dict):
            raise FirstPartySourceError("TopQuadrant Rippling detail lacks a description")
        description_html = " ".join(
            str(description.get(key) or "") for key in ("company", "role")
        )
        if not _strip_html(description_html):
            raise FirstPartySourceError("TopQuadrant Rippling detail has an empty description")
        locations = detail.get("workLocations")
        if not isinstance(locations, list):
            raise FirstPartySourceError("TopQuadrant Rippling detail lacks work locations")
        location = ", ".join(str(value) for value in locations if value)
        employment = detail.get("employmentType")
        employment_type = (
            str(employment.get("id") or employment.get("label") or "") or None
            if isinstance(employment, dict) else None
        )
        records.append(_base_record(
            source,
            source_id=item["id"],
            url=detail["url"],
            title=detail.get("name") or "",
            description=description_html,
            location=location,
            date_posted=_iso_date(detail.get("createdOn")),
            remote="remote" in location.casefold(),
            workplace_mode=location,
            employment_type=employment_type,
            requisition_id=item["id"],
        ))
    return records
