# Series adaptation and narration contract

Status: implemented scene-bound audio approval with fail-closed lineage validation  
Scope: private Studio workflow and generated animatic packages; no publication or final-episode approval

## Story and scene contract

- One scene is derived from each page of the explicitly approved story revision.
- Scene narration text is copied exactly from that page. No dialogue, transitions, or connective narration is invented.
- Every scene is bound to the exact approved page illustration, including its frame ID and SHA-256.
- Template lineage and unapproved story revisions are rejected independently of mutable project flags.
- Factory, manual production pipeline, and direct video export use the same package assembly service. Each path attaches the same adaptation script and scene mapping to its output.

## Audio approval and lineage

Dedicated series narration is separate from the audiobook. The audiobook and legacy project audio fields are never accepted as scene narration.

Each scene audio artifact is registered in the server-owned append-only ledger and bound to:

1. Project, language and approved story revision.
2. Exact adaptation script SHA-256 and scene ID.
3. Exact approved illustration frame ID and illustration SHA-256.
4. Server-owned audio path, measured duration, codec/container metadata and SHA-256.
5. Voice identity and a separately recorded series_narration consent reference.
6. Authenticated uploader and authenticated editorial approver.

The audio validator requires a real audio stream, probes its duration and codec, decodes the complete stream through FFmpeg, enforces size/duration bounds, and re-hashes the bytes. A changed file, corrupt stream, stale script, wrong scene/illustration, missing consent, revoked consent, or revoked audio approval is rejected with a named blocker.

The consent reference is a traceability pointer recorded by an authenticated owner/admin; it is not a legal opinion or an automated verification of the underlying consent document. Editorial staff remain responsible for retaining and checking the referenced authorization.

Ledger records are integrity-hashed, chained for new entries, written atomically, and serialized with a cross-process file lock. The API never accepts client-authored ledger events or approval actor identities.

## API workflow

- POST /api/videos/series-audio/{project_id}/{language}/consent records a consent reference for series_narration.
- POST /api/videos/series-audio/{project_id}/{language}/{scene_id}/upload stores and validates a dedicated audio artifact. Supply voice_identity_id and consent_record_id as query fields.
- POST /api/videos/series-audio/{project_id}/{language}/{scene_id}/approve records the authenticated editorial decision for the exact artifact and current script/illustration binding.
- POST /api/videos/series-audio/{project_id}/{language}/{scene_id}/revoke revokes a specific audio artifact.
- POST /api/videos/series-audio/{project_id}/{language}/consent/{consent_record_id}/revoke revokes the voice consent record.
- POST /api/videos/export/{project_id} resolves current approvals and builds the package.

## Package semantics

- No approved scene audio: narration_status=silent_animatic, no narration audio is muxed.
- Partial approvals: approved scene audio assets are included individually in the private package, missing scenes are named, and the MP4 remains silent.
- Every scene approved: scene tracks are concatenated in scene order and muxed into the animatic; individual scene assets remain included in the package.
- Every output remains artifact_kind=animatic, status=animatic_only, production_status=animatic_only, and finalizable=false. Approved narration does not imply character animation, final episode approval, or publishability.

## Validation boundary

Tests use synthetic local images and generated WAV audio. They prove decoding, checksum binding, scene/script/illustration lineage, consent and approval revocation, tamper rejection, package audio inclusion and factory/pipeline parity. They do not create real Baribudos approvals, voice consent, production assets, or publications.
