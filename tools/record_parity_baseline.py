#!/usr/bin/env python3
"""Record what the main repository's collector does with the parity test's inputs.

Usage: python tools/record_parity_baseline.py --okg-checkout PATH_TO_CLONE

The commit is the one in tests/parity/MAIN_COMMIT. It is read from the clone with
``git archive``; the clone is not changed. Nothing is requested from any site.
"""
from __future__ import annotations

import argparse
import io
import json
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests" / "parity"))

import baseline  # noqa: E402
import workspace  # noqa: E402

EXPORTED = (
    "jobs", "ontology.ttl", "organizations.ttl", "data/ontologies.json",
    "data/organizations.json", "data/page_qids.json", "data/software.json",
)


def record(checkout: Path, scratch: Path) -> dict:
    archive = subprocess.check_output(
        ["git", "-C", str(checkout), "archive", workspace.PIN, *EXPORTED])
    main = scratch / "main"
    with tarfile.open(fileobj=io.BytesIO(archive)) as bundle:
        bundle.extractall(main, filter="data")
    workspace.trim_inputs(main, ROOT, workspace.INPUTS)
    built = workspace.build(main / "jobs", scratch / "workspace")
    print("Running the main collector twice; this takes a few minutes.", flush=True)
    result, again = (workspace.run(built, scratch / f"run-{seed}", seed) for seed in "01")
    if result["problems"]:
        raise SystemExit("Not recorded; the scenario has gaps:\n" + "\n".join(result["problems"]))
    unstable = baseline.unexpected(baseline.compare(result, again), [])
    if unstable:
        raise SystemExit("Not recorded; two runs differ:\n" + "\n".join(unstable[:40]))
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--okg-checkout", type=Path, required=True,
                        help="clone of the main repository that has the pinned commit")
    options = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="okg-parity-") as directory:
        result = record(options.okg_checkout, Path(directory).resolve())
    stored = {"commit": workspace.PIN, "fingerprint": workspace.fingerprint(),
              **baseline.pack(result)}
    restored = baseline.unpack(json.loads(baseline.dump(stored)))
    if not all(baseline.same(restored[key], value) for key, value in result.items()):
        raise SystemExit("Not recorded; the baseline does not unpack to what was run")
    if baseline.BASELINE.exists():
        old = baseline.unpack(json.loads(baseline.BASELINE.read_text(encoding="utf-8")))
        changed = baseline.unexpected(baseline.compare(old, result), [])
        print(f"{len(changed)} differences from the previous baseline")
        print("\n".join(changed[:40]))
    baseline.BASELINE.write_text(baseline.dump(stored), encoding="utf-8")
    print(f"Recorded {workspace.PIN[:12]} in {baseline.BASELINE.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
