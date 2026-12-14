from __future__ import annotations

import hmac
import os
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field

from studio_core.core.config import APP_CONFIG
from studio_core.core.models import User, UserCreate, UserPatch, UserPinPatch, now_iso
from studio_core.core.storage import append_json_item, list_json_items, update_json_item
from studio_core.services.auth_credentials import hash_pin, is_hashed_pin, validate_pin, verify_pin
from studio_core.services.auth_principal import AuthenticatedPrincipal, get_current_principal, require_roles
from studio_core.services.auth_sessions import SessionManager, SessionStoreError

router = APIRouter(prefix="/users", tags=["users"])
USERS_FILE = "data/users.json"
# A process-local PBKDF2 hash gives unknown/inactive accounts the same expensive
# verification path as accounts with modern hashed credentials.
_DUMMY_PIN_HASH = hash_pin("baribudos-dummy-pin-never-valid")


def _private_root() -> Path:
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
        raise SessionStoreError("private root must not be inside public storage")
    private_root.mkdir(parents=True, exist_ok=True)
    return private_root


def _session_manager() -> SessionManager:
    return SessionManager(_private_root() / "auth-sessions.sqlite3")


def public_user(user: dict) -> dict:
    allowed = ("id", "name", "role", "is_active", "created_at", "updated_at")
    return {key: user[key] for key in allowed if key in user}


def _validated_pin(value: str) -> str:
    try:
        return validate_pin(value)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _bearer_token(request: Request) -> str:
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise HTTPException(status_code=401, detail="Autenticação necessária.")
    return token.strip()


def _try_revoke_user_sessions(user_id: str) -> None:
    # The credential_version increment is the authoritative invalidation barrier.
    # Physical deletion is defense in depth; a transient cleanup failure cannot
    # make a prior session valid again.
    try:
        _session_manager().revoke_user(user_id)
    except (SessionStoreError, OSError):
        pass


class OwnerBootstrapPayload(BaseModel):
    bootstrap_token: str = Field(min_length=32, max_length=4096)
    name: str = Field(min_length=1, max_length=120)
    pin: str = Field(min_length=8, max_length=20)


class LoginPayload(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    pin: str = Field(min_length=1, max_length=128)


@router.get("", dependencies=[Depends(require_roles("owner", "admin"))])
def list_users() -> dict:
    return {"ok": True, "users": [public_user(user) for user in list_json_items(USERS_FILE)]}


@router.post("/bootstrap")
def bootstrap_owner(payload: OwnerBootstrapPayload) -> dict:
    """Create the first owner only when a deployment-provided one-time token is configured."""
    configured_token = os.getenv("BARIBUDOS_BOOTSTRAP_TOKEN", "").strip()
    if len(configured_token) < 32:
        raise HTTPException(status_code=503, detail="Bootstrap inicial não está configurado.")
    if not hmac.compare_digest(payload.bootstrap_token, configured_token):
        raise HTTPException(status_code=401, detail="Token de bootstrap inválido.")
    name = payload.name.strip()
    pin = _validated_pin(payload.pin)
    if not name:
        raise HTTPException(status_code=422, detail="Nome obrigatório.")

    lock_path = _private_root() / "owner-bootstrap.lock"
    try:
        lock_fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        raise HTTPException(status_code=409, detail="Bootstrap em curso; tente novamente.") from None
    except (OSError, RuntimeError):
        raise HTTPException(status_code=503, detail="Bootstrap inicial indisponível.") from None
    try:
        if list_json_items(USERS_FILE):
            raise HTTPException(status_code=409, detail="Bootstrap já concluído.")
        owner = User(name=name, role="owner", pin=hash_pin(pin), is_active=True)
        append_json_item(USERS_FILE, owner.model_dump())
        try:
            session = _session_manager().create(owner.id, credential_version=0)
        except (RuntimeError, OSError, ValueError):
            raise HTTPException(status_code=503, detail="Owner criado, mas sessão indisponível; faça login.") from None
        return {"ok": True, "user": public_user(owner.model_dump()), "session": session}
    finally:
        os.close(lock_fd)
        try:
            lock_path.unlink()
        except FileNotFoundError:
            pass


@router.post("", dependencies=[Depends(require_roles("owner", "admin"))])
def create_user(payload: UserCreate) -> dict:
    name = payload.name.strip()
    pin = _validated_pin(payload.pin)
    if not name:
        raise HTTPException(status_code=422, detail="Nome obrigatório.")
    user = User(name=name, role=payload.role, pin=hash_pin(pin), is_active=payload.is_active)
    append_json_item(USERS_FILE, user.model_dump())
    return {"ok": True, "user": public_user(user.model_dump())}


@router.patch("/{user_id}", dependencies=[Depends(require_roles("owner", "admin"))])
def patch_user(user_id: str, payload: UserPatch) -> dict:
    security_changed = False

    def updater(current: dict) -> dict:
        nonlocal security_changed
        updated = {**current, "updated_at": now_iso()}
        for field in ("name", "role", "is_active"):
            value = getattr(payload, field)
            if value is not None and value != current.get(field):
                updated[field] = value.strip() if field == "name" else value
                security_changed = True
        if security_changed:
            updated["credential_version"] = int(current.get("credential_version", 0)) + 1
        return updated

    try:
        user = update_json_item(USERS_FILE, user_id, updater)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if security_changed:
        _try_revoke_user_sessions(user_id)
    return {"ok": True, "user": public_user(user)}


@router.patch("/{user_id}/pin", dependencies=[Depends(require_roles("owner", "admin"))])
def patch_user_pin(user_id: str, payload: UserPinPatch) -> dict:
    pin = _validated_pin(payload.pin)

    def updater(current: dict) -> dict:
        return {
            **current,
            "pin": hash_pin(pin),
            "credential_version": int(current.get("credential_version", 0)) + 1,
            "updated_at": now_iso(),
        }

    try:
        user = update_json_item(USERS_FILE, user_id, updater)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    _try_revoke_user_sessions(user_id)
    return {"ok": True, "user": public_user(user)}


@router.post("/login")
def login(payload: LoginPayload) -> dict:
    name = payload.name.strip().casefold()
    pin = payload.pin.strip()
    if not name or not pin:
        raise HTTPException(status_code=401, detail="Credenciais inválidas.")
    manager = _session_manager()
    try:
        remaining = manager.check_login_lockout(name)
    except (SessionStoreError, OSError):
        raise HTTPException(status_code=503, detail="Serviço de autenticação indisponível.") from None
    if remaining:
        raise HTTPException(
            status_code=429,
            detail="Demasiadas tentativas. Aguarda antes de voltar a tentar.",
            headers={"Retry-After": str(remaining)},
        )

    user = next(
        (
            candidate for candidate in list_json_items(USERS_FILE)
            if str(candidate.get("name", "")).strip().casefold() == name
            and candidate.get("is_active") is True
        ),
        None,
    )
    stored = user.get("pin") if isinstance(user, dict) else ""
    if isinstance(stored, str) and is_hashed_pin(stored):
        pin_valid = verify_pin(pin, stored)
    else:
        # Legacy plaintext credentials are retained temporarily for migration,
        # but still pay the dummy PBKDF2 cost. Unknown and inactive accounts
        # execute this exact same path, avoiding a username timing oracle.
        dummy_valid = verify_pin(pin, _DUMMY_PIN_HASH)
        legacy_valid = bool(
            isinstance(user, dict)
            and isinstance(stored, str)
            and stored
            and hmac.compare_digest(pin.encode("utf-8"), stored.encode("utf-8"))
        )
        pin_valid = legacy_valid and dummy_valid
    if not pin_valid:
        try:
            lock_seconds = manager.record_login_failure(name)
        except (SessionStoreError, OSError):
            raise HTTPException(status_code=503, detail="Serviço de autenticação indisponível.") from None
        if lock_seconds:
            raise HTTPException(
                status_code=429,
                detail="Demasiadas tentativas. A conta fica temporariamente protegida.",
                headers={"Retry-After": str(lock_seconds)},
            )
        raise HTTPException(status_code=401, detail="Credenciais inválidas.")

    if not is_hashed_pin(stored):
        migrated_hash = hash_pin(pin)
        user_id = str(user.get("id", ""))
        try:
            user = update_json_item(
                USERS_FILE,
                user_id,
                lambda current: {**current, "pin": migrated_hash, "updated_at": now_iso()},
            )
        except ValueError:
            raise HTTPException(status_code=503, detail="Não foi possível migrar a credencial.") from None

    user_id = str(user.get("id", ""))
    credential_version = int(user.get("credential_version", 0))
    try:
        manager.record_login_success(name)
        session = manager.create(user_id, credential_version=credential_version)
    except (RuntimeError, OSError, ValueError):
        raise HTTPException(status_code=503, detail="Serviço de autenticação indisponível.") from None
    return {"ok": True, "user": public_user(user), "session": session}


@router.get("/me")
def get_current_user(request: Request) -> dict:
    """Return the active public user attached to the presented server session."""
    token = _bearer_token(request)
    try:
        manager = _session_manager()
        resolved = manager.resolve(token)
        if resolved is None:
            raise HTTPException(status_code=401, detail="Sessão inválida ou expirada.")
        user_id = str(resolved.get("user_id", ""))
        user = next(
            (candidate for candidate in list_json_items(USERS_FILE)
             if str(candidate.get("id", "")) == user_id),
            None,
        )
        if user is None or user.get("is_active") is not True:
            manager.revoke(token)
            raise HTTPException(status_code=401, detail="Conta inativa ou inexistente.")
        if int(resolved.get("credential_version", 0)) != int(user.get("credential_version", 0)):
            manager.revoke(token)
            raise HTTPException(status_code=401, detail="Credenciais alteradas; inicia uma nova sessão.")
        return {
            "ok": True,
            "user": public_user(user),
            "session_expires_at": resolved.get("expires_at"),
        }
    except HTTPException:
        raise
    except (RuntimeError, OSError, ValueError):
        raise HTTPException(status_code=503, detail="Serviço de autenticação indisponível.") from None


@router.post("/logout")
def logout(request: Request) -> dict:
    token = _bearer_token(request)
    try:
        revoked = _session_manager().revoke(token)
    except (RuntimeError, OSError):
        raise HTTPException(status_code=503, detail="Serviço de autenticação indisponível.") from None
    if not revoked:
        raise HTTPException(status_code=401, detail="Sessão inválida.")
    return {"ok": True}


@router.post("/{user_id}/sessions/revoke-all", dependencies=[Depends(require_roles("owner", "admin"))])
def revoke_all_user_sessions(user_id: str) -> dict:
    exists = any(str(user.get("id", "")) == user_id for user in list_json_items(USERS_FILE))
    if not exists:
        raise HTTPException(status_code=404, detail="Utilizador não encontrado.")
    try:
        revoked = _session_manager().revoke_user(user_id)
    except (SessionStoreError, OSError):
        raise HTTPException(status_code=503, detail="Serviço de autenticação indisponível.") from None
    return {"ok": True, "revoked_sessions": revoked}
