"""JOB-07: every organization gets one coverage status with evidence.

Organizations, sources and pages here are made up for these tests.
"""
import json
import socket
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import source_coverage as sc  # noqa: E402

IRI = "https://openknowledgegraphs.com/organization/{}/"


def org(identifier, careers=None):
    return {"identifier": identifier, "name": identifier.title(), "iri": IRI.format(identifier),
            "careersPage": careers}


def source(key, identifier, adapter, production=True):
    return SimpleNamespace(key=key, organization_iri=IRI.format(identifier), adapter=adapter,
                           production_approved=production, review_status="evidence-reviewed")


class FakeResponse:
    def __init__(self, url, body, status=200, content_type="text/html; charset=utf-8"):
        self.url, self.status_code, self._body = url, status, body.encode()
        self.headers, self.encoding = {"Content-Type": content_type}, "utf-8"

    def iter_content(self, _size):
        yield self._body


def fetch_pages(pages):
    def fetcher(url, _headers):
        status, final, body = pages[url]
        return FakeResponse(final, body, status)
    return fetcher


PAGES = {
    "https://a.example/careers": (200, "https://a.example/careers",
                                  '<a href="https://boards.greenhouse.io/a">Open positions</a>'),
    "https://b.example/careers": (200, "https://b.example/careers",
                                  '<a href="https://b.icims.com/jobs">Search jobs</a>'),
    "https://c.example/jobs": (200, "https://c.example/jobs", "<h2>Current vacancies</h2><p>Analyst</p>"),
    "https://d.example/about": (200, "https://d.example/about", "<h1>Careers</h1><p>About us.</p>"),
    "https://e.example/careers": (404, "https://e.example/careers", "gone"),
    "https://f.example/careers": (200, "https://f.example/careers",
                                  '<script type="application/ld+json">{"@type": "JobPosting", "title": "x"}</script>'),
    "https://g.example/careers": (200, "https://g.wd3.myworkdayjobs.com/G", "<p>Workday</p>"),
}

ORGS = [
    org("connected", "https://connected.example/careers"),
    org("pending", "https://pending.example/careers"),
    org("nopage"),
    org("a", "https://a.example/careers"),
    org("b", "https://b.example/careers"),
    org("c", "https://c.example/jobs"),
    org("d", "https://d.example/about"),
    org("e", "https://e.example/careers"),
    org("f", "https://f.example/careers"),
    org("g", "https://g.example/careers"),
]
SOURCES = {
    "first-party-connected": source("first-party-connected", "connected", "firstparty-greenhouse"),
    "first-party-pending": source("first-party-pending", "pending", "firstparty-schema", production=False),
    "first-party-x": source("first-party-x", "x", "firstparty-workday-keyword"),
}


def ledger():
    fetcher = fetch_pages(PAGES)
    probes = {o["identifier"]: sc.probe(o, fetcher) for o in ORGS if o["careersPage"] in PAGES}
    return sc.build_ledger(ORGS, SOURCES, probes, {"d": {"finalUrl": "https://d.example/about", "httpStatus": 200}},
                           "2026-12-07T00:00:00Z")


def test_every_organization_gets_one_status_with_evidence():
    result = ledger()
    statuses = {entry["identifier"]: entry["status"] for entry in result["organizations"]}
    assert statuses == {
        "a": sc.CONNECT_NOW, "b": sc.NEEDS_ADAPTER, "c": sc.BESPOKE, "connected": sc.CONNECTED,
        "d": sc.NO_LISTINGS, "e": sc.UNREACHABLE, "f": sc.CONNECT_NOW, "g": sc.CONNECT_NOW,
        "nopage": sc.NO_PAGE, "pending": sc.IN_REVIEW,
    }
    assert all(entry["evidence"] and entry["reviewStatus"] == "unreviewed" for entry in result["organizations"])
    assert sum(result["counts"].values()) == len(ORGS)
    json.dumps(result)  # serializable as written


def test_evidence_names_the_platform_and_the_adapter():
    entries = {entry["identifier"]: entry for entry in ledger()["organizations"]}
    assert entries["a"]["evidence"]["platforms"] == ["greenhouse"]
    assert entries["a"]["evidence"]["adapter"] == ["greenhouse"]
    assert entries["b"]["evidence"]["platforms"] == ["icims"] and "adapter" not in entries["b"]["evidence"]
    assert entries["f"]["evidence"]["jobPostingJsonLd"] == 1 and entries["f"]["evidence"]["adapter"] == ["schema"]
    assert entries["g"]["evidence"]["adapter"] == ["workday"]  # from the redirect target
    assert entries["e"]["evidence"]["httpStatus"] == 404
    assert entries["d"]["evidence"]["careersMonitorBaseline"]["httpStatus"] == 200
    assert entries["connected"]["evidence"]["sources"] == [
        {"key": "first-party-connected", "adapter": "firstparty-greenhouse"}
    ]


def test_adapter_platforms_come_from_registered_sources():
    assert sc.adapter_platforms(SOURCES) == {"greenhouse", "schema", "workday"}


def test_the_word_careers_alone_is_not_an_opening():
    entry = {e["identifier"]: e for e in ledger()["organizations"]}["d"]
    assert entry["status"] == sc.NO_LISTINGS and entry["evidence"]["openingMarkers"] is False


def test_saved_retrieval_errors_hold_our_message_and_the_type_only():
    def fetcher(url, _headers):
        raise requests.exceptions.SSLError(f"certificate verify failed for {url}?key=sentinel-value")

    organization = org("z", "https://z.example/careers")
    probes = {"z": sc.probe(organization, fetcher)}
    entry = sc.build_ledger([organization], {}, probes, {}, "t")["organizations"][0]
    assert entry["status"] == sc.UNREACHABLE
    assert entry["evidence"]["retrievalError"] == "SSLError:request-failed"
    assert "sentinel-value" not in json.dumps([probes, entry])


def test_saved_probe_errors_are_reduced_to_the_current_form():
    assert sc._short_error("ConnectTimeout:some detail at 0x10664aa20>") == "ConnectTimeout:request-failed"
    assert sc._short_error("http-403") == "http-403"
    assert sc._short_error("DiscoveryMonitorError:response-exceeded-512000-byte-cap").endswith("byte-cap")


def test_unprobed_page_is_not_called_unreachable():
    entry = sc.build_ledger([org("z", "https://z.example/")], {}, {}, {}, "t")["organizations"][0]
    assert entry["status"] == "not checked" and entry["evidence"] == {"url": "https://z.example/"}
    entry = sc.build_ledger([org("z", "https://z.example/")], {}, {"z": {}}, {}, "t")["organizations"][0]
    assert entry["status"] == "not checked"


EARLIER_DATE = "2026-01-02T00:00:00Z"
MAIN_ORGS = [org("a", "https://a.example/careers"), org("nopage")]


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    """Made-up inputs for main(), and fake sessions that record every request."""
    requested = []

    class FakeSession:
        def get(self, url, **_kwargs):
            requested.append(url)
            status, final, body = PAGES[url]
            return FakeResponse(final, body, status)

    def refuse(*_args, **_kwargs):
        raise AssertionError("a test tried to use the network")

    monkeypatch.setattr(requests.Session, "send", refuse)
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(requests, "Session", FakeSession)
    monkeypatch.setattr(sc.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(sc, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(sc, "MONITOR_BASELINE", tmp_path / "baseline.json")
    monkeypatch.setattr(sc, "DEFAULT_OUTPUT", tmp_path / "ledger.json")
    sources = {}
    monkeypatch.setattr(sc, "load_first_party_sources", lambda: sources)
    (tmp_path / "data").mkdir()
    (tmp_path / "baseline.json").write_text('{"careersPages": []}')

    def organizations(rows):
        (tmp_path / "data" / "organizations.json").write_text(json.dumps({"organizations": rows}))

    organizations(MAIN_ORGS)
    ledger_path = tmp_path / "ledger.json"
    earlier = sc.build_ledger(
        MAIN_ORGS, {}, {"a": {"careersPage": "https://a.example/careers", "httpStatus": 403,
                              "retrievalError": "http-403"}}, {}, EARLIER_DATE)
    ledger_path.write_text(json.dumps(earlier, indent=2, ensure_ascii=False) + "\n")
    return SimpleNamespace(path=tmp_path, ledger=ledger_path, requested=requested,
                           sources=sources, organizations=organizations)


def entries(path):
    return {entry["identifier"]: entry for entry in json.loads(path.read_text())["organizations"]}


def test_a_run_without_flags_keeps_probe_results_and_makes_no_request(workspace):
    before = workspace.ledger.read_bytes()
    assert sc.main([]) == 0
    assert workspace.ledger.read_bytes() == before
    assert workspace.requested == []


def test_a_run_without_probing_adds_new_organizations_and_keeps_the_date(workspace):
    workspace.organizations(MAIN_ORGS + [org("new"), org("b", "https://b.example/careers")])
    assert sc.main([]) == 0
    result = entries(workspace.ledger)
    assert result["a"]["evidence"]["retrievalError"] == "http-403"
    assert result["new"]["status"] == sc.NO_PAGE
    assert result["b"]["status"] == sc.NOT_CHECKED
    written = json.loads(workspace.ledger.read_text())
    assert written["generatedAt"] == EARLIER_DATE and written["counts"][sc.UNREACHABLE] == 1
    assert written["counts"][sc.NOT_CHECKED] == 1
    assert workspace.requested == []


def test_a_result_is_kept_when_a_source_is_registered_or_the_page_changes(workspace):
    workspace.sources["first-party-a"] = source("first-party-a", "a", "firstparty-schema")
    assert sc.main([]) == 0
    entry = entries(workspace.ledger)["a"]
    assert entry["status"] == sc.CONNECTED
    assert entry["evidence"]["earlierProbe"]["evidence"]["retrievalError"] == "http-403"
    workspace.sources.clear()
    workspace.organizations([org("a", "https://a.example/moved"), org("nopage")])
    assert sc.main([]) == 0
    entry = entries(workspace.ledger)["a"]
    assert entry["status"] == sc.NOT_CHECKED
    assert entry["evidence"]["earlierProbe"]["evidence"]["retrievalError"] == "http-403"
    workspace.organizations(MAIN_ORGS)
    assert sc.main([]) == 0
    assert entries(workspace.ledger)["a"]["evidence"]["retrievalError"] == "http-403"


def test_results_of_a_removed_organization_need_the_flag(workspace):
    workspace.organizations([org("nopage")])
    before = workspace.ledger.read_bytes()
    assert sc.main([]) == 1
    assert workspace.ledger.read_bytes() == before
    assert sc.main(["--replace-probes"]) == 0
    assert set(entries(workspace.ledger)) == {"nopage"}


@pytest.mark.parametrize("flags", [["--live"], ["--probes", "saved.json"]])
def test_probing_over_earlier_results_is_refused_before_any_request(workspace, monkeypatch, flags):
    monkeypatch.chdir(workspace.path)
    (workspace.path / "saved.json").write_text("{}")
    before = workspace.ledger.read_bytes()
    assert sc.main(flags) == 1
    assert workspace.ledger.read_bytes() == before
    assert workspace.requested == []


def test_the_flag_allows_probing_again(workspace):
    assert sc.main(["--live", "--replace-probes"]) == 0
    assert workspace.requested == ["https://a.example/careers"]
    assert entries(workspace.ledger)["a"]["status"] == sc.NEEDS_ADAPTER


def test_saved_probes_are_not_overwritten_without_the_flag(workspace):
    workspace.ledger.unlink()
    saved = workspace.path / "probes.json"
    saved.write_text('{"kept": {}}')
    assert sc.main(["--live", "--save-probes", str(saved)]) == 1
    assert saved.read_text() == '{"kept": {}}' and workspace.requested == []
    with pytest.raises(SystemExit):
        sc.main(["--save-probes", str(saved), "--replace-probes"])
    assert saved.read_text() == '{"kept": {}}'


def test_an_unreadable_ledger_is_left_alone(workspace):
    workspace.ledger.write_text('{"organizations": [')
    assert sc.main([]) == 1
    assert sc.main(["--live"]) == 1
    assert sc.main(["--replace-probes"]) == 1
    assert workspace.ledger.read_text() == '{"organizations": ['
    assert workspace.requested == []


def test_an_interrupted_write_leaves_the_old_ledger(workspace, monkeypatch):
    before = workspace.ledger.read_bytes()
    files = sorted(workspace.path.iterdir())

    def interrupted(path, text, **_kwargs):
        path.write_bytes(text[:20].encode())
        raise KeyboardInterrupt

    monkeypatch.setattr(Path, "write_text", interrupted)
    with pytest.raises(KeyboardInterrupt):
        sc.main([])
    assert workspace.ledger.read_bytes() == before
    assert sorted(workspace.path.iterdir()) == files


class StreamedResponse(FakeResponse):
    """A long body that records how much was read and whether it was closed."""

    def __init__(self, url, chunks):
        super().__init__(url, "")
        self.chunks, self.served, self.closed = chunks, 0, False

    def iter_content(self, _size):
        for chunk in self.chunks:
            self.served += 1
            yield chunk

    def close(self):
        self.closed = True


def test_reading_stops_at_the_cap_and_the_response_is_closed():
    response = StreamedResponse("https://z.example/careers", [b"x" * 65536] * 100)
    result = sc.probe(org("z", "https://z.example/careers"), lambda *_args: response)
    assert response.served == sc.MAX_RESPONSE_BYTES // 65536 + 1
    assert response.closed
    assert result["retrievalError"].startswith("DiscoveryMonitorError:response-exceeded")


def test_a_page_within_the_cap_is_read_whole_and_closed():
    response = StreamedResponse("https://z.example/careers", [b"<p>Open ", b"positions</p>"])
    result = sc.probe(org("z", "https://z.example/careers"), lambda *_args: response)
    assert result["openingMarkers"] is True and result["responseBytes"] == 21
    assert response.closed


@pytest.mark.parametrize("body", [b'<a href="https://[sentinel-value/">x</a>', None])
def test_a_page_error_is_that_pages_result(body):
    def chunks():
        raise RuntimeError("sentinel-value")
        yield

    response = StreamedResponse("https://z.example/careers", [body] if body else chunks())
    organization = org("z", "https://z.example/careers")
    probed = sc.probe(organization, lambda *_args: response)
    entry = sc.build_ledger([organization], {}, {"z": probed}, {}, "t")["organizations"][0]
    name = "ValueError" if body else "RuntimeError"
    assert entry["evidence"]["retrievalError"] == f"{name}:page-not-processed"
    assert entry["evidence"]["httpStatus"] == 200 and response.closed
    assert "sentinel-value" not in json.dumps([probed, entry])


def test_an_error_before_any_response_is_that_pages_result():
    def fetcher(_url, _headers):
        raise LookupError("sentinel-value")

    probed = sc.probe(org("z", "https://z.example/careers"), fetcher)
    assert probed["retrievalError"] == "LookupError:request-failed" and probed["httpStatus"] is None


def test_an_interrupted_run_keeps_finished_pages_and_resumes(workspace, monkeypatch):
    workspace.organizations([org("a", "https://a.example/careers"), org("b", "https://b.example/careers")])
    partial = workspace.path / "ledger.json.partial-probes.json"
    before = workspace.ledger.read_bytes()

    def stop_after_the_second_request(_seconds):
        if len(workspace.requested) == 2:
            raise KeyboardInterrupt

    monkeypatch.setattr(sc.time, "sleep", stop_after_the_second_request)
    with pytest.raises(KeyboardInterrupt):
        sc.main(["--live", "--replace-probes"])
    assert set(json.loads(partial.read_text())) == {"a", "b"}
    assert workspace.ledger.read_bytes() == before

    workspace.requested.clear()
    assert sc.main(["--live", "--replace-probes"]) == 1
    assert workspace.requested == [] and partial.exists()
    workspace.organizations([org("a", "https://a.example/careers"), org("b", "https://b.example/careers"),
                             org("c", "https://c.example/jobs")])
    monkeypatch.setattr(sc.time, "sleep", lambda _seconds: None)
    assert sc.main(["--live", "--replace-probes", "--probes", str(partial)]) == 0
    assert workspace.requested == ["https://c.example/jobs"]
    assert not partial.exists()
    assert [entries(workspace.ledger)[key]["status"] for key in "abc"] == [
        sc.NEEDS_ADAPTER, sc.NEEDS_ADAPTER, sc.BESPOKE]


def test_the_committed_ledger_explains_unreachable_and_has_nothing_unchecked():
    path = ROOT / "source-coverage.json"
    written = json.loads(path.read_text(encoding="utf-8"))
    note = sc.build_ledger([], {}, {}, {}, "t")["note"]
    assert "says nothing about the organization, or whether the page opens in a browser" in note
    assert written["note"] == note
    assert written["counts"]["not checked"] == 0
    _date, results = sc.read_earlier(path)  # every status and error string passes
    assert results


def rewrite_first_entry(workspace, **changes):
    ledger = json.loads(workspace.ledger.read_text())
    entry = ledger["organizations"][0]
    entry["status"] = changes.get("status", entry["status"])
    entry["evidence"].update(changes.get("evidence", {}))
    workspace.ledger.write_text(json.dumps(ledger))
    return workspace.ledger.read_bytes()


@pytest.mark.parametrize("changes", [
    {"status": "blocked"},
    {"status": "connected", "evidence": {"earlierProbe": {"status": "blocked", "evidence": {}}}},
    {"evidence": {"retrievalError": "see https://sentinel-value.example/"}},
    {"evidence": {"retrievalError": "SSLError:sentinel-value"}},
])
def test_a_ledger_with_an_unrecognised_value_is_left_alone(workspace, capsys, changes):
    before = rewrite_first_entry(workspace, **changes)
    assert sc.main([]) == 1
    assert sc.main(["--live"]) == 1
    assert workspace.ledger.read_bytes() == before and workspace.requested == []
    assert "sentinel-value" not in capsys.readouterr().err


@pytest.mark.parametrize("error, kept", [
    ("sentinel-value refused us", "unrecognised-error"),
    ("see https://sentinel-value.example/", "unrecognised-error"),
    ("DiscoveryMonitorError:sentinel-value", "unrecognised-error"),
    (["sentinel-value"], "unrecognised-error"),
    ("ReadTimeout:sentinel-value", "ReadTimeout:request-failed"),
    ("http-403", "http-403"),
    ("SSLError:certificate-verify-failed", "SSLError:certificate-verify-failed"),
])
def test_supplied_error_strings_are_held_to_the_fixed_forms(workspace, error, kept):
    workspace.ledger.unlink()
    supplied = workspace.path / "supplied.json"
    supplied.write_text(json.dumps({"a": {"careersPage": "https://a.example/careers", "retrievalError": error}}))
    saved = workspace.path / "saved.json"
    assert sc.main(["--probes", str(supplied), "--save-probes", str(saved)]) == 0
    assert entries(workspace.ledger)["a"]["evidence"]["retrievalError"] == kept
    assert json.loads(saved.read_text())["a"]["retrievalError"] == kept
