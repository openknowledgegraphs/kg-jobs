"""First-party career adapter: schema.

Moved unchanged from first_party_sources.py.
"""

from __future__ import annotations

import json
from urllib.parse import urljoin

from first_party_adapters.base import (
    FirstPartySource,
    FirstPartySourceError,
    _JsonLdParser,
    _base_record,
    _enforce_record_cap,
    _iso_date,
    _walk_jsonld,
)


def schema_records(payload: str, source: FirstPartySource) -> list[dict]:
    if not isinstance(payload, str):
        raise FirstPartySourceError("Schema.org source payload must be HTML text")
    parser = _JsonLdParser()
    parser.feed(payload)
    postings = []
    for block in parser.blocks:
        try:
            decoded = json.loads(block)
        except json.JSONDecodeError as exc:
            raise FirstPartySourceError("source contains malformed JSON-LD") from exc
        postings.extend(_walk_jsonld(decoded))
    if not postings:
        if parser.explicitly_reports_no_openings:
            return []
        detail = " contains opening markers but" if parser.contains_opening_marker else ""
        raise FirstPartySourceError(
            f"{source.key} careers page{detail} yielded zero JobPosting records "
            "without an explicit reviewed no-openings statement"
        )
    _enforce_record_cap(postings, source, "Schema.org payload")
    records = []
    for index, item in enumerate(postings, start=1):
        identifier = item.get("identifier")
        if isinstance(identifier, dict):
            identifier = identifier.get("value") or identifier.get("name")
        url = urljoin(source.endpoint, str(item.get("url") or source.endpoint))
        job_location = item.get("jobLocation")
        location = None
        if isinstance(job_location, dict):
            address = job_location.get("address", job_location)
            if isinstance(address, dict):
                location = ", ".join(
                    str(address.get(key)) for key in (
                        "addressLocality", "addressRegion", "addressCountry"
                    ) if address.get(key)
                )
            else:
                location = str(address)
        elif job_location:
            location = str(job_location)
        remote = str(item.get("jobLocationType") or "").upper() == "TELECOMMUTE"
        records.append(_base_record(
            source,
            source_id=str(identifier or item.get("@id") or index),
            url=str(url),
            title=str(item.get("title") or item.get("name") or ""),
            description=str(item.get("description") or ""),
            location=location,
            date_posted=_iso_date(item.get("datePosted")),
            valid_through=_iso_date(item.get("validThrough")),
            remote=remote,
            workplace_mode=item.get("jobLocationType"),
            employment_type=str(item.get("employmentType") or "") or None,
            requisition_id=str(identifier or "") or None,
        ))
    return records
