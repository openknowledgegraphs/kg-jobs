"""First-party career adapter: successfactors.

Moved unchanged from first_party_sources.py.
"""

from __future__ import annotations

import html
import re
from html.parser import HTMLParser
from urllib.parse import quote, unquote

from first_party_adapters.base import (
    FirstPartySource,
    FirstPartySourceError,
    SUCCESSFACTORS_ADAPTER,
    _base_record,
    _date_dmy,
    _enforce_record_cap,
    _strip_html,
)


class _ItempropJobParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.job_scope_count = 0
        self.title_depth = 0
        self.description_depth = 0
        self.title_parts: list[str] = []
        self.description_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        values = {str(key).casefold(): value for key, value in attrs}
        if values.get("itemtype") in {
            "http://schema.org/JobPosting", "https://schema.org/JobPosting"
        }:
            self.job_scope_count += 1
        if self.title_depth:
            self.title_depth += 1
        elif values.get("itemprop") == "title":
            self.title_depth = 1
        if self.description_depth:
            self.description_depth += 1
        elif values.get("itemprop") == "description":
            self.description_depth = 1

    def handle_endtag(self, _tag: str) -> None:
        if self.title_depth:
            self.title_depth -= 1
        if self.description_depth:
            self.description_depth -= 1

    def handle_data(self, data: str) -> None:
        if self.title_depth:
            self.title_parts.append(data)
        if self.description_depth:
            self.description_parts.append(data)

    @property
    def title(self) -> str:
        return _strip_html(" ".join(self.title_parts))

    @property
    def description(self) -> str:
        return _strip_html(" ".join(self.description_parts))


def _successfactors_detail_url(source: FirstPartySource, job_id: str, slug: str) -> str:
    # The API mixes percent escapes with HTML entities in a single path segment.
    # Decode once, validate the decoded segment, then encode it consistently.
    if not re.fullmatch(r"[1-9]\d*", job_id) or re.search(r"%(?![0-9A-Fa-f]{2})", slug):
        raise FirstPartySourceError("SuccessFactors listing escaped the exact ID/slug contract")
    decoded = html.unescape(unquote(slug))
    if not re.fullmatch(r"[A-Za-z0-9(),_& -]+", decoded):
        raise FirstPartySourceError("SuccessFactors listing escaped the exact ID/slug contract")
    return f"https://{source.allowed_host}/job/{quote(decoded, safe='()-_')}/{job_id}-en_GB/"


def successfactors_records(payload, source: FirstPartySource) -> list[dict]:
    if source.adapter != SUCCESSFACTORS_ADAPTER or not isinstance(payload, dict):
        raise FirstPartySourceError("SuccessFactors payload requires its reviewed adapter")
    listing = payload.get("listing")
    details = payload.get("details")
    if not isinstance(listing, dict) or not isinstance(listing.get("jobSearchResult"), list):
        raise FirstPartySourceError("SuccessFactors listing requires jobSearchResult")
    if listing.get("totalJobs") != len(listing["jobSearchResult"]):
        raise FirstPartySourceError("SuccessFactors listing is partial")
    _enforce_record_cap(listing["jobSearchResult"], source, "listing")
    pages = payload.get("listingPages")
    if pages is not None:
        if not isinstance(pages, list) or not pages:
            raise FirstPartySourceError("SuccessFactors page evidence is malformed")
        combined = []
        for page in pages:
            if (not isinstance(page, dict) or page.get("totalJobs") != listing["totalJobs"]
                    or not isinstance(page.get("jobSearchResult"), list)):
                raise FirstPartySourceError("SuccessFactors page evidence is inconsistent")
            combined.extend(page["jobSearchResult"])
        if combined != listing["jobSearchResult"]:
            raise FirstPartySourceError("SuccessFactors page evidence does not match discovery")
    if not isinstance(details, list):
        raise FirstPartySourceError("SuccessFactors payload requires hydrated details")
    if (len(pages) if pages is not None else 1) + len(details) > source.max_requests_per_run:
        raise FirstPartySourceError("SuccessFactors payload exceeds its reviewed request cap")
    by_id = {}
    for detail in details:
        if not isinstance(detail, dict) or not isinstance(detail.get("html"), str):
            raise FirstPartySourceError("SuccessFactors detail is malformed")
        detail_id = str(detail.get("id") or "")
        if detail_id in by_id:
            raise FirstPartySourceError("SuccessFactors detail ID is duplicated")
        by_id[detail_id] = detail
    expected = {
        str(item.get("response", {}).get("id") or "")
        for item in listing["jobSearchResult"] if isinstance(item, dict)
    }
    if set(by_id) != expected or "" in expected or len(expected) != len(listing["jobSearchResult"]):
        raise FirstPartySourceError("SuccessFactors details do not exactly match discovery")
    records = []
    for wrapper in listing["jobSearchResult"]:
        item = wrapper.get("response") if isinstance(wrapper, dict) else None
        if not isinstance(item, dict):
            raise FirstPartySourceError("SuccessFactors result is malformed")
        job_id = str(item["id"])
        slug = str(item.get("urlTitle") or "")
        expected_url = _successfactors_detail_url(source, job_id, slug)
        detail = by_id[job_id]
        if detail.get("url") != expected_url:
            raise FirstPartySourceError("SuccessFactors detail violates the exact locale/path contract")
        parser = _ItempropJobParser()
        parser.feed(detail["html"])
        if parser.job_scope_count != 1 or parser.title != _strip_html(item.get("unifiedStandardTitle")) or len(parser.description) < 80:
            raise FirstPartySourceError("SuccessFactors detail lacks exact complete JobPosting content")
        locations = item.get("mfield1") if isinstance(item.get("mfield1"), list) else []
        location = ", ".join(str(value) for value in locations if value)
        contracts = item.get("custContractTypeJR") if isinstance(item.get("custContractTypeJR"), list) else []
        records.append(_base_record(
            source, source_id=job_id, url=expected_url, title=parser.title,
            description=parser.description, location=location or None,
            date_posted=_date_dmy(item.get("unifiedStandardStart")),
            valid_through=_date_dmy(item.get("unifiedStandardEnd")),
            remote="remote" in location.casefold(), workplace_mode=location,
            employment_type=", ".join(map(str, contracts)) or None,
            requisition_id=job_id,
        ))
    return records
