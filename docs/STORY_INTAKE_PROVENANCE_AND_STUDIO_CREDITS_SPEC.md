# Story Intake, Provenance and Studio Production Credits

**Status:** implementation specification — approved direction, not yet implemented  
**Target:** first usable import-to-production workflow  
**Baseline:** current `main` after Studio PR #98 and #104

## Product outcome

A creator can bring an existing story into Baribudos Studio as a first-class project, preserve its original authorship, attach the canonical saga and character references, record verified contributors, and then run the same production pipeline used for Studio-originated stories.

The Studio may certify production work it actually performed. It must never rewrite, replace, or imply ownership of the source author.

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
- PDF with extractable text

Reject unsupported formats and encrypted/password-protected files with actionable errors. Do not silently accept a file that yields empty or partial text. Set strict upload size, page and extracted-character limits. Validate extension, MIME and file signature; parse in a bounded worker/process with timeouts. Store the original privately and retain its cryptographic SHA-256 digest.

The intake wizard must:
1. upload and preserve the original source file;
2. extract text and show a preview before project creation;
3. ask for title, language, source type, original author(s), source date/version and rights declaration;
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

## Authorship and contributor verification

Separate these concepts:
- **Original authorship:** who wrote/created the source work.
- **Editorial ownership:** who controls the IP, saga and publication decision.
- **Production contributions:** who performed work for this Studio production.
- **Studio production credit:** the organization/system responsible for the verified production steps.

A declared author is not automatically a verified author. Use explicit states:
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
- `original_author`, `story_editor`, `adaptation`, `proofreading`
- `illustration`, `art_direction`, `cover_design`
- `narration`, `character_voice`, `voice_direction`
- `music`, `sound_design`, `editing`, `production`

Each entry contains contributor identity (user ID or external contributor record), credited name, role, scope, status, consent/evidence reference, visibility, created/updated actor and timestamps. Voice contributions must link to the voice profile and its current consent/scope; no voice generation or cloning without verified permission.

Credits are generated from the ledger but remain reviewable. Manual overrides must be explicit, attributable and auditable; rebuilding credits must not erase approved manual entries.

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

The Studio mark must be phrased as **Produced with Baribudos Studio** or **Production by Baribudos Studio** only for completed, evidenced steps. Do not say “written by Baribudos Studio” unless the Studio genuinely generated the writing and the editorial owner explicitly approves that credit. A source-only import receives no production certificate until a production step is completed.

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
- upload/drop zone, preview, metadata, saga selection, character matching
- clear pending/failed extraction states
- tests for upload, cancellation, retry and duplicate digest

### INT-3 — provenance and authorship
- append-only event ledger, contributor declarations, confirmation state machine
- audit permissions and dispute path
- tests for unauthorized confirmation and state transitions

### INT-4 — contribution credits
- structured contribution records and migration from existing product credits
- link voice profiles and consent scope
- prevent rebuild from deleting manual/approved entries

### INT-5 — production certificate
- immutable versioned manifest, artifact hashes, QR/verification page
- only certify completed steps
- tests for tampering, superseded source and partial production

### INT-6 — canon-aware production
- bind canon digest and character IDs to production runs
- continuity review and explicit exception handling

## Definition of usable for the first Baribudos story

The first usable release is reached when a TXT/DOCX/Markdown manuscript can be imported, previewed, assigned to the Baribudos saga, linked to canonical characters, saved as a project, edited/locked through Story Source, and sent through the existing production pipeline. Original author and contributors remain correctly attributed, and the Studio production credit is withheld until evidenced work is complete.

PDF extraction, invitation-based author verification, QR verification and advanced dispute handling may follow as separately gated increments if required by the first manuscript.

## Current blockers and truthfulness

- Existing Story Source accepts text payloads; it does not yet provide a secure document upload/extraction workflow.
- Existing Product Credits are mostly flat lists and are not an authorship verification ledger.
- Current credit rebuild infers writing/production from project creator; this must not be used to overwrite imported work's original author.
- Current production readiness and cloud smoke workflows do not prove this import-to-certificate workflow.
- No external author confirmation should be claimed until a real invitation/identity channel exists and is tested.
