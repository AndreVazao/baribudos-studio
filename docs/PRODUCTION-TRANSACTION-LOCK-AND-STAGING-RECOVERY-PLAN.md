# Production transaction, project locking and staging recovery

## Baseline
- Base: main at `3720fbe39f5ad0932a87c64521bfdc6d49e96a27` (merge commit of PR #113).
- This work is isolated in one draft PR. No merge or publication is authorized by opening this slice.
- Preserve the Studio as private/local authoring software; the Website remains the separately controlled public storefront.

## Implementation sequence

### A. Map every writer before locking
Inventory every path that mutates a project's source assets, story/revision ledger, exports, metadata, or upload records. The project lock must be shared by production and all relevant manual upload/mutation entry points. If any writer cannot participate in the same lock, reject it while a production transaction is active rather than silently overwrite data.

### B. Make the project transaction authoritative
Use a cross-process per-project lock with bounded acquisition and explicit busy errors. Hold it from project snapshot through staging, export commit, metadata/revision ledger finalization, and rollback. Ensure project state is reloaded after lock acquisition so stale pre-lock snapshots cannot overwrite newer uploads or edits.

### C. Make ledger and exports consistent
Prefer writing revision records into the transaction's staged storage and committing them with project metadata and exports. On failure, restore all committed components or record an explicit failed/aborted revision with an unambiguous status; never leave an apparently active revision without its corresponding content/export state.

### D. Badge semantics
Either include generated age badges in the same export commit and rewrite their paths to committed storage, or do not generate them. Every omission/failure must be explicit in run logs/ledger; never silently strip `badge_file_path`.

### E. Safe abandoned-staging collection
Give each staging run a manifest containing run ID, project ID, creation/heartbeat timestamps, PID/host or lease identity, and lifecycle state. Collection must acquire the same project/run coordination lock, verify the run is not active, apply a conservative age threshold, and only remove a path contained under the dedicated staging root. Active runs and malformed/ambiguous manifests are preserved.

### F. Related hardening
- Refuse a commerce bundle with no non-empty valid items before any Website request.
- Make the two audiobook fallback tests hermetic by injecting the exact external dependency boundary, or document and test the declared dependency explicitly.

## Required tests
1. Two simultaneous productions for one project serialize and preserve both valid outcomes without corrupting exports or project metadata.
2. A manual upload/mutation during a run is serialized and preserved, or receives a clear conflict/busy response; it must never be silently lost.
3. Failure between export, project metadata and revision ledger commit leaves a consistent rollback/failed-revision record.
4. Age badge is either committed with exports and metadata or absent with a clear recorded reason.
5. Staging collection removes only stale abandoned staging and never touches an active run.
6. Empty bundle items cause a local validation error and zero Website requests.
7. Audiobook tests pass without depending on an undeclared host espeak executable, or explicitly validate the declared system dependency.

## Validation and release gates
- Run the focused suite and full relevant backend suite.
- Run full GitHub CI and production cloud validation on the exact final head SHA.
- Muse independently reviews the implementation and runs adversarial concurrency/failure tests.
- Keep this PR Draft until the exact SHA is green and independently verified.
- Stop before merge and wait for André's explicit approval.
- No production data changes, Website publication, deployment, paid provider use, or secrets.

## Non-claims
This slice does not prove a real story provider is configured, live illustrations preserve the official character sheet, André's voice is available for audiobooks, or real Website publication works. No audiobook may be announced until a final-voice-eligible provider and artefact are verified.


## Implementation notes for PR #114

- The optional project_id upload dependency now yields normally when the field is absent; the global/editorial asset upload path is covered by an API regression test.
- The staging collector does not call os.kill or send process signals. It uses the same cross-process project lock as production, revalidates the manifest after acquiring that lock, and applies the age/path-containment checks. Active staging is represented in tests by a real held project lock, not a PID-only fixture.
- Manual project writers now share the project lock: cover build, EPUB export, audiobook export, video export, final media rendering/export, editorial engine mutations, editorial production, editorial media generation, story approvals, story source import/lock, illustration queue/import, and project asset upload. Lock contention returns HTTP 409. Project media readers use a bounded 250 ms lock wait rather than waiting for the production lock's 30-second default.
- The two missing-eSpeak audiobook tests pin APP_CONFIG.environment="test" and mock the executable lookup, so their expected missing-dependency behavior is independent of the host environment. The cloud integration suite separately declares FFmpeg/FFprobe/eSpeak in its skip guard and installs those tools in CI.
- A revision-ledger commit that reaches its replace/verification phase but cannot establish the final result is recorded as commit_outcome_uncertain, not falsely as failed_or_not_committed.

## Explicitly deferred risks

1. **Crash recovery between exports/project metadata and the revision ledger.** A process/power loss can still occur after export and project metadata commit but before the ledger commit. Closing this requires a durable transaction journal plus startup reconciliation/replay (including idempotent restoration of backups and ledger state). It is deliberately not approximated with unsafe best-effort cleanup in this slice.
2. **Full asset-tree copy per run.** Staging still copies the complete data/uploads/assets/voices/covers tree. Replacing it with a delta/overlay transaction is a separate storage-layout change and needs dedicated migration, rollback, and concurrent-reader tests; it is not silently claimed solved here.

The PR remains draft until the exact final head has all required CI workflows completed successfully and Muse independently verifies that same SHA.
