"""Validated first-party career sources and network-free fixture adapters."""

from __future__ import annotations

import hashlib
import html
import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import format_datetime, parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote, unquote, parse_qsl, urlencode, urljoin, urlparse, urlunparse

import requests
from rdflib import Graph, Namespace
from rdflib.namespace import DCTERMS, RDF

import source_progress

# Adapters live in first_party_adapters/, one module per platform. Every
# moved name is re-exported here so existing imports keep working.
from first_party_adapters.base import (  # noqa: E402,F401
    KGJOBS,
    OKG,
    DCAT,
    GRAPHWISE_ADAPTER,
    GRAPHWISE_CAREERS_URL,
    GRAPHWISE_DETAIL_ENDPOINT,
    GRAPHWISE_DETAIL_QUERY,
    GRAPHWISE_ADAPTER_REVISION,
    RIPPLING_ADAPTER,
    RIPPLING_LIST_ENDPOINT,
    RIPPLING_DETAIL_PREFIX,
    ECCENCA_ADAPTER,
    ECCENCA_CAREERS_URL,
    TEAMTAILOR_ADAPTER,
    SAME_SITE_DETAIL_ADAPTER,
    TRIPLY_CAREERS_URL,
    WORKDAY_ADAPTER,
    WORKDAY_QUERY_ADAPTER,
    ORACLE_RECRUITING_ADAPTER,
    AMAZON_JOBS_ADAPTER,
    SUCCESSFACTORS_RMK_ADAPTER,
    WEBCRUITER_ADAPTER,
    SUCCESSFACTORS_ADAPTER,
    UKG_ADAPTER,
    SOFTGARDEN_ADAPTER,
    REFLINE_ADAPTER,
    EMPLY_ADAPTER,
    PEOPLEADMIN_ADAPTER,
    SELECTMINDS_ADAPTER,
    DRUPAL_RSS_ADAPTER,
    CNRS_ADAPTER,
    MICROSOFT_RESEARCH_ADAPTER,
    FirstPartySourceError,
    FirstPartySource,
    _one,
    _positive_int,
    _https_exact_host,
    _JsonLdParser,
    _strip_html,
    _iso_date,
    _fingerprint,
    _mode,
    _location_keys,
    unicodedata_nfkc,
    _base_record,
    _enforce_record_cap,
    _walk_jsonld,
    _english_month_date,
    _ClassContainerParser,
    _date_dmy,
    _date_mdy,
    _one_jsonld_job,
)
from first_party_adapters.transport import (  # noqa: E402,F401
    _response_body,
    _fetch_body,
    _fetch_body_from_hosts,
    _bounded_request_batches,
    _request_json,
    _post_json,
    _fetch_html,
)
from first_party_adapters.greenhouse import (  # noqa: E402,F401
    greenhouse_records,
)
from first_party_adapters.lever import (  # noqa: E402,F401
    lever_records,
)
from first_party_adapters.ashby import (  # noqa: E402,F401
    ashby_records,
)
from first_party_adapters.schema import (  # noqa: E402,F401
    schema_records,
)
from first_party_adapters.rippling import (  # noqa: E402,F401
    _UUID,
    _rippling_job_url,
    rippling_discovery,
    rippling_records,
)
from first_party_adapters.eccenca import (  # noqa: E402,F401
    _EccencaCareersParser,
    eccenca_discovery_links,
    _EccencaDetailParser,
    _eccenca_job_url,
    eccenca_records,
)
from first_party_adapters.graphwise import (  # noqa: E402,F401
    _GraphwiseCareersParser,
    graphwise_discovery_links,
    _graphwise_field,
    _graphwise_job_url,
    _graphwise_apply_url,
    graphwise_records,
)
from first_party_adapters.html_detail import (  # noqa: E402,F401
    _BoundedListingParser,
    _BoundedDetailParser,
    _listing_parser,
    _validated_detail_payload,
    teamtailor_records,
    same_site_detail_records,
)
from first_party_adapters.pinpoint import (  # noqa: E402,F401
    pinpoint_records,
)
from first_party_adapters.workday import (  # noqa: E402,F401
    _workday_unavailable_id,
    workday_records,
)
from first_party_adapters.oracle_recruiting import (  # noqa: E402,F401
    oracle_recruiting_records,
)
from first_party_adapters.amazon_jobs import (  # noqa: E402,F401
    amazon_jobs_records,
)
from first_party_adapters.successfactors_rmk import (  # noqa: E402,F401
    _SuccessFactorsRmkDetailParser,
    _sap_combined_compensation,
    _successfactors_rmk_links,
    successfactors_rmk_records,
)
from first_party_adapters.webcruiter import (  # noqa: E402,F401
    _webcruiter_date,
    webcruiter_records,
    _WebcruiterDetailParser,
)
from first_party_adapters.successfactors import (  # noqa: E402,F401
    _ItempropJobParser,
    _successfactors_detail_url,
    successfactors_records,
)
from first_party_adapters.ukg import (  # noqa: E402,F401
    ukg_records,
)
from first_party_adapters.softgarden import (  # noqa: E402,F401
    _SoftgardenListingParser,
    softgarden_records,
)
from first_party_adapters.refline import (  # noqa: E402,F401
    _ReflineListingParser,
    refline_records,
)
from first_party_adapters.emply import (  # noqa: E402,F401
    _EmplyDetailParser,
    _decode_emply_string,
    _emply_listing,
    emply_records,
)
from first_party_adapters.peopleadmin import (  # noqa: E402,F401
    _PeopleAdminListingParser,
    _PeopleAdminDetailParser,
    peopleadmin_records,
)
from first_party_adapters.selectminds import (  # noqa: E402,F401
    _SelectMindsListingParser,
    _SelectMindsDetailParser,
    selectminds_records,
)
from first_party_adapters.drupal_rss import (  # noqa: E402,F401
    _drupal_rss_items,
    drupal_rss_records,
)
from first_party_adapters.cnrs import (  # noqa: E402,F401
    _CnrsListingParser,
    _CnrsDetailParser,
    cnrs_records,
)
from first_party_adapters.microsoft_research import (  # noqa: E402,F401
    microsoft_research_records,
)

ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = ROOT.parent


def load_first_party_sources(
    path: Path = REPO_ROOT / "sources.ttl",
    organizations_path: Path = REPO_ROOT / "data" / "organizations.json",
) -> dict[str, FirstPartySource]:
    graph = Graph().parse(path, format="turtle")
    try:
        organization_payload = json.loads(organizations_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise FirstPartySourceError("reviewed organization projection is missing or invalid") from exc
    organizations = {
        row.get("iri"): row for row in organization_payload.get("organizations", [])
        if row.get("iri")
    }
    output = {}
    for subject in sorted(set(graph.subjects(RDF.type, OKG.CareerSource)), key=str):
        if (subject, RDF.type, DCAT.DataService) not in graph:
            raise FirstPartySourceError(f"career source {subject} is not a dcat:DataService")
        key = str(_one(graph, subject, DCTERMS.identifier, "identifier"))
        organization_iri = str(_one(graph, subject, DCTERMS.publisher, "publisher organization"))
        organization = organizations.get(organization_iri)
        if not organization or organization.get("reviewStatus") != "evidence-reviewed":
            raise FirstPartySourceError(f"source {key} organization is not evidence-reviewed")
        if not organization.get("active"):
            raise FirstPartySourceError(f"source {key} organization is not active")
        host = str(_one(graph, subject, KGJOBS.allowedHost, "allowed host"))
        endpoint = str(_one(graph, subject, DCAT.endpointURL, "endpoint"))
        _https_exact_host(endpoint, host, f"source {key} endpoint")
        terms = str(_one(graph, subject, KGJOBS.termsURL, "terms URL"))
        robots = str(_one(graph, subject, KGJOBS.robotsURL, "robots URL"))
        attribution_url = str(_one(graph, subject, KGJOBS.attributionURL, "attribution URL"))
        careers_page = str(_one(graph, subject, DCAT.landingPage, "official careers page"))
        conforms_to = str(_one(graph, subject, DCTERMS.conformsTo, "source format contract"))
        for value, label in (
            (terms, "terms URL"), (robots, "robots URL"),
            (attribution_url, "attribution URL"), (careers_page, "official careers page"),
            (conforms_to, "source format contract"),
        ):
            if urlparse(value).scheme != "https" or not urlparse(value).hostname:
                raise FirstPartySourceError(f"source {key} {label} must be absolute HTTPS")
        adapter = str(_one(graph, subject, KGJOBS.adapter, "adapter"))
        provider = str(_one(graph, subject, KGJOBS.careerProvider, "provider"))
        allowed_adapters = {
            "pinpoint": {"firstparty-pinpoint"},
            "greenhouse": {"firstparty-greenhouse"},
            "lever": {"firstparty-lever"},
            "ashby": {"firstparty-ashby"},
            "teamtailor": {TEAMTAILOR_ADAPTER},
            "workday": {WORKDAY_ADAPTER, WORKDAY_QUERY_ADAPTER},
            "oracle-recruiting": {ORACLE_RECRUITING_ADAPTER},
            "amazon-jobs": {AMAZON_JOBS_ADAPTER},
            "webcruiter": {WEBCRUITER_ADAPTER},
            "successfactors": {SUCCESSFACTORS_ADAPTER, SUCCESSFACTORS_RMK_ADAPTER},
            "ukg": {UKG_ADAPTER},
            "softgarden": {SOFTGARDEN_ADAPTER},
            "refline": {REFLINE_ADAPTER},
            "emply": {EMPLY_ADAPTER},
            "peopleadmin": {PEOPLEADMIN_ADAPTER},
            "taleo-selectminds": {SELECTMINDS_ADAPTER},
            "drupal-rss": {DRUPAL_RSS_ADAPTER},
            "cnrs": {CNRS_ADAPTER},
            "microsoft-research": {MICROSOFT_RESEARCH_ADAPTER},
            "rippling": {RIPPLING_ADAPTER},
            "same-site": {
                "firstparty-schema", GRAPHWISE_ADAPTER, ECCENCA_ADAPTER,
                SAME_SITE_DETAIL_ADAPTER,
            },
        }
        if adapter not in allowed_adapters.get(provider, set()):
            raise FirstPartySourceError(f"source {key} has an unreviewed provider/adapter pair")
        if adapter == "firstparty-pinpoint" and (
            key != "first-party-metaphacts"
            or endpoint != "https://digitalscience.pinpointhq.com/postings.json"
            or str(_one(graph, subject, KGJOBS.tenantIdentifier, "tenant")) != "digitalscience:3706"
            or str(_one(graph, subject, KGJOBS.extractionMode, "extraction mode")) != "bounded-pinpoint-metaphacts-json"
        ):
            raise FirstPartySourceError("Pinpoint requires the reviewed Metaphacts department contract")
        if adapter == GRAPHWISE_ADAPTER and (
            key != "first-party-graphwise"
            or host != "graphwise.ai"
            or endpoint != GRAPHWISE_CAREERS_URL
            or str(_one(graph, subject, KGJOBS.extractionMode, "extraction mode"))
            != "bounded-graphwise-html-wordpress"
        ):
            raise FirstPartySourceError("Graphwise adapter requires its exact reviewed source contract")
        if adapter == RIPPLING_ADAPTER and (
            key != "first-party-topquadrant"
            or host != "ats.rippling.com"
            or endpoint != RIPPLING_LIST_ENDPOINT
            or str(_one(graph, subject, KGJOBS.extractionMode, "extraction mode"))
            != "bounded-rippling-public-api"
        ):
            raise FirstPartySourceError("TopQuadrant adapter requires its exact reviewed source contract")
        if adapter == ECCENCA_ADAPTER and (
            key != "first-party-eccenca"
            or host != "eccenca.com"
            or endpoint != ECCENCA_CAREERS_URL
            or str(_one(graph, subject, KGJOBS.extractionMode, "extraction mode"))
            != "bounded-eccenca-html-detail"
        ):
            raise FirstPartySourceError("eccenca adapter requires its exact reviewed source contract")
        if adapter == TEAMTAILOR_ADAPTER:
            endpoint_parts = urlparse(endpoint)
            if (
                endpoint_parts.path != "/jobs"
                or endpoint_parts.query
                or str(_one(graph, subject, KGJOBS.extractionMode, "extraction mode"))
                != "bounded-teamtailor-html-detail"
            ):
                raise FirstPartySourceError(
                    "Teamtailor adapter requires its exact reviewed /jobs source contract"
                )
        if adapter in {WORKDAY_ADAPTER, WORKDAY_QUERY_ADAPTER}:
            endpoint_parts = urlparse(endpoint)
            endpoint_match = re.fullmatch(
                r"/wday/cxs/([A-Za-z0-9_-]+)/([A-Za-z0-9_-]+)/jobs",
                endpoint_parts.path,
            )
            query = parse_qsl(endpoint_parts.query, keep_blank_values=True)
            tenant = str(_one(graph, subject, KGJOBS.tenantIdentifier, "tenant"))
            mode = str(_one(graph, subject, KGJOBS.extractionMode, "extraction mode"))
            if adapter == WORKDAY_ADAPTER:
                valid = (
                    endpoint_match
                    and endpoint_match.group(1) == tenant
                    and len(query) == len(dict(query))
                    and all(
                        re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", name)
                        and re.fullmatch(r"[A-Fa-f0-9]{32}", value)
                        for name, value in query
                    )
                    and mode == "bounded-workday-cxs-public-api"
                )
            else:
                reviewed = {
                    "first-party-workday-employer-review": (
                        "workday.wd5.myworkdayjobs.com", "workday",
                        "Workday", "knowledge graph",
                    ),
                    "first-party-accenture": (
                        "accenture.wd103.myworkdayjobs.com", "accenture",
                        "AccentureCareers", "ontology",
                    ),
                    "first-party-crowdstrike": (
                        "crowdstrike.wd5.myworkdayjobs.com", "crowdstrike",
                        "crowdstrikecareers", "semantics",
                    ),
                    "first-party-capital-one": (
                        "capitalone.wd12.myworkdayjobs.com", "capitalone",
                        "Capital_One", "knowledge graph",
                    ),
                }.get(key)
                valid = bool(
                    reviewed
                    and endpoint_match
                    and (host, tenant, endpoint_match.group(2), dict(query).get("searchText"))
                    == reviewed
                    and query == [("searchText", reviewed[3])]
                    and mode == "bounded-workday-cxs-keyword-api"
                )
            if not valid:
                raise FirstPartySourceError(
                    "Workday adapter requires an exact reviewed tenant/site/filter contract"
                )
        if adapter == ORACLE_RECRUITING_ADAPTER:
            endpoint_parts = urlparse(endpoint)
            query = dict(parse_qsl(endpoint_parts.query, keep_blank_values=True))
            if (
                key != "first-party-jpmorgan-chase"
                or host != "jpmc.fa.oraclecloud.com"
                or endpoint_parts.path
                != "/hcmRestApi/resources/latest/recruitingCEJobRequisitions"
                or query != {"keyword": "knowledge graph", "siteNumber": "CX_1001"}
                or str(_one(graph, subject, KGJOBS.tenantIdentifier, "tenant")) != "CX_1001"
                or str(_one(graph, subject, KGJOBS.extractionMode, "extraction mode"))
                != "bounded-oracle-recruiting-keyword-detail"
            ):
                raise FirstPartySourceError(
                    "Oracle Recruiting adapter requires JPMorganChase's exact reviewed site/query"
                )
        if adapter == AMAZON_JOBS_ADAPTER:
            endpoint_parts = urlparse(endpoint)
            if (
                key != "first-party-amazon"
                or host != "www.amazon.jobs"
                or endpoint_parts.path != "/en/search.json"
                or dict(parse_qsl(endpoint_parts.query, keep_blank_values=True))
                != {"base_query": "ontology", "sort": "relevant"}
                or str(_one(graph, subject, KGJOBS.tenantIdentifier, "tenant")) != "amazon-global"
                or str(_one(graph, subject, KGJOBS.extractionMode, "extraction mode"))
                != "bounded-amazon-jobs-keyword-json"
            ):
                raise FirstPartySourceError(
                    "Amazon Jobs adapter requires its exact reviewed global ontology query"
                )
        if adapter == WEBCRUITER_ADAPTER:
            endpoint_parts = urlparse(endpoint)
            query = dict(parse_qsl(endpoint_parts.query, keep_blank_values=True))
            if (
                endpoint_parts.path.casefold() != "/nb-no/home/companyadverts"
                or query != {
                    "companylock": str(
                        _one(graph, subject, KGJOBS.tenantIdentifier, "tenant")
                    ),
                    "link_source_ID": "0",
                }
                or not re.fullmatch(r"[1-9]\d*", query["companylock"])
                or str(_one(graph, subject, KGJOBS.extractionMode, "extraction mode"))
                != "bounded-webcruiter-company-api"
            ):
                raise FirstPartySourceError(
                    "Webcruiter adapter requires its exact companylock listing contract"
                )
        if adapter == SUCCESSFACTORS_ADAPTER:
            if (
                key != "first-party-the-open-university"
                or host != "jobs.open.ac.uk"
                or endpoint != "https://jobs.open.ac.uk/services/recruiting/v1/jobs"
                or str(_one(graph, subject, KGJOBS.tenantIdentifier, "tenant")) != "open-university"
                or str(_one(graph, subject, KGJOBS.extractionMode, "extraction mode"))
                != "bounded-successfactors-rmk-api-detail"
            ):
                raise FirstPartySourceError(
                    "SuccessFactors adapter requires the exact reviewed Open University contract"
                )
        if adapter == SUCCESSFACTORS_RMK_ADAPTER:
            endpoint_parts = urlparse(endpoint)
            if (
                key != "first-party-sap"
                or host != "careers.sap.com"
                or endpoint_parts.path != "/search/"
                or dict(parse_qsl(endpoint_parts.query, keep_blank_values=True))
                != {"createNewAlert": "false", "locale": "en_US", "q": "ontology"}
                or str(_one(graph, subject, KGJOBS.tenantIdentifier, "tenant")) != "sap:en_US"
                or str(_one(graph, subject, KGJOBS.extractionMode, "extraction mode"))
                != "bounded-successfactors-rmk-keyword-html-detail"
            ):
                raise FirstPartySourceError(
                    "SuccessFactors RMK adapter requires SAP's exact reviewed locale/query contract"
                )
        if adapter == UKG_ADAPTER:
            endpoint_parts = urlparse(endpoint)
            match = re.fullmatch(
                r"/([A-Z0-9]+)/JobBoard/([0-9a-f-]{36})/JobBoardView/LoadSearchResults",
                endpoint_parts.path,
            )
            if (
                key != "first-party-regenstrief-institute"
                or not match
                or match.group(1) != str(_one(graph, subject, KGJOBS.tenantIdentifier, "tenant"))
                or endpoint_parts.query
                or str(_one(graph, subject, KGJOBS.extractionMode, "extraction mode"))
                != "bounded-ukg-jobboard-api-detail"
            ):
                raise FirstPartySourceError("UKG adapter requires its exact reviewed board contract")
        if adapter == SOFTGARDEN_ADAPTER:
            endpoint_parts = urlparse(endpoint)
            if (
                key != "first-party-wikimedia-deutschland"
                or host != "wikimedia-deutschland.softgarden.io"
                or endpoint_parts.path != "/en/vacancies"
                or endpoint_parts.query
                or str(_one(graph, subject, KGJOBS.extractionMode, "extraction mode"))
                != "bounded-softgarden-html-schema-detail"
            ):
                raise FirstPartySourceError(
                    "Softgarden adapter requires its exact reviewed tenant listing contract"
                )
        if adapter == REFLINE_ADAPTER:
            endpoint_parts = urlparse(endpoint)
            if (
                key != "first-party-sib-swiss-institute-of-bioinformatics"
                or host != "apply.refline.ch"
                or endpoint_parts.path != "/499599/search.html"
                or dict(parse_qsl(endpoint_parts.query, keep_blank_values=True))
                != {"target": "search", "department": "sib"}
                or str(_one(graph, subject, KGJOBS.extractionMode, "extraction mode"))
                != "bounded-refline-organization-filter-detail"
            ):
                raise FirstPartySourceError(
                    "Refline adapter requires its exact reviewed department filter contract"
                )
        if adapter == EMPLY_ADAPTER:
            endpoint_parts = urlparse(endpoint)
            if (
                key != "first-party-danish-bibliographic-centre"
                or host != "dbc.career.emply.com"
                or endpoint_parts.path != "/ledige-stillinger"
                or endpoint_parts.query
                or str(_one(graph, subject, KGJOBS.extractionMode, "extraction mode"))
                != "bounded-emply-embedded-listing-html-detail"
            ):
                raise FirstPartySourceError(
                    "Emply adapter requires its exact reviewed tenant listing contract"
                )
        if adapter == PEOPLEADMIN_ADAPTER:
            endpoint_parts = urlparse(endpoint)
            query = parse_qsl(endpoint_parts.query, keep_blank_values=True)
            peopleadmin_contracts = {
                "first-party-renaissance-computing-institute": {
                    "tenant": "unc:2571",
                    "query": [
                        ("utf8", "✓"), ("query", ""),
                        ("query_v0_posted_at_date", ""),
                        ("query_organizational_tier_3_id[]", "2571"),
                        ("commit", "Search"),
                    ],
                    "mode": "bounded-peopleadmin-organization-filter-detail",
                },
                "first-party-university-of-north-carolina-at-chapel-hill": {
                    "tenant": "unc:all-staff",
                    "query": [
                        ("utf8", "✓"), ("query", ""),
                        ("query_v0_posted_at_date", ""),
                        ("1826[]", "1"), ("1826[]", "2"),
                        ("commit", "Search"),
                    ],
                    "mode": "bounded-peopleadmin-organization-board-detail",
                },
            }
            contract = peopleadmin_contracts.get(key)
            if (
                not contract or host != "unc.peopleadmin.com"
                or endpoint_parts.path != "/postings/search"
                or query != contract["query"]
                or str(_one(graph, subject, KGJOBS.tenantIdentifier, "tenant"))
                != contract["tenant"]
                or str(_one(graph, subject, KGJOBS.extractionMode, "extraction mode"))
                != contract["mode"]
            ):
                raise FirstPartySourceError(
                    "PeopleAdmin adapter requires its exact reviewed organization filter"
                )
        if adapter == SELECTMINDS_ADAPTER:
            if (
                key != "first-party-stanford-university-school-of-medicine"
                or host != "stanford.referrals.selectminds.com"
                or endpoint != "https://stanford.referrals.selectminds.com/jobs/search/"
                or str(_one(graph, subject, KGJOBS.tenantIdentifier, "tenant"))
                != "default1696:location:79"
                or str(_one(graph, subject, KGJOBS.extractionMode, "extraction mode"))
                != "bounded-selectminds-exact-location-facet-detail"
            ):
                raise FirstPartySourceError(
                    "SelectMinds adapter requires Stanford Medicine's exact reviewed location facet"
                )
        if adapter == DRUPAL_RSS_ADAPTER:
            endpoint_parts = urlparse(endpoint)
            if (
                key != "first-party-inter-university-consortium-for-political-and-social-research"
                or host != "careers.umich.edu"
                or endpoint_parts.path != "/search/feed/advanced"
                or dict(parse_qsl(endpoint_parts.query, keep_blank_values=True)) != {
                    "career_interest": "All", "department": "icpsr", "job_id": "",
                    "keyword": "", "position": "All", "regular_temporary": "All",
                    "title": "", "work_location": "All",
                }
                or str(_one(graph, subject, KGJOBS.tenantIdentifier, "tenant")) != "umich:department:icpsr"
                or str(_one(graph, subject, KGJOBS.extractionMode, "extraction mode"))
                != "bounded-drupal-department-rss-detail"
            ):
                raise FirstPartySourceError(
                    "Drupal RSS adapter requires ICPSR's exact reviewed department feed"
                )
        if adapter == CNRS_ADAPTER:
            if (
                key != "first-party-institute-of-scientific-and-technical-information"
                or host != "emploi.cnrs.fr"
                or endpoint != "https://emploi.cnrs.fr/Unites/UAR76/Offres.aspx"
                or str(_one(graph, subject, KGJOBS.tenantIdentifier, "tenant")) != "UAR76"
                or str(_one(graph, subject, KGJOBS.extractionMode, "extraction mode"))
                != "bounded-cnrs-unit-listing-detail"
            ):
                raise FirstPartySourceError(
                    "CNRS adapter requires INIST's exact reviewed unit listing"
                )
        if adapter == MICROSOFT_RESEARCH_ADAPTER:
            endpoint_parts = urlparse(endpoint)
            if (
                key != "first-party-microsoft-research"
                or host != "www.microsoft.com"
                or endpoint_parts.path
                != "/en-us/research/wp-json/microsoft-research/v1/faceted-search"
                or dict(parse_qsl(endpoint_parts.query, keep_blank_values=True)) != {
                    "facet[tax][msr-post-type]": "msr-job-opportunity",
                    "page": "1", "sort_by": "most-recent",
                }
                or str(_one(graph, subject, KGJOBS.tenantIdentifier, "tenant"))
                != "microsoft-research:msr-job-opportunity"
                or str(_one(graph, subject, KGJOBS.extractionMode, "extraction mode"))
                != "bounded-microsoft-research-faceted-api-complete-record"
            ):
                raise FirstPartySourceError(
                    "Microsoft Research adapter requires its exact reviewed faceted API"
                )
        if adapter == SAME_SITE_DETAIL_ADAPTER and (
            key != "first-party-triply"
            or host != "triply.cc"
            or endpoint != TRIPLY_CAREERS_URL
            or str(_one(graph, subject, KGJOBS.extractionMode, "extraction mode"))
            != "bounded-same-site-html-detail"
        ):
            raise FirstPartySourceError("same-site detail adapter requires its exact reviewed source contract")
        if key == "first-party-public-library-of-science":
            endpoint_parts = urlparse(endpoint)
            if (
                adapter != "firstparty-greenhouse"
                or host != "boards-api.greenhouse.io"
                or endpoint_parts.path != "/v1/boards/plos/jobs"
                or endpoint_parts.query
                or str(_one(graph, subject, KGJOBS.tenantIdentifier, "tenant")) != "plos"
            ):
                raise FirstPartySourceError(
                    "PLOS requires the exact reviewed Greenhouse tenant and API path"
                )
        review_status = str(_one(graph, subject, KGJOBS.sourceReviewStatus, "review status"))
        if review_status != "evidence-reviewed":
            raise FirstPartySourceError(f"source {key} is not evidence-reviewed")
        republication_status = str(
            _one(graph, subject, KGJOBS.republicationStatus, "republication status")
        )
        if republication_status not in {"production-approved", "local-review-only"}:
            raise FirstPartySourceError(
                f"source {key} has unsupported republication status {republication_status!r}"
            )
        production_approved = republication_status == "production-approved"
        refresh_interval = _positive_int(
            _one(graph, subject, KGJOBS.minRefreshIntervalSeconds, "refresh interval"),
            "refresh interval",
        )
        if refresh_interval < 86400:
            raise FirstPartySourceError(f"source {key} refresh interval is below 24 hours")
        max_requests_per_run = _positive_int(
            _one(graph, subject, KGJOBS.maxRequestsPerRun, "request cap"),
            "request cap",
        )
        batch_value = graph.value(subject, KGJOBS.maxRequestsPerBatch)
        max_requests_per_batch = (
            _positive_int(batch_value, "request batch cap")
            if batch_value is not None else max_requests_per_run
        )
        if max_requests_per_batch > max_requests_per_run:
            raise FirstPartySourceError(
                f"source {key} request batch cap exceeds its complete-run cap"
            )
        config = FirstPartySource(
            key=key,
            dataset_uri=str(subject),
            title=str(_one(graph, subject, DCTERMS.title, "title")),
            organization_iri=organization_iri,
            provider=provider,
            adapter=adapter,
            extraction_mode=str(_one(graph, subject, KGJOBS.extractionMode, "extraction mode")),
            tenant=str(_one(graph, subject, KGJOBS.tenantIdentifier, "tenant")),
            allowed_host=host,
            endpoint=endpoint,
            careers_page=careers_page,
            terms_url=terms,
            robots_url=robots,
            attribution_text=str(_one(graph, subject, KGJOBS.attributionText, "attribution text")),
            attribution_url=attribution_url,
            republication_status=republication_status,
            refresh_interval_seconds=refresh_interval,
            timeout_seconds=_positive_int(
                _one(graph, subject, KGJOBS.requestTimeoutSeconds, "request timeout"),
                "request timeout", 20,
            ),
            max_response_bytes=_positive_int(
                _one(graph, subject, KGJOBS.maxResponseBytes, "response cap"),
                "response cap", 15_000_000,
            ),
            max_requests_per_run=max_requests_per_run,
            max_requests_per_batch=max_requests_per_batch,
            max_records_per_run=_positive_int(
                _one(graph, subject, KGJOBS.maxRecordsPerRun, "record cap"),
                "record cap", 1_000,
            ),
            review_status=review_status,
            production_approved=production_approved,
        )
        expected_republication = (
            "production-approved" if production_approved else "local-review-only"
        )
        if config.republication_status != expected_republication:
            raise FirstPartySourceError(
                f"source {key} production and republication approvals do not agree"
            )
        if production_approved != (organization.get("jobsProductionEnabled") is True):
            raise FirstPartySourceError(
                f"source {key} republication approval does not match its reviewed organization"
            )
        if key in output:
            raise FirstPartySourceError(f"duplicate first-party source identifier {key}")
        output[key] = config
    return output


def load_production_first_party_sources(
    path: Path = REPO_ROOT / "sources.ttl",
    organizations_path: Path = REPO_ROOT / "data" / "organizations.json",
) -> dict[str, FirstPartySource]:
    """Return only explicitly reviewed and production-approved career sources."""
    sources = load_first_party_sources(path, organizations_path)
    return {
        key: source for key, source in sources.items()
        if source.production_approved
        and source.review_status == "evidence-reviewed"
        and source.republication_status == "production-approved"
    }


def records_from_payload(payload, source: FirstPartySource) -> list[dict]:
    if source.adapter == "firstparty-pinpoint":
        return pinpoint_records(payload, source)
    if source.adapter == "firstparty-greenhouse":
        return greenhouse_records(payload, source)
    if source.adapter == "firstparty-lever":
        return lever_records(payload, source)
    if source.adapter == "firstparty-ashby":
        return ashby_records(payload, source)
    if source.adapter == "firstparty-schema":
        return schema_records(payload, source)
    if source.adapter == RIPPLING_ADAPTER:
        return rippling_records(payload, source)
    if source.adapter == ECCENCA_ADAPTER:
        return eccenca_records(payload, source)
    if source.adapter == GRAPHWISE_ADAPTER:
        return graphwise_records(payload, source)
    if source.adapter == TEAMTAILOR_ADAPTER:
        return teamtailor_records(payload, source)
    if source.adapter == SAME_SITE_DETAIL_ADAPTER:
        return same_site_detail_records(payload, source)
    if source.adapter in {WORKDAY_ADAPTER, WORKDAY_QUERY_ADAPTER}:
        return workday_records(payload, source)
    if source.adapter == ORACLE_RECRUITING_ADAPTER:
        return oracle_recruiting_records(payload, source)
    if source.adapter == AMAZON_JOBS_ADAPTER:
        return amazon_jobs_records(payload, source)
    if source.adapter == WEBCRUITER_ADAPTER:
        return webcruiter_records(payload, source)
    if source.adapter == SUCCESSFACTORS_ADAPTER:
        return successfactors_records(payload, source)
    if source.adapter == SUCCESSFACTORS_RMK_ADAPTER:
        return successfactors_rmk_records(payload, source)
    if source.adapter == UKG_ADAPTER:
        return ukg_records(payload, source)
    if source.adapter == SOFTGARDEN_ADAPTER:
        return softgarden_records(payload, source)
    if source.adapter == REFLINE_ADAPTER:
        return refline_records(payload, source)
    if source.adapter == EMPLY_ADAPTER:
        return emply_records(payload, source)
    if source.adapter == PEOPLEADMIN_ADAPTER:
        return peopleadmin_records(payload, source)
    if source.adapter == SELECTMINDS_ADAPTER:
        return selectminds_records(payload, source)
    if source.adapter == DRUPAL_RSS_ADAPTER:
        return drupal_rss_records(payload, source)
    if source.adapter == CNRS_ADAPTER:
        return cnrs_records(payload, source)
    if source.adapter == MICROSOFT_RESEARCH_ADAPTER:
        return microsoft_research_records(payload, source)
    raise FirstPartySourceError(f"unsupported first-party adapter {source.adapter!r}")


def request_count_from_payload(payload, source: FirstPartySource) -> int:
    """Return the actual logical HTTP requests represented by one raw payload."""

    if not isinstance(payload, dict):
        count = 1
    elif isinstance(payload.get("requestBatches"), list):
        try:
            count = sum(
                int(batch.get("listingRequests", 0))
                + int(batch.get("detailRequests", 0))
                for batch in payload["requestBatches"]
            )
        except (AttributeError, TypeError, ValueError) as exc:
            raise FirstPartySourceError("raw request batch evidence is malformed") from exc
    elif source.adapter == GRAPHWISE_ADAPTER:
        count = 2
    elif isinstance(payload.get("listingPages"), list):
        count = len(payload["listingPages"]) + len(payload.get("details") or [])
    elif "landingHtml" in payload and "facetResponse" in payload:
        count = 2 + len(payload.get("details") or [])
    elif "listingHtml" in payload or "careersHtml" in payload:
        count = 1 + len(payload.get("details") or [])
    elif "listing" in payload and isinstance(payload.get("details"), list):
        # Webcruiter performs a landing request plus its company-scoped API
        # listing request; the other listing/detail adapters use one listing.
        count = (
            2 if source.adapter == WEBCRUITER_ADAPTER else 1
        ) + len(payload["details"])
    elif "feedXml" in payload:
        count = 1 + len(payload.get("details") or [])
    else:
        count = 1
    if count < 1 or count > source.max_requests_per_run:
        raise FirstPartySourceError(
            f"{source.key} used {count} requests outside its complete-run cap "
            f"of {source.max_requests_per_run}"
        )
    return count


class _WorkdayRequestBudget:
    def __init__(self, source):
        self.cap = source.max_requests_per_run
        self.counts = {"listingRequests": 0, "detailRequests": 0}
        self.lock = threading.Lock()

    def take(self, method):
        with self.lock:
            if sum(self.counts.values()) >= self.cap:
                raise FirstPartySourceError("Workday HTTP attempts exceed its request cap")
            self.counts["listingRequests" if method == "POST" else "detailRequests"] += 1


def _workday_request(source, session, method, endpoint, *, budget=None, **kwargs):
    # Only retry interrupted read-only requests, never HTTP errors, redirects,
    # malformed payloads or budget failures. Shared counters include retries.
    for attempt in range(3):
        if budget is not None:
            budget.take(method)
        try:
            return _workday_request_once(source, session, method, endpoint, **kwargs)
        except FirstPartySourceError as exc:
            cause = exc.__cause__
            if attempt == 2 or not isinstance(cause, (requests.ConnectionError, requests.Timeout, requests.exceptions.ChunkedEncodingError)):
                raise
            source_progress.report(retryAttempt=attempt + 1)
            time.sleep(attempt + 1)


def _retry_after(response):
    """Normalize Retry-After to seconds or an HTTP date; it is diagnostic only."""
    value = response.headers.get("Retry-After") if response is not None else None
    if value is None:
        return None
    try:
        if re.fullmatch(r"\s*[0-9]+\s*", value):
            return str(int(value))
        date = parsedate_to_datetime(value)
        # An HTTP date is always UTC, though its older forms do not say so.
        date = date.astimezone(timezone.utc) if date.tzinfo else date.replace(tzinfo=timezone.utc)
        return format_datetime(date, usegmt=True)
    except (TypeError, ValueError, IndexError, OverflowError):
        return "invalid"


def _workday_request_once(source, session, method, endpoint, **kwargs):
    _https_exact_host(endpoint, source.allowed_host, "Workday endpoint")
    started = time.monotonic()
    source_progress.report(lastStartedPath=urlparse(endpoint).path)
    response = None
    try:
        response = session.request(
            method, endpoint, timeout=source.timeout_seconds,
            allow_redirects=False, stream=True,
            headers={"User-Agent": "OKG-first-party-jobs/1.0 (+https://openknowledgegraphs.com/)"},
            **kwargs,
        )
        body = _response_body(source, response)
        source_progress.report(completed=True)
        return body
    except (requests.RequestException, FirstPartySourceError) as exc:
        source_progress.report(
            failedPath=urlparse(endpoint).path,
            failureType=type(exc).__name__,
            failureHttpStatus=getattr(response, "status_code", None),
            failureRetryAfter=_retry_after(response),
        )
        if isinstance(exc, FirstPartySourceError):
            raise
        raise FirstPartySourceError(f"{source.key} request failed: {type(exc).__name__}") from exc
    finally:
        if response is not None:
            response.close()
        source_progress.report(
            lastFinishedPath=urlparse(endpoint).path,
            lastRequestSeconds=round(time.monotonic() - started, 3),
            lastHttpStatus=getattr(response, "status_code", None),
            retryAfter=_retry_after(response),
        )


def _fetch_workday(source: FirstPartySource) -> dict:
    with requests.Session() as session:
        return _fetch_workday_with_session(source, session)


def _fetch_workday_with_session(source: FirstPartySource, session) -> dict:
    budget = _WorkdayRequestBudget(source)
    parsed = urlparse(source.endpoint)
    target = urlunparse(parsed._replace(query=""))
    query = dict(parse_qsl(parsed.query, keep_blank_values=True))
    search_text = query.pop("searchText", "")
    facets = {key: [value] for key, value in query.items()}
    page_size = min(20, source.max_records_per_run)
    listings = []
    discovered: dict[str, dict] = {}
    unavailable = set()
    offset = 0
    total = None
    while total is None or offset < total:
        if len(listings) + 1 > source.max_requests_per_run:
            raise FirstPartySourceError("Workday listing pagination exceeds its request cap")
        source_progress.report(
            phase="workday-listings", listingPages=len(listings),
            discoveredDetails=len(discovered),
        )
        body = _workday_request(source, session, "POST", target, budget=budget, json={
            "appliedFacets": facets, "limit": page_size,
            "offset": offset, "searchText": search_text,
        })
        try:
            page = json.loads(body.decode("utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise FirstPartySourceError("Workday listing returned malformed JSON") from exc
        if not isinstance(page, dict) or not isinstance(page.get("jobPostings"), list):
            raise FirstPartySourceError("Workday listing response is malformed")
        if not isinstance(page.get("total"), int) or page["total"] < 0:
            raise FirstPartySourceError("Workday listing total is malformed")
        if total is None:
            total = page["total"]
            if total > source.max_records_per_run:
                raise FirstPartySourceError(
                    f"{source.key} Workday payload exceeds its record cap "
                    f"({total} > {source.max_records_per_run})"
                )
        elif page["total"] != total and not (
            source.adapter == WORKDAY_QUERY_ADAPTER and page["total"] == 0
        ):
            raise FirstPartySourceError("Workday listing total changed during pagination")
        listings.append(page)
        for item in page["jobPostings"]:
            unavailable_id = _workday_unavailable_id(item, source)
            if unavailable_id:
                if unavailable_id in unavailable:
                    raise FirstPartySourceError("Workday contains duplicate unavailable requisitions")
                unavailable.add(unavailable_id)
                continue
            if not isinstance(item, dict) or not item.get("externalPath"):
                raise FirstPartySourceError("Workday listing entry is malformed")
            path = str(item["externalPath"])
            if path in discovered:
                raise FirstPartySourceError("Workday listing contains a duplicate job path")
            discovered[path] = item
        offset += len(page["jobPostings"])
        if offset < total and not page["jobPostings"]:
            raise FirstPartySourceError("Workday listing pagination made no progress")
    if len(listings) + len(discovered) > source.max_requests_per_run:
        raise FirstPartySourceError("Workday complete invocation exceeds its request cap")
    details = []
    request_batches = _bounded_request_batches(
        len(listings), len(discovered), source.max_requests_per_batch
    )
    base_path = parsed.path.removesuffix("/jobs")
    paths = sorted(discovered)
    source_progress.report(
        phase="workday-details", listingPages=len(listings), discoveredDetails=len(paths),
    )
    stopped = threading.Event()

    def fetch_partition(partition):
        # Sessions are owned by one worker, never shared across threads.
        rows = []
        with requests.Session() as detail_session:
            try:
                for external_path in partition:
                    if stopped.is_set():
                        break
                    detail_url = urlunparse(parsed._replace(
                        path=f"{base_path}{external_path}", query=""
                    ))
                    body = _workday_request(source, detail_session, "GET", detail_url, budget=budget)
                    try:
                        detail = json.loads(body.decode("utf-8-sig"))
                    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                        raise FirstPartySourceError("Workday detail returned malformed JSON") from exc
                    rows.append({"externalPath": external_path, "payload": detail})
            except Exception:
                # Includes 429: stop new requests and retain last-good after
                # a terminal failure. Retries count against the budget.
                stopped.set()
                raise
        return rows

    with ThreadPoolExecutor(max_workers=3) as pool:
        futures = [
            pool.submit(fetch_partition, paths[index::3])
            for index in range(min(3, len(paths)))
        ]
        for future in as_completed(futures):
            details.extend(future.result())
    if len(details) != len(paths):
        raise FirstPartySourceError("Workday detail collection is incomplete")
    details.sort(key=lambda row: row["externalPath"])
    request_batches = _bounded_request_batches(
        budget.counts["listingRequests"], budget.counts["detailRequests"], source.max_requests_per_batch
    )
    source_progress.report(phase="pipeline-after-fetch", completedDetails=len(details))
    return {
        "unavailableRequisitions": sorted(unavailable),
        "listingPages": listings,
        "details": details,
        "requestBatches": request_batches,
    }


def _fetch_oracle_recruiting(source: FirstPartySource) -> dict:
    parsed = urlparse(source.endpoint)
    target = urlunparse(parsed._replace(query=""))
    query = dict(parse_qsl(parsed.query, keep_blank_values=True))
    page_size = min(100, source.max_records_per_run)
    pages = []
    discovered = {}
    offset = 0
    total = None
    while total is None or offset < total:
        payload = _request_json(source, target, params={
            "onlyData": "true",
            "expand": "requisitionList",
            "finder": (
                f"findReqs;siteNumber={source.tenant},limit={page_size},offset={offset},"
                f"keyword={query['keyword']},useExactKeywordFlag=false"
            ),
        })
        if not isinstance(payload.get("items"), list) or len(payload["items"]) != 1:
            raise FirstPartySourceError("Oracle Recruiting listing response is malformed")
        page = payload["items"][0]
        if not isinstance(page, dict) or not isinstance(page.get("requisitionList"), list):
            raise FirstPartySourceError("Oracle Recruiting listing response is malformed")
        if total is None:
            total = page.get("TotalJobsCount")
            if not isinstance(total, int) or total < 0 or total > source.max_records_per_run:
                raise FirstPartySourceError("Oracle Recruiting result exceeds its record cap")
        elif page.get("TotalJobsCount") != total:
            raise FirstPartySourceError("Oracle Recruiting total changed during pagination")
        pages.append(page)
        for item in page["requisitionList"]:
            source_id = str(item.get("Id") or "") if isinstance(item, dict) else ""
            if not source_id or source_id in discovered:
                raise FirstPartySourceError("Oracle Recruiting listing contains a duplicate ID")
            discovered[source_id] = item
        offset += len(page["requisitionList"])
        if offset < total and not page["requisitionList"]:
            raise FirstPartySourceError("Oracle Recruiting pagination made no progress")
    if len(pages) + len(discovered) > source.max_requests_per_run:
        raise FirstPartySourceError("Oracle Recruiting invocation exceeds its request cap")
    detail_target = target.replace(
        "recruitingCEJobRequisitions", "recruitingCEJobRequisitionDetails"
    )
    details = []
    for source_id in sorted(discovered, key=int):
        payload = _request_json(source, detail_target, params={
            "onlyData": "true", "expand": "all",
            "finder": f'ById;Id="{source_id}",siteNumber={source.tenant}',
        })
        if not isinstance(payload.get("items"), list) or len(payload["items"]) != 1:
            raise FirstPartySourceError("Oracle Recruiting detail response is incomplete")
        details.append(payload["items"][0])
    return {
        "listingPages": pages,
        "details": details,
        "requestBatches": _bounded_request_batches(
            len(pages), len(details), source.max_requests_per_batch
        ),
    }


def _fetch_amazon_jobs(source: FirstPartySource) -> dict:
    parsed = urlparse(source.endpoint)
    target = urlunparse(parsed._replace(query=""))
    base = dict(parse_qsl(parsed.query, keep_blank_values=True))
    pages = []
    offset = 0
    total = None
    page_size = min(100, source.max_records_per_run)
    while total is None or offset < total:
        if len(pages) + 1 > source.max_requests_per_run:
            raise FirstPartySourceError("Amazon Jobs pagination exceeds its request cap")
        page = _request_json(source, target, params={
            **base, "offset": str(offset), "result_limit": str(page_size),
        })
        if not isinstance(page.get("jobs"), list) or not isinstance(page.get("hits"), int):
            raise FirstPartySourceError("Amazon Jobs listing response is malformed")
        if total is None:
            total = page["hits"]
            if total < 0 or total > source.max_records_per_run:
                raise FirstPartySourceError("Amazon Jobs result exceeds its record cap")
        elif page["hits"] != total:
            raise FirstPartySourceError("Amazon Jobs total changed during pagination")
        pages.append(page)
        offset += len(page["jobs"])
        if offset < total and not page["jobs"]:
            raise FirstPartySourceError("Amazon Jobs pagination made no progress")
    return {"listingPages": pages}


def _fetch_successfactors_rmk(source: FirstPartySource) -> dict:
    parsed = urlparse(source.endpoint)
    base_query = list(parse_qsl(parsed.query, keep_blank_values=True))
    pages = []
    discovered = set()
    offset = 0
    total = None
    while total is None or offset < total:
        query = [*base_query]
        if offset:
            query.append(("startrow", str(offset)))
        listing_url = urlunparse(parsed._replace(query=urlencode(query)))
        body = _fetch_body(source, listing_url)
        try:
            listing_html = body.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise FirstPartySourceError("SuccessFactors RMK listing returned invalid UTF-8") from exc
        links, page_total = _successfactors_rmk_links(listing_html, source)
        if total is None:
            total = page_total
            if total > source.max_records_per_run:
                raise FirstPartySourceError("SuccessFactors RMK result exceeds its record cap")
        elif page_total != total:
            raise FirstPartySourceError("SuccessFactors RMK total changed during pagination")
        new_links = links - discovered
        if offset < total and not new_links:
            raise FirstPartySourceError("SuccessFactors RMK pagination made no progress")
        discovered.update(new_links)
        pages.append(listing_html)
        offset = len(discovered)
    if len(pages) + len(discovered) > source.max_requests_per_run:
        raise FirstPartySourceError("SuccessFactors RMK invocation exceeds its request cap")
    details = []
    for url in sorted(discovered):
        body = _fetch_body(source, url)
        try:
            detail_html = body.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise FirstPartySourceError("SuccessFactors RMK detail returned invalid UTF-8") from exc
        details.append({"url": url, "html": detail_html})
    return {
        "listingPages": pages,
        "details": details,
        "requestBatches": _bounded_request_batches(
            len(pages), len(details), source.max_requests_per_batch
        ),
    }


def _fetch_webcruiter(source: FirstPartySource) -> dict:
    parsed = urlparse(source.endpoint)
    query = dict(parse_qsl(parsed.query, keep_blank_values=True))
    if source.max_requests_per_run < 2:
        raise FirstPartySourceError("Webcruiter adapter requires listing requests within its cap")
    session = requests.Session()
    headers = {
        "User-Agent": "OKG-first-party-jobs/1.0 (+https://openknowledgegraphs.com/)"
    }
    try:
        landing_response = session.get(
            source.endpoint,
            timeout=source.timeout_seconds,
            allow_redirects=False,
            headers=headers,
            stream=True,
        )
    except requests.RequestException as exc:
        raise FirstPartySourceError(
            f"{source.key} request failed: {type(exc).__name__}"
        ) from exc
    try:
        landing = _response_body(source, landing_response).decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise FirstPartySourceError("Webcruiter page returned invalid UTF-8") from exc
    tokens = re.findall(
        r'name="__RequestVerificationToken"[^>]+value="([^"]+)"', landing
    )
    if len(tokens) != 1:
        raise FirstPartySourceError("Webcruiter page lacks one request-verification token")
    api_url = f"https://{source.allowed_host}/api/odvert/companysearch/{source.tenant}"
    form = {
        "page": 1,
        "pageSize": source.max_records_per_run,
        "skip": 0,
        "take": source.max_records_per_run,
        "sort[0][field]": "1",
        "sort[0][dir]": "desc",
    }
    try:
        response = session.post(
            api_url,
            data=form,
            timeout=source.timeout_seconds,
            allow_redirects=False,
            headers={
                **headers,
                "Referer": source.endpoint,
                "X-Accept-Language": "nb",
                "X-RequestVerificationToken": tokens[0],
                "X-Requested-With": "XMLHttpRequest",
            },
            stream=True,
        )
    except requests.RequestException as exc:
        raise FirstPartySourceError(
            f"{source.key} request failed: {type(exc).__name__}"
        ) from exc
    body = _response_body(source, response)
    try:
        payload = json.loads(body.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise FirstPartySourceError("Webcruiter endpoint returned malformed JSON") from exc
    if not isinstance(payload, dict) or payload.get("LastFilterQuery") != (
        f"(companyIds/any(b: b eq '{query['companylock']}'))"
    ):
        raise FirstPartySourceError("Webcruiter response lacks the exact companylock filter")
    rows = payload.get("Data")
    if not isinstance(rows, list):
        raise FirstPartySourceError("Webcruiter response lacks its Data array")
    if len(rows) + 2 > source.max_requests_per_run:
        raise FirstPartySourceError("Webcruiter listing and details exceed its request cap")
    details = []
    detail_host = f"{source.tenant}.webcruiter.no"
    for item in rows:
        if not isinstance(item, dict):
            raise FirstPartySourceError("Webcruiter listing entry is malformed")
        job_id = str(item.get("Id") or "")
        detail_url = str(item.get("OpenAdvertUrl") or "")
        body = _fetch_body_from_hosts(source, detail_url, {detail_host})
        try:
            detail_html = body.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise FirstPartySourceError("Webcruiter detail returned invalid UTF-8") from exc
        details.append({"id": job_id, "url": detail_url, "html": detail_html})
    return {"listing": payload, "details": details}


def _fetch_successfactors(source: FirstPartySource) -> dict:
    # The API's "date" order is chronological; "recent" can overlap pages.
    pages = []
    rows = []
    seen_ids = set()
    total = None
    while total is None or len(rows) < total:
        # Reserve one detail request per advertised job before fetching more
        # listing pages. Never hydrate or return a partial listing.
        if len(pages) + 1 + (total or 0) > source.max_requests_per_run:
            raise FirstPartySourceError("SuccessFactors pagination exceeds its reviewed request cap")
        listing = _post_json(source, source.endpoint, {
            "keywords": "", "locale": "en_GB", "location": "",
            "pageNumber": len(pages), "sortBy": "date",
        })
        batch = listing.get("jobSearchResult") if isinstance(listing, dict) else None
        advertised = listing.get("totalJobs") if isinstance(listing, dict) else None
        if not isinstance(batch, list) or type(advertised) is not int or advertised < 0:
            raise FirstPartySourceError("SuccessFactors result is malformed")
        if total is None:
            total = advertised
        if advertised != total:
            raise FirstPartySourceError("SuccessFactors totals changed during pagination")
        if total > source.max_records_per_run or len(pages) + 1 + total > source.max_requests_per_run:
            raise FirstPartySourceError("SuccessFactors listing exceeds its reviewed caps")
        if not batch and len(rows) < total:
            raise FirstPartySourceError("SuccessFactors pagination ended before its advertised total")
        for wrapper in batch:
            item = wrapper.get("response") if isinstance(wrapper, dict) else None
            if not isinstance(item, dict):
                raise FirstPartySourceError("SuccessFactors listing entry is malformed")
            job_id = str(item.get("id") or "")
            _successfactors_detail_url(source, job_id, str(item.get("urlTitle") or ""))
            if job_id in seen_ids:
                raise FirstPartySourceError("SuccessFactors pagination repeated a job ID")
            seen_ids.add(job_id)
        pages.append(listing)
        rows.extend(batch)
        if len(rows) > total:
            raise FirstPartySourceError("SuccessFactors rows exceed the advertised total")
    details = []
    for wrapper in rows:
        item = wrapper["response"]
        job_id = str(item["id"])
        url = _successfactors_detail_url(source, job_id, str(item["urlTitle"]))
        details.append({"id": job_id, "url": url, "html": _fetch_html(source, url)})
    return {"listing": {"totalJobs": total, "jobSearchResult": rows},
            "listingPages": pages, "details": details}


def _fetch_ukg(source: FirstPartySource) -> dict:
    listing = _post_json(source, source.endpoint, {
        "opportunitySearch": {
            "QueryString": "", "Filters": [],
            "Top": source.max_records_per_run, "Skip": 0,
            "OrderBy": [{
                "Value": "postedDateDesc", "PropertyName": "PostedDate", "Ascending": False,
            }],
        }
    })
    rows = listing.get("opportunities") if isinstance(listing, dict) else None
    if not isinstance(rows, list) or listing.get("totalCount") != len(rows):
        raise FirstPartySourceError("UKG result is malformed or exceeds one bounded page")
    if len(rows) > source.max_records_per_run or len(rows) + 1 > source.max_requests_per_run:
        raise FirstPartySourceError("UKG listing exceeds its reviewed caps")
    parsed = urlparse(source.endpoint)
    board_prefix = parsed.path.split("/JobBoardView/", 1)[0]
    details = []
    for item in rows:
        job_id = str(item.get("Id") or "") if isinstance(item, dict) else ""
        if not re.fullmatch(r"[0-9a-f]{8}-[0-9a-f-]{27}", job_id):
            raise FirstPartySourceError("UKG listing contains an invalid opportunity ID")
        url = urlunparse(parsed._replace(
            path=f"{board_prefix}/OpportunityDetail", query=urlencode({"opportunityId": job_id})
        ))
        detail_html = _fetch_html(source, url)
        match = re.search(
            r"new US\.Opportunity\.CandidateOpportunityDetail\((\{.*?\})\);",
            detail_html, re.DOTALL,
        )
        if not match:
            raise FirstPartySourceError("UKG detail lacks its exact candidate-opportunity payload")
        try:
            details.append(json.loads(match.group(1)))
        except json.JSONDecodeError as exc:
            raise FirstPartySourceError("UKG detail payload is malformed") from exc
    return {"listing": listing, "details": details}


def _fetch_softgarden(source: FirstPartySource) -> dict:
    listing_html = _fetch_html(source, source.endpoint)
    parser = _SoftgardenListingParser(source)
    parser.feed(listing_html)
    if len(parser.links) + 1 > source.max_requests_per_run:
        raise FirstPartySourceError("Softgarden listing and details exceed its request cap")
    return {
        "listingHtml": listing_html,
        "details": [
            {"url": url, "html": _fetch_html(source, url)}
            for url in sorted(parser.links.values())
        ],
    }


def _fetch_refline(source: FirstPartySource) -> dict:
    parsed = urlparse(source.endpoint)
    endpoint = urlunparse(parsed._replace(query="target=search"))
    try:
        response = requests.post(
            endpoint, data={"department": "sib", "workplace": "all"},
            timeout=source.timeout_seconds, allow_redirects=False,
            headers={"User-Agent": "OKG-first-party-jobs/1.0 (+https://openknowledgegraphs.com/)"},
            stream=True,
        )
    except requests.RequestException as exc:
        raise FirstPartySourceError(f"{source.key} request failed: {type(exc).__name__}") from exc
    try:
        listing_html = _response_body(source, response).decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise FirstPartySourceError("Refline filter returned invalid UTF-8") from exc
    parser = _ReflineListingParser(source)
    parser.feed(listing_html)
    if len(parser.links) + 1 > source.max_requests_per_run:
        raise FirstPartySourceError("Refline listing and details exceed its request cap")
    return {
        "listingHtml": listing_html,
        "details": [{"url": url, "html": _fetch_html(source, url)} for url in sorted(parser.links)],
    }


def _fetch_emply(source: FirstPartySource) -> dict:
    listing_html = _fetch_html(source, source.endpoint)
    jobs = _emply_listing(listing_html, source)
    if len(jobs) + 1 > source.max_requests_per_run:
        raise FirstPartySourceError("Emply listing and details exceed its request cap")
    details = []
    for item in jobs:
        source_id = str(item.get("shortId") or "")
        slug = str(item.get("titleAsUrl") or "")
        if not re.fullmatch(r"[a-z0-9]+", source_id) or not re.fullmatch(r"[a-z0-9][a-z0-9-]*", slug):
            raise FirstPartySourceError("Emply listing contains an invalid job identity")
        url = f"https://{source.allowed_host}/ad/{slug}/{source_id}"
        details.append({"id": source_id, "url": url, "html": _fetch_html(source, url)})
    return {"listingHtml": listing_html, "details": details}


def _fetch_peopleadmin(source: FirstPartySource) -> dict:
    listing_pages = []
    pending = [source.endpoint]
    visited = set()
    links = set()
    request_batches = []

    def note_request(field: str) -> None:
        if sum(
            batch["listingRequests"] + batch["detailRequests"]
            for batch in request_batches
        ) >= source.max_requests_per_run:
            raise FirstPartySourceError(
                "PeopleAdmin complete invocation exceeds its request cap"
            )
        if (
            not request_batches
            or request_batches[-1]["listingRequests"]
            + request_batches[-1]["detailRequests"]
            >= source.max_requests_per_batch
        ):
            request_batches.append({
                "batch": len(request_batches) + 1,
                "listingRequests": 0,
                "detailRequests": 0,
            })
        request_batches[-1][field] += 1

    while pending:
        url = pending.pop(0)
        if url in visited:
            continue
        if len(visited) + 1 > source.max_records_per_run:
            raise FirstPartySourceError(
                "PeopleAdmin pagination exceeds its reviewed page/record bound"
            )
        note_request("listingRequests")
        listing_html = _fetch_html(source, url)
        visited.add(url)
        listing_pages.append({"url": url, "html": listing_html})
        parser = _PeopleAdminListingParser(source)
        parser.feed(listing_html)
        links.update(parser.links)
        pending.extend(sorted(parser.page_links - visited - set(pending)))
    _enforce_record_cap(list(links), source, "listing")
    details = []
    for url in sorted(links):
        note_request("detailRequests")
        details.append({"url": url, "html": _fetch_html(source, url)})
    if len(listing_pages) + len(details) > source.max_requests_per_run:
        raise FirstPartySourceError(
            "PeopleAdmin complete invocation exceeds its request cap"
        )
    return {
        "listingPages": listing_pages,
        "details": details,
        "requestBatches": request_batches,
    }


def _fetch_selectminds(source: FirstPartySource) -> dict:
    session = requests.Session()
    headers = {
        # This reviewed SelectMinds tenant rejects the generic OKG agent but
        # serves its public board to curl-compatible clients. Keep the
        # source-specific transport identity local to this exact adapter.
        "User-Agent": "curl/8.7.1"
    }

    def request(
        method: str,
        url: str,
        *,
        token: str | None = None,
        allow_initial_search_redirect: bool = False,
    ) -> bytes:
        _https_exact_host(url, source.allowed_host, "SelectMinds request URL")
        request_headers = dict(headers)
        if token:
            request_headers.update({
                "Referer": source.endpoint,
                "X-Requested-With": "XMLHttpRequest",
                "tss-token": token,
            })
        try:
            response = session.request(
                method, url, timeout=source.timeout_seconds, allow_redirects=False,
                headers=request_headers, stream=True,
            )
        except requests.RequestException as exc:
            raise FirstPartySourceError(
                f"{source.key} request failed: {type(exc).__name__}"
            ) from exc
        if allow_initial_search_redirect and response.status_code == 307:
            location = response.headers.get("Location") or ""
            redirect_url = urljoin(url, location)
            parsed_redirect = urlparse(redirect_url)
            if (
                parsed_redirect.scheme != "https"
                or parsed_redirect.hostname != source.allowed_host
                or parsed_redirect.username
                or parsed_redirect.password
                or parsed_redirect.query
                or parsed_redirect.fragment
                or not re.fullmatch(r"/jobs/search/[1-9]\d*", parsed_redirect.path)
            ):
                response.close()
                raise FirstPartySourceError(
                    "SelectMinds landing redirect escaped its exact search contract"
                )
            response.close()
            try:
                response = session.request(
                    method,
                    redirect_url,
                    timeout=source.timeout_seconds,
                    allow_redirects=False,
                    headers=request_headers,
                    stream=True,
                )
            except requests.RequestException as exc:
                raise FirstPartySourceError(
                    f"{source.key} request failed: {type(exc).__name__}"
                ) from exc
        return _response_body(source, response)

    try:
        landing_html = request(
            "GET", source.endpoint, allow_initial_search_redirect=True
        ).decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise FirstPartySourceError("SelectMinds landing page returned invalid UTF-8") from exc
    tokens = re.findall(r'id\s*=\s*"tsstoken"\s+value\s*=\s*"([^"]+)"', landing_html)
    base_ids = re.findall(r'data-jsid="([1-9]\d*)"', landing_html)
    if len(tokens) != 1 or len(set(base_ids)) != 1:
        raise FirstPartySourceError("SelectMinds landing page lacks one token/search ID")
    base_id = base_ids[0]
    facet_path = f"/ajax/jobs/{base_id}/add/location/79"
    if landing_html.count(f'data-href="{facet_path}"') != 1:
        raise FirstPartySourceError("SelectMinds landing page lacks the exact Medicine facet")
    facet_url = f"https://{source.allowed_host}{facet_path}?uid=1"
    try:
        facet = json.loads(request("POST", facet_url, token=tokens[0]).decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise FirstPartySourceError("SelectMinds facet endpoint returned malformed JSON") from exc
    search_id = str(facet.get("Result") or "") if isinstance(facet, dict) else ""
    total = str(facet.get("UserMessage") or "") if isinstance(facet, dict) else ""
    if facet.get("Status") != "OK" or not re.fullmatch(r"[1-9]\d*", search_id) or not total.isdigit():
        raise FirstPartySourceError("SelectMinds facet endpoint returned an invalid result")
    if int(total) > source.max_records_per_run:
        raise FirstPartySourceError("SelectMinds filtered result exceeds its record cap")
    listing_pages = []
    page = 1
    page_count = None
    discovered: set[str] = set()
    while page_count is None or page <= page_count:
        if len(listing_pages) + 3 > source.max_requests_per_run:
            raise FirstPartySourceError(
                "SelectMinds listing invocation exceeds its request cap"
            )
        query = {
            "JobSearch.id": search_id,
            "site-name": "default1696",
            "include_site": "true",
            "uid": str(page + 1),
        }
        if page > 1:
            query["page_index"] = str(page)
        results_url = (
            f"https://{source.allowed_host}/ajax/content/job_results?{urlencode(query)}"
        )
        try:
            wrapper = json.loads(request("POST", results_url, token=tokens[0]).decode("utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise FirstPartySourceError("SelectMinds results endpoint returned malformed JSON") from exc
        html_fragment = wrapper.get("Result") if isinstance(wrapper, dict) else None
        if wrapper.get("Status") != "OK" or not isinstance(html_fragment, str):
            raise FirstPartySourceError("SelectMinds results endpoint returned an invalid result")
        parser = _SelectMindsListingParser(source, search_id)
        parser.feed(html_fragment)
        if parser.result_roots != 1 or parser.current_page != page:
            raise FirstPartySourceError("SelectMinds results page identity is malformed")
        if page_count is None:
            page_count = parser.page_count
        elif parser.page_count != page_count:
            raise FirstPartySourceError("SelectMinds page count changed during pagination")
        if discovered & parser.links:
            raise FirstPartySourceError("SelectMinds results contain duplicate jobs")
        discovered.update(parser.links)
        listing_pages.append({"page": page, "url": results_url, "html": html_fragment})
        page += 1
    if len(discovered) != int(total):
        raise FirstPartySourceError(
            f"SelectMinds listing is partial ({len(discovered)} of {total})"
        )
    total_requests = len(listing_pages) + len(discovered) + 2
    if total_requests > source.max_requests_per_run:
        raise FirstPartySourceError(
            "SelectMinds complete invocation exceeds its request cap"
        )
    request_batches = _bounded_request_batches(
        len(listing_pages) + 2,
        len(discovered),
        source.max_requests_per_batch,
    )
    details = []
    for url in sorted(discovered):
        try:
            detail_html = request("GET", url).decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise FirstPartySourceError("SelectMinds detail returned invalid UTF-8") from exc
        details.append({"url": url, "html": detail_html})
    return {
        "landingHtml": landing_html,
        "facetResponse": facet,
        "listingPages": listing_pages,
        "details": details,
        "requestBatches": request_batches,
    }


def _fetch_drupal_rss(source: FirstPartySource) -> dict:
    try:
        feed_xml = _fetch_body(source, source.endpoint).decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise FirstPartySourceError("Drupal RSS feed returned invalid UTF-8") from exc
    rows = _drupal_rss_items(feed_xml, source)
    if len(rows) + 1 > source.max_requests_per_run:
        raise FirstPartySourceError("Drupal RSS feed/details exceed its request cap")
    return {
        "feedXml": feed_xml,
        "details": [
            {"url": row["url"], "html": _fetch_html(source, row["url"])}
            for row in rows
        ],
    }


def _fetch_cnrs(source: FirstPartySource) -> dict:
    listing_html = _fetch_html(source, source.endpoint)
    parser = _CnrsListingParser(source)
    parser.feed(listing_html)
    if len(parser.links) + 1 > source.max_requests_per_run:
        raise FirstPartySourceError("CNRS listing/details exceed its request cap")
    return {
        "listingHtml": listing_html,
        "details": [
            {"url": url, "html": _fetch_html(source, url)}
            for url in sorted(parser.links)
        ],
    }


def _microsoft_listing_item(wrapper) -> dict:
    item = wrapper.get("data") if isinstance(wrapper, dict) else None
    if not isinstance(item, dict):
        raise FirstPartySourceError("Microsoft Research API item is malformed")
    meta = item.get("meta")
    apply_values = meta.get("msr_opportunity_hta") if isinstance(meta, dict) else None
    apply_url = None
    if isinstance(apply_values, list):
        nonempty = [
            row.get("value") for row in apply_values
            if isinstance(row, dict) and row.get("value")
        ]
        if len(nonempty) > 1:
            raise FirstPartySourceError(
                "Microsoft Research API item has multiple application URLs"
            )
        apply_url = nonempty[0] if nonempty else None

    def term_names(taxonomy: str) -> list[str]:
        terms = item.get("terms")
        values = terms.get(taxonomy) if isinstance(terms, dict) else None
        if not isinstance(values, list):
            return []
        names = []
        for value in values:
            name = value.get("name") if isinstance(value, dict) else None
            if isinstance(name, str) and name and name not in names:
                names.append(name)
        return names

    publication_values = (
        meta.get("msr_opportunity_pubdate") if isinstance(meta, dict) else None
    )
    publication_date = None
    if isinstance(publication_values, list) and len(publication_values) == 1:
        row = publication_values[0]
        if isinstance(row, dict) and row.get("value"):
            publication_date = row["value"]
    slug = str(item.get("post_name") or "")
    research_url = (
        f"https://www.microsoft.com/en-us/research/opportunity/{slug}/"
    )
    # Some complete first-party API records now put the application URL in
    # permalink without repeating it in msr_opportunity_hta. Accept only the
    # same reviewed Microsoft application host and numeric job path.
    if not apply_url and re.fullmatch(
        r"https://apply\.careers\.microsoft\.com/careers/job/[1-9]\d*",
        str(item.get("permalink") or ""),
    ):
        apply_url = item["permalink"]
    return {
        "applyUrl": apply_url,
        "content": item.get("post_content"),
        "date": publication_date or item.get("post_date_gmt"),
        "id": item.get("ID"),
        "locations": term_names("msr-city"),
        "opportunityTypes": term_names("msr-job-opportunity-type"),
        "permalink": item.get("permalink"),
        "recordUrl": apply_url or research_url,
        "slug": slug,
        "status": item.get("post_status"),
        "title": item.get("post_title"),
        "type": item.get("post_type"),
    }


def _fetch_microsoft_research(source: FirstPartySource) -> dict:
    parsed = urlparse(source.endpoint)
    base_query = dict(parse_qsl(parsed.query, keep_blank_values=True))
    listing_pages = []
    page = 1
    max_pages = None
    discovered: dict[str, dict] = {}
    while max_pages is None or page <= max_pages:
        if len(listing_pages) + 1 > source.max_requests_per_run:
            raise FirstPartySourceError(
                "Microsoft Research listing exceeds its reviewed request cap"
            )
        query = {**base_query, "page": str(page)}
        url = urlunparse(parsed._replace(query=urlencode(query)))
        body = _fetch_body(source, url)
        try:
            payload = json.loads(body.decode("utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise FirstPartySourceError("Microsoft Research API returned malformed JSON") from exc
        if (
            not isinstance(payload, dict)
            or not isinstance(payload.get("posts"), list)
            or not isinstance(payload.get("found_posts"), int)
            or not isinstance(payload.get("max_num_pages"), int)
            or payload.get("page") != page
        ):
            raise FirstPartySourceError("Microsoft Research API page is malformed")
        if max_pages is None:
            max_pages = payload["max_num_pages"]
            if payload["found_posts"] > source.max_records_per_run:
                raise FirstPartySourceError("Microsoft Research result exceeds its record cap")
        compact_posts = [_microsoft_listing_item(item) for item in payload["posts"]]
        listing_pages.append({
            "foundPosts": payload["found_posts"],
            "maxPages": payload["max_num_pages"],
            "page": page,
            "posts": compact_posts,
        })
        for item in compact_posts:
            source_id = str(item.get("id") or "")
            if not source_id or source_id in discovered:
                raise FirstPartySourceError("Microsoft Research API returned duplicate identities")
            discovered[source_id] = item
        page += 1
    if len(discovered) != listing_pages[0]["foundPosts"]:
        raise FirstPartySourceError("Microsoft Research API pagination is partial")
    if len(listing_pages) > source.max_requests_per_run:
        raise FirstPartySourceError(
            "Microsoft Research listing exceeds its reviewed request cap"
        )
    return {
        "listingPages": listing_pages,
        "requestBatches": _bounded_request_batches(
            len(listing_pages), 0, source.max_requests_per_batch
        ),
    }


def _fetch_bounded_detail_source(source: FirstPartySource) -> dict:
    listing_pages = []
    pending = [source.endpoint]
    visited: set[str] = set()
    job_links: set[str] = set()
    while pending:
        page_url = pending.pop(0)
        if page_url in visited:
            continue
        if len(visited) + 1 > source.max_requests_per_run:
            raise FirstPartySourceError(f"{source.key} listing pages exceed its request cap")
        html_payload = _fetch_html(source, page_url)
        visited.add(page_url)
        listing_pages.append({"url": page_url, "html": html_payload})
        parser = _listing_parser(html_payload, source)
        job_links.update(parser.job_links)
        if source.adapter == TEAMTAILOR_ADAPTER:
            pending.extend(sorted(parser.page_links - visited - set(pending)))
    _enforce_record_cap(list(job_links), source, "HTML discovery")
    if len(visited) + len(job_links) > source.max_requests_per_run:
        raise FirstPartySourceError(
            f"{source.key} listing and detail requests exceed its request cap"
        )
    details = [
        {"url": url, "html": _fetch_html(source, url)}
        for url in sorted(job_links)
    ]
    return {"listingPages": listing_pages, "details": details}


def fetch_source(source: FirstPartySource):
    parsed = urlparse(source.endpoint)
    _https_exact_host(source.endpoint, source.allowed_host, "source endpoint")
    endpoint = source.endpoint
    if source.adapter == "firstparty-greenhouse":
        params = [*parse_qsl(parsed.query, keep_blank_values=True), ("content", "true")]
        endpoint = urlunparse(parsed._replace(query=urlencode(params)))
    elif source.adapter == "firstparty-lever":
        params = [*parse_qsl(parsed.query, keep_blank_values=True), ("mode", "json")]
        endpoint = urlunparse(parsed._replace(query=urlencode(params)))
    if source.adapter in {WORKDAY_ADAPTER, WORKDAY_QUERY_ADAPTER}:
        return _fetch_workday(source)
    if source.adapter == ORACLE_RECRUITING_ADAPTER:
        return _fetch_oracle_recruiting(source)
    if source.adapter == AMAZON_JOBS_ADAPTER:
        return _fetch_amazon_jobs(source)
    if source.adapter == WEBCRUITER_ADAPTER:
        return _fetch_webcruiter(source)
    if source.adapter == SUCCESSFACTORS_ADAPTER:
        return _fetch_successfactors(source)
    if source.adapter == SUCCESSFACTORS_RMK_ADAPTER:
        return _fetch_successfactors_rmk(source)
    if source.adapter == UKG_ADAPTER:
        return _fetch_ukg(source)
    if source.adapter == SOFTGARDEN_ADAPTER:
        return _fetch_softgarden(source)
    if source.adapter == REFLINE_ADAPTER:
        return _fetch_refline(source)
    if source.adapter == EMPLY_ADAPTER:
        return _fetch_emply(source)
    if source.adapter == PEOPLEADMIN_ADAPTER:
        return _fetch_peopleadmin(source)
    if source.adapter == SELECTMINDS_ADAPTER:
        return _fetch_selectminds(source)
    if source.adapter == DRUPAL_RSS_ADAPTER:
        return _fetch_drupal_rss(source)
    if source.adapter == CNRS_ADAPTER:
        return _fetch_cnrs(source)
    if source.adapter == MICROSOFT_RESEARCH_ADAPTER:
        return _fetch_microsoft_research(source)
    if source.adapter == RIPPLING_ADAPTER:
        if source.max_requests_per_run < source.max_records_per_run + 1:
            raise FirstPartySourceError(
                "TopQuadrant adapter request cap cannot hydrate its bounded record cap"
            )
        list_body = _fetch_body(source, RIPPLING_LIST_ENDPOINT)
        try:
            listing = json.loads(list_body.decode("utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise FirstPartySourceError("TopQuadrant Rippling endpoint returned malformed JSON") from exc
        discovered = rippling_discovery(listing, source)
        if len(discovered) + 1 > source.max_requests_per_run:
            raise FirstPartySourceError("TopQuadrant discovery exceeds its request cap")
        details = []
        for item in discovered:
            detail_body = _fetch_body(source, f"{RIPPLING_DETAIL_PREFIX}{item['id']}")
            try:
                details.append(json.loads(detail_body.decode("utf-8-sig")))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise FirstPartySourceError("TopQuadrant detail endpoint returned malformed JSON") from exc
        return {"listing": listing, "details": details}
    if source.adapter == ECCENCA_ADAPTER:
        if source.max_requests_per_run < source.max_records_per_run + 1:
            raise FirstPartySourceError(
                "eccenca adapter request cap cannot hydrate its bounded record cap"
            )
        careers_body = _fetch_body(source, ECCENCA_CAREERS_URL)
        try:
            careers_html = careers_body.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise FirstPartySourceError("eccenca careers page returned invalid UTF-8") from exc
        links = eccenca_discovery_links(careers_html, source)
        if len(links) + 1 > source.max_requests_per_run:
            raise FirstPartySourceError("eccenca discovery exceeds its request cap")
        details = []
        for link in links:
            detail_body = _fetch_body(source, link)
            try:
                detail_html = detail_body.decode("utf-8-sig")
            except UnicodeDecodeError as exc:
                raise FirstPartySourceError("eccenca detail page returned invalid UTF-8") from exc
            details.append({"url": link, "html": detail_html})
        return {"careersHtml": careers_html, "details": details}
    if source.adapter == GRAPHWISE_ADAPTER:
        if source.max_requests_per_run < 2:
            raise FirstPartySourceError("Graphwise adapter requires two requests within its cap")
        careers_body = _fetch_body(source, GRAPHWISE_CAREERS_URL)
        try:
            careers_html = careers_body.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise FirstPartySourceError("Graphwise careers page returned invalid UTF-8") from exc
        # Fail before requesting details when the authoritative discovery page is broken.
        graphwise_discovery_links(careers_html, source)
        detail_endpoint = f"{GRAPHWISE_DETAIL_ENDPOINT}?{urlencode(GRAPHWISE_DETAIL_QUERY)}"
        detail_body = _fetch_body(source, detail_endpoint)
        try:
            details = json.loads(detail_body.decode("utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise FirstPartySourceError("Graphwise detail endpoint returned malformed JSON") from exc
        return {"careersHtml": careers_html, "details": details}
    if source.adapter in {TEAMTAILOR_ADAPTER, SAME_SITE_DETAIL_ADAPTER}:
        return _fetch_bounded_detail_source(source)
    body = _fetch_body(source, endpoint)
    if source.adapter in {"firstparty-greenhouse", "firstparty-lever", "firstparty-ashby", "firstparty-pinpoint"}:
        try:
            return json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise FirstPartySourceError(f"{source.key} returned malformed JSON") from exc
    try:
        return body.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise FirstPartySourceError(f"{source.key} returned invalid UTF-8 HTML") from exc
