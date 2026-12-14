"""Private per-engine credentials for local-only engine APIs."""
from __future__ import annotations

import base64
import json
import os
import secrets
import stat
import threading
from pathlib import Path
from typing import Any

from studio_core.core.config import APP_CONFIG
from studio_core.services.windows_acl import apply_windows_acl
from studio_core.services.local_engine_security import require_authenticated_engine_request

_ALLOWED_PROVIDERS = {"comfyui", "automatic1111", "coqui_tts", "xtts"}
_LOCK = threading.RLock()
_HARDENED_DIRECTORIES: set[str] = set()


def _assert_no_reparse(path: Path) -> None:
    absolute = Path(os.path.abspath(os.fspath(path.expanduser())))
    cursor = Path(absolute.anchor)
    for component in absolute.parts[1:]:
        cursor = cursor / component
        try:
            metadata = cursor.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(metadata.st_mode) or int(getattr(metadata, "st_file_attributes", 0)) & 0x400:
            raise RuntimeError("Private engine credential path cannot traverse links or reparse points.")


def _private_root() -> Path:
    configured = os.getenv("BARIBUDOS_PRIVATE_ROOT", "").strip()
    if configured:
        root = Path(configured).expanduser()
    else:
        if str(APP_CONFIG.environment or "").lower() in {"production", "prod"}:
            raise RuntimeError("BARIBUDOS_PRIVATE_ROOT is required in production.")
        root = APP_CONFIG.project_root / ".private"
    if not root.is_absolute():
        raise RuntimeError("Private engine credential root must be absolute.")
    _assert_no_reparse(root)
    root.mkdir(parents=True, exist_ok=True)
    _assert_no_reparse(root)
    resolved = root.resolve(strict=True)
    _assert_no_reparse(APP_CONFIG.storage_root.expanduser())
    storage = APP_CONFIG.storage_root.expanduser().resolve()
    try:
        resolved.relative_to(storage)
    except ValueError:
        pass
    else:
        raise RuntimeError("Private engine credentials cannot be stored in public storage.")
    return resolved


def _harden_private_root(root: Path) -> None:
    key = str(root)
    if key in _HARDENED_DIRECTORIES:
        return
    if os.name == "nt":
        apply_windows_acl(root, recursive=True, directory=True)
    else:
        root.chmod(0o700)
    _HARDENED_DIRECTORIES.add(key)


def get_engine_token(provider: str) -> str:
    require_authenticated_engine_request()
    name = str(provider or "").strip()
    if name not in _ALLOWED_PROVIDERS:
        raise ValueError("Unknown local engine provider.")
    with _LOCK:
        root = _private_root()
        _harden_private_root(root)
        token_file = root / "local-engine-tokens.json"
        _assert_no_reparse(token_file)
        values: dict[str, Any] = {}
        if token_file.exists():
            try:
                loaded = json.loads(token_file.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    values = loaded
            except (OSError, ValueError):
                raise RuntimeError("Private local engine credentials are unreadable.") from None
        token = values.get(name)
        if not isinstance(token, str) or len(token) < 40:
            token = secrets.token_urlsafe(48)
            values[name] = token
            temporary = root / f".local-engine-tokens.{secrets.token_hex(8)}.tmp"
            try:
                with temporary.open("x", encoding="utf-8") as handle:
                    handle.write(json.dumps(values, sort_keys=True))
                _assert_no_reparse(temporary)
                if os.name != "nt":
                    temporary.chmod(0o600)
                temporary.replace(token_file)
                if os.name != "nt":
                    token_file.chmod(0o600)
                else:
                    apply_windows_acl(token_file, directory=False)
            finally:
                temporary.unlink(missing_ok=True)
        return token


def bearer_auth_headers(provider: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {get_engine_token(provider)}"}


def basic_auth_headers(provider: str) -> dict[str, str]:
    credential = f"baribudos:{get_engine_token(provider)}".encode("utf-8")
    encoded = base64.b64encode(credential).decode("ascii")
    return {"Authorization": f"Basic {encoded}"}
