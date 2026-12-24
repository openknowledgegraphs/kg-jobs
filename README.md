# KG Jobs collection

Migration candidate for the Open Knowledge Graphs jobs collector. Tracks
[OKG issue #670](https://github.com/openknowledgegraphs/open-knowledge-graphs/issues/670).

**Not the production collector yet.** The only workflow runs offline tests; no
schedules or credentials are installed, and this repository does not upload snapshots or deploy OKG. The
existing collector in OKG remains authoritative until the controlled cutover.
Job pages and integrated catalog publication will remain on openknowledgegraphs.com.

## Boundary

- Owns jobs adapters, source configuration, deterministic job qualification,
  reconciliation, identity rules, budgets, and source diagnostics.
- Consumes an immutable OKG catalog input bundle: catalog identities, verified
  page eligibility, organization registry, and schemas.
- Keeps shared publication-time classification and catalog deployment in OKG.
  No copy of the root shared classification engine is maintained here.
- Produces the existing local JSON/RDF runtime outputs. External snapshot
  delivery and the OKG consumer integration are the next migration stage.

The `jobs/` layout and adapters are intentionally retained. The employer adapters
are split into one module per platform in `jobs/scripts/first_party_adapters/`. Some inherited
review and site-generation utilities still assume the old monorepo and are
not part of the supported collector entry point. See [migration status](migration/STATUS.md).

## Local preparation

Python 3.12 or later and dependencies from `jobs/requirements.txt` are required.
No network requests occur in input verification or workspace preparation.

An exporter runs on the **OKG producer side** against one immutable Git commit:

```sh
python tools/export_okg_inputs.py --source /path/to/OKG \
  --commit FULL_40_CHARACTER_COMMIT --destination /tmp/okg-inputs
```

It checks the required files against that commit's catalog manifest and exports
only page identities whose HTML files exist in the same commit. The receiving
collector never needs the source checkout or those HTML files.

Prepare a fresh isolated workspace from a trusted bundle:

```sh
python tools/prepare_workspace.py --inputs /tmp/okg-inputs \
  --expected-commit FULL_40_CHARACTER_COMMIT --destination /tmp/kg-jobs-workspace
```

This creates a compatibility layout containing only jobs code/configuration and
verified data/schema inputs. It preserves the existing collectors' internal
relative paths without bringing over OKG scripts, a site tree, or deployment code.
Input hashes and the expected commit are checked again after copying. Hashes
provide integrity, not producer authentication: receive bundles only from the
trusted OKG producer pinned to the expected immutable commit. Transport trust
and cross-repository notification rules must be implemented before cutover.

The explicit live entry point, **only when a live refresh is authorized**, is:

```sh
python tools/run_collector.py --workspace /tmp/kg-jobs-workspace \
  --expected-commit FULL_40_CHARACTER_COMMIT --live --source SOURCE_IDENTIFIER
```

The wrapper verifies inputs before starting the bounded collector, preserves its
cadence/retention behavior, and writes input provenance beside local runtime
outputs. It never promotes or publishes those outputs. New workspaces do not
inherit previous runtime automatically: migrate reviewed last-good source state
and identity history explicitly before any production use.

The nightly run checks the saved source state before it requests anything. It stops,
names the sources and changes nothing when:

- a source was refreshed before but its file in `sources/` is missing or invalid.
  Restore the saved state;
- the state names a source that is not registered. If it was removed on purpose, add
  it to `RETIRED_SOURCES` in `jobs/scripts/source_state.py` with the date and the
  reason. The next run that refreshes any source then drops its jobs, its saved state and
  every mention of it in other jobs and in the job history.
  Until then, a single-source live run stops on that saved state. If the source is in
  `TASK42_SOURCE_KEYS` (`jobs/scripts/task42_source_audit.py`), take it out there too
  and lower the counts that go with it, or the nightly run stops.

A runtime without any refresh record passes, because it looks like a first run. So
losing the whole state is not detected here.

### Run a saved night again, offline

To see what a code change does to real responses, without asking any source:

```sh
python tools/replay_night.py --workspace /tmp/kg-jobs-workspace \
  --expected-commit FULL_40_CHARACTER_COMMIT \
  --before /path/to/runtime-before --night /path/to/runtime-after --output /tmp/replayed
```

`--before` is a copy of `jobs/runtime` as that night started, `--night` a copy as it
ended. Each source that night refreshed gets its saved response again; the others fail or
wait as they did. The clock is that night's. The report lists what came out differently in
the jobs, the history, the files in `sources/` and what the night reported about each
source, apart from timings and request diagnostics. With the same code and catalog, that is nothing.

Take care to give the right `--before`: a saved night does not say which state it started
from. The tool stops if the night tried other sources than that state calls for, but it
cannot notice every wrong state. When in doubt, replay with the unchanged code first.
It also stops if a source's saved file is missing from `--before`, as the nightly run would.

The network is refused in the process, and no keys are needed. The output has no
`input-provenance.json`, so it cannot be sealed as a snapshot as it is. The saved careers
check is copied, not run again. The replay starts from the saved response, so it does not cover how a response is
requested. A source that failed that night has no saved response, so a fix for it
does not show.

## Tests

```sh
python -m pytest -q tests/test_catalog_inputs.py
```

The `Tests` workflow runs on pushes and pull requests with no secrets and no
network access to job sources. It runs the input-contract tests and the parity
test, prepares a workspace from a committed catalog, and runs all of `jobs/tests`
there. Its last step checks that the pinned main commit is public.

That catalog, `tests/fixtures/catalog-inputs.tar.gz`, comes from the commit in
`tests/parity/MAIN_COMMIT` and holds only what the collector and its tests read: of
each catalog item its title, aliases and Wikidata ID, and empty files in place of the
tag and category vocabularies, which must be present but are not read.
`catalog-inputs.json` beside it holds the commit and the hash. To run the full suite
as CI does, or to rebuild the catalog:

```sh
python tools/catalog_fixture.py unpack /tmp/inputs
python tools/catalog_fixture.py build --okg-checkout PATH_TO_MAIN_CLONE
```

Collector fixture tests run inside the prepared workspace. Fixtures inject
responses; they do not require credentials or scrape employers. Tests that read
the private audit bundle are skipped. The migration status lists what the suite
covers and the parity result; passing it does not claim migration complete.

### Collector parity

`tests/test_collector_parity.py` checks that this collector does what the main
repository's collector does. It runs the real nightly refresh offline through six
made-up nights (`tests/parity/scenario.py`), with invented responses shaped like
each adapter's real format. One more night runs through the production command, with
real worker processes, and through `tools/run_collector.py`. The results are compared
with `tests/parity/baseline.json`, recorded from main. The test needs no main checkout
and takes one to two minutes.

Compared, by value and type:

- each request: method, address and body, in order, with the headers the collector
  sets, timeout, streaming, certificate check and redirect setting; the number of
  requests; and the pauses between them (for the careers monitor, a count and a hash
  for each kind of request);
- each JSON file in the runtime directory, and the hash of its bytes unless it holds
  a masked value; the hash of each raw response; `jobs.ttl` as a set of statements
  for each subject;
- from the production command: its summary, its GitHub output, and the bytes of the
  files it promotes.

Not compared:

- four measured durations, which are never the same twice: `elapsedSeconds`,
  `lastRequestSeconds`, `replayElapsedSeconds` and `workerElapsedSeconds`;
- for Workday, which asks for job pages on several threads: the order of requests and
  pauses, the first and last page in the progress record, and, when the source fails,
  which pages it had asked for (their number is compared);
- what the collector prints, apart from the summary line.

One difference is on purpose. When saved source files are lost, main carries on and this
collector stops. For the nights with lost files, the test checks that it stops, then
turns that check off to compare the rest of the night.

`tests/parity/MAIN_COMMIT` holds the main commit that the recording and the catalog
come from. It must be a public commit; the last step of the `Tests` workflow checks
that. After changing the commit, the scenario or `sources.ttl`, record again:

```sh
python tools/record_parity_baseline.py --okg-checkout PATH_TO_MAIN_CLONE
```

The command prints what changed since the last recording, and refuses to record if
two runs differ or the scenario no longer shows what it claims. Never record from
this repository's own collector: that would hide a difference.

#### How to review a new recording

Do not read the raw JSON diff. List what changed, one line each, by night, file, job
and field, with the old and new values. Each line should follow from the change to the
scenario or to main:

```sh
git show BASE:tests/parity/baseline.json > /tmp/old.json
python tests/parity/baseline.py /tmp/old.json tests/parity/baseline.json
```

If this collector must differ from main on purpose, add the exact path and value
to `tests/parity/expected_differences.json` as
`{"path": ..., "produced": ..., "reason": ...}`. The list is empty now, and an entry
that stops applying fails the test.

## Ownership and provenance

The organization registry and shared vocabularies retain their canonical OKG
IRIs and authority. This candidate's `sources.ttl` contains only jobs source
registrations, preserving their original RDF content. During migration, port any
production jobs changes from OKG before cutover rather than running two writers.

[Upstream provenance](migration/UPSTREAM.md) records the source commit, license,
file hashes, exclusions and attribution. Runtime data, raw API responses,
credentials and generated site outputs are excluded from Git.
