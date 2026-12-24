#!/usr/bin/env python3
"""Build or unpack the catalog inputs that the full test suite runs with.

    python tools/catalog_fixture.py build --okg-checkout PATH_TO_MAIN_CLONE
    python tools/catalog_fixture.py unpack NEW_DIRECTORY

``build`` exports the commit in tests/parity/MAIN_COMMIT as production does, and
keeps only what the collector and its tests read. ``unpack`` checks the hash and
writes a bundle for tools/prepare_workspace.py. Test inputs only: production uses
the whole export.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import sys
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tests" / "parity"), str(ROOT / "tools")]

from export_okg_inputs import export, verify  # noqa: E402
from workspace import PIN, PLACEHOLDERS  # noqa: E402

ARCHIVE = ROOT / "tests" / "fixtures" / "catalog-inputs.tar.gz"
RECEIPT = ROOT / "tests" / "fixtures" / "catalog-inputs.json"
CATALOGS = ("data/ontologies.json", "data/software.json")
FIELDS = ("aliases", "title", "wikidataId")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def trim(bundle: Path) -> dict:
    """Trim an exported bundle in place, and return its new manifest.

    Of the catalog's items, matching reads three fields. The placeholders are files
    that must be present with the right hash, but that nothing here opens otherwise.
    """

    for relative in CATALOGS:
        catalog = json.loads((bundle / relative).read_bytes())
        catalog["items"] = [{key: item[key] for key in FIELDS if key in item}
                            for item in catalog["items"]]
        (bundle / relative).write_text(json.dumps(
            catalog, ensure_ascii=False, indent=0) + "\n", encoding="utf-8")
    for relative in PLACEHOLDERS:
        (bundle / relative).write_text(
            "{}\n" if relative.endswith(".json") else "", encoding="utf-8")
    manifest = json.loads((bundle / "okg-input.json").read_bytes())
    manifest["trimmedForTestsFrom"] = manifest["files"]
    manifest["files"] = {
        relative: _sha256((bundle / relative).read_bytes()) for relative in manifest["files"]}
    (bundle / "okg-input.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return verify(bundle, expected_commit=PIN)


def build(checkout: Path) -> None:
    packed = io.BytesIO()
    with tempfile.TemporaryDirectory(prefix="okg-catalog-") as directory:
        bundle = Path(directory).resolve() / "inputs"
        export(checkout, PIN, bundle)
        manifest = trim(bundle)
        with tarfile.open(fileobj=packed, mode="w", format=tarfile.USTAR_FORMAT) as archive:
            for relative in sorted([*manifest["files"], "okg-input.json"]):
                data = (bundle / relative).read_bytes()
                member = tarfile.TarInfo(relative)
                member.size = len(data)
                archive.addfile(member, io.BytesIO(data))
    content = packed.getvalue()
    ARCHIVE.parent.mkdir(exist_ok=True)
    ARCHIVE.write_bytes(gzip.compress(content, 9, mtime=0))
    # The hash is of the tar file, because compressors may differ.
    RECEIPT.write_text(json.dumps({
        "producerCommit": PIN, "generationId": manifest["generationId"],
        "tarSha256": _sha256(content)}, indent=2) + "\n", encoding="utf-8")
    print(f"{ARCHIVE.relative_to(ROOT)}: {ARCHIVE.stat().st_size} bytes, tar {_sha256(content)}")


def unpack(destination: Path) -> None:
    receipt = json.loads(RECEIPT.read_text(encoding="utf-8"))
    if receipt["producerCommit"] != PIN:
        raise SystemExit("The catalog fixture and tests/parity/MAIN_COMMIT name different "
                         "commits; run: python tools/catalog_fixture.py build --okg-checkout PATH")
    content = gzip.decompress(ARCHIVE.read_bytes())
    if _sha256(content) != receipt["tarSha256"]:
        raise SystemExit(f"{ARCHIVE.name} does not have the hash in {RECEIPT.name}")
    destination.mkdir(parents=True)
    with tarfile.open(fileobj=io.BytesIO(content)) as archive:
        archive.extractall(destination, filter="data")
    verify(destination.resolve(), expected_commit=PIN)
    print(f"Unpacked the catalog of {PIN} in {destination}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("build").add_argument("--okg-checkout", type=Path, required=True)
    commands.add_parser("unpack").add_argument("destination", type=Path)
    options = parser.parse_args()
    if options.command == "build":
        build(options.okg_checkout)
    else:
        unpack(options.destination)


if __name__ == "__main__":
    main()
