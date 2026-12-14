"""Windows DACL hardening for private local application data."""
from __future__ import annotations

import getpass
import os
import subprocess
from pathlib import Path


def _is_windows() -> bool:
    return os.name == "nt"


def apply_windows_acl(path: str | Path, *, recursive: bool = False, directory: bool = False) -> bool:
    """Restrict a controlled path to the current Windows account using icacls.

    Returns False on non-Windows platforms; those platforms are not evidence of
    Windows ACL behavior. The caller must fail closed when this returns/raises.
    """
    if not _is_windows():
        return False
    target = Path(path).expanduser()
    if not target.exists():
        raise OSError("ACL target does not exist.")
    username = getpass.getuser().strip()
    domain = os.environ.get("USERDOMAIN", "").strip()
    account = f"{domain}\\{username}" if domain and domain not in {".", "?"} else username
    if not account or "\x00" in account:
        raise OSError("Current Windows account could not be resolved.")
    permission = f"{account}:(OI)(CI)F" if directory else f"{account}:F"
    command = ["icacls", str(target), "/inheritance:r", "/grant:r", permission]
    if recursive:
        command.extend(["/T", "/C"])
    completed = subprocess.run(
        command,
        shell=False,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    if completed.returncode != 0:
        raise OSError("Windows ACL hardening failed.")
    return True
