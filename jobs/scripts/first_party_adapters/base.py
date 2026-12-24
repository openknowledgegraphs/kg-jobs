"""Shared types, constants and record helpers for first-party career adapters.

Moved unchanged from first_party_sources.py.
"""

from __future__ import annotations

import hashlib
import html
import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.parse import parse_qsl, urlparse

from rdflib import Graph, Namespace


KGJOBS = Namespace("https://openknowledgegraphs.com/jobs/ontology#")
OKG = Namespace("https://openknowledgegraphs.com/ontology#")
DCAT = Namespace("http://www.w3.org/ns/dcat#")
GRAPHWISE_ADAPTER = "firstparty-graphwise"
GRAPHWISE_CAREERS_URL = "https://graphwise.ai/careers/"
GRAPHWISE_DETAIL_ENDPOINT = "https://graphwise.ai/wp-json/wp/v2/job"
GRAPHWISE_DETAIL_QUERY = {
    "per_page": "100",
    "_fields": "id,slug,link,date,title,content,toolset-meta",
}
GRAPHWISE_ADAPTER_REVISION = "wordpress-numeric-id-v2"
RIPPLING_ADAPTER = "firstparty-rippling"
RIPPLING_LIST_ENDPOINT = (
    "https://ats.rippling.com/api/v2/board/topquadrant/jobs"
    "?groupJobsByLocation=true&page=0&pageSize=2"
)
RIPPLING_DETAIL_PREFIX = "https://ats.rippling.com/api/v2/board/topquadrant/jobs/"
ECCENCA_ADAPTER = "firstparty-eccenca"
ECCENCA_CAREERS_URL = "https://eccenca.com/about-us/jobs"
TEAMTAILOR_ADAPTER = "firstparty-teamtailor"
SAME_SITE_DETAIL_ADAPTER = "firstparty-same-site-detail"
TRIPLY_CAREERS_URL = "https://triply.cc/en-US/join-us"
WORKDAY_ADAPTER = "firstparty-workday"
WORKDAY_QUERY_ADAPTER = "firstparty-workday-keyword"
ORACLE_RECRUITING_ADAPTER = "firstparty-oracle-recruiting"
AMAZON_JOBS_ADAPTER = "firstparty-amazon-jobs"
SUCCESSFACTORS_RMK_ADAPTER = "firstparty-successfactors-rmk-html"
WEBCRUITER_ADAPTER = "firstparty-webcruiter"
SUCCESSFACTORS_ADAPTER = "firstparty-successfactors"
UKG_ADAPTER = "firstparty-ukg"
SOFTGARDEN_ADAPTER = "firstparty-softgarden"
REFLINE_ADAPTER = "firstparty-refline"
EMPLY_ADAPTER = "firstparty-emply"
PEOPLEADMIN_ADAPTER = "firstparty-peopleadmin"
SELECTMINDS_ADAPTER = "firstparty-selectminds"
DRUPAL_RSS_ADAPTER = "firstparty-drupal-rss-detail"
CNRS_ADAPTER = "firstparty-cnrs-unit-detail"
MICROSOFT_RESEARCH_ADAPTER = "firstparty-microsoft-research"


class FirstPartySourceError(RuntimeError):
    """A source or payload violates the reviewed local-pilot contract."""


@dataclass(frozen=True)
class FirstPartySource:
    key: str
    dataset_uri: str
    title: str
    organization_iri: str
    provider: str
    adapter: str
    extraction_mode: str
    tenant: str
    allowed_host: str
    endpoint: str
    careers_page: str
    terms_url: str
    robots_url: str
    attribution_text: str
    attribution_url: str
    republication_status: str
    refresh_interval_seconds: int
    timeout_seconds: int
    max_response_bytes: int
    max_requests_per_run: int
    max_requests_per_batch: int
    max_records_per_run: int
    review_status: str
    production_approved: bool

    @property
    def name(self) -> str:
        return self.title

    @property
    def min_refresh_interval_seconds(self) -> int:
        return self.refresh_interval_seconds


def _one(graph: Graph, subject, predicate, label: str):
    values = list(graph.objects(subject, predicate))
    if len(values) != 1:
        raise FirstPartySourceError(
            f"first-party source {subject} requires exactly one {label}; found {len(values)}"
        )
    return values[0]


def _positive_int(value, label: str, maximum: int | None = None) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise FirstPartySourceError(f"{label} must be an integer") from exc
    if parsed <= 0 or (maximum is not None and parsed > maximum):
        suffix = f" no greater than {maximum}" if maximum else ""
        raise FirstPartySourceError(f"{label} must be positive{suffix}")
    return parsed


def _https_exact_host(url: str, host: str, label: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname != host:
        raise FirstPartySourceError(f"{label} must use HTTPS on exact host {host!r}")
    if parsed.username or parsed.password or parsed.fragment:
        raise FirstPartySourceError(f"{label} contains disallowed URL components")


class _JsonLdParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self._capturing = False
        self._parts: list[str] = []
        self.blocks: list[str] = []
        self._text: list[str] = []
        self._marker_attributes: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        values = {key.casefold(): value for key, value in attrs}
        for key in ("placeholder", "aria-label", "title", "id", "class"):
            if values.get(key):
                self._marker_attributes.append(values[key])
        if tag.casefold() == "script" and (values.get("type") or "").casefold() == "application/ld+json":
            self._capturing = True
            self._parts = []

    def handle_data(self, data: str) -> None:
        if self._capturing:
            self._parts.append(data)
        else:
            self._text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag.casefold() == "script" and self._capturing:
            self.blocks.append("".join(self._parts))
            self._capturing = False
            self._parts = []

    @property
    def normalized_text(self) -> str:
        return re.sub(
            r"[-_\s]+", " ", " ".join([*self._text, *self._marker_attributes])
        ).casefold()

    @property
    def explicitly_reports_no_openings(self) -> bool:
        return any(marker in self.normalized_text for marker in (
            "no open positions", "no current openings", "no open roles",
            "no job openings", "currently no openings", "no positions available",
            "do not have any job openings", "none at this time",
        ))

    @property
    def contains_opening_marker(self) -> bool:
        return any(marker in self.normalized_text for marker in (
            "open positions", "current openings", "open roles", "job openings",
            "search in jobs", "search jobs", "view jobs",
        ))


def _strip_html(value: str | None) -> str:
    text = re.sub(r"<[^>]+>", " ", html.unescape(str(value or "")))
    return re.sub(r"\s+", " ", text).strip()


def _iso_date(value) -> str | None:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value / 1000, timezone.utc).date().isoformat()
    match = re.match(r"^(\d{4}-\d{2}-\d{2})", str(value))
    return match.group(1) if match else None


def _fingerprint(url: str) -> str:
    return hashlib.sha256(url.strip().encode("utf-8")).hexdigest()


def _mode(remote=False, raw: str | None = None) -> str:
    text = str(raw or "").casefold()
    if re.search(r"(?<![a-z0-9])hybrid(?![a-z0-9])", text):
        return "hybrid"
    if remote or re.search(r"(?<![a-z0-9])(?:remote|telecommute)(?![a-z0-9])", text):
        return "remote"
    if re.search(r"(?<![a-z0-9])(?:on[ _-]?site)(?![a-z0-9])", text):
        return "onsite"
    return "unknown"


def _location_keys(value) -> list[str]:
    if isinstance(value, dict):
        address = value.get("address", value)
        values = [
            address.get("addressLocality"), address.get("addressRegion"),
            address.get("addressCountry"), address.get("postalCode"),
        ]
    elif isinstance(value, list):
        return sorted({key for item in value for key in _location_keys(item)})
    else:
        values = re.split(r"[,;/|]", str(value or ""))
    return sorted({
        re.sub(r"\s+", " ", unicodedata_nfkc(part).strip()).casefold()
        for part in values if part and str(part).strip()
    })


def unicodedata_nfkc(value: str) -> str:
    import unicodedata
    return unicodedata.normalize("NFKC", str(value))


def _base_record(
    source: FirstPartySource, *, source_id: str, url: str, title: str,
    description: str, location: str | None, date_posted: str | None,
    valid_through: str | None = None, remote: bool = False,
    workplace_mode: str | None = None, employment_type: str | None = None,
    requisition_id: str | None = None, source_url: str | None = None,
) -> dict:
    if not source_id or not url or not title:
        raise FirstPartySourceError(f"{source.key} posting lacks stable ID, URL, or title")
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise FirstPartySourceError(f"{source.key} posting URL must be absolute HTTPS")
    allowed_posting_hosts = {
        "pinpoint": {source.allowed_host},
        "greenhouse": {
            "boards.greenhouse.io", "job-boards.greenhouse.io",
            "job-boards.eu.greenhouse.io",
            *({"databricks.com"} if source.key == "first-party-databricks" else set()),
        },
        "lever": {"jobs.lever.co"},
        "ashby": {"jobs.ashbyhq.com"},
        "teamtailor": {source.allowed_host},
        "workday": {source.allowed_host},
        "oracle-recruiting": {source.allowed_host},
        "amazon-jobs": {source.allowed_host},
        "webcruiter": {f"{source.tenant}.webcruiter.no"},
        "successfactors": {source.allowed_host},
        "ukg": {source.allowed_host},
        "softgarden": {source.allowed_host},
        "refline": {source.allowed_host},
        "emply": {source.allowed_host},
        "peopleadmin": {source.allowed_host},
        "taleo-selectminds": {source.allowed_host},
        "drupal-rss": {source.allowed_host},
        "cnrs": {source.allowed_host},
            "microsoft-research": {
                source.allowed_host, "apply.careers.microsoft.com",
            },
        "rippling": {source.allowed_host},
        "same-site": (
            {"graphwise.bamboohr.com"}
            if source.adapter == GRAPHWISE_ADAPTER
            else {source.allowed_host}
        ),
    }.get(source.provider, set())
    if parsed.hostname not in allowed_posting_hosts:
        raise FirstPartySourceError(
            f"{source.key} posting URL uses an unapproved host"
        )
    if source.key == "first-party-public-library-of-science":
        if (
            parsed.hostname != "job-boards.eu.greenhouse.io"
            or not re.fullmatch(r"/plos/jobs/[1-9]\d*", parsed.path)
            or parsed.params
            or parsed.query
            or parsed.fragment
        ):
            raise FirstPartySourceError(
                "PLOS posting URL violates its exact Greenhouse tenant/path contract"
            )
    if source.adapter in {WORKDAY_ADAPTER, WORKDAY_QUERY_ADAPTER}:
        endpoint_parts = urlparse(source.endpoint)
        site = endpoint_parts.path.split("/")[4]
        if (
            not parsed.path.startswith(f"/{site}/job/")
            or parsed.params
            or parsed.query
            or parsed.fragment
        ):
            raise FirstPartySourceError("Workday posting URL violates its exact site/path contract")
    if source.adapter == ORACLE_RECRUITING_ADAPTER:
        if (
            parsed.path
            != f"/hcmUI/CandidateExperience/en/sites/{source.tenant}/job/{source_id}/"
            or parsed.params or parsed.query or parsed.fragment
        ):
            raise FirstPartySourceError(
                "Oracle Recruiting posting URL violates its exact site/requisition contract"
            )
    if source.adapter == AMAZON_JOBS_ADAPTER:
        if (
            not re.fullmatch(rf"/en/jobs/{re.escape(source_id)}/[a-z0-9-]+", parsed.path)
            or parsed.params or parsed.query or parsed.fragment
        ):
            raise FirstPartySourceError(
                "Amazon posting URL violates its exact locale/job contract"
            )
    if source.adapter == SUCCESSFACTORS_RMK_ADAPTER:
        if (
            not re.fullmatch(rf"/job/[^?#]+/{re.escape(source_id)}/", parsed.path)
            or parsed.params or parsed.query or parsed.fragment
        ):
            raise FirstPartySourceError(
                "SuccessFactors RMK posting URL violates its exact job-detail contract"
            )
    if source.adapter == WEBCRUITER_ADAPTER:
        query = dict(parse_qsl(parsed.query, keep_blank_values=True))
        if (
            parsed.path != f"/Main/Recruit/Public/{source_id}"
            or query != {"language": "nb", "link_source_id": "0"}
            or parsed.params
            or parsed.fragment
        ):
            raise FirstPartySourceError(
                "Webcruiter posting URL violates its exact tenant/path/query contract"
            )
    if source.adapter == MICROSOFT_RESEARCH_ADAPTER:
        exact_research_path = (
            parsed.hostname == source.allowed_host
            and re.fullmatch(
                r"/en-us/research/opportunity/(?:[a-z0-9-]|%[0-9a-f]{2})+/",
                parsed.path,
            )
        )
        exact_careers_path = (
            parsed.hostname == "apply.careers.microsoft.com"
            and re.fullmatch(r"/careers/job/[1-9]\d*", parsed.path)
        )
        if not (exact_research_path or exact_careers_path) or (
            parsed.params or parsed.query or parsed.fragment
        ):
            raise FirstPartySourceError(
                "Microsoft Research posting URL violates its exact opportunity path contract"
            )
    if source.key == "first-party-databricks" and parsed.hostname == "databricks.com":
        query = parse_qsl(parsed.query, keep_blank_values=True)
        if (
            parsed.path != "/company/careers/open-positions/job"
            or parsed.params
            or parsed.fragment
            or query != [("gh_jid", str(source_id))]
        ):
            raise FirstPartySourceError(
                "first-party-databricks posting URL violates its exact path/query contract"
            )
    normalized_description = _strip_html(description)
    record_id = f"firstparty:{source.key}:{source_id}"
    source_url = source_url or url
    occurrence = {
        "sourceDataset": source.dataset_uri,
        "sourceRecordId": str(source_id),
        "sourceUrl": source_url,
        "provider": source.provider,
        "tenant": source.tenant,
        "firstParty": True,
    }
    mode = _mode(remote, workplace_mode)
    record = {
        "id": record_id,
        "sourceDataset": source.dataset_uri,
        "sourceRecordId": str(source_id),
        "sourceUrl": source_url,
        "canonicalUrl": url,
        "canonicalFingerprint": _fingerprint(url),
        "title": _strip_html(title),
        "description": normalized_description,
        "qualifications": None,
        "responsibilities": None,
        "hiringOrganization": source.attribution_text.removeprefix("Jobs at ").removeprefix("Careers at "),
        "organizationIri": source.organization_iri,
        "location": _strip_html(location) or None,
        "locationKeys": _location_keys(location),
        "workplaceMode": mode,
        "datePosted": date_posted,
        "validThrough": valid_through,
        "employmentType": employment_type,
        "requisitionId": requisition_id,
        "firstParty": True,
        "provider": source.provider,
        "tenant": source.tenant,
        "sourceOccurrences": [occurrence],
        "discoveredBy": [source.key],
        "attributionText": source.attribution_text,
        "attributionUrl": source.attribution_url,
        "sourceName": source.attribution_text,
        "sourceAttributionUrl": source.attribution_url,
    }
    if mode in {"remote", "hybrid"}:
        record["remote"] = True
    elif mode == "onsite":
        record["remote"] = False
    return record


def _enforce_record_cap(items: list, source: FirstPartySource, label: str) -> None:
    if len(items) > source.max_records_per_run:
        raise FirstPartySourceError(
            f"{source.key} {label} exceeds its record cap "
            f"({len(items)} > {source.max_records_per_run})"
        )


def _walk_jsonld(value):
    if isinstance(value, list):
        for item in value:
            yield from _walk_jsonld(item)
    elif isinstance(value, dict):
        if "@graph" in value:
            yield from _walk_jsonld(value["@graph"])
        types = value.get("@type")
        type_values = types if isinstance(types, list) else [types]
        if "JobPosting" in type_values or "https://schema.org/JobPosting" in type_values:
            yield value


def _english_month_date(value) -> str | None:
    if not value:
        return None
    normalized = re.sub(r"\s+", " ", str(value)).strip()
    for pattern in ("%b %d, %Y", "%a %b %d %H:%M:%S UTC %Y"):
        try:
            return datetime.strptime(normalized, pattern).date().isoformat()
        except ValueError:
            pass
    return _iso_date(value)


class _ClassContainerParser(HTMLParser):
    """Capture text from exact provider-owned content containers."""

    def __init__(self, required_classes: set[str]):
        super().__init__()
        self.required_classes = required_classes
        self.depth = 0
        self.container_count = 0
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        if self.depth:
            self.depth += 1
            return
        classes = set(str(dict(attrs).get("class") or "").split())
        if tag.casefold() == "div" and self.required_classes <= classes:
            self.depth = 1
            self.container_count += 1

    def handle_endtag(self, _tag: str) -> None:
        if self.depth:
            self.depth -= 1

    def handle_data(self, data: str) -> None:
        if self.depth and data.strip():
            self.parts.append(data)

    @property
    def description(self) -> str:
        return _strip_html(" ".join(self.parts))


def _date_dmy(value) -> str | None:
    match = re.fullmatch(r"(\d{2})/(\d{2})/(\d{4})", str(value or ""))
    return f"{match.group(3)}-{match.group(2)}-{match.group(1)}" if match else _iso_date(value)


def _date_mdy(value) -> str | None:
    match = re.fullmatch(r"(\d{2})/(\d{2})/(\d{4})", str(value or ""))
    return f"{match.group(3)}-{match.group(1)}-{match.group(2)}" if match else _iso_date(value)


def _one_jsonld_job(html_payload: str) -> dict:
    parser = _JsonLdParser()
    parser.feed(html_payload)
    jobs = []
    for block in parser.blocks:
        try:
            jobs.extend(_walk_jsonld(json.loads(block)))
        except json.JSONDecodeError as exc:
            raise FirstPartySourceError("provider detail contains malformed JSON-LD") from exc
    if len(jobs) != 1:
        raise FirstPartySourceError("provider detail requires exactly one JobPosting JSON-LD record")
    return jobs[0]
