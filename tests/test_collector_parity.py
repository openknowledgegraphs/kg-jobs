"""This collector must do what the main repository's collector does.

Both run the same made-up nights offline (``tests/parity/scenario.py``). What main
produced is recorded in ``tests/parity/baseline.json``. See the README to record it
again after changing the scenario or the pinned commit.
"""
import json
import os
import pickle
import subprocess
import sys
from pathlib import Path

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


def test_collector_matches_the_recorded_baseline(tmp_path):
    built = workspace.build(ROOT / "jobs", tmp_path / "workspace")
    produced = workspace.run(
        built, tmp_path / "scratch", wrapper=ROOT / "tools" / "run_collector.py")
    wrapped = produced.pop("wrapped")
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
