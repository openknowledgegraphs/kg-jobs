"""First-party career adapter: cnrs.

Moved unchanged from first_party_sources.py.
"""

from __future__ import annotations

import re
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse, urlunparse

from first_party_adapters.base import (
    CNRS_ADAPTER,
    FirstPartySource,
    FirstPartySourceError,
    _base_record,
    _enforce_record_cap,
    _strip_html,
)


class _CnrsListingParser(HTMLParser):
    def __init__(self, source: FirstPartySource):
        super().__init__()
        self.source = source
        self.links: set[str] = set()
        self.heading_depth = 0
        self.heading_parts: list[str] = []
        self.headings: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        normalized_tag = tag.casefold()
        nested = normalized_tag not in {
            "area", "base", "br", "hr", "img", "input", "link", "meta",
        }
        if self.heading_depth:
            self.heading_depth += int(nested)
        elif normalized_tag == "h1":
            self.heading_depth = 1
            self.heading_parts = []

        href = dict(attrs).get("href")
        if normalized_tag != "a" or not href:
            return
        url = urljoin(self.source.endpoint, str(href))
        parsed = urlparse(url)
        if (
            parsed.scheme == "https"
            and parsed.hostname == self.source.allowed_host
            and re.fullmatch(
                r"/Offres/[A-Za-z]+/UAR76-[A-Z0-9-]+/Default\.aspx", parsed.path
            )
            and not parsed.query
            and not parsed.fragment
        ):
            self.links.add(urlunparse(parsed))

    def handle_endtag(self, tag: str) -> None:
        if tag.casefold() in {
            "area", "base", "br", "hr", "img", "input", "link", "meta",
        }:
            return
        if self.heading_depth:
            self.heading_depth -= 1
            if not self.heading_depth:
                self.headings.append(_strip_html(" ".join(self.heading_parts)))

    def handle_data(self, data: str) -> None:
        if self.heading_depth:
            self.heading_parts.append(data)

    @property
    def reviewed_empty_identity(self) -> bool:
        return "Les offres d'emploi de UAR76 (INIST)" in self.headings


class _CnrsDetailParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.title_depth = 0
        self.description_depth = 0
        self.description_count = 0
        self.title_parts: list[str] = []
        self.description_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        values = dict(attrs)
        nested = tag.casefold() not in {"area", "base", "br", "hr", "img", "input", "link", "meta"}
        if self.title_depth:
            self.title_depth += int(nested)
        elif tag.casefold() == "h1" and not self.title_parts:
            self.title_depth = 1
        if self.description_depth:
            self.description_depth += int(nested)
        elif values.get("id") == "CphMain_FullOfferDisplay_Description":
            self.description_depth = 1
            self.description_count += 1

    def handle_endtag(self, tag: str) -> None:
        if tag.casefold() in {"area", "base", "br", "hr", "img", "input", "link", "meta"}:
            return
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


def cnrs_records(payload, source: FirstPartySource) -> list[dict]:
    if source.adapter != CNRS_ADAPTER or not isinstance(payload, dict):
        raise FirstPartySourceError("CNRS payload requires its reviewed adapter")
    listing_html = payload.get("listingHtml")
    details = payload.get("details")
    if not isinstance(listing_html, str) or not isinstance(details, list):
        raise FirstPartySourceError("CNRS payload requires listing HTML and details")
    listing = _CnrsListingParser(source)
    listing.feed(listing_html)
    if not listing.links and not listing.reviewed_empty_identity:
        raise FirstPartySourceError(
            "CNRS unit listing yielded zero jobs without its reviewed UAR76/INIST identity"
        )
    _enforce_record_cap(list(listing.links), source, "CNRS unit listing")
    by_url = {
        str(row.get("url") or ""): row.get("html")
        for row in details if isinstance(row, dict)
    }
    if set(by_url) != listing.links or any(not isinstance(value, str) for value in by_url.values()):
        raise FirstPartySourceError("CNRS details do not exactly match its unit listing")
    records = []
    for url in sorted(listing.links):
        parser = _CnrsDetailParser()
        parser.feed(by_url[url])
        source_id = urlparse(url).path.split("/")[-2]
        if parser.description_count != 1 or not parser.title or len(parser.description) < 80:
            raise FirstPartySourceError("CNRS detail lacks its exact title/content container")
        records.append(_base_record(
            source, source_id=source_id, url=url, title=parser.title,
            description=parser.description, location=None, date_posted=None,
            remote="télétravail" in parser.description.casefold(),
            requisition_id=source_id,
        ))
    return records
