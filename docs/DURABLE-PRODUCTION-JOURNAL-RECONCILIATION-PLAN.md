# Durable production transaction journal and startup reconciliation

## Scope and invariants

This slice closes the crash window left by PR #114 between the project export swap, project metadata update, and append-only story revision ledger commit.

- Base: `main` at merge commit `84c7f3cabcabc3316c58a36c446983813c4d6f85`.
- One active implementation branch/PR; this PR remains Draft until exact-head CI and independent Muse review are complete.
- No merge, publication, deployment, real data migration, paid provider use, or secrets.
- Never infer success from a phase marker alone. Recovery is authorized only by independently recomputed hashes and verified ledger records.
- Any ambiguous/corrupt journal or divergent artifact state fails closed, leaves exports untouched, and retains evidence for operator intervention.

## Transaction model

Each production run gets a durable journal outside its disposable staging directory under `temp/production-journals/<run_id>.json`. Journal writes use a same-directory temporary file, flush + fsync, atomic replace, and parent-directory fsync where supported.

The journal is created and durably persisted before the export swap. It records:
- schema version, run/project IDs, creation/update timestamps, and monotonic phase;
- canonical SHA-256 of the previous and proposed project metadata snapshots;
- previous and proposed export-tree SHA-256 manifests (relative path, type, size, content hash; deterministic ordering);
- staging, live export, and rollback paths, all constrained beneath their expected roots;
- staged revision IDs and record hashes, plus the staged-ledger baseline identity;
- a digest over the journal payload itself, excluding the digest field.

Phases: `prepared`, `swap_started`, `exports_swapped`, `metadata_committed`, `ledger_committed`, then terminal `resolved_commit` or `resolved_rollback`. Each transition is durable before the next irreversible operation.

## Startup reconciliation

Run reconciliation during FastAPI lifespan after storage bootstrap and before background services start. Reconciliation acquires the same per-project cross-process lock used by production and manual writers.

For each incomplete journal:
1. Validate schema, journal digest, all path containment rules, project/run identity, and every recorded artifact hash before mutation.
2. Inspect live exports, staging exports, rollback backup, current project metadata, and the append-only revision ledger.
3. If the live export tree equals the proposed tree and project metadata is either the old or proposed snapshot, finish the commit idempotently: write proposed metadata if still old, append the staged ledger revisions through the existing idempotent ledger commit, verify the expected revision IDs/hashes, and persist the run as committed/reconciled.
4. If the swap did not happen and the old export tree is still live (or the live destination is absent while a verified old backup is present and the proposed tree remains staged), restore only the proven previous export tree and previous project metadata. Record a resolved rollback in the production run.
5. If ledger records already prove the transaction committed, never roll exports back. Complete project/run metadata only when the proposed export tree and metadata hashes prove the commit.
6. If any evidence is corrupt, missing where required, or hash-divergent, do not modify exports, metadata, or ledger. Retain the journal and backups, mark the run as requiring intervention if that can be done without violating the fail-closed boundary, and stop startup with a clear error.

Re-running reconciliation over a terminal/archived journal has no effect. A resolved journal is atomically moved to an archive directory; failed/corrupt evidence is retained in a quarantine/evidence area and never automatically deleted.

## Atomicity and durability details

- Journal file and archive/quarantine directories are created with restrictive permissions where supported.
- Hash manifests reject symlinks and special files; no path traversal or reparse traversal is accepted.
- Export tree hashing is deterministic and streams file contents.
- Directory fsync is attempted on platforms that support it; platform limitations are explicit in the journal/test report.
- Ledger reconciliation uses the existing append-only, hash-chain-aware, idempotent `commit_staged_story_revisions` implementation. It verifies exact expected revision IDs and record hashes after commit.
- Production run and project metadata include reconciliation outcome, source journal ID, and recovery timestamp; `commit_outcome_uncertain` is replaced only after evidence-based resolution.
- The journal is not removed until terminal state, ledger and metadata are verified, and its archive copy is durable.

## Required tests

- Simulated process crash at each boundary: before swap, between old-export move and new-export move, after export swap/before metadata, after metadata/before ledger, and after ledger/before terminal journal update.
- Every crash fixture restarts through the actual reconciliation entry point.
- Two reconciliation passes produce byte-identical terminal state and no duplicate ledger entries.
- Corrupt journal digest, malformed JSON, path escape, symlink, missing staging, changed export hash, changed metadata hash, and divergent ledger all fail closed without touching live exports.
- Old state is restored only when its hash is proven; new state is completed only when its hash is proven.
- Startup with no incomplete journals does not mutate projects, runs, exports, or ledger.
- Cross-process project locking prevents reconciliation from racing a live production or manual writer.
- POSIX and Windows CI exercise supported durability and path semantics; unsupported directory-fsync behavior is explicitly tested/documented.

## Implementation sequence

1. Add journal schema, canonical hashing, safe tree manifests, atomic durable writes, phase transitions, archive/quarantine helpers.
2. Integrate journal preparation and durable phase transitions into the existing production commit path without changing editorial/provider behavior.
3. Add deterministic startup reconciliation and call it in FastAPI lifespan after bootstrap, before any background worker or request handler can observe the reconciled state. Local AI/audio engines must not start during application lifespan; they require an authenticated and authorized API operation.
4. Add crash-point injection seams and recovery tests, including repeated reconciliation and fail-closed tampering.
5. Run focused journal/atomicity/ledger suites, full relevant backend suite, full GitHub CI and production cloud validation on the exact final SHA.
6. Obtain independent Muse review of that exact SHA. Keep Draft until complete; then report and stop for André's explicit merge decision.

## Explicitly out of scope

- Issue #26 authentication, server-side RBAC, private storage exposure and route authorization. It remains a separate P0 security boundary and must be addressed in its own slice.
- Delta/overlay replacement for the full asset-tree copy per run.
- Real story provider configuration, live character-faithful image generation, André's final audiobook voice, and real Website publication. These remain unproven and require André's configuration/decisions.


## Implementation status — PR #115

- Added `production_transaction_journal_service.py`: canonical journal digests, deterministic export-tree manifests, symlink/special-file rejection, atomic same-directory journal replacement, file fsync, parent-directory fsync where supported, and durable committed/rolled-back archives. Journal/archive/evidence directories use restrictive permissions where supported.
- The production pipeline now freezes before/after project snapshots, export manifests and staged revision identities into a durable journal before swapping exports. It persists each transaction phase and only archives the journal after the metadata, exports and expected ledger records have been verified.
- FastAPI lifespan runs reconciliation after storage bootstrap and before memory/background services start. New production runs also reconcile pending journals before starting.
- Reconciliation uses the per-project cross-process lock. It completes a commit only when the proposed export tree and project snapshot are hash-proven; it restores the prior export tree only when the previous tree is hash-proven and the ledger proves no commit. Any corrupt journal, path escape, ledger mismatch or ambiguous live state raises a fail-closed error without modifying exports.
- Resolved commits archive the journal and clean staging/backup material. Resolved rollbacks archive the journal and move staging to a separate evidence directory rather than deleting failed-run evidence.
- Added tests for crash-before-swap, crash between the two export renames, post-swap/pre-metadata, post-metadata/pre-ledger, post-ledger/pre-terminal-journal, idempotent second reconciliation, corrupt journal digest, divergent export hashes, symlink rejection, and no-op startup without journals.
- The current backend CI run reported 375 tests passing (6 skipped) on the then-current head; this is not final-head validation until all workflows finish on the final SHA.



## Independent review follow-up — rollback durability and metadata atomicity

The independent Muse review of the original head `42da6aed24a13cc455baf525a772a3b9501052fa` identified two required corrections. They are being addressed in this same Draft PR:

- Rollback retry recognizes its own already-applied project reconciliation marker only when the live export manifest still proves the old state and the ledger proves no commit. The terminal rollback sequence now persists its phase, moves staging to the protected evidence directory, and only then archives the journal. A retry can complete after a crash between project metadata and journal phase, or after the evidence move and before archive.
- The staging collector explicitly protects run IDs still owned by incomplete journals. Evidence is never left in the disposable staging root after the journal is archived.
- `storage.write_json` now writes a same-directory temporary file, flushes and fsyncs it, atomically replaces the destination, and fsyncs the parent directory where supported. All project metadata mutations using the shared storage API inherit this behavior.
- Actionable fail-closed startup errors identify the journal path and project when readable, include the underlying reason, and instruct operators to preserve and inspect evidence without automatic deletion.

New regression coverage exercises rollback crashes after export restoration, before run metadata, between project metadata and terminal journal phase, and after the evidence move but before archive; it also checks collector protection and interrupted JSON writes preserving the previous readable document.

Known residuals remain explicit: a corrupt journal intentionally blocks startup and production until reviewed operator intervention; the full asset-tree copy per run remains; and no production provider, live visual generation, final André voice, or real Website publication is claimed as proven.
