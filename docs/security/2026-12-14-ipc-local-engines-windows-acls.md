# Issue #26 — IPC, local engines and Windows ACL boundary

## Scope of this slice

This draft closes the remaining local-engine boundary work only where the implementation can enforce it safely. It does not authorize real family data, external publication, cloud providers or live production.

## Authentication and process creation

- Tauri exposes only the three native session-keyring commands (`get`, `set`, `clear`); it does not expose arbitrary filesystem or process execution commands. The desktop WebView CSP now restricts script sources and permits only the local Studio API and Tauri IPC as connection targets.

- Local engine start/stop routes remain owner/admin-only and are subject to the application-wide bearer-session gate and operation authorization matrix.
- FastAPI lifespan does not call `start_all()` or any engine launcher. The legacy `ai_runtime_bootstrap.start_all()` name is retained only for compatibility and is observation-only; it never creates directories or processes. The bootstrap only reports runtime directory/process presence.
- Internal illustration, audiobook and voice-preview services may inspect an engine, but their `ensure` calls no longer start processes. Process creation is reserved for the authenticated, operation-authorized engine-manager API.
- Process creation uses a fixed executable and argument vector, `shell=False`, a fixed working directory and no command string interpolation.
- Engine providers are selected from a closed allowlist. Parameters supplied by clients are never appended to process arguments.
- Automatic1111 starts with a fresh per-process Basic-auth credential. The credential remains in the Studio process memory and is used by the Studio client for API requests.
- Coqui and XTTS synthesis endpoints require an ephemeral bearer token. A server script without the new authentication gate is rejected at startup; rerun the authenticated local-audio setup to refresh an old generated server. Tokens remain in Studio process memory: after a Studio restart, stop any previous managed engine through its authenticated manager endpoint, then start it again to issue a fresh token.
- ComfyUI is deliberately fail-closed and cannot be started or used through the Studio until an authenticated IPC gateway exists. Its upstream local HTTP API does not provide the authentication boundary required by this project.

## Paths

- Engine installation roots must be absolute and inside the configured private Studio storage root.
- Executable, entrypoint, model, voice, output and server paths are resolved beneath the approved root.
- Parent traversal, symlink components and Windows reparse points are rejected.
- Coqui/XTTS output and speaker paths are restricted to existing paths inside the configured Studio storage root. The API does not accept a path that escapes that root.
- Engine API URLs are restricted to HTTP loopback addresses; remote hosts, credentials, query strings and arbitrary URL paths are rejected.

## Windows ACLs and platform verification

- On POSIX, the installer restricts the engine directory tree to owner-only directory permissions (`0700`).
- On Windows, the installer uses the operating system's `whoami.exe` to obtain the current user SID and `icacls.exe` with a fixed argument vector to remove inherited ACLs and grant full control only to that SID and SYSTEM across the engine directory tree.
- The ACL implementation is present, but a real Windows runtime ACL inspection has not been performed in this execution environment. Windows behavior is therefore **implemented but not independently verified on a real Windows host**. A Windows CI build is not equivalent to inspecting the resulting NTFS ACLs on the user's machine.
- Existing directories are secured and old unauthenticated start scripts are removed when the local engine installer is run again. No action is taken on André's computer by this change.

## Required negative tests

- Real FastAPI lifespan with a fake `ai_runtime/stable_diffusion/launch.py` present does not execute it and does not spawn any process.
- Authenticated owner request to the engine start API still dispatches to the manager service.
- Anonymous request to the engine start API is rejected.
- Provider strings containing shell metacharacters are rejected before process creation.
- Process creation is fixed-argv and shell-free.
- Traversal and paths outside the authorized storage root are rejected.
- Symlink/reparse components are rejected.
- Local audio server rejects missing/invalid bearer authentication and rejects output traversal.
- ComfyUI cannot start until its authenticated gateway exists.

## Explicit residuals

1. ComfyUI remains disabled until a separately reviewed authenticated gateway can protect its command and read/write APIs.
2. NTFS ACL behavior requires a real Windows host verification; code and CI alone do not prove the effective ACL on André's machine.
3. No real data, real voice credentials, live provider, publication, cloud generation or user-PC operation is authorized by this draft.
4. Managed engine token recovery across a Studio process restart is not implemented; use authenticated stop then start to rotate the process token. This lifecycle needs an end-to-end restart test.
5. Issue #26 must remain open until the independent Muse review, all exact-SHA checks, Windows ACL runtime inspection, the engine restart lifecycle test, and the ComfyUI gateway decision are complete.
