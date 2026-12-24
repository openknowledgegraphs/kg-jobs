"""Build the small workspace both collectors run in.

The main and kg-jobs collectors get the same inputs: a trimmed catalog bundle
and one frozen ``sources.ttl``, both committed under ``inputs/``. Everything
else in the workspace (scripts, vocabularies, curation) comes from the code
being compared.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
INPUTS = HERE / "inputs"
PIN = (HERE / "MAIN_COMMIT").read_text(encoding="utf-8").split()[0]  # notes may follow

# Catalog entries the made-up postings can mention. The mention policy's own
# targets are added when the bundle is trimmed.
CATALOG_TITLES = frozenset({
    "Apache Jena", "Neo4j", "PROV", "Protégé", "RDF Schema", "RDFLib",
    "Resource Description Framework", "SHACL", "SPARQL", "Web Ontology Language",
})
# In the catalog, but without a page of its own, so no job may link to it. Main sees
# that no page was built; kg-jobs sees that the bundle does not list it as eligible.
NO_PAGE = "Protégé"
# Required by the input contract but not read by a nightly run.
PLACEHOLDERS = (
    "data/tag-vocabularies.json", "vocabularies/categories.ttl",
    "vocabularies/activities.ttl", "vocabularies/software-types.ttl",
    "vocabularies/supplementary-entities.ttl", "vocabularies/tools-resources.ttl",
)


def trim_inputs(okg: Path, collector: Path, destination: Path) -> None:
    """Write the trimmed bundle from an exported main tree."""

    data = okg / "data"
    policy = json.loads(
        (okg / "jobs" / "catalog-mention-policy.json").read_text(encoding="utf-8")
    )
    wanted = {
        target["qid"]
        for section in policy.values() if isinstance(section, dict)
        for target in section.values() if isinstance(target, dict) and "qid" in target
    }
    pages = json.loads((data / "page_qids.json").read_text(encoding="utf-8"))
    bundle: dict[str, object] = {}
    kept: dict[str, dict] = {"resource": {}, "software": {}}
    for name, kind in (("ontologies", "resource"), ("software", "software")):
        catalog = json.loads((data / f"{name}.json").read_text(encoding="utf-8"))
        items = [
            {key: item[key] for key in ("aliases", "title", "wikidataId") if key in item}
            for item in catalog["items"]
            if item.get("title") in CATALOG_TITLES or _qid(item) in wanted
        ]
        bundle[f"data/{name}.json"] = {
            "generatedAt": catalog["generatedAt"],
            "items": sorted(items, key=lambda item: item["wikidataId"]),
        }
        kept[kind] = {
            _qid(item): pages[kind][_qid(item)]
            for item in items if _qid(item) in pages[kind]
        }
    without_page = next(_qid(item) for item in bundle["data/software.json"]["items"]
                        if item["title"] == NO_PAGE)
    assert without_page in kept["software"], f"{NO_PAGE} has no page address in the catalog"
    bundle["data/page_qids.json"] = kept
    bundle["data/eligible-pages.json"] = {
        kind: {qid: slug for qid, slug in slugs.items() if qid != without_page}
        for kind, slugs in kept.items()}
    if destination.exists():
        shutil.rmtree(destination)
    for relative, value in bundle.items():
        _write(destination / relative, json.dumps(
            value, ensure_ascii=False, indent=1, sort_keys=True) + "\n")
    for relative in PLACEHOLDERS:
        _write(destination / relative, "{}\n" if relative.endswith(".json") else "")
    for relative in ("ontology.ttl", "organizations.ttl", "data/organizations.json"):
        _write(destination / relative, (okg / relative).read_text(encoding="utf-8"))
    _write(destination / "sources.ttl",
           (collector / "sources.ttl").read_text(encoding="utf-8"))


def _qid(item: dict) -> str:
    return str(item.get("wikidataId") or "").rsplit("/", 1)[-1]


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def input_files() -> list[str]:
    return sorted(
        path.relative_to(INPUTS).as_posix()
        for path in INPUTS.rglob("*") if path.is_file()
    )


def fingerprint() -> str:
    """Hash everything that defines the comparison except the code compared."""

    digest = hashlib.sha256()
    paths = [INPUTS / name for name in input_files()]
    paths += [HERE / name for name in (
        "MAIN_COMMIT", "entry/sitecustomize.py", "entry_night.py", "responses.py", "runner.py",
        "scenario.py", "transport.py", "workspace.py",
    )]
    for path in paths:
        digest.update(path.relative_to(HERE).as_posix().encode() + b"\0")
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def build(jobs: Path, destination: Path) -> Path:
    """Combine one collector's ``jobs/`` directory with the shared inputs."""

    shutil.copytree(jobs, destination / "jobs", ignore=shutil.ignore_patterns(
        "__pycache__", ".pytest_cache", "runtime", "tests"))
    for name in input_files():
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(INPUTS / name, target)
    files = {
        name: hashlib.sha256((INPUTS / name).read_bytes()).hexdigest()
        for name in input_files() if name != "sources.ttl"
    }
    _write(destination / "okg-input.json", json.dumps({
        "schemaVersion": "2",
        "producerRepository": "openknowledgegraphs/open-knowledge-graphs",
        "producerCommit": PIN,
        "generationId": "collector-parity",
        "files": files,
    }, indent=1, sort_keys=True))
    # Main decides page eligibility from built pages, kg-jobs from the bundle.
    pages = json.loads((INPUTS / "data/eligible-pages.json").read_text(encoding="utf-8"))
    for kind, slugs in pages.items():
        for slug in slugs.values():
            _write(destination / "site" / kind / slug / "index.html", "")
    return destination


def run(workspace: Path, scratch: Path, hash_seed: str = "0", wrapper: Path | None = None) -> dict:
    """Run the collector in ``workspace`` through every night, in its own process."""

    scratch.mkdir(parents=True)
    result = scratch / "result.json"
    environment = {name: os.environ[name] for name in ("PATH", "HOME", "LANG", "TMPDIR")
                   if name in os.environ}
    done = subprocess.run(
        [sys.executable, str(HERE / "runner.py"), str(workspace), str(scratch / "run"),
         str(result), *([str(wrapper)] if wrapper else [])],
        # The runner replaces the network. If that ever failed, this proxy refuses.
        env={**environment, **dict.fromkeys(
            ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"), "http://127.0.0.1:1"),
             "PYTHONHASHSEED": hash_seed, "PYTHONDONTWRITEBYTECODE": "1"},
        capture_output=True, text=True, timeout=1200, check=False,
    )
    if done.returncode:
        raise RuntimeError(f"the collector run stopped:\n{done.stderr[-3000:]}")
    return json.loads(result.read_text(encoding="utf-8"))
