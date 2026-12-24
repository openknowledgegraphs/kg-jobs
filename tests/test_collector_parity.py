"""This collector must do what the main repository's collector does.

Both run the same made-up nights offline (``tests/parity/scenario.py``). What main
produced is recorded in ``tests/parity/baseline.json``. See the README to record it
again after changing the scenario or the pinned commit.
"""
import json
import os
import pickle
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests" / "parity"))

import baseline  # noqa: E402
import workspace  # noqa: E402

RECORD = "python tools/record_parity_baseline.py --okg-checkout PATH_TO_MAIN_CLONE"


def stored() -> dict:
    return json.loads(baseline.BASELINE.read_text(encoding="utf-8"))


def test_baseline_belongs_to_this_scenario_and_pin():
    recorded = stored()
    assert recorded["commit"] == workspace.PIN, f"record again: {RECORD}"
    assert recorded["fingerprint"] == workspace.fingerprint(), \
        f"the scenario or its inputs changed; record again: {RECORD}"
    assert recorded["problems"] == []
    catalog = json.loads(
        (ROOT / "tests" / "fixtures" / "catalog-inputs.json").read_text(encoding="utf-8"))
    assert catalog["producerCommit"] == workspace.PIN, \
        "rebuild: python tools/catalog_fixture.py build --okg-checkout PATH_TO_MAIN_CLONE"


def test_frozen_sources_match_this_repository():
    assert (workspace.INPUTS / "sources.ttl").read_bytes() == \
        (ROOT / "sources.ttl").read_bytes(), f"sources.ttl changed; record again: {RECORD}"


def test_comparison_reports_every_kind_of_difference():
    old = {"a": 1, "b": [1, 2], "c": {"d": None}, "e": 0}
    new = {"a": 1, "b": [1, 3], "c": {}, "e": False, "f": "x"}
    found = baseline.differences(old, new)
    assert [row[0] for row in found] == ["b > 1", "c > d", "e", "f"]
    allowed = [{"path": "b > 1", "produced": 3, "reason": "made up"}]
    assert len(baseline.unexpected(found, allowed)) == 3
    allowed[0]["produced"] = 4
    assert len(baseline.unexpected(found, allowed)) == 5


def test_types_are_compared_at_every_depth():
    old = {"pay": {"low": 90000}, "flags": [True], "rows": [{"n": 1}], "same": 1.5}
    new = {"pay": {"low": 90000.0}, "flags": [1], "rows": [{"n": True}], "same": 1.5}
    found = baseline.differences(old, new)
    assert [row[0] for row in found] == ["flags > 0", "pay > low", "rows > 0 > n"]
    allowed = [{"path": "pay > low", "produced": 90000, "reason": "made up"}]
    assert len(baseline.unexpected(found, allowed)) == 4
    # A change of type alone, between two nights, survives being stored.
    nights = [{"name": str(number), "at": str(number), "state": {
        "jobs.json": {"order": ["a"], "rows": {"a": {"pay": pay, "on": [on]}}},
        "sources/x.json": {"rows": {"a": {"pay": 90000, "on": [True]}}}}}
        for number, (pay, on) in enumerate([(90000, True), (90000.0, 1), (90000, True)])]
    result = {"nights": nights[:2], "entry": {**nights[2], "at": "0"}}
    assert baseline.same(
        baseline.unpack(json.loads(baseline.dump(baseline.pack(result)))), result)


NETWORK_USE = """
import socket
from transport import UnexpectedRequest
address, name = ("192.0.2.1", 9), "made-up.invalid"
tcp, udp = socket.socket(), socket.socket(type=socket.SOCK_DGRAM)
for use, *values in (
        (tcp.connect, address), (tcp.connect_ex, address), (udp.connect, address),
        (udp.sendto, b"x", address), (udp.sendmsg, [b"x"], [], 0, address),
        (socket.create_connection, address, 1), (socket.getaddrinfo, name, 80),
        (socket.getnameinfo, address, 0), (socket.gethostbyname, name),
        (socket.gethostbyname_ex, name), (socket.gethostbyaddr, address[0])):
    try:
        use(*values)
    except UnexpectedRequest:
        print("refused", flush=True)
"""


def test_no_process_can_use_the_network(tmp_path):
    plan = tmp_path / "plan"
    plan.write_bytes(pickle.dumps(
        {"log": str(tmp_path), "at": "2026-12-01T00:00:00Z", "replies": {}}))
    # The command and a worker that it starts each try every way out.
    code = (f"import multiprocessing\ncode = {NETWORK_USE!r}\nexec(code)\n"
            "worker = multiprocessing.get_context('spawn').Process(target=exec, args=(code,))\n"
            "worker.start()\nworker.join()\n")
    done = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=60,
        env={**os.environ, "PARITY_ENTRY": str(plan),
             "PYTHONPATH": str(ROOT / "tests" / "parity" / "entry")})
    assert done.stdout.split() == ["refused"] * 22, done.stderr
    logs = [path.read_text().splitlines() for path in tmp_path.glob("*.jsonl")]
    assert [len(lines) for lines in logs] == [11, 11]


@pytest.fixture(scope="module")
def replay(tmp_path_factory):
    """Every made-up night, run once: the workspace, the scratch folder and the results."""
    root = tmp_path_factory.mktemp("replay")
    built = workspace.build(ROOT / "jobs", root / "workspace")
    return built, root / "scratch", workspace.run(
        built, root / "scratch", wrapper=ROOT / "tools" / "run_collector.py")


def test_collector_matches_the_recorded_baseline(replay):
    built, _, produced = replay
    produced = dict(produced)
    wrapped = json.loads(json.dumps(produced.pop("wrapped")))
    allowed = json.loads(baseline.EXPECTED.read_text(encoding="utf-8"))
    assert all(row.keys() == {"path", "produced", "reason"} for row in allowed)
    lines = baseline.unexpected(
        baseline.compare(baseline.unpack(stored()), produced), allowed)
    assert not lines, f"{len(lines)} differences from main:\n" + "\n".join(lines[:40])

    # run_collector.py starts the same command, does not promote, and adds one file.
    provenance = wrapped["state"].pop("input-provenance.json")
    assert provenance == json.loads((built / "okg-input.json").read_text(encoding="utf-8"))
    del wrapped["state"]["bytes"]["input-provenance.json"]
    direct = {key: value for key, value in produced["entry"].items()
              if key not in ("githubOutput", "promoted", "besidePromoted")}
    lines = baseline.unexpected(baseline.differences(direct, wrapped), [])
    assert not lines, "run_collector.py gives another result:\n" + "\n".join(lines[:40])


def replay_night(built, before, night, output):
    """Run tools/replay_night.py without any keys in the environment."""
    environment = {name: value for name, value in os.environ.items()
                   if not name.startswith(("ADZUNA", "JOOBLE"))}
    return subprocess.run(
        [sys.executable, str(ROOT / "tools" / "replay_night.py"), "--workspace", str(built),
         "--expected-commit", workspace.PIN, "--before", str(before), "--night", str(night),
         "--output", str(output)],
        capture_output=True, text=True, env=environment, timeout=600)


def test_a_saved_night_can_be_run_again_offline(replay, tmp_path):
    built, scratch, _ = replay
    before, night = scratch / "saved", tmp_path / "night"
    shutil.copytree(built / "jobs" / "runtime", night)
    statuses = {row["sourceKey"]: row["status"] for row in
                json.loads((night / "nightly-run.json").read_text())["sourceResults"]}
    assert {"refreshed", "retained-last-good"} <= set(statuses.values())

    done = replay_night(built, before, night, tmp_path / "same")
    assert done.returncode == 0, done.stderr[-3000:]
    report = json.loads(done.stdout)
    assert report == {"same": True, "changedFiles": [], "changedSummary": [], "changedSources": {},
                      "jobsAdded": [], "jobsRemoved": [], "jobsChanged": {}}
    # It cannot be sealed as a collected night.
    assert not (tmp_path / "same" / "input-provenance.json").exists()
    assert json.loads((tmp_path / "same" / "nightly-run.json").read_text())["mode"] == \
        "offline-replay"
    assert sorted(path.name for path in tmp_path.iterdir()) == ["night", "same"]

    # Another saved response gives another result, if the night used that response.
    for key, used in (("jobicy", True), ("himalayas", False)):
        assert (statuses[key] == "refreshed") is used
        other = tmp_path / f"{key}-changed"
        shutil.copytree(night, other)
        title = json.loads((other / "sources" / f"{key}.json").read_text())[0]["title"]
        raw = other / "raw" / f"{key}.json"
        text = raw.read_text(encoding="utf-8")
        assert json.dumps(title) in text
        raw.write_text(text.replace(json.dumps(title), json.dumps(f"Lead {title}")),
                       encoding="utf-8")
        done = replay_night(built, before, other, tmp_path / key)
        assert done.returncode == 0, done.stderr[-3000:]
        report = json.loads(done.stdout)
        assert report["same"] is not used
        assert (f"sources/{key}.json" in report["changedFiles"]) is used


def test_a_replay_refuses_another_starting_point(replay, tmp_path):
    built, _, _ = replay
    night = built / "jobs" / "runtime"
    done = replay_night(built, night, night, tmp_path / "output")
    assert done.returncode and "Is --before the state it started from?" in done.stderr
    assert not list(tmp_path.iterdir())

    other = tmp_path / "other"
    shutil.copytree(night, other)
    provenance = json.loads((other / "input-provenance.json").read_text())
    (other / "input-provenance.json").write_text(json.dumps({**provenance, "producerCommit": "0" * 40}))
    done = replay_night(built, night, other, tmp_path / "output")
    assert done.returncode and "used another catalog commit" in done.stderr


def test_a_replay_reports_what_the_night_said_about_its_sources(replay, tmp_path):
    night, other = replay[0] / "jobs" / "runtime", tmp_path / "other"
    shutil.copytree(night, other)
    summary = json.loads((other / "nightly-run.json").read_text())
    first, second, *_, last = summary["sourceResults"]
    first["completeSourceSnapshot"] = "changed"
    second["workerElapsedSeconds"] = 999
    last["sourceKey"] = "made-up"
    summary["sourceFailures"] += 1
    (other / "nightly-run.json").write_text(json.dumps(summary))
    code = ("import json, sys\nfrom pathlib import Path\nfrom replay_night import differences\n"
            "print(json.dumps(differences(*map(Path, sys.argv[1:]))))")
    done = subprocess.run([sys.executable, "-c", code, str(night), str(other)], text=True,
                          capture_output=True, cwd=ROOT / "tools", timeout=60)
    report = json.loads(done.stdout)
    assert not report["same"] and report["changedSummary"] == ["sourceFailures"]
    gone = (set(report["changedSources"]) - {first["sourceKey"], "made-up"}).pop()
    assert len(report["changedSources"]) == 3
    assert report["changedSources"][first["sourceKey"]]["fields"] == ["completeSourceSnapshot"]
    assert report["changedSources"]["made-up"]["before"] is None
    assert report["changedSources"][gone]["after"] is None


def test_a_replay_cannot_use_the_network():
    code = (f"import sys\nsys.path.insert(0, {str(ROOT / 'tools')!r})\n"
            "import socket\nfrom replay_night import NetworkUse as UnexpectedRequest, "
            "refuse_network\nattempts = refuse_network()\n"
            + NETWORK_USE.replace("from transport import UnexpectedRequest\n", "")
            + "print(len(attempts))\n")
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    assert done.stdout.split() == ["refused"] * 11 + ["11"], done.stderr
