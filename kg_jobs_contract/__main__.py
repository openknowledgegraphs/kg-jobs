import argparse
import json
from pathlib import Path
from . import seal, store_snapshot, verify

p = argparse.ArgumentParser(description='Explicit KG Jobs collection snapshot handoff')
sub = p.add_subparsers(dest='command', required=True)
s = sub.add_parser('seal')
s.add_argument('--runtime', type=Path, required=True)
s.add_argument('--destination', type=Path, required=True)
s.add_argument('--code', required=True)
s.add_argument('--parent')
v = sub.add_parser('verify'); v.add_argument('bundle', type=Path)
u = sub.add_parser('store'); u.add_argument('bundle', type=Path)
a = p.parse_args()
if a.command == 'seal': result = seal(a.runtime, a.destination, a.code, a.parent)
elif a.command == 'verify': result = verify(a.bundle)
else: result = {'commit': store_snapshot(a.bundle)}
print(json.dumps(result, indent=2))
