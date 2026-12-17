# Series adaptation and narration contract

Status: fail-closed implementation gate; not an editorial approval or production record  
Scope: Studio project output metadata; no database migration or production-data mutation

## Non-negotiable separation

The first adaptation slice creates one scene per approved story page. Each scene's narration_text is copied directly from that page's approved text; no dialogue, transitions, or connective narration is invented. Every scene must reference the unique approved illustration for the same page. Template lineage is rejected independently of mutable approval flags.

The generated video remains a silent animatic. A script is not a narration recording, and a scene's source text must never be treated as an audio artifact.

The audiobook is the complete spoken edition of the canonical story. It must never be supplied to the miniseries renderer as narration.

A miniseries requires its own adaptation script, its own separately approved narration/dialogue track, and traceable voice consent. The current FFmpeg slideshow renderer is an **animatic renderer**, not a character-animation pipeline. Every output from it must remain **animatic_only** and **finalizable=false**, even when a separate technical audio track is supplied in an isolated renderer test.

## Current trust boundary

No project-embedded approval metadata is currently trusted as an authoritative approval source. The resolver deliberately returns no series-audio path until an immutable, server-owned editorial approval ledger exists and can be read by the backend. A field such as status=approved, a client-supplied decision ID, or a consent-shaped JSON object is not sufficient by itself.

Consequences:

- The video export route now creates a page-faithful adaptation script and passes only the matching approved page illustrations to the animatic renderer.
- The script and scene mapping are attached to the animatic result for editorial review.
- Scene audio remains unavailable until a server-owned, authenticated approval and consent ledger can bind a real decoded audio artifact to the exact scene and approved script revision.

- Studio factory, manual production pipeline and video export route do not pass any project audio to the miniseries renderer.
- The legacy audiobook output and legacy audio_path field are ignored.
- Missing authoritative approval evidence means silent animatic output only.
- No approval, consent, voice, script or asset is created or inferred by this change.

## Future ledger record requirements

When the immutable approval ledger is implemented, a series adaptation must be linked to an IP, story revision, episode and language. The record must bind:

1. Non-empty adaptation script text, revision and SHA-256.
2. Human editorial decision ID, decision, actor, timestamp, exact script revision and checksum.
3. Separate audio artifact path and SHA-256, with a human decision bound to that exact checksum.
4. Voice identity and consent record with matching voice ID, scope=series_narration, grantor, timestamp and revocation state.
5. Provenance from the approved script revision to the audio artifact.

The future resolver must verify the ledger record server-side and re-hash the file before returning a path. It must not trust an approval object supplied by an API request or ordinary project JSON.

## Output semantics

The current renderer emits artifact_kind=animatic, status=animatic_only, production_status=animatic_only, finalizable=false, and blocked_reason=real_character_animation_pipeline_not_implemented.

A separate approved narration track may eventually be included in an animatic for technical review, but this does not turn the output into a final miniseries. Real approved character animation, visual continuity and editorial/pedagogical review remain separate gates.

## Validation scope

Automated tests use temporary files and synthetic bytes/audio. They prove routing and output-state behavior only. They do not create editorial approval, voice consent, publishable content or real Baribudos assets.
