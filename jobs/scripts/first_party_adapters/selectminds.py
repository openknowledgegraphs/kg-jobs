"""First-party career adapter: selectminds.

Moved unchanged from first_party_sources.py.
"""

from __future__ import annotations

import re
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse, urlunparse

from first_party_adapters.base import (
    FirstPartySource,
    FirstPartySourceError,
    SELECTMINDS_ADAPTER,
    _base_record,
    _strip_html,
)


class _SelectMindsListingParser(HTMLParser):
    """Parse one exact-location SelectMinds result fragment."""

    def __init__(self, source: FirstPartySource, search_id: str):
        super().__init__()
        self.source = source
        self.search_id = search_id
        self.result_roots = 0
        self.links: set[str] = set()
        self.locations: list[str] = []
        self._location_depth = 0
        self._location_parts: list[str] = []
        self._page_count_depth = 0
        self._page_count_parts: list[str] = []
        self._current_page_depth = 0
        self._current_page_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        values = {str(key).casefold(): value for key, value in attrs}
        classes = set(str(values.get("class") or "").split())
        nested = tag.casefold() not in {"area", "base", "br", "hr", "img", "input", "link", "meta"}
        if tag.casefold() == "div" and {"results_content", "jResultsContent"} <= classes:
            if (
                str(values.get("data-jsid") or "") != self.search_id
                or str(values.get("data-location-ids") or "") != "79"
            ):
                raise FirstPartySourceError(
                    "SelectMinds result escaped the exact filtered search/location contract"
                )
            self.result_roots += 1
        if tag.casefold() == "a" and "job_link" in classes:
            url = urljoin(self.source.endpoint, str(values.get("href") or ""))
            parsed = urlparse(url)
            if (
                parsed.scheme != "https"
                or parsed.hostname != self.source.allowed_host
                or not re.fullmatch(
                    r"/jobs/(?:[a-z0-9_-]|%[0-9A-Fa-f]{2})+-[1-9]\d*",
                    parsed.path,
                )
                or parsed.query
                or parsed.fragment
            ):
                raise FirstPartySourceError(
                    "SelectMinds result contains an invalid job URL"
                )
            self.links.add(urlunparse(parsed))
        if self._location_depth:
            self._location_depth += int(nested)
        elif "location" in classes:
            self._location_depth = 1
            self._location_parts = []
        if values.get("id") == "jPaginateNumPages":
            self._page_count_depth = 1
        elif self._page_count_depth:
            self._page_count_depth += int(nested)
        if values.get("id") == "jPaginateCurrPage":
            self._current_page_depth = 1
        elif self._current_page_depth:
            self._current_page_depth += int(nested)

    def handle_endtag(self, _tag: str) -> None:
        if _tag.casefold() in {"area", "base", "br", "hr", "img", "input", "link", "meta"}:
            return
        if self._location_depth:
            self._location_depth -= 1
            if not self._location_depth:
                self.locations.append(_strip_html(" ".join(self._location_parts)))
        if self._page_count_depth:
            self._page_count_depth -= 1
        if self._current_page_depth:
            self._current_page_depth -= 1

    def handle_data(self, data: str) -> None:
        if self._location_depth:
            self._location_parts.append(data)
        if self._page_count_depth:
            self._page_count_parts.append(data)
        if self._current_page_depth:
            self._current_page_parts.append(data)

    @property
    def page_count(self) -> int:
        value = _strip_html(" ".join(self._page_count_parts))
        match = re.fullmatch(r"([1-9]\d*)\.0", value)
        if not match:
            raise FirstPartySourceError("SelectMinds result lacks an exact page count")
        return int(match.group(1))

    @property
    def current_page(self) -> int:
        value = _strip_html(" ".join(self._current_page_parts))
        if not re.fullmatch(r"[1-9]\d*", value):
            raise FirstPartySourceError("SelectMinds result lacks an exact current page")
        return int(value)


class _SelectMindsDetailParser(HTMLParser):
    """Extract only the SelectMinds title, location, and job-description container."""

    def __init__(self):
        super().__init__()
        self.title_depth = 0
        self.location_depth = 0
        self.description_depth = 0
        self.title_parts: list[str] = []
        self.location_parts: list[str] = []
        self.description_parts: list[str] = []
        self.description_count = 0
        self.job_id: str | None = None
        self.requisition_id: str | None = None

    def handle_starttag(self, tag: str, attrs) -> None:
        values = {str(key).casefold(): value for key, value in attrs}
        classes = set(str(values.get("class") or "").split())
        nested = tag.casefold() not in {"area", "base", "br", "hr", "img", "input", "link", "meta"}
        if tag.casefold() == "input":
            if values.get("name") == "Job.id":
                self.job_id = str(values.get("value") or "")
            elif values.get("name") == "Job.taleo_job_number":
                self.requisition_id = str(values.get("value") or "")
        if self.title_depth:
            self.title_depth += int(nested)
        elif tag.casefold() == "h1" and "title" in classes:
            self.title_depth = 1
        if self.location_depth:
            self.location_depth += int(nested)
        elif "primary_location" in classes:
            self.location_depth = 1
        if self.description_depth:
            self.description_depth += int(nested)
        elif tag.casefold() == "div" and "job_description" in classes:
            self.description_depth = 1
            self.description_count += 1

    def handle_endtag(self, _tag: str) -> None:
        if _tag.casefold() in {"area", "base", "br", "hr", "img", "input", "link", "meta"}:
            return
        if self.title_depth:
            self.title_depth -= 1
        if self.location_depth:
            self.location_depth -= 1
        if self.description_depth:
            self.description_depth -= 1

    def handle_data(self, data: str) -> None:
        if self.title_depth:
            self.title_parts.append(data)
        if self.location_depth:
            self.location_parts.append(data)
        if self.description_depth:
            self.description_parts.append(data)

    @property
    def title(self) -> str:
        return _strip_html(" ".join(self.title_parts))

    @property
    def location(self) -> str:
        return _strip_html(" ".join(self.location_parts))

    @property
    def description(self) -> str:
        return _strip_html(" ".join(self.description_parts))


def selectminds_records(payload, source: FirstPartySource) -> list[dict]:
    if source.adapter != SELECTMINDS_ADAPTER or not isinstance(payload, dict):
        raise FirstPartySourceError("SelectMinds payload requires its reviewed adapter")
    landing_html = payload.get("landingHtml")
    facet = payload.get("facetResponse")
    listings = payload.get("listingPages")
    details = payload.get("details")
    batches = payload.get("requestBatches")
    if (
        not isinstance(landing_html, str)
        or not isinstance(facet, dict)
        or not isinstance(listings, list)
        or not listings
        or not isinstance(details, list)
        or not isinstance(batches, list)
        or not batches
    ):
        raise FirstPartySourceError("SelectMinds payload is incomplete")
    base_ids = re.findall(r'data-jsid="([1-9]\d*)"', landing_html)
    if len(set(base_ids)) != 1:
        raise FirstPartySourceError("SelectMinds landing page lacks one base search ID")
    facet_paths = re.findall(
        rf'data-href="(/ajax/jobs/{base_ids[0]}/add/location/79)"', landing_html
    )
    if len(facet_paths) != 1 or "School of Medicine" not in landing_html:
        raise FirstPartySourceError("SelectMinds landing page lacks the exact Medicine facet")
    search_id = str(facet.get("Result") or "")
    total_text = str(facet.get("UserMessage") or "")
    if (
        facet.get("Status") != "OK"
        or not re.fullmatch(r"[1-9]\d*", search_id)
        or not re.fullmatch(r"\d+", total_text)
    ):
        raise FirstPartySourceError("SelectMinds facet response is malformed")
    total = int(total_text)
    if total > source.max_records_per_run:
        raise FirstPartySourceError("SelectMinds filtered result exceeds its record cap")
    if (
        any(
            not isinstance(batch, dict)
            or batch.get("listingRequests", 0) + batch.get("detailRequests", 0)
            > source.max_requests_per_batch
            or batch.get("listingRequests", 0) < 0
            or batch.get("detailRequests", 0) < 0
            for batch in batches
        )
        or sum(row["listingRequests"] for row in batches) != len(listings) + 2
        or sum(row["detailRequests"] for row in batches) != len(details)
        or len(listings) + len(details) + 2 > source.max_requests_per_run
    ):
        raise FirstPartySourceError("SelectMinds request batches violate the per-batch cap")
    discovered: set[str] = set()
    expected_pages = None
    supplied_pages = set()
    exact_location = "School of Medicine, Stanford, California, United States"
    for row in listings:
        if not isinstance(row, dict) or not isinstance(row.get("html"), str):
            raise FirstPartySourceError("SelectMinds listing page is malformed")
        parser = _SelectMindsListingParser(source, search_id)
        parser.feed(row["html"])
        if parser.result_roots != 1:
            raise FirstPartySourceError("SelectMinds listing lacks one filtered result root")
        if any(location != exact_location for location in parser.locations):
            raise FirstPartySourceError("SelectMinds listing escaped the School of Medicine facet")
        page = parser.current_page
        if page in supplied_pages:
            raise FirstPartySourceError("SelectMinds listing contains a duplicate page")
        supplied_pages.add(page)
        if expected_pages is None:
            expected_pages = parser.page_count
        elif parser.page_count != expected_pages:
            raise FirstPartySourceError("SelectMinds page count changed during pagination")
        overlap = discovered & parser.links
        if overlap:
            raise FirstPartySourceError("SelectMinds listing contains duplicate jobs")
        discovered.update(parser.links)
    if supplied_pages != set(range(1, (expected_pages or 0) + 1)):
        raise FirstPartySourceError("SelectMinds listing pagination is partial")
    if len(discovered) != total:
        raise FirstPartySourceError(
            f"SelectMinds listing is partial ({len(discovered)} of {total})"
        )
    by_url = {
        str(row.get("url") or ""): row.get("html")
        for row in details if isinstance(row, dict)
    }
    if set(by_url) != discovered or any(not isinstance(value, str) for value in by_url.values()):
        raise FirstPartySourceError("SelectMinds details do not exactly match filtered discovery")
    records = []
    for url in sorted(discovered):
        match = re.fullmatch(
            r"/jobs/(?:[a-z0-9_-]|%[0-9A-Fa-f]{2})+-([1-9]\d*)",
            urlparse(url).path,
        )
        detail_html = by_url[url]
        parser = _SelectMindsDetailParser()
        parser.feed(detail_html)
        detail_location = re.sub(r"^🔍\s*", "", parser.location)
        if (
            not match
            or parser.job_id != match.group(1)
            or parser.description_count != 1
            or detail_location != exact_location
            or len(parser.description) < 80
            or not parser.title
            or not re.fullmatch(r"[1-9]\d*", str(parser.requisition_id or ""))
            or not re.search(
                r'location:\s*\{\s*name:\s*"School of Medicine, Stanford, California, United States",\s*id:\s*"79"\s*\}',
                detail_html,
            )
        ):
            raise FirstPartySourceError(
                "SelectMinds detail violates its exact Medicine contract "
                f"(jobIdMatches={bool(match) and parser.job_id == match.group(1)}, "
                f"requisitionIdPresent={bool(parser.requisition_id)}, "
                f"descriptions={parser.description_count}, "
                f"descriptionBytes={len(parser.description.encode('utf-8'))}, "
                f"locationMatches={detail_location == exact_location}, "
                f"titlePresent={bool(parser.title)})"
            )
        records.append(_base_record(
            source,
            source_id=parser.job_id,
            url=url,
            title=parser.title,
            description=parser.description,
            location=detail_location,
            date_posted=None,
            remote="remote" in parser.description.casefold(),
            workplace_mode=detail_location,
            requisition_id=parser.requisition_id,
        ))
    return records
