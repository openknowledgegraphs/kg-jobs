"""Collection-only extension of OKG dataset snapshots; no publication authority."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import quote

from rdflib import Graph, Namespace, URIRef
from rdflib.namespace import RDF

PRODUCER = 'openknowledgegraphs/kg-jobs'
INPUT_PRODUCER = 'openknowledgegraphs/open-knowledge-graphs'
REF = 'refs/heads/dataset-snapshots/jobs'
URL = 'https://github.com/' + PRODUCER + '.git'
FILES = frozenset({'data/jobs/jobs.json', 'data/jobs/jobs.ttl', 'data/jobs/run.json',
                   'data/jobs/identity-history.json', 'input-provenance.json'})
# GitHub rejects a pushed file over 100 MiB. Stop below that, and warn well before.
MAX_FILE_BYTES = 95 * 1024 * 1024
WARN_FILE_BYTES = 80 * 1024 * 1024
MAX_TOTAL_BYTES = 384 * 1024 * 1024
SCHEMA = Namespace('https://schema.org/')


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                    separators=(',', ':')).encode()).hexdigest()


def checksum(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read(path):
    return json.loads(Path(path).read_text())


def write(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + '\n')


def sha(value):
    if not isinstance(value, str) or not re.fullmatch('[0-9a-f]{40}', value):
        raise ValueError('Expected full immutable Git SHA')
    return value


def timestamp(value):
    parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if parsed.tzinfo is None:
        raise ValueError('Timestamp must include timezone')
    return parsed


def mib(size):
    return f'{size / 1024 / 1024:.1f} MiB'


def check_sizes(sizes):
    """Raise if a file, or all files together, are over the limit."""
    for name, size in sorted(sizes.items()):
        if size > MAX_FILE_BYTES:
            raise ValueError(f'Snapshot exceeds size limit: {name} is {mib(size)} '
                             f'({size} bytes); the limit for one file is {mib(MAX_FILE_BYTES)}')
    total = sum(sizes.values())
    if total > MAX_TOTAL_BYTES:
        raise ValueError(f'Snapshot exceeds size limit: all files together are {mib(total)} '
                         f'({total} bytes); the limit is {mib(MAX_TOTAL_BYTES)}')


def warn_sizes(sizes):
    """Name files near the limit. On stderr, because commands print JSON on stdout."""
    for name, size in sorted(sizes.items()):
        if size >= WARN_FILE_BYTES:
            print(f'Warning: snapshot file {name} is {mib(size)}; '
                  f'the limit for one file is {mib(MAX_FILE_BYTES)}', file=sys.stderr)


def verify(root, expected=None):
    root = Path(root).resolve()
    for path in root.rglob('*'):
        if path.is_symlink():
            raise ValueError('Symlinks are forbidden')
    actual = {p.relative_to(root).as_posix() for p in root.rglob('*') if p.is_file()}
    if actual != FILES | {'snapshot.json'}:
        raise ValueError('Missing or unlisted snapshot file')
    sizes = {p: (root/p).stat().st_size for p in actual}
    check_sizes(sizes)
    warn_sizes(sizes)
    m = read(root/'snapshot.json')
    if m.get('schemaVersion') != 3 or m.get('dataset') != 'jobs' or m.get('stage') != 'collected':
        raise ValueError('Unsupported collection snapshot contract')
    if m.get('producerRepository') != PRODUCER:
        raise ValueError('Unknown jobs producer')
    sha(m['code'])
    if m['parentCommit'] is not None:
        sha(m['parentCommit'])
    identity = dict(m); identity.pop('snapshotId', None)
    if m.get('snapshotId') != digest(identity):
        raise ValueError('Snapshot identity mismatch')
    if set(m['files']) != FILES or m['effectiveDigest'] != digest(m['files']):
        raise ValueError('Invalid artifact manifest')
    for name, wanted in m['files'].items():
        if checksum(root/name) != wanted:
            raise ValueError('Snapshot checksum mismatch: ' + name)
    timestamp(m['createdAt'])
    timestamp(m['sourceRetrievedAt'])
    inp = read(root/'input-provenance.json')
    if inp.get('schemaVersion') != '2' or inp.get('producerRepository') != INPUT_PRODUCER:
        raise ValueError('Unsupported input provenance')
    sha(inp['producerCommit'])
    wanted_input = {'commit': inp['producerCommit'], 'generationId': inp['generationId'],
                    'manifestSha256': checksum(root/'input-provenance.json')}
    if m['inputCatalog'] != wanted_input or not inp['generationId']:
        raise ValueError('Input provenance mismatch')
    if expected is not None:
        for key in ('producerRepository', 'code', 'snapshotId', 'inputCatalog'):
            if m[key] != expected[key]:
                raise ValueError('Unexpected pinned ' + key)
    run = read(root/'data/jobs/run.json')
    if set(run) != {'schemaVersion', 'sourceRefreshes', 'sourceHealth', 'runId', 'retrievedAt'} or run['schemaVersion'] != 1:
        raise ValueError('Invalid public run metadata')
    if not isinstance(run['runId'], str) or not run['runId']:
        raise ValueError('Missing collection run identity')
    timestamp(run['retrievedAt'])
    refreshes = run['sourceRefreshes']
    if not isinstance(refreshes, dict) or not refreshes:
        raise ValueError('Missing source freshness')
    for key, value in refreshes.items():
        if not isinstance(key, str) or not key:
            raise ValueError('Invalid source identity')
        if timestamp(value) > timestamp(m['createdAt']):
            raise ValueError('Source timestamp is in the future')
    if m['sourceRetrievedAt'] != max(refreshes.values(), key=timestamp):
        raise ValueError('Incorrect source freshness summary')
    health = run['sourceHealth']
    if not isinstance(health, list) or not health:
        raise ValueError('Missing source health')
    keys = set()
    for source in health:
        if set(source) != {'sourceKey', 'status', 'completeSourceSnapshot'} or not isinstance(source['sourceKey'], str) or not source['sourceKey'] or source['sourceKey'] in keys:
            raise ValueError('Invalid or duplicate source health')
        keys.add(source['sourceKey'])
        if source['completeSourceSnapshot'] is not None and type(source['completeSourceSnapshot']) is not bool:
            raise ValueError('Invalid completeness flag')
        if source['status'] not in {'refreshed', 'refresh-interval-retained', 'retained-last-good', 'isolated-failure'}:
            raise ValueError('Unsupported source health status')
        if source['status'] != 'isolated-failure' and source['sourceKey'] not in refreshes:
            raise ValueError('Retained/refreshed source missing its honest timestamp')
    if not keys.intersection(refreshes):
        raise ValueError('No last-good source coverage')
    if m['sourceHealth'] != health:
        raise ValueError('Source health summary mismatch')
    history = read(root/'data/jobs/identity-history.json')
    if history.get('schemaVersion') != 1 or not isinstance(history.get('records'), dict):
        raise ValueError('Invalid identity history')
    rows = read(root/'data/jobs/jobs.json')
    if not isinstance(rows, list) or len(rows) != m['recordCount']:
        raise ValueError('Incorrect record count')
    graph = Graph().parse(root/'data/jobs/jobs.ttl', format='turtle')
    subjects = set()
    for row in rows:
        if not isinstance(row.get('id'), str) or not row['id']:
            raise ValueError('Missing job identity')
        subject = URIRef('https://openknowledgegraphs.com/jobs/live/job/' + quote(row['id'], safe=''))
        if subject in subjects:
            raise ValueError('Duplicate job identity')
        subjects.add(subject)
        for field, pred in [('id', SCHEMA.identifier), ('title', SCHEMA.title), ('description', SCHEMA.description)]:
            if {str(v) for v in graph.objects(subject, pred)} != {row[field]}:
                raise ValueError('JSON/RDF source evidence mismatch: ' + field)
    if set(graph.subjects(RDF.type, SCHEMA.JobPosting)) != subjects:
        raise ValueError('JSON/RDF job membership mismatch')
    return m


def seal(runtime, destination, code, parent=None):
    """Copy only public collection artifacts. Raw payloads/state never travel."""
    runtime, destination = Path(runtime), Path(destination)
    sha(code)
    if parent is not None: sha(parent)
    if destination.exists(): raise ValueError('Destination must be new')
    destination.mkdir(parents=True)
    try:
        for name in ('jobs.json', 'jobs.ttl', 'identity-history.json'):
            source = runtime/name
            if source.is_symlink(): raise ValueError('Symlinked runtime input')
            target = destination/'data/jobs'/name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
        inp = read(runtime/'input-provenance.json')
        write(destination/'input-provenance.json', inp)
        summary = read(runtime/'nightly-run.json')
        health = [{'sourceKey': r['sourceKey'], 'status': r['status'], 'completeSourceSnapshot': r.get('completeSourceSnapshot')} for r in summary['sourceResults']]
        # Never export arbitrary error strings, endpoints, raw payloads or diagnostics.
        original_run = read(runtime/'run.json')
        refreshes = original_run['sourceRefreshes']
        write(destination/'data/jobs/run.json', {'schemaVersion': 1, 'sourceRefreshes': refreshes, 'sourceHealth': health,
            'runId': original_run['runId'], 'retrievedAt': original_run['retrievedAt']})
        hashes = {p: checksum(destination/p) for p in sorted(FILES)}
        m = {'schemaVersion': 3, 'dataset': 'jobs', 'stage': 'collected',
             'producerRepository': PRODUCER, 'code': code, 'parentCommit': parent,
             'createdAt': datetime.now(timezone.utc).isoformat(),
             'sourceRetrievedAt': max(refreshes.values(), key=timestamp),
             'files': hashes, 'effectiveDigest': digest(hashes),
             'recordCount': len(read(destination/'data/jobs/jobs.json')),
             'inputCatalog': {'commit': inp['producerCommit'], 'generationId': inp['generationId'],
                              'manifestSha256': hashes['input-provenance.json']}, 'sourceHealth': health}
        m['snapshotId'] = digest(m)
        write(destination/'snapshot.json', m)
        verify(destination)
        return m
    except BaseException:
        shutil.rmtree(destination)
        raise


def git(repo, *args, input=None):
    return subprocess.check_output(['git', *args], cwd=repo, input=input).decode().strip()


def fetch_snapshot(request, destination, previous=None):
    """Fetch a reviewed immutable pin from the sole allowlisted producer/ref.

    Notifications do not supply URLs. The pin must be in the branch history, so
    newer snapshots do not invalidate it, and must descend from previous, the
    last accepted snapshot. Pass previous=None if that one came from elsewhere,
    which skips the descent check. Duplicate selection is safe. No code from the
    producer is executed.
    """
    if request['producerRepository'] != PRODUCER or request['ref'] != REF:
        raise ValueError('Untrusted producer or ref')
    commit = sha(request['commit']); sha(request['code'])
    if Path(destination).exists(): raise ValueError('Destination must be new')
    with tempfile.TemporaryDirectory() as tmp:
        repo = Path(tmp)
        git(repo, 'init', '--bare', '-q')
        git(repo, 'fetch', '--quiet', '--no-tags', URL, REF)
        if subprocess.call(['git', 'merge-base', '--is-ancestor', commit, 'FETCH_HEAD'], cwd=repo):
            raise ValueError('Reviewed commit is not on the snapshot branch')
        if previous:
            sha(previous['commit'])
            if previous['producerRepository'] != PRODUCER:
                raise ValueError('Unexpected previous producer')
            if subprocess.call(['git', 'merge-base', '--is-ancestor', previous['commit'], commit], cwd=repo):
                raise ValueError('Out-of-order or rewritten jobs snapshot history')
        entries = subprocess.check_output(['git', 'ls-tree', '-rz', commit], cwd=repo)
        blobs = {}
        sizes = {}
        for entry in entries.split(b'\0'):
            if not entry: continue
            meta, name = entry.split(b'\t', 1)
            mode, kind, oid = meta.decode().split(); name = name.decode()
            if mode != '100644' or kind != 'blob' or name not in FILES | {'snapshot.json'}:
                raise ValueError('Unexpected snapshot Git object')
            sizes[name] = int(git(repo, 'cat-file', '-s', oid))
            blobs[name] = oid
        check_sizes(sizes)  # before any file is written; verify() below also warns
        stage = repo/'bundle'; stage.mkdir()
        for name, oid in blobs.items():
            p = stage/name; p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(subprocess.check_output(['git', 'cat-file', 'blob', oid], cwd=repo))
        manifest = verify(stage, request)
        parent = git(repo, 'rev-list', '--parents', '-n', '1', commit).split()[1:]
        if parent != ([manifest['parentCommit']] if manifest['parentCommit'] else []):
            raise ValueError('Manifest ancestry disagrees with Git')
        if previous and timestamp(manifest['createdAt']) < timestamp(previous['createdAt']):
            raise ValueError('Snapshot creation time regressed')
        shutil.copytree(stage, destination)
        return manifest


def store_snapshot(bundle):
    """Opt-in writer: publish only the verified bundle, with parent CAS protection."""
    bundle = Path(bundle).resolve()
    manifest = verify(bundle)
    with tempfile.TemporaryDirectory() as tmp:
        repo = Path(tmp)
        git(repo, 'init', '-q')
        git(repo, 'config', 'user.name', 'github-actions[bot]')
        git(repo, 'config', 'user.email', '41898282+github-actions[bot]@users.noreply.github.com')
        remote = git(repo, 'ls-remote', URL, REF)
        parent = remote.split()[0] if remote else None
        if parent != manifest['parentCommit']:
            raise ValueError('Producer head changed; re-pin state before collection')
        if parent:
            git(repo, 'fetch', '--quiet', '--no-tags', URL, REF)
            if git(repo, 'rev-parse', 'FETCH_HEAD') != parent:
                raise ValueError('Producer changed while pinning')
        for relative in FILES | {'snapshot.json'}:
            target = repo/relative; target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(bundle/relative, target)
        git(repo, 'add', '--', *sorted(FILES | {'snapshot.json'}))
        tree = git(repo, 'write-tree')
        commit = git(repo, 'commit-tree', tree, *(['-p', parent] if parent else []),
                     '-m', 'jobs snapshot ' + manifest['snapshotId'])
        # Fast-forward ancestry plus an exact lease protects both first-writer
        # creation and a race after the last read. Never delete/reset a snapshot.
        git(repo, 'push', '--force-with-lease=' + REF + ':' + (parent or ''), URL, commit + ':' + REF)
        return commit
