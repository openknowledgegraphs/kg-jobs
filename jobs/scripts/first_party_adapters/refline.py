"""First-party career adapter: refline.

Moved unchanged from first_party_sources.py.
"""

from __future__ import annotations

import re
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse, urlunparse

from first_party_adapters.base import (
    FirstPartySource,
    FirstPartySourceError,
    REFLINE_ADAPTER,
    _base_record,
    _enforce_record_cap,
    _iso_date,
    _one_jsonld_job,
)


class _ReflineListingParser(HTMLParser):
    def __init__(self, source: FirstPartySource):
        super().__init__()
        self.source = source
        self.links: set[str] = set()
        self.text: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag.casefold() == "a" and dict(attrs).get("href"):
            parsed = urlparse(urljoin(self.source.endpoint, dict(attrs)["href"]))
            if parsed.scheme == "https" and parsed.hostname == self.source.allowed_host and re.fullmatch(r"/499599/[0-9]{4}/pub/[1-9]\d*/index\.html", parsed.path) and not parsed.query and not parsed.fragment:
                self.links.add(urlunparse(parsed))

    def handle_data(self, data: str) -> None:
        self.text.append(data)

    @property
    def explicit_zero(self) -> bool:
        return "there are no opportunities" in " ".join(self.text).casefold()


def refline_records(payload, source: FirstPartySource) -> list[dict]:
    if source.adapter != REFLINE_ADAPTER or not isinstance(payload, dict):
        raise FirstPartySourceError("Refline payload requires its reviewed adapter")
    listing = payload.get("listingHtml")
    details = payload.get("details")
    if not isinstance(listing, str) or not isinstance(details, list):
        raise FirstPartySourceError("Refline payload requires listing HTML and details")
    parser = _ReflineListingParser(source)
    parser.feed(listing)
    if not parser.links and not parser.explicit_zero:
        raise FirstPartySourceError("Refline filter yielded zero jobs without its explicit marker")
    _enforce_record_cap(list(parser.links), source, "listing")
    by_url = {str(row.get("url") or ""): row.get("html") for row in details if isinstance(row, dict)}
    if set(by_url) != parser.links or any(not isinstance(value, str) for value in by_url.values()):
        raise FirstPartySourceError("Refline details do not exactly match filtered discovery")
    records = []
    for url in sorted(parser.links):
        item = _one_jsonld_job(by_url[url])
        match = re.fullmatch(r"/499599/([0-9]{4})/pub/([1-9]\d*)/index\.html", urlparse(url).path)
        source_id = f"{match.group(1)}:{match.group(2)}"
        location = item.get("jobLocation")
        address = location.get("address", {}) if isinstance(location, dict) else {}
        location_text = ", ".join(str(address.get(key)) for key in ("addressLocality", "addressRegion", "addressCountry") if address.get(key))
        records.append(_base_record(
            source, source_id=source_id, url=url, title=item.get("title") or "",
            description=item.get("description") or "", location=location_text or None,
            date_posted=_iso_date(item.get("datePosted")), valid_through=_iso_date(item.get("validThrough")),
            remote=str(item.get("jobLocationType") or "").upper() == "TELECOMMUTE",
            workplace_mode=item.get("jobLocationType"),
            employment_type=", ".join(item.get("employmentType", [])) if isinstance(item.get("employmentType"), list) else item.get("employmentType"),
        ))
    return records
