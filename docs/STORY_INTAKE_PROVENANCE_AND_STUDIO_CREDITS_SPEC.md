# Story Intake, Provenance and Studio Production Credits

**Status:** implementation specification — approved direction, not yet implemented  
**Target:** first usable import-to-production workflow  
**Baseline:** current `main` after Studio PR #98 and #104

## Product outcome

A creator can bring a story developed by the user and ChatGPT in another conversation into Baribudos Studio as a first-class Baribudos project. It remains part of the Baribudos creative ecosystem even when its manuscript or first e-book edition was assembled in another conversation or external publishing platform.

The Studio must not treat this normal cross-conversation workflow as acquisition of a third party's work. Intake defaults to Baribudos-origin / cross-conversation when the owner declares that provenance, while retaining the original file, source digest, declared collaborators and source version. A separate third-party/imported-work path remains available for genuinely external works.

The Studio takes editorial and production custody of a working copy: it audits, improves, adapts and rebuilds the work to the Baribudos editorial and visual standard. It preserves the untouched source and a versioned change history, and lets the owner review/approve substantial rewrites before the official edition is locked.

The Studio may certify production work it actually performed. Credits distinguish the user's creative authorship, collaborative AI-assisted development, and the Studio's editorial/art/voice/layout/formatting/production contributions. Never invent a human author, contributor confirmation or work step.

## Existing capabilities to preserve

- `story-source` already stores pasted/imported text and external-chat origin, with a text-first gate.
- `product-credits` already builds basic credits from project ownership and voice profiles.
- Project creation already supports saga, project mode and continuity fields.
- IP canon and character endpoints already expose canonical source material.
- Voice profiles already contain owner/credited-name and consent-related fields.

These are foundations, not proof that file intake, authorship verification, contribution evidence or a production certificate are complete.

## Intake experience

Add a dedicated **Import existing story** action to the project creation/editorial entry point.

Supported initial formats:
- TXT and Markdown
- DOCX
- EPUB (safe extraction of package text and metadata; reject malformed or hostile archives)
- PDF with extractable text
- ZIP project bundle only when it matches a documented, allow-listed Baribudos export manifest; never unpack arbitrary paths

Reject unsupported formats and encrypted/password-protected files with actionable errors. Do not silently accept a file that yields empty or partial text. Set strict upload size, page and extracted-character limits. Validate extension, MIME and file signature; parse in a bounded worker/process with timeouts. Store the original privately and retain its cryptographic SHA-256 digest.

The intake wizard must:
1. upload and preserve the original source file;
2. extract text and show a preview before project creation;
3. ask for title, language, source type, creative origin (Baribudos cross-conversation, Baribudos external-platform edition, or genuinely third-party source), original author(s)/collaborators, source date/version and rights declaration;
4. allow saga/IP selection and canonical character matching;
5. show detected names/characters as suggestions only — never auto-assert canon membership;
6. create the project with source metadata and an immutable intake event;
7. route the story into the existing Story Source / text-first workflow.

No OCR in the first release unless an explicit OCR provider is configured. If PDF extraction is empty or unreliable, ask for a text/DOCX/Markdown source rather than pretending the import succeeded.

## Provenance model

Store provenance separately from editable story text.

Minimum record:
- `source_id`, `project_id`, `source_kind`, `original_filename`
- `content_sha256`, `storage_asset_id`, `mime_type`, `byte_size`
- `extraction_status`, `extraction_version`, `extracted_at`
- `declared_authors[]`, `declared_attribution`, `rights_basis`
- `imported_by_user_id`, `imported_at`
- `source_version`, `supersedes_source_id` (when a new source version replaces an earlier one)

Every import, replacement, text edit, lock, approval and credit change creates an append-only audit event with actor, timestamp, action, before/after digest where applicable, and reason. Never store secrets or raw authentication tokens in audit events.

## Baribudos-origin works and authorship

For the normal workflow, a manuscript created by the user and ChatGPT in another conversation is declared **Baribudos-origin / cross-conversation**. The project is not reclassified as third-party merely because the text was copied from another chat or laid out as an e-book on another platform.

The intake wizard offers a first-class provenance choice:
- `baribudos_cross_conversation` — story developed by the user and ChatGPT in another conversation;
- `baribudos_external_edition` — the same Baribudos work already laid out/exported with another e-book or design platform;
- `third_party_source` — genuinely external work, requiring a separate rights basis.

For the first two states, preserve the declared creator/collaboration context and associate the project with the Baribudos saga/IP. Do not demand third-party author invitations as a prerequisite for the owner's own declared Baribudos project. Keep the provenance declaration auditable and allow correction if the declaration is disputed.

## Authorship and contributor verification

Separate these concepts:
- **Original authorship:** who wrote/created the source work.
- **Editorial ownership:** who controls the IP, saga and publication decision.
- **Production contributions:** who performed work for this Studio production.
- **Studio production credit:** the organization/system responsible for the verified production steps.

A declared author is not automatically an independently verified external contributor. For a Baribudos cross-conversation project, preserve the owner's declaration and collaboration provenance without falsely claiming an external identity check. Use explicit states:
- `declared`
- `verification_pending`
- `verified`
- `disputed`
- `rejected`

Verification must be evidence-based and consent-aware. For the first release:
- allow the project owner to record a declaration and attach evidence/reference;
- support a confirmation invitation to the named contributor when account/email delivery is configured;
- require an explicit confirmation action by the contributor for `verified`;
- preserve the verifier, method, timestamp and evidence reference;
- do not expose private evidence publicly;
- do not allow an administrator to silently turn a disputed claim into verified status; record the resolution and actor.

If invitations/identity delivery are not configured, keep the state pending and show the limitation. Never display a pending claim as a verified credit.

## Contribution ledger

Use structured contribution entries rather than comma-separated strings.

Roles include:
- `original_author`, `co_creator`, `ai_assisted_development`, `story_editor`, `adaptation`, `proofreading`
- `illustration`, `art_direction`, `cover_design`
- `narration`, `character_voice`, `voice_direction`
- `music`, `sound_design`, `editing`, `production`

Each entry contains contributor identity (user ID or external contributor record), credited name, role, scope, status, consent/evidence reference, visibility, created/updated actor and timestamps. Voice contributions must link to the voice profile and its current consent/scope; no voice generation or cloning without verified permission.

Credits are generated from the ledger but remain reviewable. Manual overrides must be explicit, attributable and auditable; rebuilding credits must not erase approved manual entries.

## Rework Engine — official Baribudos edition

Add a dedicated **Rework / Officialise with Baribudos** workflow to the imported-project workspace.

The engine must:
1. analyse the source manuscript and report structure, pacing, language, continuity, character/canon alignment, dialogue, repeated passages, illustration coverage and production readiness;
2. create a separate working edition; never overwrite the imported original;
3. offer controlled operations: preserve and format, editorial polish, developmental rewrite, canon/continuity adaptation, illustration/art-direction refresh, cover redesign and full Baribudos edition rebuild;
4. compare source and working editions by chapter/section, with a readable change summary and approval state;
5. preserve intentional plot, character and world facts unless the owner approves a change;
6. bind character references to stable canon IDs and flag uncertainty rather than guessing;
7. record model/engine, prompt/workflow version, operation, actor, timestamps and input/output digests for every material transformation;
8. support checkpoints, rollback to a prior working revision and explicit owner approval before final lock;
9. generate the final edition using the Studio's design system and production pipeline.

The owner may choose a light-touch edition that preserves wording or a full editorial rework. The Studio must not silently change the story's meaning or canon. A final report lists what changed, what was preserved, unresolved issues and which production outputs were actually generated.

## Studio production certificate

Generate a versioned production manifest only after the project passes its production gates.

The certificate must state:
- original work title and declared/verified original author(s);
- source digest and source version;
- saga/IP and canon revision used;
- Studio production identifier and manifest version;
- production steps actually completed (e.g. editorial formatting, illustrations, layout, EPUB, audiobook, video);
- verified contributors and their approved roles;
- generated artifact identifiers and SHA-256 digests;
- issue timestamp and verification URL/QR identifier.

The Studio mark must be phrased as **Official Baribudos Studio Edition** and/or **Produced with Baribudos Studio** only after the rework/production gates are passed. The credit panel separately shows original creative authorship/collaboration and verified Studio production contributions. Do not imply that the Studio authored every source word merely because it reworked or formatted the work. A source-only import receives no production certificate until a production step is completed.

Certificate revisions are immutable. Re-running production creates a new manifest version; never rewrite a previously issued certificate.

## Canon and character integration

At intake, saga selection binds the project to a specific canon revision/digest. Character matching is a review step:
- match by stable character ID where possible;
- flag name-only matches as suggestions;
- show missing/ambiguous character references;
- never modify canonical character records during story import;
- record canon revision used for each production run.

If a source contradicts the canon, surface a continuity report and let the editorial owner decide whether to adapt the story, mark an intentional exception, or reject the match.

## Security and privacy requirements

- Require authenticated project-create permission and ownership checks on every source/credit endpoint.
- Keep original files and evidence in private storage; serve through authenticated open-handle media routes.
- Enforce size/type/signature limits and path-safe storage keys.
- Scan or safely reject active content; never render imported HTML as trusted markup.
- Treat extracted text and document metadata as untrusted input.
- Protect against ZIP bombs and pathological DOCX/PDF parsing.
- Add rate limits and bounded concurrent extraction.
- Retain deletion/retention policy and audit trail; deletion of source binaries must not erase the minimum integrity record required by policy.
- No public certificate or verification endpoint may reveal private source text, personal contact data or evidence.

## Delivery sequence

### INT-1 — intake backend
- private upload, strict validation, extraction adapters, SHA-256, source metadata
- project creation integration and safe error handling
- tests for malformed, oversized, empty, encrypted and adversarial files

### INT-2 — intake UI
- upload/drop zone, preview, metadata, creative-origin selection, saga selection, character matching
- clear pending/failed extraction states
- tests for upload, cancellation, retry and duplicate digest

### INT-3 — Rework Engine
- source analysis and editorial/continuity report
- isolated working copy, chapter-level diff, approvals, checkpoints and rollback
- configurable light polish / developmental rewrite / canon adaptation / official edition rebuild
- transformation provenance and final change report

### INT-4 — provenance and authorship
- append-only event ledger, contributor declarations, confirmation state machine
- audit permissions and dispute path
- tests for unauthorized confirmation and state transitions

### INT-5 — contribution credits
- structured contribution records and migration from existing product credits
- link voice profiles and consent scope
- prevent rebuild from deleting manual/approved entries

### INT-6 — production certificate
- immutable versioned manifest, artifact hashes, QR/verification page
- only certify completed steps
- tests for tampering, superseded source and partial production

### INT-7 — canon-aware production
- bind canon digest and character IDs to production runs
- continuity review and explicit exception handling

## Definition of usable for the first Baribudos story

The first usable release is reached when a TXT/DOCX/Markdown/EPUB manuscript from another conversation can be imported as a Baribudos-origin project, previewed, assigned to the Baribudos saga, linked to canonical characters, saved, analysed, revised in an isolated working edition, compared against the source, approved, and sent through the existing production pipeline. The untouched original remains recoverable and the project retains accurate creative and production credits.

The Rework Engine's first increment should support source analysis, light editorial polish, chapter-level revision and explicit approval. Full developmental rewrite, PDF extraction, advanced ZIP bundles, invitation-based verification for genuinely external contributors, QR verification and advanced dispute handling can follow in separate gated increments.

## Current blockers and truthfulness

- Existing Story Source accepts text payloads; it does not yet provide a secure document upload/extraction workflow or a dedicated Rework Engine.
- Existing Product Credits are mostly flat lists and are not an authorship verification ledger.
- Current credit rebuild infers writing/production from project creator; this must not be used to overwrite imported work's original author.
- Current production readiness and cloud smoke workflows do not prove this import-to-certificate workflow.
- Cross-conversation Baribudos provenance is a declared creative-origin record, not cryptographic proof of a chat transcript. Do not claim independent identity verification unless a real confirmation channel is implemented and tested.
- No external author confirmation should be claimed until a real invitation/identity channel exists and is tested.
