# Upstream provenance

Source: https://github.com/openknowledgegraphs/open-knowledge-graphs

Baseline: https://github.com/openknowledgegraphs/open-knowledge-graphs/tree/57861bb8954562c0e926c6bb518eab96dfcbe97e

The upstream Git history of the imported paths (`jobs/` and `LICENSE`) up to the
baseline is carried in this repository: 47 commits, path-limited from a full
upstream clone, with original authors, dates and messages. The extraction commit
sits on top of that history with its tree unchanged, so `git log -- jobs/` and
`git blame` reach back to the original work. Every imported file at the last
upstream commit matches its baseline hash in `upstream-files.json`. Commits
outside those paths remain in the upstream repository. The Apache 2.0 LICENSE is
copied unchanged. Existing source notices remain intact.

The employer adapters have since moved from `jobs/scripts/first_party_sources.py`
to `jobs/scripts/first_party_adapters/`. To follow moved lines to their original
commits, use `git blame -C -C`. Short lines that repeat across adapters may be
credited to a look-alike.

`upstream-files.json` lists every imported file and its baseline SHA-256, plus
omitted generated output paths. New migration code and modifications appear in
subsequent commits. The jobs source registry was extracted as RDF statements with
blank-node closure; resource/software import mappings were excluded. Source-loader
parity is checked separately from Turtle serialization.

No runtime cache, secret, private review record, generated site, or production
job-data snapshot is included. Saved regression fixtures were already tracked in
the public upstream repository.

## Porting changes to first_party_sources.py

A change in the main repository to `jobs/scripts/first_party_sources.py` does not
apply here to code that has moved. Make it by hand in the module that owns the code:
the platform's own module, `base.py` for shared types and helpers, or `transport.py`
for HTTP helpers. The source loader, dispatchers and fetch functions are still in
`first_party_sources.py`. Re-export any new name in the adapter modules from
`first_party_sources.py`.
