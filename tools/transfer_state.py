#!/usr/bin/env python3
"""Audit and copy local migration state; never upload state or change a writer.

Diagnostics contain operational source evidence and must remain outside Git.
A transfer fails closed when last-good source state is missing.
"""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"jobs/scripts"))
from source_state import expected_sources, RECOVERY_MARKERS

CORE = ('jobs.json', 'jobs.ttl', 'run.json', 'identity-history.json')


def read(path):
    return json.loads(path.read_text())


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def regular(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f'Expected regular file: {path.name}')


def inspect(snapshot, diagnostics):
    snapshot, diagnostics = Path(snapshot), Path(diagnostics)
    manifest = read(snapshot/'snapshot.json')
    if manifest.get('schemaVersion') != 2 or manifest.get('dataset') != 'jobs':
        raise ValueError('Expected OKG schema 2 jobs snapshot')
    files = {}
    for name in CORE:
        relative = 'data/jobs/'+name
        path = snapshot/relative
        regular(path)
        if digest(path) != manifest['files'].get(relative):
            raise ValueError(f'Snapshot checksum mismatch: {name}')
        files[name] = path
    regular(diagnostics/'run.json')
    if digest(diagnostics/'run.json') != digest(files['run.json']):
        raise ValueError('Diagnostics and snapshot are from different runs')
    regular(diagnostics/'jobs.json')
    # Publisher enrichment can change JSON/RDF bytes, but not job identity/history.
    def identities(rows):
        result = {row['id']: row.get('firstSeenAt') for row in rows}
        if len(result) != len(rows):
            raise ValueError('Duplicate job identities')
        return result
    records = read(files['jobs.json'])
    if identities(records) != identities(read(diagnostics/'jobs.json')):
        raise ValueError('Diagnostics job identities/history differ from snapshot')
    source_keys = set()
    for directory in ('sources', 'raw'):
        folder = diagnostics/directory
        if folder.is_symlink():
            raise ValueError('Symlink state directory')
        for path in sorted(folder.glob('*.json')):
            regular(path)
            payload = read(path)
            if directory == 'sources':
                if not isinstance(payload, list) or any(not isinstance(r, dict) or not r.get('id') for r in payload):
                    raise ValueError(f'Invalid source snapshot: {path.name}')
                source_keys.add(path.stem)
            files[directory+'/'+path.name] = path
    history = read(files['run.json']).get('sourceRefreshes', {})
    missing = sorted(expected_sources(history) - source_keys)
    return files, {'schemaVersion': 1, 'snapshotId': manifest['snapshotId'],
                   'recordCount': len(records), 'sourceSnapshotCount': len(source_keys),
                   'recognizedRecoveryMarkers': {k: v for k, v in history.items() if RECOVERY_MARKERS.get(k) == v},
                   'missingSourceSnapshots': missing, 'ready': not missing,
                   'files': {name: digest(path) for name, path in files.items()}}


def transfer(snapshot, diagnostics, destination):
    files, report = inspect(snapshot, diagnostics)
    if not report['ready']:
        raise ValueError('Missing last-good source snapshots: '+', '.join(report['missingSourceSnapshots']))
    destination = Path(destination)
    if destination.exists():
        raise ValueError('Destination must be new; do not overwrite a writer runtime')
    destination.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix='.state-transfer-', dir=destination.parent))
    try:
        for name, source in files.items():
            target = stage/name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
            target.chmod(0o600)
            if digest(target) != report['files'][name]:
                raise ValueError('State changed during transfer')
        (stage/'transfer-receipt.json').write_text(json.dumps(report, indent=2)+'\n')
        stage.rename(destination)
    finally:
        if stage.exists():
            shutil.rmtree(stage)
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--snapshot', type=Path, required=True)
    parser.add_argument('--diagnostics', type=Path, required=True)
    parser.add_argument('--destination', type=Path)
    args = parser.parse_args()
    result = (transfer(args.snapshot, args.diagnostics, args.destination) if args.destination
              else inspect(args.snapshot, args.diagnostics)[1])
    print(json.dumps(result, indent=2))
