"""Changing the settings files needs no code edit, and inconsistent settings fail.

Each case copies the collector and its settings, changes only the settings, and
runs the nightly refresh offline in its own process. The added source is made up.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = ROOT.parent
sys.path.insert(0, str(ROOT / "scripts"))

import task42_nightly  # noqa: E402
from task42_source_audit import fixed_cohort, uncovered_count  # noqa: E402

NEW = "first-party-made-up"
OUTSIDE_COHORT = "bloomberg"
MONITORED = "african-studies-centre-leiden"
INGESTED = "linux-foundation"

# Workers and page requests are replaced; everything else is the real run.
NIGHT = """
import json, sys
from pathlib import Path
import requests
sys.path.insert(0, "jobs/scripts")
import task42_nightly as nightly
from career_discovery_monitor import run_monitor

def workers(batch, _sources, _timeout):
    print("collection started", file=sys.stderr)
    return {key: {"error": "made-up failure", "rawPayload": None} for key in batch}

def refuse(_url, _headers):
    raise requests.ConnectionError("made-up failure")

summary = nightly.run_nightly(
    runtime_dir=Path("runtime"), retrieved_at="2026-12-01T00:00:00Z", batch_executor=workers,
    monitor_runner=lambda **values: run_monitor(fetcher=refuse, **values))
summary["monitored"] = [row["identifier"] for row in json.loads(
    Path("runtime/careers-discovery/run.json").read_text())["pages"]]
print(json.dumps(summary))
"""


class Settings:
    def __init__(self, root: Path):
        self.root = root
        self.sources = root / "sources.ttl"
        self.organizations = root / "data" / "organizations.json"
        self.baseline = root / "jobs" / "career-monitor-baseline.json"
        shutil.copytree(ROOT, root / "jobs", ignore=shutil.ignore_patterns(
            "__pycache__", ".pytest_cache", "audits", "runtime", "tests"))
        self.organizations.parent.mkdir()
        shutil.copy2(REPO_ROOT / "sources.ttl", self.sources)
        shutil.copy2(REPO_ROOT / "data" / "organizations.json", self.organizations)

    def _edit(self, path: Path, change) -> None:
        payload = json.loads(path.read_text(encoding="utf-8"))
        change(payload)
        path.write_text(json.dumps(payload), encoding="utf-8")

    def organization(self, identifier: str, **values) -> None:
        def change(payload):
            row, = (r for r in payload["organizations"] if r["identifier"] == identifier)
            row.update(values)
        self._edit(self.organizations, change)

    def add_source(self, identifier: str) -> None:
        """Register one more Lever board, copied from Stardog's."""
        text = self.sources.read_text(encoding="utf-8")
        start = text.index("kgjs:first-party-stardog a ")
        block = text[start:text.index(" .\n", start) + 3]
        block = block.replace("first-party-stardog", NEW).replace(
            "/organization/stardog-union/", f"/organization/{identifier}/")
        self.sources.write_text(f"{text}\n{block}", encoding="utf-8")
        self.organization(identifier, jobsProductionEnabled=True)

    def remove_source(self, key: str) -> None:
        text = self.sources.read_text(encoding="utf-8")
        start = text.index(f"kgjs:{key} a ")
        self.sources.write_text(
            text[:start] + text[text.index(" .\n", start) + 3:], encoding="utf-8")

    def forget_page(self, identifier: str) -> None:
        def change(payload):
            rows = [r for r in payload["careersPages"] if r["identifier"] != identifier]
            assert len(rows) == len(payload["careersPages"]) - 1
            payload["careersPages"] = rows
        self._edit(self.baseline, change)

    def list_page(self, identifier: str) -> None:
        self._edit(self.baseline, lambda payload: payload["careersPages"].append(
            {**payload["careersPages"][0], "identifier": identifier}))

    def night(self) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, "-c", NIGHT], cwd=self.root,
                              capture_output=True, text=True, timeout=300)

    def passes(self) -> dict:
        done = self.night()
        assert done.returncode == 0, done.stderr[-3000:]
        return json.loads(done.stdout.splitlines()[-1])

    def fails_before_collection(self) -> str:
        done = self.night()
        assert done.returncode != 0
        assert "collection started" not in done.stderr
        return done.stderr.strip().splitlines()[-1]


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(tmp_path / "workspace")


def test_todays_settings(settings):
    summary = settings.passes()
    assert summary["productionSourceCount"] == 44
    assert summary["task42SourceCount"] == 17
    assert summary["discovery"]["pages"] == len(summary["monitored"]) == 68
    assert summary["uncoveredOrganizations"] == 22


@pytest.mark.parametrize("identifier", [OUTSIDE_COHORT, MONITORED])
def test_adding_a_source_needs_no_code_edit(settings, identifier):
    settings.add_source(identifier)
    summary = settings.passes()
    assert NEW in {row["sourceKey"] for row in summary["sourceResults"]}
    assert summary["productionSourceCount"] == 45
    assert summary["discovery"]["pages"] == 68
    assert summary["uncoveredOrganizations"] == 22


def test_a_page_missing_from_the_baseline_is_named(settings):
    settings.forget_page(MONITORED)
    error = settings.fails_before_collection()
    assert "NightlyRunError" in error and MONITORED in error


@pytest.mark.parametrize("identifier", ["made-up-organization", INGESTED])
def test_a_baseline_page_that_is_not_monitored_is_named(settings, identifier):
    known = {row["identifier"] for row in fixed_cohort()}
    assert (identifier in known) == (identifier == INGESTED)
    settings.list_page(identifier)
    error = settings.fails_before_collection()
    assert f"missing: {identifier}; unexpected: none" in error


def test_a_careers_page_lost_from_the_registry_fails(settings):
    settings.organization(MONITORED, careersPage=None)
    error = settings.fails_before_collection()
    assert "NightlyRunError" in error and "expected 85, found 84" in error


def test_a_source_missing_from_the_settings_is_named(settings):
    settings.remove_source(f"first-party-{INGESTED}")
    settings.organization(INGESTED, jobsProductionEnabled=False)
    assert f"approvals are incomplete: first-party-{INGESTED}" in settings.fails_before_collection()


def test_a_page_the_monitor_did_not_visit_is_named(tmp_path):
    pages = [{"identifier": name} for name in sorted(task42_nightly.discovery_identifiers())]
    lost = pages.pop()["identifier"]
    # The same number of pages is not enough: they must be the right ones.
    for visited, count in ((pages, 67), ([*pages, {"identifier": "made-up"}], 68)):
        with pytest.raises(task42_nightly.NightlyRunError, match=f"drift.*missing: {lost};"):
            task42_nightly.run_nightly(
                runtime_dir=tmp_path / "runtime",
                batch_executor=lambda batch, *_: {
                    key: {"error": "made-up failure", "rawPayload": None} for key in batch},
                monitor_runner=lambda **_: {"counts": {"pages": count}, "pages": visited})
        assert not (tmp_path / "runtime").exists()


def test_uncovered_organizations_are_counted_from_the_registry():
    cohort = fixed_cohort()
    assert uncovered_count(cohort) == 22
    assert uncovered_count([*cohort, {"careersPage": None}, {"careersPage": "x"}]) == 23


def test_the_time_budget_uses_the_number_of_monitored_pages(monkeypatch):
    monkeypatch.setattr(task42_nightly, "discovery_identifiers", lambda: set(range(10_000)))
    with pytest.raises(task42_nightly.NightlyRunError, match="workflow-overhead budget"):
        task42_nightly.worst_case_seconds(source_batches=1)
