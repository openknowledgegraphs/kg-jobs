"""Run one night the way it is started in production.

The state of an earlier night is split into what the workflow commits
(``data/jobs``) and what it caches (``sources`` and ``raw``), and put back as the
workflow does. Then the real command runs, with real worker processes, and the real
promotion script replaces ``data/jobs``. ``entry/sitecustomize.py`` replaces the
network and the clock in each of those processes.
"""
from __future__ import annotations

import json
import os
import pickle
import shutil
import subprocess
import sys
from pathlib import Path

import scenario

HERE = Path(__file__).resolve().parent
COMMITTED = ("jobs.json", "jobs.ttl", "run.json", "identity-history.json")
CACHED = ("sources", "raw")


def restore(state: Path, workspace: Path) -> None:
    """The workflow's two restore steps, plus the committed files they start from."""

    runtime, data = workspace / "jobs" / "runtime", workspace / "data" / "jobs"
    for old in (runtime, data):
        if old.exists():
            shutil.rmtree(old)
    data.mkdir(parents=True)
    for name in COMMITTED:
        shutil.copyfile(state / name, data / name)
    (data / "manifest.json").write_text('{"kept": "by the promotion script"}\n', encoding="utf-8")
    runtime.mkdir()
    for name in COMMITTED:
        shutil.copyfile(data / name, runtime / name)
    for name in CACHED:
        shutil.copytree(state / name, runtime / name)


def plan(sources, scratch: Path) -> Path:
    replies, owners = {}, {}
    for key, routes in scenario.entry_routes(sources).items():
        for request, answers in routes.replies.items():
            if request in replies:
                raise ValueError(f"two sources send the same request: {request}")
            replies[request], owners[" ".join(part for part in request if part)] = answers, key
    (scratch / "log").mkdir(parents=True)
    path = scratch / "plan.pickle"
    path.write_bytes(pickle.dumps(
        {"at": scenario.ENTRY_AT, "log": str(scratch / "log"), "replies": replies}))
    (scratch / "owners.json").write_text(json.dumps(owners), encoding="utf-8")
    return path


def sent(scratch: Path, sources, by_sender, threaded) -> tuple[dict, list[str]]:
    """What each process sent, named after the source it worked for."""

    owners = json.loads((scratch / "owners.json").read_text(encoding="utf-8"))
    fetches, problems = {}, []
    for path in (scratch / "log").iterdir():
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        problems += [row["problem"] for row in rows if "problem" in row]
        requests = [row for row in rows if "request" in row]
        if not requests:
            continue
        name = owners.get(requests[0]["request"], "careers monitor")
        if name in fetches:
            problems.append(f"two processes sent requests for {name}")
        if name == "careers monitor":
            fetches[name] = by_sender(requests)
            continue
        in_order = sorted if sources[name].adapter in threaded else list
        fetches[name] = {
            "requests": in_order(row["request"] for row in requests),
            "senders": by_sender(requests),
            "sleeps": in_order(row["sleep"] for row in rows if "sleep" in row),
        }
    return fetches, problems


def run(workspace: Path, state: Path, scratch: Path, sources, command: list[str],
        promote: bool = True) -> dict:
    """Start ``command`` from ``state``; return its exit code, output and requests."""

    restore(state, workspace)
    environment = {**os.environ, "PYTHONPATH": str(HERE / "entry"),
                   "PARITY_ENTRY": str(plan(sources, scratch))}

    def start(arguments: list[str]) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, *arguments], cwd=workspace / "jobs",
                              env=environment, capture_output=True, text=True, check=False)

    done = start(command)
    if done.returncode:
        raise RuntimeError(f"{command[0]} exited {done.returncode}:\n{done.stderr[-3000:]}")
    outcome = {"summary": json.loads(next(
        line for line in done.stdout.splitlines()[::-1] if line.startswith("{")))}
    if promote:
        promoted = start(["scripts/promote_jobs_snapshot.py", "--runtime", "runtime",
                          "--destination", "../data/jobs"])
        if promoted.returncode:
            raise RuntimeError(f"promotion failed:\n{promoted.stderr[-3000:]}")
    return outcome
