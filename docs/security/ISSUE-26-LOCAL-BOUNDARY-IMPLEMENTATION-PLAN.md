# Issue #26 — local-only API, storage and CORS boundary

**Base:** `main` at `57cac12eca05104d10f7280431c6edac6e645cee` (PR #115 merge).
**Working branch:** `security/issue-26-local-only-default-auth-storage-cors-2026-12-14`.
**Scope:** first contained P0 slice only. Draft PR; no merge, deployment, publication, production data or secrets.

## Reconciliation of the historical security chain

All comparisons below were made against the current main tree, not by merging old branches.

| Historical PR | Current-main evidence | Disposition |
|---|---|---|
| #100 | The client media policy introduced later is present through the #102 integration; current `client/mobile-app/src/utils/media.js` and `OutputsPanel.jsx` match the #102 branch blobs. | Superseded; do not merge. |
| #101 | `asset_registry_service.py` on main has a cross-process registry lock around every mutation and same-directory atomic replacement. | Its core change is present; its old branch is obsolete. |
| #102 | Main has the exact media URL policy and OutputsPanel implementation from the #102 integration branch. | Already present; do not merge. |
| #103 | Main contains lock + atomic registry writes, corruption/structure validation that fails closed, and `tests/test_asset_registry_atomic.py` matching the #103 integration branch. | Functionality already present; branch diff is stale. |
| #104 | Closed as merged at `9d75eb24bdffe874181ea9b22e0ae842a4a89889`; it documented the media-serving gates. | Historical documentation merged. |
| #105 | Main has a newer `secure_media_stream.py` with native Windows handle-relative traversal, plus explicit project-media producer paths. The #105 branch is the earlier POSIX-only iteration. | Superseded by #106/current main; do not merge. |
| #106 | Main `secure_media_stream.py` and `tests/test_secure_media_stream.py` have the exact same blob SHAs as the #106 head. | Already present exactly; open PR is redundant. |

The old PRs #100–#106 are not a safe integration stack. None is to be merged as part of this slice.

## Existing controls proven in current main

- No `/storage` StaticFiles mount exists in `studio_core/api/main.py`; the only conditional static mount is `/public`, rooted at the project public directory, not the private storage root.
- Private project media is guarded by `require_project_path_access`; private asset routes require server-side roles; media bytes are streamed from the already-open descriptor/handle.
- Storage path resolution rejects paths that resolve outside the configured root; media serving independently rejects traversal and symlink/reparse traversal.
- CORS already rejects wildcard, uses explicit origins, and disables credentialed cookies. The remaining gap was that arbitrary remote origins could still be configured.
- Server-side opaque sessions, active-account checks and role dependencies already exist, but no application-wide API dependency enforced authentication on routes lacking local dependencies.
- The configured bind host and the supported Python launchers, root npm scripts, dev orchestrator, deployment example and Vite server previously used `0.0.0.0`, which contradicted the local-only product boundary.

## This slice

1. Bind the Studio only to localhost/loopback; reject non-loopback `HOST`/`BARIBUDOS_HOST` in the application, both checked-in Python backend launchers, the development orchestrator, root npm scripts, deployment environment example and Vite dev server. An ASGI middleware also rejects non-loopback peer addresses and non-local Host headers, including if a caller overrides the bind address.
2. Restrict every configured CORS origin to an explicit local origin: localhost, a `.localhost` name, or a loopback IP. Continue to reject wildcard and credentials.
3. Add application-wide deny-by-default authentication for API routes.
4. Keep only named anonymous exceptions:
   - `GET /api/health`: minimal liveness response only.
   - `POST /api/users/login`: credential exchange for a server-side opaque session.
   - `POST /api/users/bootstrap`: one-time bootstrap token is validated by the handler.
   - `GET /api/public/assets/{asset_id}/file`: only the existing published-asset handler, which checks registry status before serving.
   - `/public/*`: static files from the separate project public directory; never the storage root.
5. Reject absolute paths, parent/dot components and every symlink component in storage path resolution. Do not normalize an absolute input into a relative path.

## Required validation

- Anonymous request rejected on an otherwise unclassified API route.
- Anonymous request rejected on private project media.
- Unauthenticated published-asset delivery works only for registry entries marked published.
- Non-local CORS preflight rejected.
- Storage traversal, absolute paths and symlink components rejected.
- Authenticated owner/project media flow succeeds.
- Local bind host and local CORS-origin allowlist covered by unit tests.
- Existing storage, auth, CORS, private-media and route-manifest suites plus full CI on the exact final SHA.

## Issue #26 residual work after this slice

This slice establishes the local network boundary and authentication as the default gate, but it does not finish fine-grained authorization. The remaining work includes:

- Complete handler → service → persistence/side-effect authorization matrix (coordinate with issue #43).
- Verify role and project/IP ownership scopes for every route; app-wide authentication is not equivalent to correct authorization.
- Login rate limiting, bootstrap lifecycle hardening and account recovery policy.
- Session revocation on every credential/role/account change and complete inactive/expired/revoked-session integration tests.
- Audit remaining client-supplied identity/role inputs and remove trust in them.
- Audit static public content, local engine/control processes and desktop IPC. Interactive docs and OpenAPI are disabled by default in this slice.
- Native Windows storage write-path/reparse protections and filesystem permission/ACL review, beyond the media-read handle implementation already present.
- Audit any future launcher or external process supervisor before allowing it to start the backend; every checked-in backend/frontend launcher and dev configuration now uses loopback.
- Run the full Muse independent security review and threat-model pass.

## Proposed next slice

A separate Draft PR for the handler-to-service authorization matrix: classify every registered route, trace it through services and side effects, define explicit principal/role/project/IP scopes, then enforce and test those scopes route by route. Do not weaken the global authentication gate or widen anonymous exceptions to make old client flows pass.
