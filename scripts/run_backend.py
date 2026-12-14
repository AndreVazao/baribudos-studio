from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


def main() -> int:
    project_root = Path(__file__).resolve().parent.parent
    if str(project_root) not in sys.path:
        sys.path.insert(0, str(project_root))

    from studio_core.core.config import is_loopback_bind_host

    host = os.getenv("BARIBUDOS_HOST", "127.0.0.1")
    if not is_loopback_bind_host(host):
        raise SystemExit("Baribudos Studio is local-only; BARIBUDOS_HOST must be loopback.")

    cmd = [
        sys.executable,
        "-m",
        "uvicorn",
        "studio_core.api.main:app",
        "--host",
        host,
        "--port",
        "8787",
    ]
    return subprocess.call(cmd)


if __name__ == "__main__":
    raise SystemExit(main())
