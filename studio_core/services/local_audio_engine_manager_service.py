from __future__ import annotations

import secrets
import platform
import shutil
import time
import urllib.request
from pathlib import Path
from typing import Any, Dict

from studio_core.core.config import APP_CONFIG
from studio_core.core.models import now_iso
from studio_core.core.storage import read_json, write_json
from studio_core.services.local_engine_security import resolve_engine_path, secure_engine_directory, validate_engine_install_root, spawn_fixed_process, validate_loopback_api_url
from studio_core.services.local_engine_manager_service import _process_create_time, _terminate_managed_process

LOCAL_AUDIO_STATUS_FILE = "data/local_audio_status.json"
LOCAL_AUDIO_ENGINE_STATE_FILE = "data/local_audio_engine_state.json"
_ENGINE_TOKENS: Dict[str, str] = {}


def get_audio_engine_auth_token(provider: str) -> str:
    token = _ENGINE_TOKENS.get(_safe_text(provider))
    if not token:
        raise RuntimeError("engine_start_requires_authenticated_api")
    return token


def _safe_dict(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _safe_text(value: Any) -> str:
    return str(value or "").strip()


def _is_windows() -> bool:
    return platform.system().lower().startswith("win")


def _command_exists(command: str) -> bool:
    return shutil.which(command) is not None


def _load_status() -> Dict[str, Any]:
    return _safe_dict(read_json(LOCAL_AUDIO_STATUS_FILE, {}))


def _load_state() -> Dict[str, Any]:
    return _safe_dict(read_json(LOCAL_AUDIO_ENGINE_STATE_FILE, {}))


def _save_state(state: Dict[str, Any]) -> None:
    write_json(LOCAL_AUDIO_ENGINE_STATE_FILE, state)


def _check_http(url: str, provider: str) -> bool:
    try:
        token = _ENGINE_TOKENS.get(provider, "")
        if not token:
            return False
        req = urllib.request.Request(
            url,
            headers={"Authorization": f"Bearer {token}"},
            method="GET",
        )
        with urllib.request.urlopen(req, timeout=5) as res:
            return 200 <= getattr(res, "status", 200) < 500
    except Exception:
        return False


def _provider_health_url(provider: str, status: Dict[str, Any]) -> str:
    providers = _safe_dict(status.get("providers", {}))
    entry = _safe_dict(providers.get(provider, {}))
    raw = _safe_text(entry.get("api_url"))
    return validate_loopback_api_url(raw) if raw else ""


def _provider_health_path(provider: str) -> str:
    if provider in {"coqui_tts", "xtts"}:
        return "/health/auth"
    return ""


def get_local_audio_engine_status() -> Dict[str, Any]:
    status = _load_status()
    state = _load_state()

    result = {
        "configured": bool(status),
        "default_provider": _safe_text(status.get("default_provider", "system_tts")) or "system_tts",
        "fallback_provider": _safe_text(status.get("fallback_provider", "system_tts")) or "system_tts",
        "requirements": _safe_dict(status.get("requirements", {})),
        "providers": {},
        "updated_at": now_iso(),
    }

    for provider in ["system_tts", "coqui_tts", "xtts"]:
        health_url = _provider_health_url(provider, status)
        health_path = _provider_health_path(provider)

        if provider == "system_tts":
            running = bool(_safe_dict(status.get("providers", {})).get("system_tts", {}).get("available", False))
            result["providers"][provider] = {
                "running": running,
                "health": {
                    "ok": running,
                    "url": "",
                },
                "state": _safe_dict(state.get(provider, {})),
            }
            continue

        url = f"{health_url.rstrip('/')}{health_path}" if health_url and health_path else ""
        running = _check_http(url, provider) if url else False

        result["providers"][provider] = {
            "running": running,
            "health": {
                "ok": running,
                "url": url,
            },
            "state": _safe_dict(state.get(provider, {})),
        }

    return result



def start_audio_provider(provider: str, timeout_seconds: int = 60) -> Dict[str, Any]:
    provider = _safe_text(provider)
    if provider not in {"coqui_tts", "xtts"}:
        raise ValueError("Provider de áudio inválido para arranque local.")

    status = _load_status()
    if not status:
        raise ValueError("Local Audio ainda não foi configurado.")

    current = get_local_audio_engine_status()
    provider_info = _safe_dict(_safe_dict(current.get("providers", {})).get(provider, {}))
    if bool(provider_info.get("running", False)):
        return {
            "ok": True,
            "provider": provider,
            "already_running": True,
            "running": True,
        }

    paths = _safe_dict(status.get("paths", {}))
    root_value = _safe_text(paths.get("root", ""))
    if not root_value:
        raise ValueError("Raiz privada de motores de áudio não configurada.")
    secure_engine_directory(validate_engine_install_root(root_value))
    root_key = "coqui_root" if provider == "coqui_tts" else "xtts_root"
    provider_root = _safe_text(paths.get(root_key, ""))
    if not provider_root:
        raise ValueError("Raiz do motor de áudio não configurada.")
    python_name = "python.exe" if _is_windows() else "python"
    python_path = resolve_engine_path(provider_root, "venv", "Scripts" if _is_windows() else "bin", python_name)
    server_name = "server_coqui.py" if provider == "coqui_tts" else "server_xtts.py"
    server_path = resolve_engine_path(provider_root, server_name)
    server_source = server_path.read_text(encoding="utf-8")
    if "_require_engine_auth" not in server_source or "BARIBUDOS_STORAGE_ROOT" not in server_source:
        raise ValueError("engine_server_requires_secure_reconfiguration")
    argv = [
        str(python_path), "-m", "uvicorn",
        f"{'server_coqui' if provider == 'coqui_tts' else 'server_xtts'}:app",
        "--host", "127.0.0.1",
        "--port", "8020" if provider == "coqui_tts" else "8030",
    ]
    root = _safe_text(paths.get("root", ""))
    token = secrets.token_urlsafe(32)
    env = {
        "BARIBUDOS_AUDIO_MODELS_ROOT": str(resolve_engine_path(root, "models")),
        "BARIBUDOS_AUDIO_OUTPUTS_ROOT": str(resolve_engine_path(root, "outputs")),
        "BARIBUDOS_STORAGE_ROOT": str(APP_CONFIG.storage_root.expanduser().resolve()),
        "BARIBUDOS_ENGINE_TOKEN": token,
    }
    if provider == "xtts":
        env["BARIBUDOS_AUDIO_VOICES_ROOT"] = str(resolve_engine_path(root, "voices"))
    _ENGINE_TOKENS[provider] = token
    process = None
    try:
        process = spawn_fixed_process(argv, cwd=Path(provider_root).resolve(), env_overrides=env)
        process_create_time = _process_create_time(process.pid)
    except Exception:
        _ENGINE_TOKENS.pop(provider, None)
        if process is not None:
            try:
                process.terminate()
                process.wait(timeout=2)
            except Exception:
                pass
        raise

    # Persist ownership immediately after spawn. The uvicorn module token is
    # checked with PID and creation time before any process termination.
    state = _load_state()
    entrypoint = 'server_coqui:app' if provider == 'coqui_tts' else 'server_xtts:app'
    state[provider] = {
        'started_at': now_iso(), 'pid': process.pid,
        'process_create_time': process_create_time, 'script_path': entrypoint,
        'entrypoint': entrypoint, 'running': True, 'starting': True,
    }
    try:
        _save_state(state)
    except Exception:
        _ENGINE_TOKENS.pop(provider, None)
        _terminate_managed_process(state[provider])
        raise

    started = time.time()
    while time.time() - started < timeout_seconds:
        time.sleep(2)
        check = get_local_audio_engine_status()
        provider_check = _safe_dict(_safe_dict(check.get("providers", {})).get(provider, {}))
        if bool(provider_check.get("running", False)):
            state = _load_state()
            state[provider] = {
                **_safe_dict(state.get(provider, {})),
                'started_at': now_iso(), 'pid': process.pid,
                'process_create_time': process_create_time,
                'script_path': entrypoint, 'entrypoint': entrypoint,
                'running': True, 'starting': False,
            }
            _save_state(state)
            return {
                "ok": True,
                "provider": provider,
                "already_running": False,
                "running": True,
                "pid": process.pid,
            }

    _ENGINE_TOKENS.pop(provider, None)
    state = _load_state()
    provider_state = _safe_dict(state.get(provider, {}))
    stopped = _terminate_managed_process(provider_state)
    state[provider] = {
        **provider_state, 'running': False, 'starting': False, 'timeout': True,
        'orphaned': not stopped.get('ok'), 'stop_error': stopped.get('reason'),
        'last_pid': process.pid if stopped.get('ok') else None,
        'pid': None if stopped.get('ok') else process.pid,
        'process_create_time': None if stopped.get('ok') else process_create_time,
        'stopped_at': now_iso() if stopped.get('ok') else None,
    }
    _save_state(state)

    return {
        "ok": False,
        "provider": provider,
        "running": False,
        "pid": process.pid,
        "timeout": True,
    }


def ensure_audio_provider_running(provider: str) -> Dict[str, Any]:
    if provider == "system_tts":
        status = get_local_audio_engine_status()
        info = _safe_dict(_safe_dict(status.get("providers", {})).get("system_tts", {}))
        return {
            "ok": bool(info.get("running", False)),
            "provider": provider,
            "running": bool(info.get("running", False)),
            "action": "checked",
        }

    current = get_local_audio_engine_status()
    provider_info = _safe_dict(_safe_dict(current.get("providers", {})).get(provider, {}))
    if bool(provider_info.get("running", False)):
        return {
            "ok": True,
            "provider": provider,
            "running": True,
            "action": "already_running",
        }

    # Internal synthesis services may observe an engine, never launch one.
    # Process creation is reserved for the authenticated /start API operation.
    return {
        "ok": False,
        "provider": provider,
        "running": False,
        "action": "not_started",
        "reason": "engine_start_requires_authenticated_api",
    }


def _finish_audio_stop(state: Dict[str, Any], provider: str, provider_state: Dict[str, Any]) -> None:
    state[provider] = {
        **provider_state,
        'last_pid': provider_state.get('pid') or provider_state.get('last_pid'),
        'pid': None, 'process_create_time': None, 'running': False,
        'starting': False, 'orphaned': False, 'stopped_at': now_iso(),
    }
    _save_state(state)
    _ENGINE_TOKENS.pop(provider, None)


def _stop_audio_provider_from_ledger(provider: str, *, fail_closed: bool) -> Dict[str, Any]:
    state = _load_state()
    provider_state = _safe_dict(state.get(provider, {}))
    if not provider_state.get('pid') and not provider_state.get('running'):
        _ENGINE_TOKENS.pop(provider, None)
        return {'ok': True, 'provider': provider, 'stopped': True, 'already_stopped': True}
    result = _terminate_managed_process(provider_state)
    _ENGINE_TOKENS.pop(provider, None)
    if not result.get('ok'):
        state[provider] = {**provider_state, 'orphaned': True, 'stop_error': result.get('reason', 'unknown')}
        _save_state(state)
        if fail_closed:
            raise RuntimeError('Audio engine shutdown could not prove process termination: ' + str(result.get('reason')))
        return {'ok': False, 'provider': provider, 'stopped': False, 'reason': result.get('reason')}
    _finish_audio_stop(state, provider, provider_state)
    return {'ok': True, 'provider': provider, 'stopped': True}


def stop_audio_provider(provider: str) -> Dict[str, Any]:
    provider = _safe_text(provider)
    if provider not in {'coqui_tts', 'xtts'}:
        raise ValueError('Provider de áudio inválido para paragem local.')
    return _stop_audio_provider_from_ledger(provider, fail_closed=False)


def reconcile_audio_engines_after_restart() -> Dict[str, Any]:
    results: Dict[str, Any] = {}
    for provider in ('coqui_tts', 'xtts'):
        result = _stop_audio_provider_from_ledger(provider, fail_closed=True)
        results[provider] = {'stopped': bool(result.get('stopped'))}
    return results


def shutdown_audio_engines() -> Dict[str, Any]:
    results: Dict[str, Any] = {}
    for provider in ('coqui_tts', 'xtts'):
        result = _stop_audio_provider_from_ledger(provider, fail_closed=True)
        results[provider] = {'stopped': bool(result.get('stopped'))}
    return results
