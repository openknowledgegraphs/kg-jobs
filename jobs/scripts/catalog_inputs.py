"""Verify an explicit OKG input bundle; no network access or source checkout."""
from __future__ import annotations
import hashlib
import json
import re
from pathlib import Path

PRODUCER = 'openknowledgegraphs/open-knowledge-graphs'
FILES = frozenset({'ontology.ttl', 'organizations.ttl', 'data/organizations.json',
    'data/ontologies.json', 'data/software.json', 'data/page_qids.json',
    'data/eligible-pages.json', 'data/tag-vocabularies.json',
    'vocabularies/categories.ttl', 'vocabularies/activities.ttl',
    'vocabularies/software-types.ttl', 'vocabularies/supplementary-entities.ttl',
    'vocabularies/tools-resources.ttl'})

class CatalogInputError(ValueError):
    pass


def verify(root: Path, *, expected_commit: str | None = None) -> dict:
    root = Path(root).resolve()
    try:
        manifest = json.loads((root / 'okg-input.json').read_text())
        if manifest.get('schemaVersion') != '2' or manifest.get('producerRepository') != PRODUCER:
            raise CatalogInputError('Unsupported input contract or producer')
        commit = manifest.get('producerCommit', '')
        if not isinstance(commit, str) or not re.fullmatch(r'[0-9a-f]{40}', commit):
            raise CatalogInputError('Input commit must be an immutable SHA')
        if expected_commit is not None and commit != expected_commit:
            raise CatalogInputError('Unexpected input commit')
        if not isinstance(manifest.get('generationId'), str) or not manifest['generationId']:
            raise CatalogInputError('Missing catalog generation')
        hashes = manifest.get('files', {})
        if set(hashes) != FILES:
            raise CatalogInputError('Missing or unexpected input files')
        for relative, expected in hashes.items():
            path = root / relative
            if path.resolve() != root / relative or not path.is_file():
                raise CatalogInputError('Input file missing or symlinked: ' + relative)
            if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
                raise CatalogInputError('Input checksum mismatch: ' + relative)
        pages = json.loads((root / 'data/eligible-pages.json').read_text())
        mapping = json.loads((root / 'data/page_qids.json').read_text())
        if set(pages) != {'resource', 'software'}:
            raise CatalogInputError('Invalid page eligibility datasets')
        for kind in pages:
            if not isinstance(pages[kind], dict):
                raise CatalogInputError('Invalid page eligibility mapping')
            for qid, slug in pages[kind].items():
                if not re.fullmatch(r'Q[1-9][0-9]*', qid) or not isinstance(slug, str) or not re.fullmatch(r'[a-z0-9][a-z0-9-]*', slug):
                    raise CatalogInputError('Invalid eligible page identity')
                if mapping.get(kind, {}).get(qid) != slug:
                    raise CatalogInputError('Eligibility disagrees with canonical page registry')
        return manifest
    except (OSError, json.JSONDecodeError, TypeError, AttributeError) as exc:
        raise CatalogInputError('Invalid or incomplete OKG input bundle') from exc


def eligible_pages(root: Path) -> dict:
    verify(root)
    return json.loads((Path(root) / 'data/eligible-pages.json').read_text())
