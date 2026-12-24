"""Run one collector through the made-up nights and write what it produced.

Usage: python runner.py WORKSPACE RUNTIME_PARENT RESULT.json [RUN_COLLECTOR.py]

It runs as its own process, so the code under test is only ever the code in
WORKSPACE. ``run_nightly`` is the real one, including the source workers, the
replay, the merge, SHACL validation and the careers monitor. Only the network,
the clock, ``time.sleep`` and the process pool are replaced, and unchanged RDF
inputs are parsed once instead of once per source.

Then one night runs through the production command, with real worker processes
(``entry_night.py``). kg-jobs has its own way to start that command; given its path,
the same night also runs that way, and the result is kept apart as ``wrapped``.

``problems`` in the result lists where the scenario did not do what it claims.
The recorder refuses a baseline that has any; the test compares the list.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import tempfile
import time
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

HERE = Path(__file__).resolve().parent
FAKE_KEYS = {
    "ADZUNA_APP_ID": "parity-id", "ADZUNA_APP_KEY": "parity-key",
    "JOOBLE_API_KEY": "parity-key",
}
# The only output left out of the comparison: measured durations, and which of
# several concurrent Workday requests happened to start or finish last.
TIMINGS = frozenset({
    "elapsedSeconds", "lastRequestSeconds", "replayElapsedSeconds", "workerElapsedSeconds",
})
RACES = frozenset({"lastStartedPath", "lastFinishedPath"})
WORKDAY = ("firstparty-workday", "firstparty-workday-keyword")


class RunnerError(RuntimeError):
    """The run cannot be compared at all."""


def digest(value) -> str:
    text = json.dumps(value, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def by_sender(sent: list[dict]) -> list[dict]:
    """The requests in one hash per kind of sender: headers, timeout, redirects."""

    groups: dict[str, list[str]] = {}
    for row in sent:
        groups.setdefault(json.dumps(row["sender"], sort_keys=True), []).append(row["request"])
    return [{"sender": json.loads(sender), "count": len(rows), "requests": digest(sorted(rows))}
            for sender, rows in sorted(groups.items())]


def without(value, names):
    if isinstance(value, dict):
        return {key: without(item, names) for key, item in value.items() if key not in names}
    if isinstance(value, list):
        return [without(item, names) for item in value]
    return value


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def by_id(rows: list[dict]) -> dict:
    keyed: dict[str, dict] = {}
    for row in rows:
        name = row["id"]
        while name in keyed:
            name += " (repeated)"
        keyed[name] = row
    return {"order": list(keyed), "rows": keyed}


def remember_parsed_inputs(workspace: Path) -> None:
    """Parse each unchanged RDF input once; every source reads the same files."""

    import rdflib

    parse, parsed = rdflib.Graph.parse, {}

    def remembering(graph, source=None, *args, **options):
        path = Path(source) if isinstance(source, (str, os.PathLike)) else None
        if (path is None or args or set(options) - {"format"} or type(graph) is not rdflib.Graph
                or not path.is_file() or not path.resolve().is_relative_to(workspace)):
            return parse(graph, source, *args, **options)
        stat = path.stat()
        key = (path.resolve(), stat.st_mtime_ns, stat.st_size)
        if key not in parsed:
            parsed[key] = parse(rdflib.Graph(), source, **options)
        for prefix, namespace in parsed[key].namespaces():
            graph.bind(prefix, namespace, replace=True)
        graph += parsed[key]
        return graph

    rdflib.Graph.parse = remembering


def statements(path: Path) -> dict[str, str]:
    """A hash of the RDF statements about each subject, whatever their order."""

    import rdflib
    from rdflib.compare import to_canonical_graph

    grouped: dict[str, list[str]] = {}
    for subject, predicate, value in to_canonical_graph(rdflib.Graph().parse(path)):
        grouped.setdefault(subject.n3(), []).append(f"{predicate.n3()} {value.n3()}")
    return {subject: digest(sorted(rows))[:16] for subject, rows in sorted(grouped.items())}


def runtime_state(runtime: Path) -> dict:
    """Everything the collector installed.

    ``bytes`` has a hash of each JSON file exactly as written, unless something in
    it is masked. Raw payloads are only compared that way.
    """

    state = {"bytes": {}}
    for path in sorted(runtime.rglob("*")):
        if not path.is_file():
            continue
        name = path.relative_to(runtime).as_posix()
        if name.startswith("raw/"):
            state["bytes"][name] = file_hash(path)
        elif name.endswith(".ttl"):
            state[name] = statements(path)
        elif name.endswith(".json"):
            whole = read_json(path)
            value = without(whole, TIMINGS)
            if value == whole:
                state["bytes"][name] = file_hash(path)
            rows = value.get("jobs") if isinstance(value, dict) else value
            if isinstance(rows, list) and rows and all(
                isinstance(row, dict) and "id" in row for row in rows
            ):
                rows = by_id(rows)
                value = {**value, "jobs": rows} if isinstance(value, dict) else rows
            state[name] = value
        else:
            state[name] = path.read_text(encoding="utf-8")
    return state


def run(workspace: Path, parent: Path, wrapper: Path | None = None) -> dict:
    scripts = workspace / "jobs" / "scripts"
    sys.path[:0] = [str(scripts), str(HERE)]
    os.environ.update(FAKE_KEYS)

    import live_pipeline
    import source_progress
    import task42_nightly

    import entry_night
    import scenario
    from transport import Transport

    for module in (live_pipeline, task42_nightly, sys.modules["first_party_sources"]):
        if Path(module.__file__).resolve().parent != scripts.resolve():
            raise RunnerError(f"{module.__name__} was not loaded from the workspace")

    remember_parsed_inputs(workspace)
    transport = Transport()
    transport.install()
    time.sleep = transport.sleep
    sources = task42_nightly.production_sources()
    runtime, saved = parent / "runtime", parent.with_name("saved")
    nights, problems = [], []
    for night in scenario.nights(sources):
        night.prepare(runtime)
        guard = getattr(task42_nightly, "check_saved_state", None)
        if guard and night.state_lost:
            # Main carries on without the lost files; this collector stops on purpose.
            # Check that it does, then skip the check to compare the rest of the night.
            try:
                guard(runtime, sources)
            except ValueError:
                pass
            else:
                problems.append(f"{night.name}: the lost state was not refused")
            task42_nightly.check_saved_state = lambda *_args: []
        fetches: dict[str, dict] = {}

        def executor(batch, due, _timeout):
            outcomes = {}
            with tempfile.TemporaryDirectory(dir=parent) as directory:
                for key in batch:
                    routes = night.routes(key)
                    transport.begin(f"{night.name} {key}", routes)
                    output = Path(directory) / f"{key}.json"
                    task42_nightly._source_worker(key, str(output))
                    source_progress._path = None  # the worker process would end here
                    outcome = read_json(output)
                    outcome["status"] = "fetch-failure" if outcome.get("error") else "fetched"
                    outcome["workerElapsedSeconds"] = 0.0
                    progress = without(
                        source_progress.read(output.with_suffix(".progress.json")), TIMINGS)
                    if due[key].adapter in WORKDAY:
                        progress = without(progress, RACES)
                    outcome["diagnostics"] = progress
                    outcomes[key] = outcome
                    problems.extend(transport.unexpected)
                    if not routes.partial:
                        problems.extend(f"{transport.name}: never requested {request}"
                                        for request in transport.unused())
                    count = len(transport.sent)
                    if count > due[key].max_requests_per_run:
                        problems.append(f"{transport.name}: {count} requests exceed the cap")
                    senders = {json.dumps(row["sender"], sort_keys=True)
                               for row in transport.sent}
                    requests = [row["request"] for row in transport.sent]
                    # Workday fetches its details on several threads at once, so
                    # their order varies, and so does which one a failure skips.
                    threaded = due[key].adapter in WORKDAY
                    in_order = sorted if threaded else list
                    if threaded and outcome["error"]:
                        requests = [row for row in requests if not row.startswith("GET ")]
                    fetches[key] = {
                        "requests": in_order(requests),
                        "count": count, "cap": due[key].max_requests_per_run,
                        "senders": [json.loads(row) for row in sorted(senders)],
                        "sleeps": in_order(transport.sleeps),
                    }
            transport.begin(f"{night.name} careers monitor", scenario.careers_page)
            return outcomes

        transport.begin(f"{night.name} careers monitor", scenario.careers_page)
        live_pipeline.utc_now = lambda: night.at
        log = StringIO()
        with redirect_stdout(log):
            summary = task42_nightly.run_nightly(
                runtime_dir=runtime, retrieved_at=night.at, batch_executor=executor,
                selected_source=night.source, force_refresh=night.source != "all",
            )
        if guard:
            task42_nightly.check_saved_state = guard
        leftovers = sorted(path.name for path in parent.iterdir() if path != runtime)
        if leftovers:
            problems.append(f"{night.name} left files behind: {leftovers}")
        if night.at < scenario.ENTRY_AT:
            shutil.rmtree(saved, ignore_errors=True)
            shutil.copytree(runtime, saved)
        nights.append({
            "name": night.name, "at": night.at, "fetches": fetches,
            "monitor": by_sender(transport.sent), "state": runtime_state(runtime),
        })
    result = {"nights": nights, "problems": problems + scenario.gaps(sources, nights),
              "entry": {}}

    def start(name: str, command: list[str], **options) -> dict:
        scratch = parent.with_name(name)
        outcome = entry_night.run(workspace, saved, scratch, sources, command, **options)
        fetches, found = entry_night.sent(scratch, sources, by_sender, WORKDAY)
        state = without(runtime_state(workspace / "jobs" / "runtime"), RACES)
        produced = {**outcome, "at": scenario.ENTRY_AT, "fetches": fetches, "state": state}
        result["problems"] += [f"{name}: {text}"
                               for text in found + scenario.entry_gaps(produced)]
        return produced

    output = parent.with_name("github-output")
    output.write_text("earlier=kept\n", encoding="utf-8")  # as an earlier step would
    entry = result["entry"] = start("entry", [
        "scripts/task42_nightly.py", "--live", "--runtime-dir", "runtime", "--source", "all",
        "--github-output", str(output)])
    data = workspace / "data" / "jobs"
    entry["githubOutput"] = output.read_text(encoding="utf-8")
    entry["promoted"] = {path.name: file_hash(path) for path in sorted(data.iterdir())}
    entry["besidePromoted"] = sorted(path.name for path in data.parent.iterdir())
    if wrapper:
        result["wrapped"] = start("wrapped", [
            str(wrapper), "--live", "--workspace", str(workspace), "--expected-commit",
            read_json(workspace / "okg-input.json")["producerCommit"]], promote=False)
    return result


def main() -> None:
    workspace, parent, result, *wrapper = (Path(value).resolve() for value in sys.argv[1:])
    parent.mkdir(parents=True, exist_ok=True)
    produced = run(workspace, parent, *wrapper)
    text = json.dumps(produced, ensure_ascii=False, indent=1, sort_keys=True)
    for path in (workspace, parent):  # nothing saved should name them, but show it if so
        text = text.replace(str(path), f"<{'workspace' if path == workspace else 'runtime'}>")
    result.write_text(text + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
