"""First-party career adapter: ukg.

Moved unchanged from first_party_sources.py.
"""

from __future__ import annotations

from urllib.parse import urlencode, urlparse, urlunparse

from first_party_adapters.base import (
    FirstPartySource,
    FirstPartySourceError,
    UKG_ADAPTER,
    _base_record,
    _enforce_record_cap,
    _iso_date,
    _strip_html,
)


def ukg_records(payload, source: FirstPartySource) -> list[dict]:
    if source.adapter != UKG_ADAPTER or not isinstance(payload, dict):
        raise FirstPartySourceError("UKG payload requires its reviewed adapter")
    listing = payload.get("listing")
    details = payload.get("details")
    if not isinstance(listing, dict) or not isinstance(listing.get("opportunities"), list):
        raise FirstPartySourceError("UKG listing requires opportunities")
    if listing.get("totalCount") != len(listing["opportunities"]):
        raise FirstPartySourceError("UKG listing is partial")
    _enforce_record_cap(listing["opportunities"], source, "listing")
    if not isinstance(details, list):
        raise FirstPartySourceError("UKG payload requires hydrated details")
    by_id = {str(row.get("Id") or ""): row for row in details if isinstance(row, dict)}
    expected = {str(row.get("Id") or "") for row in listing["opportunities"]}
    if set(by_id) != expected or "" in expected or len(by_id) != len(details):
        raise FirstPartySourceError("UKG details do not exactly match discovery")
    endpoint = urlparse(source.endpoint)
    board_prefix = endpoint.path.split("/JobBoardView/", 1)[0]
    records = []
    for item in listing["opportunities"]:
        job_id = str(item["Id"])
        detail = by_id[job_id]
        description = str(detail.get("Description") or detail.get("BriefDescription") or "")
        if len(_strip_html(description)) < 80 or _strip_html(detail.get("Title")) != _strip_html(item.get("Title")):
            raise FirstPartySourceError("UKG detail lacks complete reviewed content")
        locations = detail.get("Locations") if isinstance(detail.get("Locations"), list) else item.get("Locations", [])
        location_parts = []
        for location in locations or []:
            address = location.get("Address", {}) if isinstance(location, dict) else {}
            location_parts.extend(str(address.get(key)) for key in ("City", "State", "Country") if address.get(key))
        location = ", ".join(location_parts)
        url = urlunparse(endpoint._replace(
            path=f"{board_prefix}/OpportunityDetail", query=urlencode({"opportunityId": job_id})
        ))
        records.append(_base_record(
            source, source_id=job_id, url=url, title=detail.get("Title") or "",
            description=description, location=location or None,
            date_posted=_iso_date(detail.get("PostedDate") or item.get("PostedDate")),
            remote="remote" in location.casefold(), workplace_mode=location,
            employment_type="FULL_TIME" if detail.get("FullTime") else None,
            requisition_id=str(detail.get("RequisitionNumber") or "") or None,
        ))
    return records
