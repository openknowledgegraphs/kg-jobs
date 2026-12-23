"""First-party career adapter: workday.

Moved unchanged from first_party_sources.py.
"""

from __future__ import annotations

import re

from first_party_adapters.base import (
    FirstPartySource,
    FirstPartySourceError,
    WORKDAY_ADAPTER,
    WORKDAY_QUERY_ADAPTER,
    _base_record,
    _enforce_record_cap,
    _iso_date,
    _strip_html,
)


def _workday_unavailable_id(item, source):
    # Accenture's public feed sometimes exposes only these two bullet fields.
    # Preserve this exact shape as unavailable evidence, never invent a URL.
    if source.key != "first-party-accenture" or not isinstance(item, dict) or set(item) != {"bulletFields"}:
        return None
    fields = item["bulletFields"]
    if (isinstance(fields, list) and len(fields) == 2
            and isinstance(fields[0], str) and re.fullmatch(r"R[0-9]+", fields[0])
            and fields[1] == "Location Negotiable"):
        return fields[0]
    return None


def workday_records(payload, source: FirstPartySource) -> list[dict]:
    if source.adapter not in {WORKDAY_ADAPTER, WORKDAY_QUERY_ADAPTER}:
        raise FirstPartySourceError("Workday records require the Workday adapter")
    if not isinstance(payload, dict):
        raise FirstPartySourceError("Workday payload must be an object")
    listings = payload.get("listingPages")
    details = payload.get("details")
    if not isinstance(listings, list) or not listings or not isinstance(details, list):
        raise FirstPartySourceError("Workday payload requires listingPages and details arrays")
    if len(listings) + len(details) > source.max_requests_per_run:
        raise FirstPartySourceError("Workday payload exceeds its complete-run request cap")
    batches = payload.get("requestBatches")
    if batches is not None:
        if (
            not isinstance(batches, list) or not batches
            or any(
                not isinstance(batch, dict)
                or batch.get("listingRequests", 0) + batch.get("detailRequests", 0)
                > source.max_requests_per_batch
                or batch.get("listingRequests", 0) < 0
                or batch.get("detailRequests", 0) < 0
                for batch in batches
            )
            or not len(listings) <= sum(batch["listingRequests"] for batch in batches) <= 3 * len(listings)
            or not len(details) <= sum(batch["detailRequests"] for batch in batches) <= 3 * len(details)
            or sum(batch["listingRequests"] + batch["detailRequests"] for batch in batches) > source.max_requests_per_run
        ):
            raise FirstPartySourceError("Workday request batches violate the per-batch cap")
    discovered: dict[str, dict] = {}
    unavailable = set()
    expected_total = None
    for page in listings:
        if not isinstance(page, dict) or not isinstance(page.get("jobPostings"), list):
            raise FirstPartySourceError("Workday listing page is malformed")
        total = page.get("total")
        if not isinstance(total, int) or total < 0:
            raise FirstPartySourceError("Workday listing total is malformed")
        if expected_total is None:
            expected_total = total
        elif total != expected_total and not (
            source.adapter == WORKDAY_QUERY_ADAPTER and total == 0
        ):
            raise FirstPartySourceError("Workday listing total changed during pagination")
        for item in page["jobPostings"]:
            if not isinstance(item, dict):
                raise FirstPartySourceError("Workday listing entries must be objects")
            unavailable_id = _workday_unavailable_id(item, source)
            if unavailable_id:
                if unavailable_id in unavailable:
                    raise FirstPartySourceError("Workday contains duplicate unavailable requisitions")
                unavailable.add(unavailable_id)
                continue
            external_path = str(item.get("externalPath") or "")
            path_segments = external_path.split("/")
            if (
                not re.fullmatch(r"/job/[^/?#]+(?:/[^/?#]+)?", external_path)
                or len(path_segments) not in {3, 4}
                or any(segment in {".", ".."} for segment in path_segments[2:])
                or external_path in discovered
            ):
                raise FirstPartySourceError(
                    "Workday listing contains an invalid or duplicate job path"
                )
            discovered[external_path] = item
    if sorted(unavailable) != payload.get("unavailableRequisitions", []):
        raise FirstPartySourceError("Workday unavailable requisition evidence does not match listings")
    if expected_total != len(discovered) + len(unavailable):
        raise FirstPartySourceError(
            f"Workday listing is partial ({len(discovered)} of {expected_total})"
        )
    _enforce_record_cap(list(discovered), source, "payload")
    by_path = {}
    for detail in details:
        if (
            not isinstance(detail, dict)
            or not isinstance(detail.get("externalPath"), str)
            or not isinstance(detail.get("payload"), dict)
            or detail["externalPath"] in by_path
        ):
            raise FirstPartySourceError("Workday detail payload is malformed or duplicated")
        by_path[detail["externalPath"]] = detail["payload"]
    if set(by_path) != set(discovered):
        raise FirstPartySourceError("Workday details do not exactly match discovered openings")
    records = []
    for external_path in sorted(discovered):
        detail = by_path[external_path]
        info = detail.get("jobPostingInfo")
        if not isinstance(info, dict):
            raise FirstPartySourceError("Workday detail lacks jobPostingInfo")
        source_id = str(info.get("jobReqId") or "")
        url = str(info.get("externalUrl") or "")
        description = str(info.get("jobDescription") or "")
        if not source_id or len(_strip_html(description)) < 40:
            raise FirstPartySourceError("Workday detail lacks stable requisition ID or description")
        location = str(info.get("location") or discovered[external_path].get("locationsText") or "")
        records.append(_base_record(
            source,
            source_id=source_id,
            url=url,
            title=str(info.get("title") or discovered[external_path].get("title") or ""),
            description=description,
            location=location or None,
            date_posted=_iso_date(info.get("startDate")),
            valid_through=_iso_date(info.get("endDate")),
            remote="remote" in location.casefold(),
            workplace_mode=location,
            employment_type=str(info.get("timeType") or "") or None,
            requisition_id=source_id,
        ))
    return records
