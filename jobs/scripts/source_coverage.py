#!/usr/bin/env python3
"""Build the jobs source-coverage ledger: one status, with evidence, per organization.

Every organization in data/organizations.json gets exactly one status:

  connected             a production-approved first-party source exists
  source in review      a first-party source is registered but not production-approved
  no careers page       the organization record has no careersPage
  connect now           its careers page links to a platform an existing adapter reads
  needs an adapter      its careers page links to a known platform no adapter reads
  bespoke page          the page uses an English opening phrase but no known platform
  no listings found     the page loaded, with no opening phrase or platform link
  unreachable           one request on the probe date returned no usable page
  not checked           the page has not been requested

The five from "connect now" to "unreachable" come from one bounded GET of the careers page (the careers
discovery monitor's check: 512 KB cap, 15 s timeout, no publication). Every
entry is a lead for review, never an admitted source: admission still goes
through sources.ttl review and the source's terms.

Run it in a prepared collector workspace, which is where
data/organizations.json exists. It writes to that workspace's copy of the
ledger unless --output says otherwise.

Earlier probe results are kept. A run without --live or --probes makes no
request: it rebuilds the ledger from the current records, carries the earlier
results over and keeps their date. Probing again, or reading saved probes, over
a ledger that holds results needs --replace-probes.

A live run saves each page's result as it goes, to --save-probes or else to
OUTPUT's name plus .partial-probes.json, which is removed once the ledger is
written. After an interrupted run, pass that file to --probes with --live: only
the remaining pages are requested.

Usage:
    python3 scripts/source_coverage.py                   # rebuild, no requests
    python3 scripts/source_coverage.py --live            # first probe
    python3 scripts/source_coverage.py --live --replace-probes    # probe again
    python3 scripts/source_coverage.py --probes FILE     # rebuild from saved probes
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = ROOT.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))

import source_progress  # noqa: E402
from career_discovery_monitor import MAX_RESPONSE_BYTES, _check, _fetch  # noqa: E402
from first_party_sources import load_first_party_sources  # noqa: E402
from task42_discovery import LinkParser, _jobposting_count, _provider  # noqa: E402

# Beside career-monitor-baseline.json, outside jobs/curation, so re-probing
# does not change the dataset code digest.
DEFAULT_OUTPUT = ROOT / "source-coverage.json"
MONITOR_BASELINE = ROOT / "career-monitor-baseline.json"
REQUEST_SPACING_SECONDS = 1.0
# Phrases that say a page lists openings. Stricter than the careers monitor's
# list, which also accepts the bare word "careers" and so matches almost any
# careers page. English only: a page in another language with no platform
# link lands in "no listings found".
OPENING_MARKERS = (
    "open positions", "current vacancies", "current openings", "job openings",
    "search jobs", "view jobs", "open roles",
)

CONNECTED = "connected"
IN_REVIEW = "source in review"
NO_PAGE = "no careers page"
CONNECT_NOW = "connect now"
NEEDS_ADAPTER = "needs an adapter"
BESPOKE = "bespoke page"
NO_LISTINGS = "no listings found"
UNREACHABLE = "unreachable"
NOT_CHECKED = "not checked"
STATUSES = (CONNECTED, IN_REVIEW, CONNECT_NOW, NEEDS_ADAPTER, BESPOKE, NO_LISTINGS, UNREACHABLE, NO_PAGE,
            NOT_CHECKED)
PROBED_STATUSES = (CONNECT_NOW, NEEDS_ADAPTER, BESPOKE, NO_LISTINGS, UNREACHABLE)
# The ledger is read on its own, so it says what "unreachable" does not mean.
NOTE = ("Leads for review. No entry admits a source; admission goes through sources.ttl review. "
        '"unreachable" means one automated request on the probe date did not return a usable page; '
        "it says nothing about the organization, or whether the page opens in a browser.")
# Our message for a page that stopped the probe for a reason other than a
# failed request, such as a link that cannot be parsed.
NOT_PROCESSED = "page-not-processed"
UNRECOGNISED_ERROR = "unrecognised-error"
CAP_ERROR = f"DiscoveryMonitorError:response-exceeded-{MAX_RESPONSE_BYTES}-byte-cap"
# The error forms kept as they are: what the probe writes, and the two older
# forms in the first ledger.
FIXED_ERROR = re.compile(r"http-[0-9]{3}|[A-Za-z_][A-Za-z0-9_]{0,63}:(request-failed|page-not-processed)")
OTHER_FIXED_ERRORS = (CAP_ERROR, UNRECOGNISED_ERROR, "ConnectTimeout", "SSLError:certificate-verify-failed")


class LedgerError(RuntimeError):
    """Writing would lose earlier probe results, or they cannot be read."""


def adapter_platforms(sources) -> set[str]:
    """Platforms an existing first-party adapter reads, e.g. 'greenhouse'."""
    return {
        source.adapter.removeprefix("firstparty-").removesuffix("-keyword")
        for source in sources.values()
    }


def _short_error(error) -> str | None:
    """A fixed error form, never exception or response text.

    "Type:detail" from an older saved probe keeps its type; anything else that
    is not a fixed form becomes "unrecognised-error".
    """
    if not error:
        return None
    if isinstance(error, str):
        if FIXED_ERROR.fullmatch(error) or error in OTHER_FIXED_ERRORS:
            return error
        older = re.match(r"([A-Za-z_][A-Za-z0-9_]{0,63}(Error|Exception|Timeout)):", error)
        if older and older[1] != "DiscoveryMonitorError":
            return f"{older[1]}:request-failed"
    return UNRECOGNISED_ERROR


def classify_probe(probe: dict, platforms: set[str]) -> tuple[str, dict]:
    evidence = {
        "url": probe.get("careersPage"),
        "finalUrl": probe.get("finalUrl"),
        "httpStatus": probe.get("httpStatus"),
    }
    if not probe.get("retrievalError") and not probe.get("httpStatus"):
        return NOT_CHECKED, {"url": probe.get("careersPage")}
    if probe.get("retrievalError") or not probe.get("httpStatus") or probe["httpStatus"] >= 400:
        evidence["retrievalError"] = _short_error(probe.get("retrievalError"))
        return UNREACHABLE, evidence
    providers = sorted({c["provider"] for c in probe.get("providerCandidates", [])}
                       | ({probe["finalProvider"]} if probe.get("finalProvider") else set()))
    if probe.get("jobPostingCount"):
        providers = sorted(set(providers) | {"schema"})
        evidence["jobPostingJsonLd"] = probe["jobPostingCount"]
    if providers:
        evidence["platforms"] = providers
        evidence["platformLinks"] = [c["url"] for c in probe.get("providerCandidates", [])][:5]
        covered = [p for p in providers if p in platforms]
        if covered:
            evidence["adapter"] = covered
            return CONNECT_NOW, evidence
        return NEEDS_ADAPTER, evidence
    evidence["openingMarkers"] = bool(probe.get("openingMarkers"))
    return (BESPOKE if probe.get("openingMarkers") else NO_LISTINGS), evidence


def _counts(entries: list[dict]) -> dict[str, int]:
    counts = Counter(entry["status"] for entry in entries)
    return {status: counts.get(status, 0) for status in STATUSES}


def build_ledger(organizations: list[dict], sources, probes: dict[str, dict],
                 monitor_baseline: dict[str, dict], generated_at: str) -> dict:
    platforms = adapter_platforms(sources)
    by_organization: dict[str, list] = {}
    for source in sources.values():
        by_organization.setdefault(source.organization_iri, []).append(source)
    entries = []
    for organization in sorted(organizations, key=lambda o: o["identifier"]):
        registered = sorted(by_organization.get(organization["iri"], []), key=lambda s: s.key)
        production = [s for s in registered if s.production_approved]
        entry = {
            "identifier": organization["identifier"],
            "name": organization["name"],
            "organizationIri": organization["iri"],
            "careersPage": organization.get("careersPage"),
            "reviewStatus": "unreviewed",
        }
        if production:
            entry["status"] = CONNECTED
            entry["evidence"] = {"sources": [{"key": s.key, "adapter": s.adapter} for s in production]}
        elif registered:
            entry["status"] = IN_REVIEW
            entry["evidence"] = {"sources": [
                {"key": s.key, "adapter": s.adapter, "reviewStatus": s.review_status} for s in registered
            ]}
        elif not organization.get("careersPage"):
            entry["status"] = NO_PAGE
            entry["evidence"] = {"organizationRecord": "no careersPage"}
        elif organization["identifier"] in probes:
            entry["status"], entry["evidence"] = classify_probe(probes[organization["identifier"]], platforms)
        else:
            entry["status"] = NOT_CHECKED
            entry["evidence"] = {"url": organization["careersPage"]}
        monitored = monitor_baseline.get(organization["identifier"])
        if monitored:
            entry["evidence"]["careersMonitorBaseline"] = {
                "finalUrl": monitored.get("finalUrl"), "httpStatus": monitored.get("httpStatus"),
            }
        entries.append(entry)
    return {
        "schemaVersion": 1,
        "generatedAt": generated_at,
        "method": "one bounded GET per careers page; see jobs/scripts/source_coverage.py",
        "note": NOTE,
        "counts": _counts(entries),
        "organizations": entries,
    }


def read_earlier(path: Path) -> tuple[str | None, dict[str, dict]]:
    """The date and probe results of the ledger at ``path``, if there is one."""
    if not path.exists():
        return None, {}
    try:
        ledger = json.loads(path.read_text(encoding="utf-8"))
        results = {}
        for entry in ledger["organizations"]:
            status, evidence = entry["status"], entry["evidence"]
            if status not in STATUSES:
                raise LedgerError("the earlier ledger has an unrecognised status")
            if status in PROBED_STATUSES:
                result = {"status": status, "evidence": evidence}
            elif "earlierProbe" in evidence:
                result = evidence["earlierProbe"]
            else:
                continue
            if result["status"] not in PROBED_STATUSES:
                raise LedgerError("the earlier ledger has an unrecognised status")
            error = result["evidence"].get("retrievalError")
            if error != _short_error(error):
                raise LedgerError("the earlier ledger has an unrecognised error string")
            results[entry["identifier"]] = result
        return ledger["generatedAt"], results
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise LedgerError(f"cannot read the earlier ledger ({type(exc).__name__})") from None


def carry_over(ledger: dict, earlier: dict[str, dict]) -> None:
    """Put earlier probe results into a ledger built without probing.

    A result becomes the entry's status again when the entry still needs a probe
    of the same careers page. Otherwise (a source was registered, or the page
    changed or was removed) it is kept under ``evidence.earlierProbe``.
    """
    for entry in ledger["organizations"]:
        result = earlier.get(entry["identifier"])
        if not result:
            continue
        current = entry["evidence"]
        if (entry["status"] == NOT_CHECKED
                and result["evidence"].get("url") == entry["careersPage"]):
            entry["status"] = result["status"]
            entry["evidence"] = dict(result["evidence"])
            if "careersMonitorBaseline" in current:
                entry["evidence"]["careersMonitorBaseline"] = current["careersMonitorBaseline"]
        else:
            current["earlierProbe"] = result
    ledger["counts"] = _counts(ledger["organizations"])


def write_json(path: Path, payload, **options) -> None:
    """Replace ``path`` in one step, so an interrupted run leaves the old file."""
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        temporary.write_text(json.dumps(payload, indent=2, **options) + "\n", encoding="utf-8")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def probe(organization: dict, fetcher=_fetch) -> dict:
    """The careers monitor's check, plus the platform of the final URL and a
    JobPosting JSON-LD count read from the same single response.

    The body is read only as far as the monitor's cap and the response is then
    closed. An error on this page is returned as its result, never raised.
    """
    captured = {"body": bytearray()}

    def capturing_fetcher(url, headers):
        response = captured["response"] = fetcher(url, headers)
        read = response.iter_content

        def keeping(chunk_size):
            # _check stops asking once the body passes MAX_RESPONSE_BYTES.
            for chunk in read(chunk_size):
                captured["body"].extend(chunk[:MAX_RESPONSE_BYTES - len(captured["body"])])
                yield chunk

        response.iter_content = keeping
        return response

    page = {"identifier": organization["identifier"], "name": organization["name"],
            "careersPage": organization["careersPage"], "baselineSha256": None}
    try:
        result = _check(page, capturing_fetcher)
        result["finalProvider"] = (_provider(result.get("finalUrl") or "")
                                   or _provider(organization["careersPage"]))
        result["jobPostingCount"] = 0
        result["openingMarkers"] = False
        body = captured["body"]
        if body and "html" in str(result.get("contentType") or "").casefold():
            text = body.decode("utf-8", errors="replace")
            parser = LinkParser(result.get("finalUrl") or organization["careersPage"])
            parser.feed(text)
            result["jobPostingCount"] = _jobposting_count(parser.json_ld)
            normalized = " ".join(text.casefold().split())
            result["openingMarkers"] = any(marker in normalized for marker in OPENING_MARKERS)
        return result
    except Exception as exc:  # one page must not end the run
        response = captured.get("response")
        message = "request-failed" if response is None else NOT_PROCESSED
        return {
            **page,
            "finalUrl": None if response is None else str(response.url),
            "httpStatus": None if response is None else int(response.status_code),
            "retrievalError": f"{type(exc).__name__}:{message}",
        }
    finally:
        close = getattr(captured.get("response"), "close", None)
        if close:
            close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--live", action="store_true", help="probe careers pages over the network")
    parser.add_argument("--probes", type=Path, help="saved probe results (JSON object by identifier)")
    parser.add_argument("--save-probes", type=Path, help="write probe results here")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--replace-probes", action="store_true",
                        help="allow earlier probe results to be overwritten or dropped")
    args = parser.parse_args(argv)
    probing = args.live or args.probes is not None
    if args.save_probes and not probing:
        parser.error("--save-probes needs --live or --probes")
    # Checked before any request is made.
    try:
        earlier_date, earlier = read_earlier(args.output)
    except LedgerError as exc:
        if not (probing and args.replace_probes):
            print(f"Nothing written: {exc}.", file=sys.stderr)
            return 1
        earlier_date, earlier = None, {}
    if probing and not args.replace_probes:
        if earlier:
            print("Nothing written: the ledger holds probe results. "
                  "Pass --replace-probes to overwrite them.", file=sys.stderr)
            return 1
        if args.save_probes and args.save_probes.exists():
            print("Nothing written: the --save-probes file exists. "
                  "Pass --replace-probes to overwrite it.", file=sys.stderr)
            return 1
    progress = args.save_probes or args.output.with_name(args.output.name + ".partial-probes.json")
    if (args.live and not args.save_probes and progress.exists()
            and (args.probes is None or args.probes.resolve() != progress.resolve())):
        print(f"Nothing written: {progress} holds results of an unfinished run. "
              "Pass it to --probes to finish that run, or move it away.", file=sys.stderr)
        return 1
    organizations = json.loads((REPO_ROOT / "data" / "organizations.json").read_text(encoding="utf-8"))["organizations"]
    sources = load_first_party_sources()
    registered = {source.organization_iri for source in sources.values()}
    baseline = {
        row["identifier"]: row
        for row in json.loads(MONITOR_BASELINE.read_text(encoding="utf-8"))["careersPages"]
    }
    probes: dict[str, dict] = json.loads(args.probes.read_text(encoding="utf-8")) if args.probes else {}
    for saved in probes.values():
        if "retrievalError" in saved:
            saved["retrievalError"] = _short_error(saved["retrievalError"])
    if args.live:
        for organization in organizations:
            if (organization.get("careersPage") and organization["iri"] not in registered
                    and organization["identifier"] not in probes):
                probes[organization["identifier"]] = probe(organization)
                write_json(progress, probes, sort_keys=True)
                time.sleep(REQUEST_SPACING_SECONDS)
    if args.save_probes:
        write_json(args.save_probes, probes, sort_keys=True)
    generated_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    ledger = build_ledger(organizations, sources, probes, baseline, generated_at)
    if not probing and earlier:
        dropped = sorted(set(earlier) - {organization["identifier"] for organization in organizations})
        if dropped and not args.replace_probes:
            print("Nothing written: earlier results belong to organizations no longer listed: "
                  f"{', '.join(dropped)}. Pass --replace-probes to drop them.", file=sys.stderr)
            return 1
        carry_over(ledger, earlier)
        ledger["generatedAt"] = earlier_date
    write_json(args.output, ledger, ensure_ascii=False)
    if args.live and not args.save_probes:
        progress.unlink(missing_ok=True)
    print(json.dumps(ledger["counts"]))
    return 0


if __name__ == "__main__":
    sys.excepthook = source_progress.print_unexpected
    raise SystemExit(main())
