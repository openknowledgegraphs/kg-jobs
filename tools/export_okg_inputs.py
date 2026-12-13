#!/usr/bin/env python3
"""Export catalog inputs from one immutable OKG commit (migration/export side only)."""
import argparse
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'jobs/scripts'))
from catalog_inputs import FILES, PRODUCER, verify


def export(source: Path, commit: str, destination: Path):
    if not re.fullmatch(r'[0-9a-f]{40}', commit):
        raise ValueError('Pass a full immutable commit SHA')
    if destination.exists():
        raise ValueError('Destination must be new')
    def git(*args):
        return subprocess.check_output(['git', '-C', str(source), *args])
    if git('rev-parse', commit + '^{commit}').decode().strip() != commit:
        raise ValueError('Commit identity mismatch')
    def read(path):return git('show', commit + ':' + path)
    manifest = json.loads(read('data/manifest.json'))
    expected = {x['path']: x['sha256'] for x in manifest['artifacts']}
    contents = {}
    for name in sorted(FILES - {'data/eligible-pages.json'}):
        contents[name] = read(name)
        if hashlib.sha256(contents[name]).hexdigest() != expected.get(name):
            raise ValueError('Source catalog manifest does not verify ' + name)
    paths = set(git('ls-tree', '-r', '--name-only', commit, 'site/resource', 'site/software').decode().splitlines())
    mapping = json.loads(contents['data/page_qids.json'])
    eligible = {kind: {q: slug for q, slug in mapping[kind].items()
        if isinstance(slug, str) and f'site/{kind}/{slug.strip("/")}/index.html' in paths}
        for kind in ('resource', 'software')}
    contents['data/eligible-pages.json'] = (json.dumps(eligible, indent=2, sort_keys=True) + '\n').encode()
    for name, data in contents.items():
        path = destination / name;path.parent.mkdir(parents=True, exist_ok=True);path.write_bytes(data)
    receipt = {'schemaVersion': '2', 'producerRepository': PRODUCER, 'producerCommit': commit,
        'generationId': manifest['generationId'],
        'sourceManifestSha256': hashlib.sha256(read('data/manifest.json')).hexdigest(),
        'files': {name: hashlib.sha256(data).hexdigest() for name, data in sorted(contents.items())}}
    (destination / 'okg-input.json').write_text(json.dumps(receipt, indent=2) + '\n')
    verify(destination, expected_commit=commit)
    return receipt

if __name__ == '__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--source',type=Path,required=True);p.add_argument('--commit',required=True);p.add_argument('--destination',type=Path,required=True);a=p.parse_args()
    r=export(a.source,a.commit,a.destination);print(json.dumps({'generation':r['generationId'],'commit':r['producerCommit']}))
