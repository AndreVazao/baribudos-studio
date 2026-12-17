# Series adaptation and audio approval ledger

Status: first authenticated scene-audio workflow implemented; final character animation and publishable episode remain out of scope.

## Implemented

- Page-faithful adaptation scripts are generated only from approved story revisions and approved page illustrations.
- Scene IDs bind page number, exact page narration text, story revision, illustration frame ID and illustration SHA-256.
- Audio is uploaded into private Studio storage, decoded with FFmpeg, probed for stream/codec/duration, size-bounded and SHA-256 hashed.
- A server-owned append-only JSONL ledger records artifact creation, authenticated editorial approval, voice consent references, audio revocation and consent revocation.
- New ledger records are hash-chained, written atomically, and serialized with a cross-process file lock.
- Resolution checks project, language, story revision, script hash, scene ID, illustration identity/hash, audio hash, active consent and approval/revocation state.
- The direct video export, Studio factory and manual production pipeline all use the same miniseries package builder and attach the adaptation script.
- Fully approved scene tracks are concatenated in scene order and muxed into the animatic. Partial approvals include only the approved scene assets as sidecars while the MP4 remains silent.
- Every output remains an animatic and finalizable=false.

## Editorial and trust boundaries

- Client payloads cannot create ledger events or set actor identities/roles.
- Only authenticated owner/admin/editor roles can upload and approve; only owner/admin can revoke audio or consent.
- The consent reference is a traceability pointer, not automated proof of legal validity. Editorial staff must retain and inspect the underlying authorization.
- Audiobook output and legacy audio_path fields are never used as miniseries narration.
- A valid narration mix does not establish character animation, final episode approval, or publishability.
- No provider, API key, external service, real project data, publication, or PC operation is required by this implementation.

## Required tests

Synthetic WAV and image fixtures cover real decode, duration and checksum checks; wrong scene and illustration binding; stale script revision; corrupted or modified audio; missing/revoked consent; revoked audio approval; ledger tampering; full and partial package behavior; and factory/manual/direct-export parity.
