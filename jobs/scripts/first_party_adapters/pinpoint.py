"""First-party career adapter: pinpoint.

Moved unchanged from first_party_sources.py.
"""

from __future__ import annotations

import re

from first_party_adapters.base import (
    FirstPartySource,
    FirstPartySourceError,
    _base_record,
    _enforce_record_cap,
)


def pinpoint_records(payload, source: FirstPartySource) -> list[dict]:
    # Digital Science's public board is shared by several businesses. Only its
    # explicitly named Metaphacts department belongs to this employer source.
    if not isinstance(payload, dict) or set(payload) != {"data"} or not isinstance(payload["data"], list):
        raise FirstPartySourceError("Pinpoint requires its complete public data array")
    _enforce_record_cap(payload["data"], source, "Pinpoint board")
    records = []
    seen = set()
    for item in payload["data"]:
        if not isinstance(item, dict) or not isinstance(item.get("job"), dict):
            raise FirstPartySourceError("Pinpoint posting lacks job metadata")
        group = item["job"].get("structure_custom_group_one")
        if not isinstance(group, dict) or not group.get("id") or not group.get("name"):
            raise FirstPartySourceError("Pinpoint posting lacks department identity")
        if str(group["id"]) != "3706":
            continue
        if group["name"] != "Metaphacts":
            raise FirstPartySourceError("Pinpoint Metaphacts department identity changed")
        identifier = str(item.get("id") or "")
        if identifier in seen:
            raise FirstPartySourceError("Pinpoint contains duplicate postings")
        seen.add(identifier)
        url = str(item.get("url") or "")
        if not re.fullmatch(r"https://digitalscience\.pinpointhq\.com/en/postings/[0-9a-f-]{36}", url):
            raise FirstPartySourceError("Pinpoint posting has an unreviewed URL")
        description = "\n".join(str(item.get(key) or "") for key in (
            "description", "key_responsibilities", "skills_knowledge_expertise", "benefits"))
        records.append(_base_record(
            source, source_id=identifier, url=url, title=item.get("title"),
            description=description, location=(item.get("location") or {}).get("name"),
            date_posted=None, valid_through=item.get("deadline_at"),
            remote=item.get("workplace_type") == "remote",
            workplace_mode=item.get("workplace_type"), employment_type=item.get("employment_type_text"),
            requisition_id=item["job"].get("requisition_id"),
        ))
    return records
