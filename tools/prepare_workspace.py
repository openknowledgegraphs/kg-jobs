#!/usr/bin/env python3
"""Materialize a collector-only workspace from code and verified catalog inputs."""
import argparse
import shutil
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'jobs/scripts'))
from catalog_inputs import FILES, verify


def prepare(inputs: Path, destination: Path, expected_commit: str):
    manifest = verify(inputs, expected_commit=expected_commit)
    if destination.exists():
        raise ValueError('Workspace must be new; previous runtime state must be migrated explicitly')
    destination.mkdir(parents=True)
    try:
        shutil.copytree(ROOT / 'jobs', destination / 'jobs', ignore=shutil.ignore_patterns('__pycache__', '.pytest_cache', 'runtime'))
        shutil.copy2(ROOT / 'sources.ttl', destination / 'sources.ttl')
        for relative in sorted(FILES | {'okg-input.json'}):
            target=destination/relative;target.parent.mkdir(parents=True,exist_ok=True)
            shutil.copy2(inputs/relative,target)
        verify(destination, expected_commit=expected_commit)
    except BaseException:
        shutil.rmtree(destination)
        raise
    return manifest

if __name__ == '__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--inputs',type=Path,required=True);p.add_argument('--destination',type=Path,required=True);p.add_argument('--expected-commit',required=True);a=p.parse_args()
    print(prepare(a.inputs,a.destination,a.expected_commit)['generationId'])
