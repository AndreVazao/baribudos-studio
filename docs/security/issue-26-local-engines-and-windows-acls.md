# Local engines, IPC and Windows ACL boundary

## Authenticated control

- Local engine manager operations remain owner/admin-only in the operation authorization matrix.
- The service layer additionally requires a server-resolved principal in the current request context. Direct Python calls, startup hooks, and unauthenticated local processes cannot call the process-start/stop functions.
- Studio startup no longer launches AI/audio engines. Legacy bootstrap functions are non-spawning compatibility shims.
- Project production services may request an engine only while executing inside an authenticated API request; the API operation matrix must authorize that request before its handler runs.

## Process invocation

- Engine launch commands are authored by the service from a fixed provider allowlist.
- Windows .bat launch wrappers and cmd /c are not used to start engines.
- Launch uses the installed virtual-environment Python executable, a fixed entrypoint/module, and fixed loopback host/port arguments with shell=False.
- User/provider values are validated against exact allowlists and never interpolated into a command string.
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

These controls authenticate Studio's process-management API and protect Studio-managed files. They do not prove that third-party engine HTTP servers themselves enforce bearer authentication against every other process running under the same Windows account. Engine endpoints remain loopback-bound by their launch arguments/configuration. A same-account local process may still be able to connect to a loopback engine port unless the engine provides its own authentication or an OS-level isolation boundary. Do not describe that stronger isolation as complete until independently verified.