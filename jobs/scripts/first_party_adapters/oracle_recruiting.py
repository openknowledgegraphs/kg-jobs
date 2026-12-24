"""First-party career adapter: oracle_recruiting.

Moved unchanged from first_party_sources.py.
"""

from __future__ import annotations

import re

from first_party_adapters.base import (
    FirstPartySource,
    FirstPartySourceError,
    ORACLE_RECRUITING_ADAPTER,
    _base_record,
    _enforce_record_cap,
    _iso_date,
    _strip_html,
)


def oracle_recruiting_records(payload, source: FirstPartySource) -> list[dict]:
    if source.adapter != ORACLE_RECRUITING_ADAPTER or not isinstance(payload, dict):
        raise FirstPartySourceError("Oracle Recruiting payload requires its reviewed adapter")
    pages = payload.get("listingPages")
    details = payload.get("details")
    if not isinstance(pages, list) or not pages or not isinstance(details, list):
        raise FirstPartySourceError("Oracle Recruiting payload requires listings and details")
    if len(pages) + len(details) > source.max_requests_per_run:
        raise FirstPartySourceError("Oracle Recruiting payload exceeds its request cap")
    total = None
    discovered = {}
    for page in pages:
        if not isinstance(page, dict) or not isinstance(page.get("requisitionList"), list):
            raise FirstPartySourceError("Oracle Recruiting listing page is malformed")
        if page.get("SiteNumber") != source.tenant or page.get("Keyword") != "knowledge graph":
            raise FirstPartySourceError("Oracle Recruiting listing escaped its reviewed site/query")
        if not isinstance(page.get("TotalJobsCount"), int) or page["TotalJobsCount"] < 0:
            raise FirstPartySourceError("Oracle Recruiting total is malformed")
        if total is None:
            total = page["TotalJobsCount"]
        elif page["TotalJobsCount"] != total:
            raise FirstPartySourceError("Oracle Recruiting total changed during pagination")
        for item in page["requisitionList"]:
            source_id = str(item.get("Id") or "") if isinstance(item, dict) else ""
            if not re.fullmatch(r"[1-9]\d*", source_id) or source_id in discovered:
                raise FirstPartySourceError("Oracle Recruiting listing ID is invalid or duplicated")
            discovered[source_id] = item
    if total != len(discovered):
        raise FirstPartySourceError(
            f"Oracle Recruiting listing is partial ({len(discovered)} of {total})"
        )
    _enforce_record_cap(list(discovered), source, "Oracle Recruiting listing")
    by_id = {}
    for detail in details:
        source_id = str(detail.get("Id") or "") if isinstance(detail, dict) else ""
        if not re.fullmatch(r"[1-9]\d*", source_id) or source_id in by_id:
            raise FirstPartySourceError("Oracle Recruiting detail is invalid or duplicated")
        by_id[source_id] = detail
    if set(by_id) != set(discovered):
        raise FirstPartySourceError("Oracle Recruiting details do not match discovery")
    records = []
    for source_id in sorted(discovered, key=int):
        detail = by_id[source_id]
        description = str(detail.get("ExternalDescriptionStr") or "")
        if len(_strip_html(description)) < 80:
            raise FirstPartySourceError("Oracle Recruiting detail lacks a full external description")
        url = (
            f"https://{source.allowed_host}/hcmUI/CandidateExperience/en/sites/"
            f"{source.tenant}/job/{source_id}/"
        )
        location = str(detail.get("PrimaryLocation") or "") or None
        records.append(_base_record(
            source, source_id=source_id, url=url,
            title=str(detail.get("Title") or discovered[source_id].get("Title") or ""),
            description=description, location=location,
            date_posted=_iso_date(detail.get("ExternalPostedStartDate")),
            valid_through=_iso_date(detail.get("ExternalPostedEndDate")),
            remote="remote" in str(location or "").casefold(),
            workplace_mode=str(detail.get("WorkplaceType") or "") or location,
            employment_type=str(detail.get("JobSchedule") or "") or None,
            requisition_id=source_id,
        ))
    return records
