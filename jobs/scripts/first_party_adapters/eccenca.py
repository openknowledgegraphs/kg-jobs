"""First-party career adapter: eccenca.

Moved unchanged from first_party_sources.py.
"""

from __future__ import annotations

import html
import re
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse, urlunparse

from first_party_adapters.base import (
    ECCENCA_ADAPTER,
    ECCENCA_CAREERS_URL,
    FirstPartySource,
    FirstPartySourceError,
    _base_record,
    _enforce_record_cap,
    _strip_html,
)


class _EccencaCareersParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links: set[str] = set()
        self.text: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag.casefold() != "a":
            return
        href = next((value for key, value in attrs if key.casefold() == "href"), None)
        if not href:
            return
        parsed = urlparse(urljoin(ECCENCA_CAREERS_URL, html.unescape(href)))
        if (
            parsed.scheme == "https"
            and parsed.hostname == "eccenca.com"
            and re.fullmatch(r"/about-us/jobs/[a-z0-9][a-z0-9-]*", parsed.path)
            and not parsed.params
            and not parsed.query
            and not parsed.fragment
        ):
            self.links.add(urlunparse(parsed))

    def handle_data(self, data: str) -> None:
        self.text.append(data)

    @property
    def explicitly_reports_no_openings(self) -> bool:
        text = re.sub(r"[-_\s]+", " ", " ".join(self.text)).casefold()
        return any(marker in text for marker in (
            "no open positions", "no current openings", "no open roles",
            "no job openings", "currently no openings", "no positions available",
        ))


def eccenca_discovery_links(payload: str, source: FirstPartySource) -> list[str]:
    if (
        source.adapter != ECCENCA_ADAPTER
        or source.key != "first-party-eccenca"
        or source.endpoint != ECCENCA_CAREERS_URL
        or source.allowed_host != "eccenca.com"
    ):
        raise FirstPartySourceError("eccenca discovery source contract changed")
    if not isinstance(payload, str):
        raise FirstPartySourceError("eccenca careers payload must be HTML text")
    parser = _EccencaCareersParser()
    parser.feed(payload)
    links = sorted(parser.links)
    if not links and not parser.explicitly_reports_no_openings:
        raise FirstPartySourceError(
            "eccenca careers page yielded zero exact job links without an explicit no-openings statement"
        )
    _enforce_record_cap(links, source, "eccenca discovery")
    return links


class _EccencaDetailParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.in_main = False
        self.in_first_heading = False
        self.have_heading = False
        self.heading: list[str] = []
        self.content: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        values = {key.casefold(): value for key, value in attrs}
        if tag.casefold() == "main" and (
            values.get("id") == "inhalt"
            or "page-main" in str(values.get("class") or "").split()
        ):
            self.in_main = True
        if self.in_main and tag.casefold() == "h1" and not self.have_heading:
            self.in_first_heading = True

    def handle_endtag(self, tag: str) -> None:
        if tag.casefold() == "h1" and self.in_first_heading:
            self.in_first_heading = False
            self.have_heading = True
        if tag.casefold() == "main" and self.in_main:
            self.in_main = False

    def handle_data(self, data: str) -> None:
        if self.in_main:
            self.content.append(data)
            if self.in_first_heading:
                self.heading.append(data)


def _eccenca_job_url(value: str) -> tuple[str, str]:
    parsed = urlparse(value)
    match = re.fullmatch(r"/about-us/jobs/([a-z0-9][a-z0-9-]*)", parsed.path)
    if (
        parsed.scheme != "https"
        or parsed.hostname != "eccenca.com"
        or not match
        or parsed.params
        or parsed.query
        or parsed.fragment
    ):
        raise FirstPartySourceError("eccenca job URL violates the exact host/path contract")
    return urlunparse(parsed), match.group(1)


def eccenca_records(payload, source: FirstPartySource) -> list[dict]:
    if not isinstance(payload, dict):
        raise FirstPartySourceError("eccenca payload requires discovery HTML and detail records")
    discovered = eccenca_discovery_links(payload.get("careersHtml"), source)
    details = payload.get("details")
    if not isinstance(details, list):
        raise FirstPartySourceError("eccenca detail payload requires an array")
    _enforce_record_cap(details, source, "eccenca detail payload")
    by_url = {}
    for detail in details:
        if not isinstance(detail, dict) or not isinstance(detail.get("html"), str):
            raise FirstPartySourceError("eccenca detail records require URL and HTML text")
        detail_url, _ = _eccenca_job_url(str(detail.get("url") or ""))
        if detail_url in by_url:
            raise FirstPartySourceError("eccenca detail payload contains a duplicate URL")
        by_url[detail_url] = detail["html"]
    if set(by_url) != set(discovered):
        raise FirstPartySourceError("eccenca details do not exactly match discovery")
    records = []
    for detail_url in discovered:
        _, slug = _eccenca_job_url(detail_url)
        parser = _EccencaDetailParser()
        parser.feed(by_url[detail_url])
        title = _strip_html(" ".join(parser.heading))
        description = _strip_html(" ".join(parser.content))
        if not title or len(description) < 80:
            raise FirstPartySourceError("eccenca detail page lacks reviewed job content")
        records.append(_base_record(
            source,
            source_id=slug,
            url=detail_url,
            title=title,
            description=description,
            location=None,
            date_posted=None,
            remote="remote" in title.casefold(),
            workplace_mode=title,
        ))
    return records
