"""Fail-closed local engine process and path boundary helpers."""
from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path
import secrets
from typing import Sequence

from studio_core.services.auth_principal import current_request_authorization, current_request_principal


class LocalEngineSecurityError(PermissionError):
    """Raised when a local engine action is outside an authenticated API request."""


def require_authenticated_engine_request() -> None:
    principal = current_request_principal()
    if principal is None or not principal.user_id.strip():
        raise LocalEngineSecurityError("Local engines can only be controlled by an authenticated API request.")
    if str(principal.role or "").strip().lower() not in {"owner", "admin", "editor", "creator"}:
        raise LocalEngineSecurityError("This authenticated role is not authorized to use local engines.")
    authorization = current_request_authorization()
    if authorization is None:
        raise LocalEngineSecurityError("Local engine control requires an authorized operation-matrix context.")
    tag, operation_class, _path = authorization
    allowed_tags = {
        "local-engine-manager", "local-audio-engine-manager",
        "illustration-generation", "illustration-provider",
        "voice-preview", "audiobooks",
    }
    if tag not in allowed_tags or operation_class not in {"administration", "production"}:
        raise LocalEngineSecurityError("The current API operation is not authorized to control local engines.")


def _assert_no_reparse_components(path: Path) -> None:
    absolute = Path(os.path.abspath(os.fspath(path.expanduser())))
    cursor = Path(absolute.anchor)
    for component in absolute.parts[1:]:
        cursor = cursor / component
        try:
            metadata = cursor.lstat()
        except FileNotFoundError:
            continue
        attributes = int(getattr(metadata, "st_file_attributes", 0))
        if stat.S_ISLNK(metadata.st_mode) or attributes & 0x400:
            raise LocalEngineSecurityError("Symbolic links and Windows reparse points are not allowed.")


def resolve_engine_path(root: str | Path, *parts: str, must_exist: bool = True) -> Path:
    """Resolve a fixed child path beneath an install root without traversing links."""
    raw_root = Path(root).expanduser()
    if any(part in {"..", "."} for part in raw_root.parts) or "\x00" in os.fspath(raw_root):
        raise LocalEngineSecurityError("Engine installation root contains traversal components.")
    if not raw_root.is_absolute():
        raise LocalEngineSecurityError("Engine installation root must be absolute.")
    _assert_no_reparse_components(raw_root)
    trusted_root = raw_root.resolve(strict=True)
    candidate = trusted_root.joinpath(*parts)
    if any(part in {"", ".", ".."} or "\x00" in part for part in parts):
        raise LocalEngineSecurityError("Invalid engine path component.")
    _assert_no_reparse_components(candidate)
    resolved = candidate.resolve(strict=must_exist)
    try:
        resolved.relative_to(trusted_root)
    except ValueError as exc:
        raise LocalEngineSecurityError("Engine path escapes its approved installation root.") from exc
    return resolved


def spawn_fixed_argv(argv: Sequence[str], *, cwd: Path, env: dict[str, str]):
    """Start an engine with a server-authored argv list; never invoke a shell."""
    require_authenticated_engine_request()
    if not argv or any(not isinstance(value, str) or not value for value in argv):
        raise LocalEngineSecurityError("Invalid fixed engine command.")
    return subprocess.Popen(
        list(argv),
        cwd=str(cwd),
        env=env,
        shell=False,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) if os.name == "nt" else 0,
        start_new_session=os.name != "nt",
    )



def write_engine_guard_file(root: str | Path, relative_parts: Sequence[str], content: str) -> Path:
    """Atomically write a server-authored guard file beneath an engine root."""
    if not relative_parts:
        raise LocalEngineSecurityError("Guard file path is empty.")
    parent = resolve_engine_path(root, *relative_parts[:-1], must_exist=False)
    parent.mkdir(parents=True, exist_ok=True)
    _assert_no_reparse_components(parent)
    target = resolve_engine_path(root, *relative_parts, must_exist=False)
    temporary = parent / f".baribudos-{secrets.token_hex(8)}.tmp"
    try:
        temporary.write_text(content, encoding="utf-8")
        _assert_no_reparse_components(temporary)
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
    return resolve_engine_path(root, *relative_parts, must_exist=True)
