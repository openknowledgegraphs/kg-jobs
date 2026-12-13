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

`upstream-files.json` lists every imported file and its baseline SHA-256, plus
omitted generated output paths. New migration code and modifications appear in
subsequent commits. The jobs source registry was extracted as RDF statements with
blank-node closure; resource/software import mappings were excluded. Source-loader
parity is checked separately from Turtle serialization.

No runtime cache, secret, private review record, generated site, or production
job-data snapshot is included. Saved regression fixtures were already tracked in
the public upstream repository.
