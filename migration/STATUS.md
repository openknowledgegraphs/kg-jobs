# Migration status

Candidate only; production remains in OKG. See
https://github.com/openknowledgegraphs/open-knowledge-graphs/issues/670.

Prepared:
- Attributed source snapshot with generated outputs excluded.
- Jobs-only source configuration with original identifiers/budgets.
- Pinned, checksummed catalog input contract and producer-side exporter.
- Explicit verified page eligibility replacing local generated HTML checks.
- Isolated workspace preparation and a collection-only runner.
- Input-contract rejection tests and unchanged-adapter fixture verification.

Still required before production cutover:
- Finish adapting the monorepo-dependent review utilities; keep
  publisher-only operations in OKG. `rebuild_catalog_mentions.py`,
  `repair_job_provenance.py` and `task46_review_rebuild.py` are inherited utilities
  that reference root catalog code and are not standalone entry points.
- Integrate the opt-in snapshot/consumer contracts into production orchestration only
  after broader parity, review carryover and rollback verification.
- Expand parity tests to all supported source/failure/retirement scenarios.
- Reconcile any jobs changes made in OKG after the extraction baseline.
- Provision credentials and migrate reviewed last-good state and identity history.
- Test one-writer scheduling, duplicate/out-of-order notifications and rollback.
- Activate only after an explicitly controlled cutover and live verification.

No schedules, secrets, or deployment workflows are installed in this candidate. The
only workflow (`.github/workflows/tests.yml`) runs the offline tests below.

## Verified on December 12, 2026

- 10 input-contract tests passed (checksums, producer/schema/commit, eligible-page
  registry agreement, unexpected files and symlinks).
- 144 existing collector tests passed in the prepared standalone workspace:
  `test_first_party_sources`, `test_workday_transport`, `test_live_pipeline`,
  `test_live_normalization`, `test_reconciliation`, `test_emply_decoding`,
  `test_overnight_source_recovery`, and `test_rdf_homonym_context`.
- Frozen Himalayas replay at a fixed retrieval time matched the upstream
  collector's job JSON, run metadata, both production source registries, and
  RDF graph isomorphism.
- `first_party_sources.py` remains byte-identical to the baseline. All Python
  modules compile. No live source requests or Actions runs were performed.

These checks establish the first extraction boundary; they do not claim full
cross-repository delivery, full historical test-suite portability, or production
cutover is complete.

## Contract handoff candidate — December 13, 2026

Input schema 2 includes pinned shared vocabularies. Collection schema 3 and the
installable validator support sanitized source health, immutable Git delivery and
CAS writes. See [CONTRACTS.md](CONTRACTS.md) for ownership and compatibility.
31 offline input/output tests passed, including RDF page eligibility and local-Git
duplicate/stale/rewritten delivery. No production writer or trigger is enabled.

## State-transfer tooling

Local audit/transfer tooling and seven offline tests cover exact state copy,
rollback into a fresh runtime, mismatched runs/history/checksums, missing source
state, symlinks and overwrite rejection. See [CUTOVER.md](CUTOVER.md). This does
not enable production workflows or claim a scheduler/publication rollback test.

## Full collector suite — December 22, 2026

All of `jobs/tests` now runs in the prepared standalone workspace, and the
`Tests` workflow is set to run all of it. A local run of the workflow's steps on
Python 3.11 gave 508 passed and 15 skipped. The skipped tests read the private
audit bundle, which is not committed here or in OKG.

Tests of the OKG publisher, site and refresh workflow stay in OKG. The checks on
the text of the refresh workflows need to move here with those workflows.

## Collector parity — December 23, 2026

`tests/test_collector_parity.py` runs this collector offline through six made-up
nights, and one more through the production command with real worker processes, and
compares it with a recording of main's collector at the commit in
`tests/parity/MAIN_COMMIT`. No differences were found. The test covers every
production source: all first-party adapter types and the five production aggregators,
with failed and partial fetches, a crashed worker, retired and retained jobs,
first-seen dates, identity history, lost state, request budgets and promotion. The
README lists what is compared and what is not.

It does not run:

- most checks that reject bad input. The first-party adapters and their shared code
  raise errors in 424 places. The six nights reach 23 of them, and with the full suite
  76. Not reached, for example: a posting on an unapproved host, a SelectMinds
  search that does not match its filter, and a snapshot that fails SHACL validation;
- the limit on a worker's running time;
- the Remotive adapter, which is not in production;
- reviewed employer and requisition corrections, and the unlisted-job guard for
  Rippling;
- main's `restore_source_state.py`, which only audits restored state and is not in
  this repository, and the steps after promotion;
- the way main decides which catalog pages exist when it exports them.

From today's sources, no aggregator advert can share a requisition with the employer's
own advert, so night 4 adds one to a saved row to test that merge. Where the made-up
listing and job page agree, as for some titles and places, the test cannot tell which
one the collector used. It says nothing about how real sites behave today.

## Saved source state — December 23, 2026

The nightly run now stops before any request when a source with a refresh record has no
valid saved file, or when the state names an unregistered source. Before, the first case
published without that source's jobs unless they were fetched again that night, and the
second dropped the jobs silently. Removing a source needs an entry in `RETIRED_SOURCES`.

Main's collector does neither, so this is the one intended difference from it. Main's
workflow does stop earlier when a source's file is missing and cannot be restored
(`restore_source_state.py`). Still
missing: detecting that the whole state is gone, comparing the files with the published
snapshot, and an explicit entry for a new source's first run. They need the state bundle
that kg-jobs does not make yet.

## Adapter split — December 23, 2026

The record parsers from `first_party_sources.py` now live in
`jobs/scripts/first_party_adapters/`, one module per platform, with every
definition unchanged. `first_party_sources.py` keeps the source loader,
dispatchers and fetch functions, and still exports every moved name.
