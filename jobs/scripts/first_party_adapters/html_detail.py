"""First-party career adapter: html_detail.

Moved unchanged from first_party_sources.py.
"""

from __future__ import annotations

import re
from html.parser import HTMLParser
from urllib.parse import parse_qsl, urljoin, urlparse, urlunparse

from first_party_adapters.base import (
    FirstPartySource,
    FirstPartySourceError,
    SAME_SITE_DETAIL_ADAPTER,
    TEAMTAILOR_ADAPTER,
    _base_record,
    _enforce_record_cap,
    _https_exact_host,
)


class _BoundedListingParser(HTMLParser):
    """Collect only reviewed job and pagination links from one HTML page."""

    def __init__(self, source: FirstPartySource):
        super().__init__()
        self.source = source
        self.job_links: set[str] = set()
        self.page_links: set[str] = set()
        self._text: list[str] = []
        self._attributes: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        values = {key.casefold(): value for key, value in attrs}
        for key in ("placeholder", "aria-label", "title", "id", "class"):
            if values.get(key):
                self._attributes.append(str(values[key]))
        if tag.casefold() != "a" or not values.get("href"):
            return
        href = urljoin(self.source.endpoint, str(values["href"]))
        parsed = urlparse(href)
        if (
            parsed.scheme != "https"
            or parsed.hostname != self.source.allowed_host
            or parsed.params
            or parsed.fragment
        ):
            return
        if self.source.adapter == TEAMTAILOR_ADAPTER:
            if re.fullmatch(r"/jobs/[1-9]\d*-[a-z0-9][a-z0-9-]*", parsed.path) and not parsed.query:
                self.job_links.add(urlunparse(parsed))
            elif parsed.path == "/jobs/show_more":
                query = dict(parse_qsl(parsed.query, keep_blank_values=True))
                if set(query) == {"page"} and re.fullmatch(r"[1-9]\d*", query["page"]):
                    self.page_links.add(urlunparse(parsed))
        elif self.source.adapter == SAME_SITE_DETAIL_ADAPTER:
            path = parsed.path
            if re.fullmatch(r"/vacancies/[a-z0-9][a-z0-9-]*", path):
                path = "/en-US" + path
            if re.fullmatch(r"/en-US/vacancies/[a-z0-9][a-z0-9-]*", path) and not parsed.query:
                self.job_links.add(urlunparse(parsed._replace(path=path)))

    def handle_data(self, data: str) -> None:
        self._text.append(data)

    @property
    def normalized_text(self) -> str:
        return re.sub(
            r"[-_\s]+", " ", " ".join([*self._text, *self._attributes])
        ).casefold()

    @property
    def explicitly_reports_no_openings(self) -> bool:
        return any(marker in self.normalized_text for marker in (
            "no open positions", "no current openings", "no open roles",
            "no job openings", "currently no openings", "none at this time",
        ))

    @property
    def contains_opening_marker(self) -> bool:
        return any(marker in self.normalized_text for marker in (
            "open positions", "current openings", "open roles", "job openings",
            "search jobs", "join us", "vacancies",
        ))


class _BoundedDetailParser(HTMLParser):
    """Extract only the reviewed job-content container and its page title."""

    _VOID_TAGS = {
        "area", "base", "br", "col", "embed", "hr", "img", "input", "link",
        "meta", "param", "source", "track", "wbr",
    }

    def __init__(self, adapter: str):
        super().__init__()
        self.adapter = adapter
        self._main_depth = 0
        self._content_depth = 0
        self._ignored_depth = 0
        self._h1_depth = 0
        self._main_count = 0
        self._content_count = 0
        self._text: list[str] = []
        self._title: list[str] = []

    def _is_content_container(self, tag: str, attrs) -> bool:
        values = dict(attrs)
        classes = set(str(values.get("class") or "").split())
        if self.adapter == TEAMTAILOR_ADAPTER:
            return tag == "div" and {"max-w-750", "prose", "font-company-body"} <= classes
        if self.adapter == SAME_SITE_DETAIL_ADAPTER:
            return (
                tag == "div"
                and values.get("id") == "content"
                and any(value.startswith("Vacancies_vacancyContent__") for value in classes)
            )
        return False

    def handle_starttag(self, tag: str, attrs) -> None:
        tag = tag.casefold()
        nested = tag not in self._VOID_TAGS
        if self._main_depth:
            self._main_depth += int(nested)
        elif tag == "main":
            self._main_depth = 1
            self._main_count += 1

        if self._content_depth:
            self._content_depth += int(nested)
        elif self._main_depth and self._is_content_container(tag, attrs):
            self._content_depth = 1
            self._content_count += 1

        if self._ignored_depth:
            self._ignored_depth += int(nested)
        elif tag in {"script", "style", "noscript", "svg"}:
            self._ignored_depth = 1

        if self._h1_depth:
            self._h1_depth += int(nested)
        elif tag == "h1" and self._main_depth and not self._ignored_depth and not self._title:
            self._h1_depth = 1

    def handle_endtag(self, _tag: str) -> None:
        if _tag.casefold() in self._VOID_TAGS:
            return
        if self._h1_depth:
            self._h1_depth -= 1
        if self._ignored_depth:
            self._ignored_depth -= 1
        if self._content_depth:
            self._content_depth -= 1
        if self._main_depth:
            self._main_depth -= 1

    def handle_data(self, data: str) -> None:
        if self._ignored_depth:
            return
        value = re.sub(r"\s+", " ", data).strip()
        if not value:
            return
        if self._content_depth:
            self._text.append(value)
        if self._h1_depth:
            self._title.append(value)

    @property
    def title(self) -> str:
        return " ".join(self._title).strip()

    @property
    def description(self) -> str:
        return " ".join(self._text).strip()

    @property
    def has_exact_reviewed_structure(self) -> bool:
        return self._main_count == 1 and self._content_count == 1


def _listing_parser(payload: str, source: FirstPartySource) -> _BoundedListingParser:
    if not isinstance(payload, str):
        raise FirstPartySourceError(f"{source.key} listing payload must be HTML text")
    parser = _BoundedListingParser(source)
    parser.feed(payload)
    return parser


def _validated_detail_payload(payload, source: FirstPartySource) -> tuple[list[str], dict[str, str]]:
    if not isinstance(payload, dict):
        raise FirstPartySourceError(f"{source.key} requires listing and detail payloads")
    listing_pages = payload.get("listingPages")
    details = payload.get("details")
    if not isinstance(listing_pages, list) or not listing_pages:
        raise FirstPartySourceError(f"{source.key} requires a non-empty listingPages array")
    if not isinstance(details, list):
        raise FirstPartySourceError(f"{source.key} requires a details array")
    if len(listing_pages) + len(details) > source.max_requests_per_run:
        raise FirstPartySourceError(
            f"{source.key} listing and detail payload exceeds its request cap"
        )
    discovered: set[str] = set()
    listing_urls: set[str] = set()
    explicit_zero = False
    opening_marker = False
    for index, page in enumerate(listing_pages):
        if not isinstance(page, dict) or not isinstance(page.get("html"), str):
            raise FirstPartySourceError(f"{source.key} listing pages must contain HTML")
        page_url = str(page.get("url") or "")
        if index == 0 and page_url != source.endpoint:
            raise FirstPartySourceError(f"{source.key} first listing URL changed")
        _https_exact_host(page_url, source.allowed_host, f"{source.key} listing URL")
        parsed_page = urlparse(page_url)
        if index and source.adapter == TEAMTAILOR_ADAPTER:
            query = dict(parse_qsl(parsed_page.query, keep_blank_values=True))
            if (
                parsed_page.path != "/jobs/show_more"
                or set(query) != {"page"}
                or not re.fullmatch(r"[1-9]\d*", query["page"])
            ):
                raise FirstPartySourceError(
                    f"{source.key} pagination URL violates its exact path contract"
                )
        elif index:
            raise FirstPartySourceError(
                f"{source.key} adapter does not permit additional listing pages"
            )
        if page_url in listing_urls:
            raise FirstPartySourceError(f"{source.key} contains a duplicate listing URL")
        listing_urls.add(page_url)
        parser = _listing_parser(page["html"], source)
        discovered.update(parser.job_links)
        explicit_zero = explicit_zero or parser.explicitly_reports_no_openings
        opening_marker = opening_marker or parser.contains_opening_marker
    if not discovered:
        if explicit_zero:
            if details:
                raise FirstPartySourceError(f"{source.key} zero-opening payload has unexpected details")
            return [], {}
        detail = " contains opening markers but" if opening_marker else ""
        raise FirstPartySourceError(
            f"{source.key} careers page{detail} yielded zero exact job links"
        )
    _enforce_record_cap(list(discovered), source, "HTML discovery")
    by_url: dict[str, str] = {}
    for detail in details:
        if not isinstance(detail, dict) or not isinstance(detail.get("html"), str):
            raise FirstPartySourceError(f"{source.key} detail entries must contain HTML")
        url = str(detail.get("url") or "")
        _https_exact_host(url, source.allowed_host, f"{source.key} detail URL")
        if url in by_url:
            raise FirstPartySourceError(f"{source.key} contains a duplicate detail URL")
        by_url[url] = detail["html"]
    if set(discovered) != set(by_url):
        raise FirstPartySourceError(
            f"{source.key} detail payload does not exactly match discovered openings"
        )
    return sorted(discovered), by_url


def teamtailor_records(payload, source: FirstPartySource) -> list[dict]:
    if source.adapter != TEAMTAILOR_ADAPTER:
        raise FirstPartySourceError("Teamtailor records require the Teamtailor adapter")
    links, details = _validated_detail_payload(payload, source)
    records = []
    for url in links:
        parsed = urlparse(url)
        match = re.fullmatch(r"/jobs/([1-9]\d*)-[a-z0-9][a-z0-9-]*", parsed.path)
        if not match or parsed.query or parsed.fragment:
            raise FirstPartySourceError("Teamtailor detail URL violates its exact path contract")
        detail = _BoundedDetailParser(source.adapter)
        detail.feed(details[url])
        if (
            not detail.has_exact_reviewed_structure
            or not detail.title
            or len(detail.description) < 40
        ):
            raise FirstPartySourceError("Teamtailor detail page is missing job title or content")
        records.append(_base_record(
            source,
            source_id=match.group(1),
            url=url,
            title=detail.title,
            description=detail.description,
            location=None,
            date_posted=None,
            source_url=url,
        ))
        records[-1].pop("requisitionId", None)
    return records


def same_site_detail_records(payload, source: FirstPartySource) -> list[dict]:
    if source.adapter != SAME_SITE_DETAIL_ADAPTER:
        raise FirstPartySourceError("same-site records require the reviewed detail adapter")
    links, details = _validated_detail_payload(payload, source)
    records = []
    for url in links:
        parsed = urlparse(url)
        match = re.fullmatch(r"/en-US/vacancies/([a-z0-9][a-z0-9-]*)", parsed.path)
        if not match or parsed.query or parsed.fragment:
            raise FirstPartySourceError("same-site detail URL violates its exact path contract")
        detail = _BoundedDetailParser(source.adapter)
        detail.feed(details[url])
        if (
            not detail.has_exact_reviewed_structure
            or not detail.title
            or len(detail.description) < 40
        ):
            raise FirstPartySourceError("same-site detail page is missing job title or content")
        records.append(_base_record(
            source,
            source_id=match.group(1),
            url=url,
            title=detail.title,
            description=detail.description,
            location=None,
            date_posted=None,
            remote="remote" in detail.description.casefold(),
            source_url=url,
        ))
        records[-1].pop("requisitionId", None)
    return records
