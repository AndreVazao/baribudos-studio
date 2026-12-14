from __future__ import annotations

import os
import sys
from pathlib import Path

import uvicorn


def main() -> None:
    project_root = Path(__file__).resolve().parent.parent
    os.chdir(project_root)

    if str(project_root) not in sys.path:
        sys.path.insert(0, str(project_root))

    from studio_core.core.config import is_loopback_bind_host

    host = os.getenv("BARIBUDOS_HOST", os.getenv("HOST", "127.0.0.1"))
    if not is_loopback_bind_host(host):
        raise SystemExit("Baribudos Studio is local-only; BARIBUDOS_HOST must be loopback.")
    port = int(os.getenv("BARIBUDOS_PORT", "8787"))
    reload_enabled = os.getenv("BARIBUDOS_RELOAD", "0").strip() == "1"

    uvicorn.run(
        "studio_core.api.main:app",
        host=host,
        port=port,
        reload=reload_enabled,
        workers=1,
    )


if __name__ == "__main__":
    main()
