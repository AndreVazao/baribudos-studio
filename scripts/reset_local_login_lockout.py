"""Clear one account's local login throttle without touching credentials or sessions."""
from __future__ import annotations

import argparse
import os
from pathlib import Path

from studio_core.core.config import APP_CONFIG
from studio_core.services.auth_sessions import SessionManager


def private_root() -> Path:
    configured = os.getenv("BARIBUDOS_PRIVATE_ROOT", "").strip()
    if configured:
        root = Path(configured).expanduser().resolve()
    else:
        if APP_CONFIG.environment.lower() in {"production", "prod"}:
            raise RuntimeError("BARIBUDOS_PRIVATE_ROOT tem de estar configurado.")
        root = (APP_CONFIG.project_root / ".private").resolve()
    storage = APP_CONFIG.storage_root.expanduser().resolve()
    try:
        root.relative_to(storage)
    except ValueError:
        pass
    else:
        raise RuntimeError("A diretoria privada não pode estar dentro do armazenamento público.")
    return root


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--username", required=True, help="Nome da conta cujo bloqueio local será limpo.")
    args = parser.parse_args()
    database = private_root() / "auth-sessions.sqlite3"
    if not database.is_file():
        raise SystemExit("Base de sessões privada não encontrada; nenhuma alteração efetuada.")
    changed = SessionManager(database).clear_login_lockout(args.username)
    print("Bloqueio local removido." if changed else "Não existia bloqueio ativo para essa conta.")


if __name__ == "__main__":
    main()
