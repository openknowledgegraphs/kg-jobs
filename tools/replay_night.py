#!/usr/bin/env python3
"""Run one saved night again, offline, and report what comes out differently.

It needs two copies of the collector's runtime directory: the one that night started
from, and the one it left. Each source gets the response saved that night, or fails
as it failed then. The result goes to a new directory; nothing else is changed.
"""
import argparse
import json
import shutil
import sys
import tempfile
from pathlib import Path

NOT_DUE = 'refresh-interval-retained'
NETWORK = ('socket.connect', 'socket.getaddrinfo', 'socket.getnameinfo', 'socket.gethostby',
           'socket.sendto', 'socket.sendmsg')
TIMINGS = {'diagnostics', 'replayElapsedSeconds', 'workerElapsedSeconds'}
JOB_FILES = ('jobs.json', 'jobs.ttl', 'run.json', 'identity-history.json')


class NetworkUse(RuntimeError):
    """The replay tried to use the network."""


def refuse_network() -> list:
    """Refuse every connection and lookup in this process, for good. Returns the attempts."""
    attempts = []

    def hook(event, _args):
        if event.startswith(NETWORK):
            attempts.append(event)
            raise NetworkUse(f'A replay must stay offline: {event}')

    sys.addaudithook(hook)
    return attempts


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def replay(workspace, before, night, output, expected_commit):
    workspace, before, night, output = (
        Path(path).resolve() for path in (workspace, before, night, output))
    if output.exists():
        raise ValueError('The output directory must be new')
    if any(output.is_relative_to(path) for path in (workspace, before, night)):
        raise ValueError('The output directory must be outside the workspace and the saved states')
    attempts = refuse_network()
    sys.path.insert(0, str(workspace / 'jobs/scripts'))
    from catalog_inputs import verify
    verify(workspace, expected_commit=expected_commit)
    import task42_nightly

    provenance = night / 'input-provenance.json'
    if provenance.is_file() and read(provenance)['producerCommit'] != expected_commit:
        raise ValueError('That night used another catalog commit: ' + read(provenance)['producerCommit'])
    summary = read(night / 'nightly-run.json')
    saved = {row['sourceKey']: row for row in summary['sourceResults']}
    tried = {key for key, row in saved.items() if row['status'] != NOT_DUE}
    replayed = set()

    def executor(batch, _due, _timeout):
        if not tried.issuperset(batch):
            raise ValueError('That night did not try ' + ', '.join(sorted(set(batch) - tried))
                             + '. Is --before the state it started from?')
        replayed.update(batch)
        outcomes = {}
        for key in batch:
            row = saved[key]
            outcome = {'error': row['error'], 'rawPayload': None, 'status': 'fetch-failure',
                       'workerElapsedSeconds': row.get('workerElapsedSeconds'),
                       'diagnostics': row.get('diagnostics')}
            # Raw files of other sources can be left from an earlier night, so only the
            # night's own record says which ones to use.
            if row['status'] == 'refreshed':
                outcome.update(status='fetched', rawPayload=read(night / 'raw' / f'{key}.json'))
            outcomes[key] = outcome
        return outcomes

    def monitor(*, output, retrieved_at):
        output.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(night / 'careers-discovery/run.json', output)
        return read(output)

    output.parent.mkdir(parents=True, exist_ok=True)
    # The collector cleans up beside its runtime directory, so give it a folder of its own.
    with tempfile.TemporaryDirectory(prefix='.replay-', dir=output.parent) as folder:
        runtime = Path(folder) / 'runtime'
        shutil.copytree(before, runtime)
        # Nothing may take this for a collected night: a snapshot needs the provenance file.
        (runtime / 'input-provenance.json').unlink(missing_ok=True)
        # The logs go to stderr, so that stdout holds only the report.
        task42_nightly.run_nightly(
            runtime_dir=runtime, retrieved_at=summary['retrievedAt'],
            selected_source=next(iter(saved)) if len(saved) == 1 else 'all',
            force_refresh=summary['forceRefreshRequested'],
            max_parallel=summary['maxParallelSources'],
            batch_request_cap=summary['batchRequestCap'],
            source_timeout_seconds=summary['sourceTimeoutSeconds'],
            batch_executor=executor, monitor_runner=monitor)
        if attempts:
            raise NetworkUse(f'The replay tried to use the network: {sorted(set(attempts))}')
        if tried != replayed:
            raise ValueError('That night also tried ' + ', '.join(sorted(tried - replayed))
                             + '. Is --before the state it started from?')
        result = read(runtime / 'nightly-run.json')
        (runtime / 'nightly-run.json').write_text(
            json.dumps({**result, 'mode': 'offline-replay'}, indent=2, sort_keys=True) + '\n',
            encoding='utf-8')
        report = differences(night, runtime)
        runtime.rename(output)
    return report


def differences(old, new):
    """What the replay changed: files, jobs, and what the night reported about its sources."""
    from rdflib import Graph
    from rdflib.compare import isomorphic

    def same(name):
        first, second = old / name, new / name
        if not first.is_file() or not second.is_file():
            return False
        if first.read_bytes() == second.read_bytes():
            return True
        if name.endswith('.ttl'):
            return isomorphic(Graph().parse(first), Graph().parse(second))
        return read(first) == read(second)

    names = {*JOB_FILES, *(path.relative_to(root).as_posix() for root in (old, new)
                           for path in (root / 'sources').glob('*.json'))}
    def changes(first, second, ignored=frozenset()):
        return sorted(name for name in (first.keys() | second.keys()) - ignored
                      if (name in first, first.get(name)) != (name in second, second.get(name)))

    nights = [read(root / 'nightly-run.json') for root in (old, new)]
    rows = [{row['sourceKey']: row for row in night['sourceResults']} for night in nights]
    sources = {}
    for key in sorted(rows[0].keys() | rows[1].keys()):
        first, second = (side.get(key, {}) for side in rows)
        fields = changes(first, second, TIMINGS)
        if fields:
            sources[key] = {'before': first.get('status'), 'after': second.get('status'),
                            'error': second.get('error'), 'fields': fields}
    jobs = [{row['id']: row for row in read(root / 'jobs.json')} for root in (old, new)]
    changed = {}
    for key in sorted(jobs[0].keys() & jobs[1].keys()):
        fields = changes(jobs[0][key], jobs[1][key])
        if fields:
            changed[key] = fields
    report = {
        'changedFiles': sorted(name for name in names if not same(name)),
        'changedSummary': changes(*nights, {'mode', 'sourceResults', 'executedBatches'}),
        'changedSources': sources,
        'jobsAdded': sorted(jobs[1].keys() - jobs[0].keys()),
        'jobsRemoved': sorted(jobs[0].keys() - jobs[1].keys()),
        'jobsChanged': changed,
    }
    return {'same': not any(report.values()), **report}


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--workspace', type=Path, required=True, help='from prepare_workspace.py')
    p.add_argument('--expected-commit', required=True, help='the catalog commit of the workspace')
    p.add_argument('--before', type=Path, required=True, help='the runtime that night started from')
    p.add_argument('--night', type=Path, required=True, help='the runtime that night left')
    p.add_argument('--output', type=Path, required=True, help='a new directory')
    a = p.parse_args()
    from contextlib import redirect_stdout
    with redirect_stdout(sys.stderr):
        found = replay(a.workspace, a.before, a.night, a.output, a.expected_commit)
    print(json.dumps(found, indent=2))
