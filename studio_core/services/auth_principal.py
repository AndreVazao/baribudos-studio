"""Resolve an authenticated principal exclusively from a server-side session.

The caller's user ID and role are never accepted as identity claims. The session
store is deliberately placed outside APP_CONFIG.storage_root, which is mounted
by the Studio API for static media compatibility.
"""
from __future__ import annotations

import os
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from studio_core.core.config import APP_CONFIG
from studio_core.core.storage import get_json_item
from studio_core.services.auth_sessions import SessionManager, SessionStoreError


_bearer = HTTPBearer(auto_error=False)


def current_request_principal() -> "AuthenticatedPrincipal | None":
    """Return the principal resolved for the current API request, never a client claim."""
    return _REQUEST_PRINCIPAL.get()


@dataclass(frozen=True, slots=True)
class AuthenticatedPrincipal:
    user_id: str
    name: str
    role: str


_REQUEST_PRINCIPAL: ContextVar[AuthenticatedPrincipal | None] = ContextVar("baribudos_request_principal", default=None)
_REQUEST_AUTHORIZATION: ContextVar[tuple[str, str, str] | None] = ContextVar("baribudos_request_authorization", default=None)


def set_current_request_principal(principal: "AuthenticatedPrincipal") -> None:
    """Bind the verified server-side principal to the current request context."""
    _REQUEST_PRINCIPAL.set(principal)


def current_request_authorization() -> tuple[str, str, str] | None:
    """Return the operation tag/class/path authorized for the current request."""
    return _REQUEST_AUTHORIZATION.get()


def set_current_request_authorization(tag: str, operation_class: str, path: str) -> None:
    """Set the server-derived authorization context after the global matrix runs."""
    _REQUEST_AUTHORIZATION.set((str(tag), str(operation_class), str(path)))




def _session_manager() -> SessionManager:
    configured_root = os.getenv("BARIBUDOS_PRIVATE_ROOT", "").strip()
    if configured_root:
        private_root = Path(configured_root).expanduser().resolve()
    else:
        if APP_CONFIG.environment.lower() in {"production", "prod"}:
            raise SessionStoreError("BARIBUDOS_PRIVATE_ROOT must be configured outside public storage")
        private_root = (APP_CONFIG.project_root / ".private").resolve()

    storage_root = APP_CONFIG.storage_root.expanduser().resolve()
    try:
        private_root.relative_to(storage_root)
    except ValueError:
        pass
    else:
        raise SessionStoreError("private session root must not be inside public storage")

    return SessionManager(private_root / "auth-sessions.sqlite3")


async def get_current_principal(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> AuthenticatedPrincipal:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Autenticação necessária.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        session = _session_manager().resolve(credentials.credentials)
    except (SessionStoreError, OSError):
        raise HTTPException(status_code=503, detail="Serviço de autenticação indisponível.") from None

    if session is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Sessão inválida ou expirada.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    session_user_id = (
        str(session.get("user_id", "")).strip()
        if isinstance(session, dict)
        else ""
    )
    if not session_user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Sessão inválida ou expirada.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    user = get_json_item("data/users.json", session_user_id)
    persisted_user_id = str(user.get("id", "")).strip() if isinstance(user, dict) else ""
    # Fail closed: legacy/malformed account records without an explicit boolean
    # active flag must not be treated as enabled. A migration must set this
    # field deliberately before those accounts can authenticate.
    active_status = user.get("is_active") if isinstance(user, dict) else None
    if (
        not isinstance(user, dict)
        or persisted_user_id != session_user_id
        or active_status is not True
    ):
        try:
            _session_manager().revoke(credentials.credentials)
        except (SessionStoreError, OSError):
            pass
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Conta inativa, sem estado ativo válido ou inexistente.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    stored_version = int(user.get("credential_version", 0))
    session_version = int(session.get("credential_version", 0))
    if session_version != stored_version:
        try:
            _session_manager().revoke(credentials.credentials)
        except (SessionStoreError, OSError):
            pass
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Credenciais alteradas; inicia uma nova sessão.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    name = user.get("name")
    role = user.get("role")
    principal = AuthenticatedPrincipal(
        user_id=session_user_id,
        name=name.strip() if isinstance(name, str) else "",
        role=role.strip() if isinstance(role, str) and role.strip() else "viewer",
    )
    _REQUEST_PRINCIPAL.set(principal)
    return principal


# The only anonymous API operations are deliberately enumerated here. Every
# other /api request must resolve a live server-side session before its handler.
_PUBLIC_API_EXACT = {
    ("GET", "/api/health"),                 # Minimal liveness; no private state.
    ("POST", "/api/users/login"),           # Exchanges credentials for an opaque session.
    ("POST", "/api/users/bootstrap"),       # One-time bootstrap token is verified by the handler.
}


def _is_explicit_public_api_request(method: str, path: str) -> bool:
    normalized_method = str(method or "").upper()
    if (normalized_method, path) in _PUBLIC_API_EXACT:
        return True
    # Public bytes are available only through the published-asset handler,
    # which independently checks registry status == "published".
    if normalized_method == "GET":
        parts = path.split("/")
        if (
            len(parts) == 6
            and parts[:4] == ["", "api", "public", "assets"]
            and parts[5] == "file"
            and parts[4]
            and all(character.isalnum() or character == "-" for character in parts[4])
        ):
            return True
    return False


async async def require_api_auth(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> AuthenticatedPrincipal | None:
    """Application-wide deny-by-default API authentication dependency."""
    if _is_explicit_public_api_request(request.method, request.url.path):
        return None
    principal = await get_current_principal(credentials)
    _REQUEST_PRINCIPAL.set(principal)
    return principal


def require_roles(*allowed_roles: str):
    normalized = frozenset(str(role).strip().lower() for role in allowed_roles if str(role).strip())

    async def dependency(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> AuthenticatedPrincipal:
        _REQUEST_PRINCIPAL.set(principal)
        if principal.role.strip().lower() not in normalized:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Permissão insuficiente.")
        return principal

    return dependency
