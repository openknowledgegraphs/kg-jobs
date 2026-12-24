"""First-party career adapter: peopleadmin.

Moved unchanged from first_party_sources.py.
"""

from __future__ import annotations

import re
from html.parser import HTMLParser
from urllib.parse import parse_qsl, urljoin, urlparse, urlunparse

from first_party_adapters.base import (
    FirstPartySource,
    FirstPartySourceError,
    PEOPLEADMIN_ADAPTER,
    _base_record,
    _date_mdy,
    _enforce_record_cap,
    _https_exact_host,
    _strip_html,
)


class _PeopleAdminListingParser(HTMLParser):
    def __init__(self, source: FirstPartySource):
        super().__init__()
        self.source = source
        self.links: set[str] = set()
        self.page_links: set[str] = set()
        self.text: list[str] = []
        self.result_heading: list[str] = []
        self.in_result_heading = False

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag.casefold() == "h2" and dict(attrs).get("id") == "search-results":
            self.in_result_heading = True
        if tag.casefold() != "a" or not dict(attrs).get("href"):
            return
        parsed = urlparse(urljoin(self.source.endpoint, dict(attrs)["href"]))
        if parsed.scheme != "https" or parsed.hostname != self.source.allowed_host:
            return
        if re.fullmatch(r"/postings/[1-9]\d*", parsed.path) and not parsed.query:
            self.links.add(urlunparse(parsed))
        if parsed.path == "/postings/search":
            pairs = parse_qsl(parsed.query, keep_blank_values=True)
            pages = [value for key, value in pairs if key == "page"]
            if len(pages) == 1 and re.fullmatch(r"[1-9]\d*", pages[0]):
                self.page_links.add(urlunparse(parsed))

    def handle_data(self, data: str) -> None:
        self.text.append(data)
        if self.in_result_heading:
            self.result_heading.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag.casefold() == "h2":
            self.in_result_heading = False

    @property
    def explicit_zero(self) -> bool:
        text = re.sub(r"\s+", " ", " ".join(self.text)).casefold()
        heading = " ".join(" ".join(self.result_heading).split())
        return ("no postings found" in text or "no results found" in text
                or re.fullmatch(r"View Results\s*\(\s*0\s*\)", heading) is not None)


class _PeopleAdminDetailParser(HTMLParser):
    INCLUDED_FIELDS = (
        "Primary Purpose of Organizational Unit", "Position Summary",
        "Minimum Education and Experience Requirements",
        "Required Qualifications, Competencies, and Experience",
        "Preferred Qualifications, Competencies, and Experience",
    )

    def __init__(self):
        super().__init__()
        self.h2_depth = 0
        self.first_h2: list[str] = []
        self.in_row = False
        self.th_depth = 0
        self.td_depth = 0
        self.th: list[str] = []
        self.td: list[str] = []
        self.fields: dict[str, str] = {}

    def handle_starttag(self, tag: str, _attrs) -> None:
        tag = tag.casefold()
        if tag == "h2" and not self.first_h2:
            self.h2_depth = 1
        elif self.h2_depth:
            self.h2_depth += 1
        if tag == "tr":
            self.in_row = True
            self.th, self.td = [], []
        elif self.in_row and tag == "th":
            self.th_depth = 1
        elif self.th_depth:
            self.th_depth += 1
        if self.in_row and tag == "td":
            self.td_depth = 1
        elif self.td_depth:
            self.td_depth += 1

    def handle_endtag(self, tag: str) -> None:
        tag = tag.casefold()
        if self.h2_depth:
            self.h2_depth -= 1
        if self.th_depth:
            self.th_depth -= 1
        if self.td_depth:
            self.td_depth -= 1
        if tag == "tr" and self.in_row:
            key = _strip_html(" ".join(self.th))
            value = _strip_html(" ".join(self.td))
            if key and key not in self.fields:
                self.fields[key] = value
            self.in_row = False

    def handle_data(self, data: str) -> None:
        if self.h2_depth:
            self.first_h2.append(data)
        if self.th_depth:
            self.th.append(data)
        if self.td_depth:
            self.td.append(data)

    @property
    def title(self) -> str:
        return _strip_html(" ".join(self.first_h2))

    @property
    def description(self) -> str:
        return " ".join(
            f"{key}: {self.fields[key]}" for key in self.INCLUDED_FIELDS
            if self.fields.get(key)
        )


def peopleadmin_records(payload, source: FirstPartySource) -> list[dict]:
    if source.adapter != PEOPLEADMIN_ADAPTER or not isinstance(payload, dict):
        raise FirstPartySourceError("PeopleAdmin payload requires its reviewed adapter")
    listing = payload.get("listingHtml")
    listing_pages = payload.get("listingPages")
    details = payload.get("details")
    if listing_pages is None and isinstance(listing, str):
        listing_pages = [{"url": source.endpoint, "html": listing}]
    if not isinstance(listing_pages, list) or not listing_pages or not isinstance(details, list):
        raise FirstPartySourceError("PeopleAdmin payload requires listing pages and details")
    if len(listing_pages) + len(details) > source.max_requests_per_run:
        raise FirstPartySourceError(
            "PeopleAdmin payload exceeds its complete-run request cap"
        )
    batches = payload.get("requestBatches")
    if batches is not None and (
        not isinstance(batches, list)
        or not batches
        or any(
            not isinstance(batch, dict)
            or batch.get("listingRequests", 0) < 0
            or batch.get("detailRequests", 0) < 0
            or batch.get("listingRequests", 0) + batch.get("detailRequests", 0)
            > source.max_requests_per_batch
            for batch in batches
        )
        or sum(batch["listingRequests"] for batch in batches) != len(listing_pages)
        or sum(batch["detailRequests"] for batch in batches) != len(details)
        or len(listing_pages) + len(details) > source.max_requests_per_run
    ):
        raise FirstPartySourceError(
            "PeopleAdmin request batches violate the per-batch cap"
        )
    discovered: set[str] = set()
    supplied_pages = set()
    required_pages = set()
    explicit_zero = False
    for index, page in enumerate(listing_pages):
        if not isinstance(page, dict) or not isinstance(page.get("html"), str):
            raise FirstPartySourceError("PeopleAdmin listing page is malformed")
        page_url = str(page.get("url") or "")
        if index == 0 and page_url != source.endpoint:
            raise FirstPartySourceError("PeopleAdmin first listing URL changed")
        _https_exact_host(page_url, source.allowed_host, "PeopleAdmin listing URL")
        if page_url in supplied_pages:
            raise FirstPartySourceError("PeopleAdmin listing page is duplicated")
        supplied_pages.add(page_url)
        parser = _PeopleAdminListingParser(source)
        parser.feed(page["html"])
        discovered.update(parser.links)
        required_pages.update(parser.page_links)
        explicit_zero = explicit_zero or parser.explicit_zero
    if not required_pages <= supplied_pages:
        raise FirstPartySourceError("PeopleAdmin listing pagination is partial")
    if not discovered and not explicit_zero:
        raise FirstPartySourceError("PeopleAdmin filter yielded zero jobs without an explicit marker")
    _enforce_record_cap(list(discovered), source, "listing")
    by_url = {str(row.get("url") or ""): row.get("html") for row in details if isinstance(row, dict)}
    if set(by_url) != discovered or any(not isinstance(value, str) for value in by_url.values()):
        raise FirstPartySourceError("PeopleAdmin details do not exactly match filtered discovery")
    records = []
    for url in sorted(discovered):
        detail = _PeopleAdminDetailParser()
        detail.feed(by_url[url])
        source_id = urlparse(url).path.rsplit("/", 1)[-1]
        if not detail.title or len(detail.description) < 80:
            raise FirstPartySourceError("PeopleAdmin detail lacks reviewed job fields")
        records.append(_base_record(
            source, source_id=source_id, url=url, title=detail.title,
            description=detail.description,
            location=detail.fields.get("Work Location") or detail.fields.get("Position Location"),
            date_posted=_date_mdy(detail.fields.get("Posting Open Date")),
            valid_through=_date_mdy(detail.fields.get("Application Deadline")),
            remote="remote" in str(detail.fields.get("Work Location") or "").casefold(),
            workplace_mode=detail.fields.get("Work Location"),
            employment_type=detail.fields.get("Full-time/Part-time") or detail.fields.get("Position Type"),
            requisition_id=detail.fields.get("Vacancy ID"),
        ))
    return records
