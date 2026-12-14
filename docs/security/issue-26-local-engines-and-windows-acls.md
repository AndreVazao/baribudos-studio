# Local engines, IPC and Windows ACL boundary

## Authenticated control

- Local engine manager operations remain owner/admin-only in the operation authorization matrix.
- The service layer additionally requires a server-resolved principal and the exact operation tag/class from the global authorization matrix. Only the local-engine-manager, local-audio-engine-manager, illustration-generation, illustration-provider, voice-preview and audiobooks operations can reach engine controls; read-only routes cannot.
- Direct Python calls, startup hooks, and unauthenticated local processes cannot call the process-start/stop functions.
- Studio startup no longer launches AI/audio engines. Legacy bootstrap functions are non-spawning compatibility shims.
- Project production services may request an engine only while executing inside an authenticated API request; the API operation matrix must authorize that request before its handler runs.

## Process invocation

- Engine launch commands are authored by the service from a fixed provider allowlist.
- ComfyUI is launched behind a server-authored bearer-auth middleware; Automatic1111 receives API and UI Basic authentication; Coqui/XTTS FastAPI endpoints require bearer authentication.
- Engine credentials are generated per provider, stored in the private root with restrictive filesystem permissions/ACLs, and never written to logs or command-line arguments. Studio clients send the appropriate Authorization header.
- Windows .bat launch wrappers and cmd /c are not used to start engines.
- Launch uses the installed virtual-environment Python executable, a fixed entrypoint/module, and fixed loopback host/port arguments with shell=False.
- User/provider values are validated against exact allowlists and never interpolated into a command string.
- TTS servers generate output filenames themselves; request bodies cannot select arbitrary output paths. XTTS speaker files must be beneath the engine-managed voices root. Studio copies voice samples from its approved voice library and transfers generated audio from the engine outputs root into Studio storage using handle-relative, no-reparse file opens.
- Stop operations accept only a positive integer PID read from engine state and invoke taskkill with a fixed argv list and shell=False.

## Filesystem boundary

- Engine paths are derived from the configured installation root and fixed provider-relative components.
- Absolute roots are required. Traversal components, symlinks, and Windows reparse points are rejected before resolving child paths.
- Executables, entrypoints, model/output/voice directories must resolve beneath the configured engine installation root.
- A path that cannot be checked or resolved fails closed.

## Windows ACLs

- On Windows, the private session-store directory is hardened with icacls: inheritance is removed and full control is granted to the current Windows account, recursively for the private store.
- The local AI and audio installers apply the same restrictive ACL to the engine-owned subdirectories they create/manage, including model, output, voice and script directories.
- ACL operations use argument arrays, shell=False, bounded execution time and fail closed on non-zero exit.
- On non-Windows platforms the ACL helper is intentionally a no-op; POSIX permissions and symlink checks are separate controls and are not evidence of Windows DACL behavior.
- Windows ACL/reparse-point behavior must be confirmed by the Windows validation job. If that environment cannot exercise the relevant filesystem semantics, the result must be reported as unverified.

## Explicit limitation

The third-party engine HTTP APIs now require bearer/Basic authentication, and all Studio callers send those credentials. This blocks an ordinary local process that does not possess the engine credential. However, the credential file and child-process environment are protected by the current Windows account's ACL, not by a distinct per-process identity. Another process running as the same Windows account may be able to read the credential file or inspect the child process environment, then authenticate to the engine. More importantly, the third-party engine process itself still runs under the Studio user's OS identity and inherits that identity's filesystem access; Python-level path checks do not sandbox arbitrary engine/custom-node code. ACLs isolate other OS accounts, not processes sharing the same account. Strong containment requires a restricted token/AppContainer or dedicated service identity, explicit filesystem ACLs and network isolation, plus Windows-specific validation. This PR does not create OS accounts, alter the PC, or claim that full 'no unauthenticated local process can read/write outside authorized paths' guarantee.