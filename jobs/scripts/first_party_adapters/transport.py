"""Bounded HTTP fetches shared by first-party career adapters.

Moved unchanged from first_party_sources.py.
"""

from __future__ import annotations

import json
import re
from urllib.parse import urlparse

import requests

from first_party_adapters.base import (
    FirstPartySource,
    FirstPartySourceError,
    _https_exact_host,
)


def _response_body(source: FirstPartySource, response) -> bytes:
    try:
        if response.is_redirect or response.is_permanent_redirect:
            raise FirstPartySourceError(f"{source.key} returned a disallowed redirect")
        response.raise_for_status()
        declared = response.headers.get("Content-Length")
        if declared:
            normalized_declared = str(declared).strip()
            if not re.fullmatch(r"\d+", normalized_declared):
                raise FirstPartySourceError(f"{source.key} returned malformed Content-Length")
            if int(normalized_declared) > source.max_response_bytes:
                raise FirstPartySourceError(f"{source.key} response exceeds its byte cap")
        body = bytearray()
        for chunk in response.iter_content(64 * 1024):
            body.extend(chunk)
            if len(body) > source.max_response_bytes:
                raise FirstPartySourceError(f"{source.key} response exceeds its byte cap")
    except requests.RequestException as exc:
        status = getattr(getattr(exc, "response", None), "status_code", None)
        detail = f"HTTP {status}" if status is not None else type(exc).__name__
        raise FirstPartySourceError(f"{source.key} request failed: {detail}") from exc
    return bytes(body)


def _fetch_body(source: FirstPartySource, endpoint: str) -> bytes:
    _https_exact_host(endpoint, source.allowed_host, "source endpoint")
    try:
        response = requests.get(
            endpoint,
            timeout=source.timeout_seconds,
            allow_redirects=False,
            headers={"User-Agent": "OKG-first-party-jobs/1.0 (+https://openknowledgegraphs.com/)"},
            stream=True,
        )
    except requests.RequestException as exc:
        raise FirstPartySourceError(f"{source.key} request failed: {type(exc).__name__}") from exc
    return _response_body(source, response)


def _fetch_body_from_hosts(
    source: FirstPartySource, endpoint: str, allowed_hosts: set[str]
) -> bytes:
    parsed = urlparse(endpoint)
    if (
        parsed.scheme != "https" or parsed.hostname not in allowed_hosts
        or parsed.username or parsed.password or parsed.fragment
    ):
        raise FirstPartySourceError(
            f"{source.key} detail URL escaped its reviewed hosts"
        )
    try:
        response = requests.get(
            endpoint, timeout=source.timeout_seconds, allow_redirects=False,
            headers={"User-Agent": "OKG-first-party-jobs/1.0 (+https://openknowledgegraphs.com/)"},
            stream=True,
        )
    except requests.RequestException as exc:
        raise FirstPartySourceError(
            f"{source.key} request failed: {type(exc).__name__}"
        ) from exc
    return _response_body(source, response)


def _bounded_request_batches(
    listing_requests: int, detail_requests: int, batch_cap: int
) -> list[dict[str, int]]:
    """Describe a complete invocation as ordered batches within ``batch_cap``."""

    if listing_requests < 0 or detail_requests < 0 or batch_cap <= 0:
        raise FirstPartySourceError("request batch inputs must be non-negative")
    batches: list[dict[str, int]] = []
    remaining = {
        "listingRequests": listing_requests,
        "detailRequests": detail_requests,
    }
    while any(remaining.values()):
        batch = {
            "batch": len(batches) + 1,
            "listingRequests": 0,
            "detailRequests": 0,
        }
        capacity = batch_cap
        for field in ("listingRequests", "detailRequests"):
            taken = min(remaining[field], capacity)
            batch[field] = taken
            remaining[field] -= taken
            capacity -= taken
        batches.append(batch)
    return batches


def _request_json(source: FirstPartySource, endpoint: str, *, params: dict) -> dict:
    _https_exact_host(endpoint, source.allowed_host, f"{source.key} request")
    try:
        response = requests.get(
            endpoint, params=params, timeout=source.timeout_seconds,
            allow_redirects=False,
            headers={
                "Accept": "application/json",
                "User-Agent": "OKG-first-party-jobs/1.0 (+https://openknowledgegraphs.com/)",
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
        raise FirstPartySourceError(f"{source.key} returned malformed JSON") from exc
    if not isinstance(payload, dict):
        raise FirstPartySourceError(f"{source.key} returned a non-object JSON payload")
    return payload


def _post_json(source: FirstPartySource, endpoint: str, payload: dict) -> dict:
    _https_exact_host(endpoint, source.allowed_host, "source endpoint")
    try:
        response = requests.post(
            endpoint, json=payload, timeout=source.timeout_seconds,
            allow_redirects=False,
            headers={
                "Content-Type": "application/json",
                "User-Agent": "OKG-first-party-jobs/1.0 (+https://openknowledgegraphs.com/)",
            },
            stream=True,
        )
    except requests.RequestException as exc:
        raise FirstPartySourceError(
            f"{source.key} request failed: {type(exc).__name__}"
        ) from exc
    try:
        return json.loads(_response_body(source, response).decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise FirstPartySourceError(f"{source.key} endpoint returned malformed JSON") from exc


def _fetch_html(source: FirstPartySource, url: str) -> str:
    try:
        return _fetch_body(source, url).decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise FirstPartySourceError(f"{source.key} returned invalid UTF-8 HTML") from exc
