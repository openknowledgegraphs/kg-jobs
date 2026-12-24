"""First-party career adapter: drupal_rss.

Moved unchanged from first_party_sources.py.
"""

from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime

from first_party_adapters.base import (
    DRUPAL_RSS_ADAPTER,
    FirstPartySource,
    FirstPartySourceError,
    _ClassContainerParser,
    _base_record,
    _enforce_record_cap,
)


def _drupal_rss_items(feed_xml: str, source: FirstPartySource) -> list[dict]:
    if not isinstance(feed_xml, str):
        raise FirstPartySourceError("Drupal RSS feed must be XML text")
    try:
        root = ET.fromstring(feed_xml)
    except ET.ParseError as exc:
        raise FirstPartySourceError("Drupal RSS feed is malformed") from exc
    channel = root.find("channel") if root.tag == "rss" else None
    if (
        channel is None
        or (channel.findtext("title") or "").strip() != "New Career Opportunities at U-M"
        or (channel.findtext("link") or "").strip() != "https://careers.umich.edu/"
    ):
        raise FirstPartySourceError("Drupal RSS feed identity is malformed")
    rows = []
    for item in channel.findall("item"):
        url = (item.findtext("link") or "").strip()
        guid = (item.findtext("guid") or "").strip()
        title = (item.findtext("title") or "").strip()
        match = re.fullmatch(
            r"https://careers\.umich\.edu/job_detail/([1-9]\d*)/[a-z0-9][a-z0-9-]*",
            url,
        )
        title_match = re.fullmatch(r"(.+?) \(([1-9]\d*)\)", title)
        if not match or guid != url or not title_match or title_match.group(2) != match.group(1):
            raise FirstPartySourceError("Drupal RSS item violates its exact detail identity")
        try:
            posted = parsedate_to_datetime((item.findtext("pubDate") or "").strip())
        except (TypeError, ValueError) as exc:
            raise FirstPartySourceError("Drupal RSS item has an invalid publication date") from exc
        rows.append({
            "id": match.group(1), "url": url,
            "title": html.unescape(title_match.group(1)),
            "datePosted": posted.date().isoformat(),
        })
    _enforce_record_cap(rows, source, "Drupal RSS feed")
    return rows


def drupal_rss_records(payload, source: FirstPartySource) -> list[dict]:
    if source.adapter != DRUPAL_RSS_ADAPTER or not isinstance(payload, dict):
        raise FirstPartySourceError("Drupal RSS payload requires its reviewed adapter")
    rows = _drupal_rss_items(payload.get("feedXml"), source)
    details = payload.get("details")
    if not isinstance(details, list):
        raise FirstPartySourceError("Drupal RSS payload requires hydrated details")
    by_url = {
        str(row.get("url") or ""): row.get("html")
        for row in details if isinstance(row, dict)
    }
    if set(by_url) != {row["url"] for row in rows} or any(
        not isinstance(value, str) for value in by_url.values()
    ):
        raise FirstPartySourceError("Drupal RSS details do not exactly match the feed")
    records = []
    for row in rows:
        parser = _ClassContainerParser({"details-listing", "field_job_description"})
        parser.feed(by_url[row["url"]])
        if parser.container_count != 1 or len(parser.description) < 80:
            raise FirstPartySourceError("Drupal job detail lacks its exact content container")
        records.append(_base_record(
            source, source_id=row["id"], url=row["url"], title=row["title"],
            description=parser.description, location=None,
            date_posted=row["datePosted"], requisition_id=row["id"],
        ))
    return records
