#!/usr/bin/env python3
"""Run only collection in a prepared workspace. No upload or OKG deployment."""
import argparse
import json
import subprocess
import sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'jobs/scripts'))
from catalog_inputs import verify

if __name__ == '__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--workspace',type=Path,required=True);p.add_argument('--expected-commit',required=True);p.add_argument('--live',action='store_true');p.add_argument('--source',default='all');p.add_argument('--force-refresh',action='store_true');a=p.parse_args()
    if not a.live:p.error('Network access requires explicit --live')
    workspace=a.workspace.resolve();manifest=verify(workspace,expected_commit=a.expected_commit)
    # Keep original cadence, worker isolation, retention, validation and budgets.
    cmd=[sys.executable,str(workspace/'jobs/scripts/task42_nightly.py'),'--live','--source',a.source]
    if a.force_refresh:cmd.append('--force-refresh')
    result=subprocess.run(cmd,cwd=workspace/'jobs')
    if result.returncode:sys.exit(result.returncode)
    runtime=workspace/'jobs/runtime';runtime.mkdir(exist_ok=True)
    (runtime/'input-provenance.json').write_text(json.dumps(manifest,indent=2)+'\n')
    print('Collection complete locally; no snapshot upload or publication requested.')
