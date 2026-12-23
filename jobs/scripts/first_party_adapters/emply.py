"""First-party career adapter: emply.

Moved unchanged from first_party_sources.py.
"""

from __future__ import annotations

import json
import re

from first_party_adapters.base import (
    EMPLY_ADAPTER,
    FirstPartySource,
    FirstPartySourceError,
    _ClassContainerParser,
    _base_record,
    _enforce_record_cap,
    _iso_date,
    _strip_html,
)


class _EmplyDetailParser(_ClassContainerParser):
    def __init__(self):
        super().__init__({"csa_jobadText"})
        self.title_parts: list[str] = []
        self.title_depth = 0

    def handle_starttag(self, tag: str, attrs) -> None:
        classes = set(str(dict(attrs).get("class") or "").split())
        if tag.casefold() == "h1" and "css_headline" in classes:
            self.title_depth = 1
        elif self.title_depth:
            self.title_depth += 1
        super().handle_starttag(tag, attrs)

    def handle_endtag(self, tag: str) -> None:
        if self.title_depth:
            self.title_depth -= 1
        super().handle_endtag(tag)

    def handle_data(self, data: str) -> None:
        if self.title_depth:
            self.title_parts.append(data)
        super().handle_data(data)

    @property
    def title(self) -> str:
        return _strip_html(" ".join(self.title_parts))


def _decode_emply_string(value: str) -> str:
    """Decode Emply's single-quoted JavaScript string without executing code.

    Convert the outer string to JSON string syntax, preserving its escapes.
    The resulting text is still JSON and must be parsed separately.
    """
    parts = []
    index = 0
    while index < len(value):
        char = value[index]
        index += 1
        if char == "\\":
            if index == len(value):
                raise ValueError("Unterminated JavaScript escape")
            escaped = value[index]
            index += 1
            if escaped == "'":
                parts.append("'")
            elif escaped == "v":
                parts.append(r"\u000b")
            elif escaped == "x":
                digits = value[index:index + 2]
                if not re.fullmatch(r"[0-9a-fA-F]{2}", digits):
                    raise ValueError("Invalid JavaScript hex escape")
                parts.append(r"\u00" + digits)
                index += 2
            elif escaped in "\r\n":
                if escaped == "\r" and value[index:index + 1] == "\n":
                    index += 1
            else:
                # JSON validates backslashes, quotes, controls and Unicode escapes.
                parts.append("\\" + escaped)
        elif char == '"':
            parts.append(r'\"')
        elif char == "'":
            raise ValueError("Unescaped JavaScript string delimiter")
        else:
            parts.append(char)
    return json.loads('"' + "".join(parts) + '"')


def _emply_listing(payload: str, source: FirstPartySource) -> list[dict]:
    matches = re.findall(r"proceedBatch\(\{ vacancies : JSON\.parse\('(\[.*?\])'\), count : (\d+)\}\);", payload, re.DOTALL)
    if len(matches) != 1:
        raise FirstPartySourceError("Emply listing lacks one embedded bounded vacancy batch")
    try:
        rows = json.loads(_decode_emply_string(matches[0][0]))
    except ValueError as exc:
        raise FirstPartySourceError("Emply embedded vacancy batch is malformed") from exc
    if not isinstance(rows, list) or int(matches[0][1]) != len(rows):
        raise FirstPartySourceError("Emply embedded vacancy batch is partial")
    jobs = [row for row in rows if isinstance(row, dict) and not row.get("talentPool")]
    _enforce_record_cap(jobs, source, "listing")
    return jobs


def emply_records(payload, source: FirstPartySource) -> list[dict]:
    if source.adapter != EMPLY_ADAPTER or not isinstance(payload, dict):
        raise FirstPartySourceError("Emply payload requires its reviewed adapter")
    listing = payload.get("listingHtml")
    details = payload.get("details")
    if not isinstance(listing, str) or not isinstance(details, list):
        raise FirstPartySourceError("Emply payload requires listing HTML and details")
    jobs = _emply_listing(listing, source)
    expected = {str(row.get("shortId") or "") for row in jobs}
    by_id = {str(row.get("id") or ""): row for row in details if isinstance(row, dict)}
    if set(by_id) != expected or "" in expected or len(by_id) != len(details):
        raise FirstPartySourceError("Emply details do not exactly match discovery")
    records = []
    for item in jobs:
        source_id = str(item["shortId"])
        slug = str(item.get("titleAsUrl") or "")
        url = f"https://{source.allowed_host}/ad/{slug}/{source_id}"
        detail = by_id[source_id]
        if detail.get("url") != url or not isinstance(detail.get("html"), str):
            raise FirstPartySourceError("Emply detail violates the exact tenant/path contract")
        parser = _EmplyDetailParser()
        parser.feed(detail["html"])
        if parser.container_count != 1 or len(parser.description) < 80 or not parser.title:
            raise FirstPartySourceError("Emply detail lacks exact complete job content")
        records.append(_base_record(
            source, source_id=source_id, url=url, title=parser.title,
            description=parser.description, location=str(item.get("location") or "") or None,
            date_posted=_iso_date(item.get("published")), valid_through=_iso_date(item.get("deadline")),
            remote="remote" in str(item.get("location") or "").casefold(),
            workplace_mode=item.get("location"), requisition_id=str(item.get("number") or "") or None,
        ))
    return records
