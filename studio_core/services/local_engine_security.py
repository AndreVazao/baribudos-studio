from __future__ import annotations

import csv
import ctypes
import io
import os
import stat
import subprocess
import ipaddress
from urllib.parse import urlsplit
from pathlib import Path
from typing import Mapping, Sequence

from studio_core.core.config import APP_CONFIG


def _is_reparse_or_link(path: Path) -> bool:
    info = path.lstat()
    attributes = getattr(info, "st_file_attributes", 0)
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    return path.is_symlink() or bool(attributes & reparse_flag)


def _assert_no_link_components(path: Path) -> Path:
    absolute = Path(os.path.abspath(os.fspath(path)))
    cursor = Path(absolute.anchor)
    for component in absolute.parts[1:]:
        cursor = cursor / component
        if not cursor.exists() and not cursor.is_symlink():
            raise ValueError("engine_path_component_missing")
        if _is_reparse_or_link(cursor):
            raise ValueError("engine_path_reparse_or_symlink")
    return absolute



def validate_engine_install_root(root_value: str | os.PathLike[str]) -> Path:
    raw = Path(root_value).expanduser()
    if not raw.is_absolute():
        raise ValueError("engine_root_must_be_absolute")
    candidate = Path(os.path.abspath(os.fspath(raw)))
    storage_root = APP_CONFIG.storage_root.expanduser().resolve()
    try:
        candidate.relative_to(storage_root)
    except ValueError as exc:
        raise ValueError("engine_root_outside_authorized_storage") from exc

    cursor = Path(candidate.anchor)
    for component in candidate.parts[1:]:
        cursor = cursor / component
        if cursor.exists() or cursor.is_symlink():
            if _is_reparse_or_link(cursor):
                raise ValueError("engine_path_reparse_or_symlink")
        else:
            break
    return candidate

def resolve_engine_path(root_value: str | os.PathLike[str], *parts: str) -> Path:
    raw_root = Path(root_value).expanduser()
    if not raw_root.is_absolute():
        raise ValueError("engine_root_must_be_absolute")
    root = _assert_no_link_components(raw_root)
    resolved_root = root.resolve(strict=True)
    storage_root = APP_CONFIG.storage_root.expanduser().resolve()
    try:
        resolved_root.relative_to(storage_root)
    except ValueError as exc:
        raise ValueError("engine_root_outside_authorized_storage") from exc

    candidate = root.joinpath(*parts)
    if any(part in {"", ".", ".."} for part in parts):
        raise ValueError("engine_path_traversal")
    _assert_no_link_components(candidate)
    resolved = candidate.resolve(strict=True)
    try:
        resolved.relative_to(resolved_root)
    except ValueError as exc:
        raise ValueError("engine_path_outside_root") from exc
    return resolved




def validate_loopback_api_url(raw: str) -> str:
    value = str(raw or "").strip()
    parsed = urlsplit(value)
    host = (parsed.hostname or "").strip("[]").lower()
    if (
        parsed.scheme != "http"
        or not parsed.netloc
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
        or not host
    ):
        raise ValueError("engine_api_url_invalid")
    if host != "localhost":
        try:
            if not ipaddress.ip_address(host).is_loopback:
                raise ValueError("engine_api_url_must_be_loopback")
        except ValueError as exc:
            if str(exc) == "engine_api_url_must_be_loopback":
                raise
            raise ValueError("engine_api_url_must_be_loopback") from exc
    if parsed.port is not None and not 1 <= parsed.port <= 65535:
        raise ValueError("engine_api_url_port_invalid")
    authority_host = f"[{host}]" if ":" in host else host
    return f"http://{authority_host}:{parsed.port}" if parsed.port else f"http://{authority_host}"

def secure_engine_directory(path: str | os.PathLike[str]) -> None:
    directory = Path(path)
    _assert_no_link_components(directory)
    if os.name != "nt":
        for current, child_dirs, _files in os.walk(directory, followlinks=False):
            current_path = Path(current)
            os.chmod(current_path, 0o700)
            for child in child_dirs:
                child_path = current_path / child
                if child_path.is_symlink():
                    raise ValueError("engine_path_reparse_or_symlink")
        return

    system_buffer = ctypes.create_unicode_buffer(32768)
    system_length = ctypes.windll.kernel32.GetSystemDirectoryW(system_buffer, len(system_buffer))
    if not system_length or system_length >= len(system_buffer):
        raise OSError("windows_system_directory_unavailable")
    system_root = Path(system_buffer.value)
    whoami = system_root / "whoami.exe"
    icacls = system_root / "icacls.exe"
    if not whoami.is_file() or not icacls.is_file():
        raise OSError("windows_acl_tools_unavailable")
    _assert_no_link_components(whoami)
    _assert_no_link_components(icacls)
    identity = subprocess.run(
        [str(whoami), "/user", "/fo", "csv", "/nh"],
        shell=False,
        check=True,
        capture_output=True,
        text=True,
        timeout=10,
    )
    rows = list(csv.reader(io.StringIO(identity.stdout)))
    if not rows or len(rows[0]) < 2 or not rows[0][1].startswith("S-1-"):
        raise OSError("windows_current_user_sid_unavailable")
    user_sid = rows[0][1]
    subprocess.run(
        [str(icacls), str(directory), "/reset", "/T", "/C"],
        shell=False,
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    subprocess.run(
        [
            str(icacls), str(directory), "/inheritance:r", "/grant:r",
            f"*{user_sid}:(OI)(CI)F", "*S-1-5-18:(OI)(CI)F", "/T", "/C",
        ],
        shell=False,
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )

def spawn_fixed_process(
    argv: Sequence[str | os.PathLike[str]],
    *,
    cwd: Path,
    env_overrides: Mapping[str, str] | None = None,
) -> subprocess.Popen:
    if not argv:
        raise ValueError("engine_command_empty")
    executable = Path(argv[0])
    if not executable.is_absolute() or not executable.is_file():
        raise ValueError("engine_executable_not_authorized")
    _assert_no_link_components(executable)
    _assert_no_link_components(cwd)
    environment = os.environ.copy()
    if env_overrides:
        environment.update({str(key): str(value) for key, value in env_overrides.items()})
    return subprocess.Popen(
        [os.fspath(item) for item in argv],
        shell=False,
        cwd=os.fspath(cwd),
        env=environment,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        start_new_session=(os.name != "nt"),
        creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) if os.name == "nt" else 0,
    )
