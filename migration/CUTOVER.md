# State transfer and cutover rehearsal

Production still belongs to OKG. No scheduler or collection workflow is enabled
by this change. The transfer tool is local-only and does not certify that a
writer has stopped. Run it only against immutable captured inputs.

## Capture and audit

1. Record the immutable OKG jobs snapshot commit, manifest and producer code,
   current published catalog generation, scheduler settings and workflow IDs.
2. Capture matching operational state from the successful producing run. Do not
   assume Actions caches transfer between repositories. Do not commit raw state,
   diagnostics or credentials; do not treat public-repository artifacts as secret
   storage. Provision credentials separately through the secret store.
3. Run `python tools/transfer_state.py --snapshot SNAPSHOT --diagnostics STATE`.
   The audit checks the four core checksums, matching run bytes, job IDs and
   first-seen dates. It inventories raw and per-source JSON without printing it.
   Every real refresh-history key must have a source snapshot. The exact
   `retained-multi-source-recovery` marker dated `2026-09-17T08:21:53Z` from
   OKG PR78 is recorded as a recognized marker, not a source. Other names or
   timestamps still fail closed. A missing source file
   is unresolved state, not proof of an empty source. Investigate synthetic or
   obsolete keys explicitly rather than silently fabricating empty snapshots.
4. Only a ready audit may be installed using the same command with
   `--destination NEW_WORKSPACE/jobs/runtime`. Existing runtimes are never
   overwritten. The receipt records exact copied hashes. The immutable source
   snapshot and diagnostics remain untouched for rollback.

## Single-writer switch (not implemented by the transfer tool)

All entry points must share an effective ownership gate before production:
Cloudflare scheduling, combined-refresh workflow calls, manual jobs dispatches,
snapshot writes and external snapshot consumption. Repository-local concurrency
names do not coordinate two repositories. A variable checked once is not a lock.

Use a maintenance interval for the first controlled switch:

1. Disable automatic combined refresh dispatch and old jobs workflow admission.
   Block manual collection/writes too. Drain running and queued old collector
   runs; verify both queues again before capturing the final state.
2. Keep the new collector disabled. Capture and audit final state and record the
   exact old jobs snapshot ref as the rollback baseline. Abort on missing state.
3. Install verified state in the new workspace. Provision narrow repository
   credentials without granting the producer OKG deployment permission.
4. Enable exactly one controlled new collector run. A completed run must persist
   operational state as well as the public snapshot, including retained sources.
5. Feed the immutable request to OKG staging, run normal publication verification,
   and check live job IDs, first-seen dates, catalog links, API and search.
6. Only then redirect the combined scheduler to the new orchestration and confirm
   that old manual/reusable workflow paths still cannot collect or write.

## Rollback exercise

Before cutover, prove a local transfer can be restored byte-for-byte to a fresh
old-layout runtime, preserving both public history and per-source state. Tests
exercise this local round trip and rejection without mutation. This is not yet
an end-to-end scheduler or publication rollback test.

After a new writer has collected data, rollback must use its **last accepted
operational state and compatible published snapshot**, not merely the pre-switch
baseline (which would lose new first-seen history). Stop admission and drain the
new writer before restoring that state to the old writer. Revalidate compatibility
and publication, then enable old collection and scheduling. Keep the new writer
disabled. If no new snapshot was accepted, restore the recorded baseline instead.

Remaining prerequisites: production orchestration and a shared writer gate,
secure operational-state storage/export, complete state capture, controlled live
collection/publication and an actual scheduler/publication rollback rehearsal.
