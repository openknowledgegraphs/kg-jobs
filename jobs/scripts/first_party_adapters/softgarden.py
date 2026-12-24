"""First-party career adapter: softgarden.

Moved unchanged from first_party_sources.py.
"""

from __future__ import annotations

import html
import re
from html.parser import HTMLParser
from urllib.parse import parse_qsl, urljoin, urlparse, urlunparse

from first_party_adapters.base import (
    FirstPartySource,
    FirstPartySourceError,
    SOFTGARDEN_ADAPTER,
    _base_record,
    _enforce_record_cap,
    _iso_date,
    _one_jsonld_job,
)


class _SoftgardenListingParser(HTMLParser):
    def __init__(self, source: FirstPartySource):
        super().__init__()
        self.source = source
        self.links: dict[str, str] = {}
        self.text: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag.casefold() != "a":
            return
        href = dict(attrs).get("href")
        if not href:
            return
        parsed = urlparse(urljoin(self.source.endpoint, html.unescape(href)))
        match = re.fullmatch(r"/job/([1-9]\d*)/[A-Za-z0-9_%().,+&-]+", parsed.path)
        query = dict(parse_qsl(parsed.query, keep_blank_values=True))
        if (
            parsed.scheme == "https" and parsed.hostname == self.source.allowed_host
            and match and set(query) == {"jobDbPVId", "l"}
            and re.fullmatch(r"[1-9]\d*", query["jobDbPVId"]) and query["l"] == "en"
            and not parsed.params and not parsed.fragment
        ):
            self.links[match.group(1)] = urlunparse(parsed)

    def handle_data(self, data: str) -> None:
        self.text.append(data)

    @property
    def explicit_zero(self) -> bool:
        text = re.sub(r"\s+", " ", " ".join(self.text)).casefold()
        return any(marker in text for marker in ("no vacancies", "no open positions", "no jobs found"))


def softgarden_records(payload, source: FirstPartySource) -> list[dict]:
    if source.adapter != SOFTGARDEN_ADAPTER or not isinstance(payload, dict):
        raise FirstPartySourceError("Softgarden payload requires its reviewed adapter")
    listing = payload.get("listingHtml")
    details = payload.get("details")
    if not isinstance(listing, str) or not isinstance(details, list):
        raise FirstPartySourceError("Softgarden payload requires listing HTML and details")
    parser = _SoftgardenListingParser(source)
    parser.feed(listing)
    if not parser.links and not parser.explicit_zero:
        raise FirstPartySourceError("Softgarden listing yielded zero exact jobs without a zero marker")
    _enforce_record_cap(list(parser.links), source, "listing")
    by_url = {str(row.get("url") or ""): row.get("html") for row in details if isinstance(row, dict)}
    if set(by_url) != set(parser.links.values()) or any(not isinstance(value, str) for value in by_url.values()):
        raise FirstPartySourceError("Softgarden details do not exactly match discovery")
    records = []
    for job_id, url in sorted(parser.links.items()):
        item = _one_jsonld_job(by_url[url])
        location = item.get("jobLocation")
        address = location.get("address", {}) if isinstance(location, dict) else {}
        location_text = ", ".join(str(address.get(key)) for key in ("addressLocality", "addressRegion", "addressCountry") if address.get(key))
        records.append(_base_record(
            source, source_id=job_id, url=url, title=item.get("title") or "",
            description=item.get("description") or "", location=location_text or None,
            date_posted=_iso_date(item.get("datePosted")), valid_through=_iso_date(item.get("validThrough")),
            remote=str(item.get("jobLocationType") or "").upper() == "TELECOMMUTE",
            workplace_mode=item.get("jobLocationType"),
            employment_type=", ".join(item.get("employmentType", [])) if isinstance(item.get("employmentType"), list) else item.get("employmentType"),
        ))
    return records
