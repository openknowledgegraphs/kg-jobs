"""First-party career adapter: graphwise.

Moved unchanged from first_party_sources.py.
"""

from __future__ import annotations

import html
import re
from html.parser import HTMLParser
from urllib.parse import parse_qsl, urlparse, urlunparse

from first_party_adapters.base import (
    FirstPartySource,
    FirstPartySourceError,
    GRAPHWISE_ADAPTER,
    GRAPHWISE_CAREERS_URL,
    _base_record,
    _iso_date,
)


class _GraphwiseCareersParser(HTMLParser):
    """Discover only absolute Graphwise job-detail links from the reviewed careers page."""

    def __init__(self):
        super().__init__()
        self.links: set[str] = set()
        self._text: list[str] = []
        self._marker_attributes: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        for key, value in attrs:
            if key.casefold() in {"placeholder", "aria-label", "title", "id", "class"} and value:
                self._marker_attributes.append(value)
        if tag.casefold() != "a":
            return
        href = next((value for key, value in attrs if key.casefold() == "href"), None)
        if not href:
            return
        parsed = urlparse(html.unescape(href))
        if (
            parsed.scheme == "https"
            and parsed.hostname == "graphwise.ai"
            and re.fullmatch(r"/jobs/[a-z0-9][a-z0-9-]*/", parsed.path)
            and not parsed.params
            and not parsed.query
            and not parsed.fragment
        ):
            self.links.add(urlunparse(parsed))

    def handle_data(self, data: str) -> None:
        self._text.append(data)

    @property
    def contains_opening_marker(self) -> bool:
        text = " ".join([*self._text, *self._marker_attributes])
        text = re.sub(r"[-_\s]+", " ", text).casefold()
        return "open positions" in text or "search in jobs" in text


def graphwise_discovery_links(payload: str, source: FirstPartySource) -> list[str]:
    if source.adapter != GRAPHWISE_ADAPTER:
        raise FirstPartySourceError("Graphwise discovery requires the Graphwise adapter")
    if source.endpoint != GRAPHWISE_CAREERS_URL or source.allowed_host != "graphwise.ai":
        raise FirstPartySourceError("Graphwise discovery source contract changed")
    if not isinstance(payload, str):
        raise FirstPartySourceError("Graphwise careers payload must be HTML text")
    parser = _GraphwiseCareersParser()
    parser.feed(payload)
    links = sorted(parser.links)
    if not links and parser.contains_opening_marker:
        raise FirstPartySourceError(
            "Graphwise careers page contains opening markers but yielded zero job links"
        )
    if len(links) > source.max_records_per_run:
        raise FirstPartySourceError("Graphwise discovery exceeds its record cap")
    return links


def _graphwise_field(item: dict, group: str, field: str) -> str | None:
    toolset = item.get("toolset-meta")
    if not isinstance(toolset, dict):
        return None
    group_value = toolset.get(group)
    if not isinstance(group_value, dict):
        return None
    field_value = group_value.get(field)
    if not isinstance(field_value, dict):
        return None
    raw = field_value.get("raw")
    return str(raw).strip() if raw is not None and str(raw).strip() else None


def _graphwise_job_url(value: str) -> tuple[str, str]:
    parsed = urlparse(value)
    match = re.fullmatch(r"/jobs/([a-z0-9][a-z0-9-]*)/", parsed.path)
    if (
        parsed.scheme != "https"
        or parsed.hostname != "graphwise.ai"
        or not match
        or parsed.params
        or parsed.query
        or parsed.fragment
    ):
        raise FirstPartySourceError("Graphwise detail URL violates the exact host/path contract")
    return urlunparse(parsed), match.group(1)


def _graphwise_apply_url(value: str) -> str:
    parsed = urlparse(value)
    if (
        parsed.scheme != "https"
        or parsed.hostname != "graphwise.bamboohr.com"
        or not re.fullmatch(r"/careers/\d+", parsed.path)
        or parsed.params
        or parsed.fragment
        or any(key != "source" for key, _ in parse_qsl(parsed.query, keep_blank_values=True))
    ):
        raise FirstPartySourceError("Graphwise apply URL violates the BambooHR host/path contract")
    return urlunparse(parsed)


def graphwise_records(payload, source: FirstPartySource) -> list[dict]:
    if not isinstance(payload, dict):
        raise FirstPartySourceError("Graphwise payload requires discovery HTML and detail records")
    discovered = graphwise_discovery_links(payload.get("careersHtml"), source)
    details = payload.get("details")
    if not isinstance(details, list):
        raise FirstPartySourceError("Graphwise detail payload requires an array")
    if len(details) > source.max_records_per_run:
        raise FirstPartySourceError("Graphwise detail payload exceeds its record cap")
    by_url = {}
    for item in details:
        if not isinstance(item, dict):
            raise FirstPartySourceError("Graphwise detail records must be objects")
        detail_url, slug = _graphwise_job_url(str(item.get("link") or ""))
        if str(item.get("slug") or "") != slug:
            raise FirstPartySourceError("Graphwise detail slug does not match its URL")
        if detail_url in by_url:
            raise FirstPartySourceError("Graphwise detail payload contains a duplicate URL")
        by_url[detail_url] = item
    missing = sorted(set(discovered) - set(by_url))
    if missing:
        raise FirstPartySourceError(
            f"Graphwise detail payload is missing {len(missing)} discovered opening(s)"
        )
    records = []
    for detail_url in discovered:
        item = by_url[detail_url]
        wordpress_id = item.get("id")
        if isinstance(wordpress_id, bool) or not isinstance(wordpress_id, int) or wordpress_id <= 0:
            raise FirstPartySourceError("Graphwise detail record lacks a stable WordPress item ID")
        title = item.get("title")
        content = item.get("content")
        if not isinstance(title, dict) or not isinstance(content, dict):
            raise FirstPartySourceError("Graphwise detail record lacks rendered title or content")
        apply_url = _graphwise_apply_url(_graphwise_field(item, "job-form", "bamboo-url") or "")
        location = _graphwise_field(item, "skills", "location")
        contract = _graphwise_field(item, "skills", "contract-type")
        record = _base_record(
            source,
            source_id=str(wordpress_id),
            url=apply_url,
            source_url=detail_url,
            title=str(title.get("rendered") or ""),
            description=str(content.get("rendered") or ""),
            location=location,
            date_posted=_iso_date(item.get("date")),
            remote="remote" in str(location or "").casefold(),
            workplace_mode=location,
            employment_type=contract,
        )
        # WordPress documents this value as a content item ID, not a requisition ID.
        record.pop("requisitionId", None)
        records.append(record)
    return records
