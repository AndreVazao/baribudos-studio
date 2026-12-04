# Storage media serving — open-handle hardening plan

**Date:** 2026-12-04  
**Status:** BLOCKED — design and source audit only; no serving code changed  
**Parent:** Studio PR #98 (`security/studio-private-storage-serving-2026-11-26`)

## 1. Confirmed exposure window

The following routes validate a canonical path and then return Starlette `FileResponse(path)`, which opens the path later:

- `studio_core/api/routes/project_media.py`
- `studio_core/api/routes/assets.py`
- `studio_core/api/routes/public_assets.py`

The current checks reject symlinks that already escape the storage root. They do not bind the later file open to the object that was checked. Replacing a path component or final symlink between validation and `FileResponse` opening remains a TOCTOU window.

This branch deliberately does **not** claim the issue is fixed. A path-based fallback on Windows would preserve the same race and is not an acceptable security fix.

## 2. Required serving contract

Implement a shared storage-open primitive that:

1. Accepts only a validated relative storage path; rejects absolute, drive, UNC, empty, dot and parent components.
2. Opens the configured storage root as a directory handle.
3. Traverses every parent component relative to the already-open directory handle, refusing symlinks/reparse points.
4. Opens the final object relative to the final parent handle with no-follow semantics.
5. Uses the opened handle for all subsequent metadata and response bytes; never reopens by pathname.
6. Verifies with handle-based metadata that the object is a regular file.
7. Streams from that same handle in bounded chunks and closes it in a guaranteed finalizer, including client disconnect and exception paths.
8. Preserves existing authorization, status, content-disposition, MIME, cache and nosniff policies.

### POSIX

Use descriptor-relative traversal (`openat` semantics via Python `os.open(..., dir_fd=...)`), `O_DIRECTORY` and `O_NOFOLLOW` for each directory, and `O_NOFOLLOW` for the final file. Validate the final descriptor with `fstat`. Do not resolve a path and then open it by name.

### Windows

Do not treat `Path.resolve()`, `is_file()`, `lstat()` followed by `open()`, or `O_NOFOLLOW` assumptions as equivalent protection.

The Windows implementation must use handle-based traversal that rejects reparse points for each component and opens the final file without following a reparse point. If the implementation cannot provide and test that contract, the endpoint must fail closed on Windows and the product gate must remain BLOCKED; do not silently fall back to path-based `FileResponse`.

## 3. Deterministic regression tests

Add tests that prove:

- ordinary in-root files stream successfully from the already-open handle;
- pre-existing symlink and nested symlink escapes are rejected;
- a deterministic hook swaps the final symlink/path after validation but before response consumption; no outside bytes are returned;
- parent directory replacement/reparse-point attempts are rejected;
- non-regular objects are rejected;
- handles close after normal completion, generator exception and client disconnect;
- Windows tests exercise the real handle/reparse-point implementation, not only mocked path checks.

Test all three routes: authenticated project media, private registered asset, and published public asset. Retain ownership and publication-state tests.

## 4. Project media authorization schema audit

The current `_project_media_paths()` recursively walks every dictionary and accepts generic keys such as `file_path`, `storage_path`, `cover_image`, `illustration_path`, `thumbnail_path` and `preview_path` at arbitrary depth. This is broader than an explicit project-media contract.

Source inspection confirms these real project shapes/producers:

- `studio_core/api/routes/projects.py` creates `story.pages` as an empty list and patches `story` as a nested object.
- `studio_core/api/routes/projects.py` exposes top-level `cover_image` and `illustration_path` patch fields.
- `studio_core/api/routes/covers.py` writes top-level `cover_image` and `outputs.covers` (the build result).
- `outputs` is a heterogeneous, evolving map; its actual producers must be inventoried before defining nested allowlisted paths.

Required follow-up:

1. Search every writer of project media references and document the exact path contract by output type.
2. Replace recursive key discovery with explicit, versioned extraction paths.
3. Accept only strings at those exact paths; do not recurse into arbitrary user-controlled metadata.
4. Add positive tests for each real producer and negative tests for identical keys under unknown/untrusted subdocuments.
5. Treat unknown output schema versions as no media authorization (fail closed).

## 5. Manifest publication-state tests

Add HTTP-level tests for draft, approved, published and archived assets across:

- IP manifest;
- contextual manifest;
- project manifest;
- legacy raw manifest;
- public file endpoint.

Only published records may produce public file URLs or downloadable bytes. Draft/approved/archived records must not leak storage paths or public URLs, including when nested in a manifest.

## 6. Merge gates

This plan is not a security fix and must not be marked DONE until all are true:

- POSIX open-handle implementation and deterministic race tests pass.
- Windows handle/reparse-point implementation and native Windows tests pass, or Windows serving is explicitly disabled with an approved product decision.
- All three media routes stream from the already-open handle.
- Explicit project media schema replaces recursive key scanning.
- Manifest HTTP tests pass.
- Full Studio CI, Story Production Cloud Validation, Distribution Hub V6 and Tauri Windows checks pass on the final code SHA.
- Independent review confirms no path-based reopen remains in the protected media-serving routes.

No merge, deployment, production migration, secret change or live operation is authorized by this document.


## 7. Additional producer inventory — confirmed paths

Further source inspection found concrete nested media fields that the schema extraction must account for (or deliberately exclude with a migration plan):

- `story.pages[].illustration_path`: produced by `illustration_integration_service.enrich_story_pages_with_illustrations()`; story pages are also created by the project factory and production pipeline.
- `outputs.covers.file_path`: written by `covers.py`, `factory_service.py` and `production_pipeline_service.py`.
- `outputs.epub[language].file_path`, `outputs.audiobook[language].file_path`, and `outputs.video[language].file_path`: output maps written by factory/production flows.
- `outputs.final_video.file_path` and `outputs.epub_editorial[language].file_path`: written by `final_media_render_service.py`.
- `video_storyboard_package.slides[].image_path`: consumed by `final_media_render_service.py` when rendering a final video.
- `story_layout.pages[].illustration_path`: produced by the story-layout service and separate from `story.pages[]`.
- Project-level `cover_image` and `illustration_path`: declared in `Project` and `ProjectPatch`, and written by project/covers/production flows.

The current media key set does not include every producer key (for example `image_path` and `cover_path`), so the explicit schema must be based on endpoint consumer needs, not a blanket expansion of accepted keys. In particular, storyboard and illustration frame references should be traced to their authoritative registry and project ownership before granting project-media access.

Source files inspected on the PR #98 base: `studio_core/core/models.py`, `studio_core/api/routes/projects.py`, `studio_core/api/routes/covers.py`, `studio_core/services/factory_service.py`, `studio_core/services/production_pipeline_service.py`, `studio_core/services/illustration_integration_service.py`, `studio_core/services/final_media_render_service.py`, `studio_core/services/story_layout_service.py`, and `studio_core/api/routes/videos.py`.
