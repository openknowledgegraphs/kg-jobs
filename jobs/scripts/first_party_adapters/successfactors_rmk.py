"""First-party career adapter: successfactors_rmk.

Moved unchanged from first_party_sources.py.
"""

from __future__ import annotations

import html
import re
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse

from first_party_adapters.base import (
    FirstPartySource,
    FirstPartySourceError,
    SUCCESSFACTORS_RMK_ADAPTER,
    _base_record,
    _enforce_record_cap,
    _english_month_date,
    _strip_html,
)


class _SuccessFactorsRmkDetailParser(HTMLParser):
    _VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}

    def __init__(self) -> None:
        super().__init__()
        self.title_parts = []
        self.description_parts = []
        self.title_depth = 0
        self.description_depth = 0
        self.location = None
        self.address = {}
        self.date_posted = None
        self.job_depth = 0
        self.postal_depth = 0

    def handle_starttag(self, tag: str, attrs) -> None:
        tag = tag.casefold()
        values = {key.casefold(): value for key, value in attrs}
        itemprop = (values.get("itemprop") or "").casefold()
        itemtype = (values.get("itemtype") or "").casefold()
        if self.job_depth and tag not in self._VOID:
            self.job_depth += 1
        elif itemtype.endswith("/jobposting"):
            self.job_depth = 1
        if self.postal_depth and tag not in self._VOID:
            self.postal_depth += 1
        elif self.job_depth and itemtype.endswith("/postaladdress"):
            self.postal_depth = 1
        if tag == "meta" and self.job_depth and (
            itemprop == "streetaddress" or self.postal_depth and itemprop in {
                "addresslocality", "addressregion", "addresscountry", "postalcode"
            }
        ):
            self.address[itemprop] = values.get("content")
            if itemprop == "streetaddress":
                self.location = values.get("content")
        elif tag == "meta" and self.job_depth and itemprop == "dateposted":
            self.date_posted = values.get("content")
        if self.title_depth and tag not in self._VOID:
            self.title_depth += 1
        elif itemprop == "title":
            self.title_depth = 1
        if self.description_depth and tag not in self._VOID:
            self.description_depth += 1
        elif itemprop == "description":
            self.description_depth = 1

    def handle_startendtag(self, tag: str, attrs) -> None:
        self.handle_starttag(tag, attrs)
        if self.title_depth:
            self.title_depth -= 1
        if self.description_depth:
            self.description_depth -= 1

    def handle_data(self, data: str) -> None:
        if self.title_depth:
            self.title_parts.append(data)
        if self.description_depth:
            self.description_parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if self.title_depth:
            self.title_depth -= 1
        if self.description_depth:
            self.description_depth -= 1
        if self.postal_depth:
            self.postal_depth -= 1
        if self.job_depth:
            self.job_depth -= 1

    @property
    def title(self) -> str:
        return _strip_html(" ".join(self.title_parts))

    @property
    def description(self) -> str:
        return _strip_html(" ".join(self.description_parts))

    @property
    def resolved_location(self) -> str | None:
        if self.location:
            return _strip_html(self.location) or None
        parts = [
            self.address.get(key) for key in (
                "addresslocality", "addressregion", "addresscountry", "postalcode"
            )
        ]
        return ", ".join(_strip_html(part) for part in parts if _strip_html(part)) or None


def _sap_combined_compensation(description: str) -> tuple[dict | None, str | None]:
    if not re.search(r"\bcompensation\s+range\s+transparency\b", description, re.IGNORECASE):
        return None, None
    leads = re.findall(
        r"targeted annual combined range for this position is\s+([^.]*)",
        description, flags=re.IGNORECASE,
    )
    if not leads:
        return None, "reviewed transparency wording lacks a combined-range value"
    parsed = []
    for raw_value in leads:
        value = raw_value.strip()
        numeric = r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)"
        match = re.fullmatch(
            rf"\$?\s*({numeric})\s*-\s*\$?\s*({numeric})\s*\(?\s*(USD|CAD)\s*\)?",
            value, flags=re.IGNORECASE,
        )
        if not match:
            return None, f"ambiguous or unsupported combined compensation value: {value}"
        minimum, maximum = (int(item.replace(",", "")) for item in match.group(1, 2))
        if minimum <= 0 or maximum <= 0:
            return None, "combined compensation bounds must be positive"
        if minimum > maximum:
            return None, "combined compensation minimum exceeds maximum"
        parsed.append((minimum, maximum, match.group(3).upper()))
    if len(set(parsed)) > 1:
        return None, "conflicting reviewed combined compensation ranges"
    minimum, maximum, currency = parsed[0]
    return {
        "minValue": minimum,
        "maxValue": maximum,
        "currency": currency,
        "unitText": "annual",
        "basis": "base-plus-variable-target",
    }, None


def _successfactors_rmk_links(listing_html: str, source: FirstPartySource) -> tuple[set[str], int]:
    links = {
        urljoin(source.endpoint, html.unescape(value))
        for value in re.findall(
            r'<a\b[^>]*\bclass="[^"]*\bjobTitle-link\b[^"]*"[^>]*\bhref="([^"]+)"',
            listing_html, flags=re.IGNORECASE,
        )
    } | {
        urljoin(source.endpoint, html.unescape(value))
        for value in re.findall(
            r'<a\b[^>]*\bhref="([^"]+)"[^>]*\bclass="[^"]*\bjobTitle-link\b[^"]*"',
            listing_html, flags=re.IGNORECASE,
        )
    }
    text = _strip_html(listing_html)
    match = re.search(r"Results\s+\d+\s*[–-]\s*\d+\s+of\s+(\d+)", text)
    if not match:
        empty = re.search(r"Results\s+0\s+of\s+0", text)
        if empty:
            return set(), 0
        raise FirstPartySourceError("SuccessFactors RMK listing lacks a stable result total")
    for url in links:
        parsed = urlparse(url)
        if (
            parsed.scheme != "https" or parsed.hostname != source.allowed_host
            or not re.fullmatch(r"/job/[^?#]+/[1-9]\d*/", parsed.path)
            or parsed.params or parsed.query or parsed.fragment
        ):
            raise FirstPartySourceError("SuccessFactors RMK listing escaped its exact detail path")
    return links, int(match.group(1))


def successfactors_rmk_records(payload, source: FirstPartySource) -> list[dict]:
    if source.adapter != SUCCESSFACTORS_RMK_ADAPTER or not isinstance(payload, dict):
        raise FirstPartySourceError("SuccessFactors RMK payload requires its reviewed adapter")
    pages, details = payload.get("listingPages"), payload.get("details")
    if not isinstance(pages, list) or not pages or not isinstance(details, list):
        raise FirstPartySourceError("SuccessFactors RMK payload requires listings and details")
    if len(pages) + len(details) > source.max_requests_per_run:
        raise FirstPartySourceError("SuccessFactors RMK payload exceeds its request cap")
    discovered = set()
    total = None
    for page in pages:
        if not isinstance(page, str):
            raise FirstPartySourceError("SuccessFactors RMK listing must be HTML")
        links, page_total = _successfactors_rmk_links(page, source)
        if total is None:
            total = page_total
        elif page_total != total:
            raise FirstPartySourceError("SuccessFactors RMK total changed during pagination")
        discovered.update(links)
    if total != len(discovered):
        raise FirstPartySourceError(
            f"SuccessFactors RMK listing is partial ({len(discovered)} of {total})"
        )
    _enforce_record_cap(list(discovered), source, "SuccessFactors RMK listing")
    by_url = {
        str(row.get("url") or ""): row.get("html")
        for row in details if isinstance(row, dict)
    }
    if set(by_url) != discovered or any(not isinstance(value, str) for value in by_url.values()):
        raise FirstPartySourceError("SuccessFactors RMK details do not match discovery")
    records = []
    for url in sorted(discovered):
        source_id = urlparse(url).path.rstrip("/").rsplit("/", 1)[-1]
        parser = _SuccessFactorsRmkDetailParser()
        parser.feed(by_url[url])
        if not parser.title or len(parser.description) < 80:
            raise FirstPartySourceError("SuccessFactors RMK detail lacks title or job description")
        description = parser.description
        requisition = re.search(r"\bRequisition ID:\s*([A-Za-z0-9-]+)", description)
        employment = re.search(r"\bEmployment Type:\s*([^|]+?)(?:\s*\||$)", description)
        marker = re.search(r"(?<![A-Za-z0-9])#LI-Hybrid(?![A-Za-z0-9])", description)
        record = _base_record(
            source, source_id=source_id, url=url, title=parser.title,
            description=description, location=parser.resolved_location,
            date_posted=_english_month_date(parser.date_posted),
            workplace_mode="hybrid" if marker else None,
            employment_type=_strip_html(employment.group(1)) if employment else None,
            requisition_id=requisition.group(1) if requisition else None,
        )
        compensation, reason = _sap_combined_compensation(description)
        if compensation:
            record["combinedCompensation"] = compensation
        elif reason:
            record["normalizationDiagnostics"] = [{
                "code": "sap-invalid-combined-compensation",
                "sourceRecordId": source_id,
                "sourceField": "description",
                "reason": reason,
            }]
        records.append(record)
    return records
