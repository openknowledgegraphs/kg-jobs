"""First-party career adapter: microsoft_research.

Moved unchanged from first_party_sources.py.
"""

from __future__ import annotations

import html
import re

from first_party_adapters.base import (
    FirstPartySource,
    FirstPartySourceError,
    MICROSOFT_RESEARCH_ADAPTER,
    _base_record,
    _iso_date,
    _strip_html,
)


def microsoft_research_records(payload, source: FirstPartySource) -> list[dict]:
    if source.adapter != MICROSOFT_RESEARCH_ADAPTER or not isinstance(payload, dict):
        raise FirstPartySourceError("Microsoft Research payload requires its reviewed adapter")
    pages = payload.get("listingPages")
    batches = payload.get("requestBatches")
    if not isinstance(pages, list) or not pages or not isinstance(batches, list):
        raise FirstPartySourceError("Microsoft Research payload is incomplete")
    total = None
    max_pages = None
    listings: dict[str, dict] = {}
    supplied_pages = set()
    for page in pages:
        if not isinstance(page, dict) or not isinstance(page.get("posts"), list):
            raise FirstPartySourceError("Microsoft Research listing page is malformed")
        if total is None:
            total, max_pages = page.get("foundPosts"), page.get("maxPages")
        if page.get("foundPosts") != total or page.get("maxPages") != max_pages:
            raise FirstPartySourceError("Microsoft Research totals changed during pagination")
        page_number = page.get("page")
        if not isinstance(page_number, int) or page_number < 1 or page_number in supplied_pages:
            raise FirstPartySourceError("Microsoft Research page identity is malformed")
        supplied_pages.add(page_number)
        for item in page["posts"]:
            source_id = str(item.get("id") or "") if isinstance(item, dict) else ""
            if (
                not re.fullmatch(r"[1-9]\d*", source_id)
                or item.get("type") != "msr-job-opportunity"
                or item.get("status") != "publish"
                or source_id in listings
            ):
                raise FirstPartySourceError("Microsoft Research listing item is malformed")
            slug = str(item.get("slug") or "")
            permalink = str(item.get("permalink") or "")
            research_url = (
                f"https://www.microsoft.com/en-us/research/opportunity/{slug}/"
            )
            apply_url = str(item.get("applyUrl") or "")
            url = str(item.get("recordUrl") or "")
            if (
                not re.fullmatch(r"(?:[a-z0-9-]|%[0-9a-f]{2})+", slug)
                or not permalink
                or permalink not in {research_url, apply_url}
                or url != (apply_url or research_url)
                or len(_strip_html(str(item.get("content") or ""))) < 80
            ):
                raise FirstPartySourceError(
                    "Microsoft Research complete API record violates its exact "
                    "permalink/content contract (contentBytes="
                    f"{len(_strip_html(str(item.get('content') or '')).encode('utf-8'))})"
                )
            if apply_url and not re.fullmatch(
                r"https://apply\.careers\.microsoft\.com/careers/job/[1-9]\d*",
                apply_url,
            ):
                raise FirstPartySourceError("Microsoft Research apply URL escaped its exact host/path")
            listings[source_id] = item
    if (
        not isinstance(total, int) or total < 0 or total > source.max_records_per_run
        or not isinstance(max_pages, int) or max_pages < 1
        or supplied_pages != set(range(1, max_pages + 1))
        or len(listings) != total
    ):
        raise FirstPartySourceError("Microsoft Research listing pagination is partial")
    if (
        any(
            not isinstance(batch, dict)
            or batch.get("listingRequests", 0) + batch.get("detailRequests", 0)
            > source.max_requests_per_batch
            for batch in batches
        )
        or sum(row.get("listingRequests", 0) for row in batches) != len(pages)
        or sum(row.get("detailRequests", 0) for row in batches) != 0
        or len(pages) > source.max_requests_per_run
    ):
        raise FirstPartySourceError("Microsoft Research request batches violate the cap")
    records = []
    for source_id in sorted(listings, key=int):
        listing = listings[source_id]
        title = html.unescape(str(listing.get("title") or ""))
        description = str(listing.get("content") or "")
        location = " | ".join(
            str(value) for value in listing.get("locations", []) if value
        ) or None
        employment_type = " | ".join(
            str(value) for value in listing.get("opportunityTypes", []) if value
        ) or None
        apply_url = str(listing.get("applyUrl") or "")
        records.append(_base_record(
            source, source_id=source_id, url=listing["recordUrl"], title=title,
            description=description, location=location,
            date_posted=_iso_date(listing.get("date")), valid_through=None,
            remote="remote" in str(location or "").casefold(),
            workplace_mode=location, employment_type=employment_type,
            requisition_id=apply_url.rsplit("/", 1)[-1] if apply_url else None,
        ))
    return records
