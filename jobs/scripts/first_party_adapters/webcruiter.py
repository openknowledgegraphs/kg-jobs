"""First-party career adapter: webcruiter.

Moved unchanged from first_party_sources.py.
"""

from __future__ import annotations

import re

from first_party_adapters.base import (
    FirstPartySource,
    FirstPartySourceError,
    WEBCRUITER_ADAPTER,
    _ClassContainerParser,
    _base_record,
    _enforce_record_cap,
    _iso_date,
)


def _webcruiter_date(value) -> str | None:
    if value is None or value == "":
        return None
    match = re.fullmatch(r"(\d{2})\.(\d{2})\.(\d{4})", str(value))
    if match:
        return f"{match.group(3)}-{match.group(2)}-{match.group(1)}"
    return _iso_date(value)


def webcruiter_records(payload, source: FirstPartySource) -> list[dict]:
    if source.adapter != WEBCRUITER_ADAPTER:
        raise FirstPartySourceError("Webcruiter records require the Webcruiter adapter")
    if not isinstance(payload, dict) or "listing" not in payload or "details" not in payload:
        raise FirstPartySourceError(
            "Webcruiter payload requires listing data and full hydrated details"
        )
    listing = payload.get("listing")
    details = payload.get("details")
    if not isinstance(listing, dict) or not isinstance(listing.get("Data"), list):
        raise FirstPartySourceError("Webcruiter payload requires a Data array")
    total = listing.get("Total")
    if not isinstance(total, int) or total < 0 or total != len(listing["Data"]):
        raise FirstPartySourceError("Webcruiter response total is malformed or partial")
    _enforce_record_cap(listing["Data"], source, "payload")
    detail_by_id = {}
    if not isinstance(details, list):
        raise FirstPartySourceError("Webcruiter detail payload must be an array")
    for detail in details:
        if not isinstance(detail, dict) or not isinstance(detail.get("html"), str):
            raise FirstPartySourceError("Webcruiter details require ID and HTML")
        detail_id = str(detail.get("id") or "")
        if detail_id in detail_by_id:
            raise FirstPartySourceError("Webcruiter detail payload contains a duplicate ID")
        detail_by_id[detail_id] = detail["html"]
    if set(detail_by_id) != {str(item.get("Id") or "") for item in listing["Data"]}:
        raise FirstPartySourceError("Webcruiter details do not exactly match discovery")
    records = []
    seen = set()
    for item in listing["Data"]:
        if not isinstance(item, dict):
            raise FirstPartySourceError("Webcruiter entries must be objects")
        source_id = str(item.get("Id") or "")
        if not re.fullmatch(r"[1-9]\d*", source_id) or source_id in seen:
            raise FirstPartySourceError("Webcruiter entry has an invalid or duplicate ID")
        seen.add(source_id)
        if str(item.get("TenantId") or "") != source.tenant:
            raise FirstPartySourceError("Webcruiter entry escaped the reviewed companylock")
        description = str(item.get("Presentation") or "")
        detail_parser = _WebcruiterDetailParser()
        detail_parser.feed(detail_by_id[source_id])
        description = detail_parser.description
        if detail_parser.container_count < 1 or len(description) < 80:
            raise FirstPartySourceError(
                "Webcruiter detail lacks complete reviewed job-description containers"
            )
        records.append(_base_record(
            source,
            source_id=source_id,
            url=str(item.get("OpenAdvertUrl") or ""),
            title=str(item.get("Heading") or ""),
            description=description,
            location=str(item.get("Workplace") or "") or None,
            date_posted=_webcruiter_date(item.get("PublishedDate")),
            valid_through=_iso_date(item.get("ApplicationDeadline")),
            employment_type=str(item.get("JobType") or "") or None,
            requisition_id=None,
        ))
    return records


class _WebcruiterDetailParser(_ClassContainerParser):
    def __init__(self):
        super().__init__({"we-editable", "disabled", "we-bullets"})
