# Jobs/catalog contracts (migration candidate)

Production collection and publication remain in OKG. These tools are opt-in;
merging them does not enable a scheduler, live collection or deployment.

## Vocabulary ownership

The job tagging vocabulary is the union of OKG-owned shared concepts and
jobs-owned extensions. OKG owns categories, activities, software types, catalog
resource/software identities, supplementary entities and canonical page eligibility.
Jobs owns roles, seniority and additional job-specific concepts and matching policy.
A shared concept retains its OKG identity; jobs must not mint another identity just
because it is used on a job. Category membership is not itself a resource page.

Input schema **2** pins `data/tag-vocabularies.json` and the shared vocabulary TTL
files alongside resource/software records, organizations and verified page eligibility.
All artifacts come from one immutable OKG commit and are checked against its catalog
manifest. The receiver verifies every checksum before preparing its workspace.
Schema 1 bundles must be re-exported, not silently supplemented from moving main.

The inherited `jobs/vocabularies/kg-jobs.ttl` still controls qualification and its
weighted matching rules. Those legacy skill IRIs are not a second authority for
public shared tags. Preserve their existing IRIs for compatibility. Expanding the
shared catalog must not implicitly change qualification scores. OKG's existing
publication-time classification stage remains the sole shared-tag projection engine,
including corrections, source-bound evidence and stale-review checks. Consolidating
legacy matching terms into explicit shared-identity mappings remains a later migration
step; this change does not claim every legacy term has been remapped.

RDF links use the pinned Q54872 catalog identity and verified canonical page;
a catalog item without an eligible page never acquires a fabricated link.
The input-contract fixture exercises both cases without a generated site tree.

## Collection snapshot schema 3

This extends the existing dataset manifest shape for an explicitly `collected`
stage. It is not accepted directly as a publication-ready schema 2 snapshot.
`kg_jobs_contract` is the shared installable validator and immutable-delivery client.

Public artifact allowlist:
- `data/jobs/jobs.json` and `data/jobs/jobs.ttl`: normalized records/source evidence.
- `data/jobs/identity-history.json`: stable identities and first-seen history.
- `data/jobs/run.json`: sanitized run identity, per-source freshness and health.
- `input-provenance.json`: the exact pinned OKG input receipt.
- `snapshot.json`: schema/stage, code SHA, parent commit, checksums, record count,
  input generation and receipt hash, honest source freshness and health summary.

Raw responses, operational caches, credentials, arbitrary error strings and private
review material are excluded. Retained source records keep their original timestamps;
sealing a new bundle does not make an outage fresh. The collector still owns source
completeness and retirement logic; the contract verifies metadata, not source truth.

Example (all revisions must be full immutable SHAs):

```sh
python -m kg_jobs_contract seal --runtime /path/to/runtime --destination /tmp/jobs-bundle --code CODE_SHA --parent PREVIOUS_SNAPSHOT_SHA
python -m kg_jobs_contract verify /tmp/jobs-bundle
# Explicit writer operation, not invoked by CI or the collection runner:
python -m kg_jobs_contract store /tmp/jobs-bundle
```

Omit `--parent` only for first creation. Storage uses compare-and-swap against
`openknowledgegraphs/kg-jobs`, `refs/heads/dataset-snapshots/jobs`. A competing writer
fails rather than overwriting another snapshot. Consumers accept only that repository
and ref, pin the exact commit/code/snapshot/input identities and verify Git ancestry.
A pinned commit stays usable after newer snapshots are stored, if it is in the branch
history and descends from the last accepted one. Commits outside that history,
including after a rewrite, and commits older than the last accepted one are refused.
When the last accepted snapshot did not come from this branch, the consumer passes no
previous commit and only the history check applies. Duplicate selection is safe.
Artifact sizes and paths are bounded; producer code is never executed during
consumption. One file may be at most 95 MiB, because GitHub rejects files over 100 MiB,
and all files together at most 384 MiB. From 80 MiB a file gives a warning on stderr,
which does not fail the command or change its JSON output.

The reviewable request JSON contains `producerRepository`, `ref`, `commit`, `code`,
`snapshotId` and `inputCatalog` (commit, generationId, manifestSha256). It is a trusted
selection, not an unauthenticated webhook payload. Cross-repository trigger
authentication is deliberately not enabled in this tranche.

## OKG consumer

The paired OKG tool accepts a reviewed request into a disposable prepared staging
root with current pinned datasets and OKG classification state. It validates before
copying records, preserves previous classification context, reapplies current OKG
projections, then creates a normal validated schema 2 jobs snapshot for assembly.
Resource/software selections are untouched. External code/input provenance travels
with the selected jobs dataset. Any projection failure discards the staging root.

Before production: reconcile upstream collector changes, prove broader saved-response
parity and review carryover, migrate last-good operational state securely, exercise
rollback and one-writer scheduling, then perform an explicitly controlled cutover.
