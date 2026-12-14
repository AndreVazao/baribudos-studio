from __future__ import annotations

import base64
import os
import platform
import secrets
import signal
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict

from studio_core.core.models import now_iso
from studio_core.core.storage import read_json, write_json
from studio_core.services.local_engine_security import resolve_engine_path, secure_engine_directory, spawn_fixed_process, validate_engine_install_root, validate_loopback_api_url

LOCAL_AI_STATUS_FILE = "data/local_ai_status.json"
LOCAL_ENGINE_STATE_FILE = "data/local_engine_state.json"
_ENGINE_TOKENS: Dict[str, str] = {}


def get_engine_auth_token(provider: str) -> str:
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


def _load_local_ai_status() -> Dict[str, Any]:
    return _safe_dict(read_json(LOCAL_AI_STATUS_FILE, {}))


def _load_engine_state() -> Dict[str, Any]:
    return _safe_dict(read_json(LOCAL_ENGINE_STATE_FILE, {}))


def _save_engine_state(state: Dict[str, Any]) -> None:
    write_json(LOCAL_ENGINE_STATE_FILE, state)


def _http_status(url: str, authorization: str) -> int:
    req = urllib.request.Request(url, headers={"Authorization": authorization}, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=5) as response:
            return int(getattr(response, "status", 200))
    except urllib.error.HTTPError as exc:
        return int(exc.code)
    except Exception:
        return 0


def _check_http(url: str, provider: str = "") -> bool:
    token = _ENGINE_TOKENS.get(provider)
    if not token:
        return False
    valid = base64.b64encode(f"baribudos:{token}".encode("utf-8")).decode("ascii")
    invalid = base64.b64encode(b"baribudos:invalid-probe-token").decode("ascii")
    valid_status = _http_status(url, f"Basic {valid}")
    invalid_status = _http_status(url, f"Basic {invalid}")
    # A running but unauthenticated upstream must never be accepted as our engine.
    return 200 <= valid_status < 400 and invalid_status == 401


def _provider_runtime_url(provider: str, status: Dict[str, Any]) -> str:
    providers = _safe_dict(status.get("providers", {}))

    if provider == "automatic1111":
        return validate_loopback_api_url(_safe_text(_safe_dict(providers.get("automatic1111", {})).get("api_url", "http://127.0.0.1:7860")))
    if provider == "stable_diffusion":
        return validate_loopback_api_url(_safe_text(_safe_dict(providers.get("comfyui", {})).get("api_url", "http://127.0.0.1:8188")))
    return ""


def _provider_health_path(provider: str) -> str:
    if provider == "automatic1111":
        return "/sdapi/v1/progress"
    if provider == "stable_diffusion":
        return "/system_stats"
    return ""


def is_provider_running(provider: str) -> Dict[str, Any]:
    status = _load_local_ai_status()
    base_url = _provider_runtime_url(provider, status)
    health_path = _provider_health_path(provider)

    if not base_url or not health_path:
        return {
            "ok": False,
            "provider": provider,
            "running": False,
            "reason": "provider_not_configured",
        }

    if provider == "stable_diffusion":
        return {"ok": False, "provider": provider, "running": False, "reason": "comfyui_authenticated_gateway_not_implemented"}
    running = _check_http(f"{base_url.rstrip('/')}{health_path}", provider)
    return {
        "ok": True,
        "provider": provider,
        "running": running,
        "url": f"{base_url.rstrip('/')}{health_path}",
    }



def start_provider(provider: str, timeout_seconds: int = 60) -> Dict[str, Any]:
    provider = _safe_text(provider)
    if provider == "stable_diffusion":
        raise ValueError("ComfyUI permanece desativado até existir gateway IPC autenticado.")
    if provider != "automatic1111":
        raise ValueError("Provider inválido para arranque local.")

    running_info = is_provider_running(provider)
    if running_info.get("running", False):
        return {
            "ok": True,
            "provider": provider,
            "already_running": True,
            "running": True,
        }

    status = _load_local_ai_status()
    if not status:
        raise ValueError("Local AI ainda não foi configurada.")

    paths = _safe_dict(status.get("paths", {}))
    root_value = _safe_text(paths.get("root", ""))
    if not root_value:
        raise ValueError("Raiz privada de motores não configurada.")
    secure_engine_directory(validate_engine_install_root(root_value))
    root_key = "comfyui_root" if provider == "stable_diffusion" else "automatic1111_root"
    provider_root = _safe_text(paths.get(root_key, ""))
    if not provider_root:
        raise ValueError("Raiz do motor local não configurada.")
    python_name = "python.exe" if _is_windows() else "python"
    python_path = resolve_engine_path(provider_root, "venv", "Scripts" if _is_windows() else "bin", python_name)
    entrypoint = "main.py" if provider == "stable_diffusion" else "launch.py"
    entry_path = resolve_engine_path(provider_root, entrypoint)
    token = secrets.token_urlsafe(32)
    argv = [str(python_path), str(entry_path), "--api", "--listen", "127.0.0.1", "--port", "7860", "--api-auth", f"baribudos:{token}"]
    env = {}
    _ENGINE_TOKENS[provider] = token
    try:
        process = spawn_fixed_process(argv, cwd=Path(provider_root).resolve(), env_overrides=env)
    except Exception:
        _ENGINE_TOKENS.pop(provider, None)
        raise

    started = time.time()
    while time.time() - started < timeout_seconds:
        time.sleep(2)
        check = is_provider_running(provider)
        if check.get("running", False):
            state = _load_engine_state()
            state[provider] = {
                "started_at": now_iso(),
                "pid": process.pid,
                "script_path": str(entry_path),
                "running": True,
            }
            _save_engine_state(state)

            return {
                "ok": True,
                "provider": provider,
                "already_running": False,
                "running": True,
                "pid": process.pid,
            }

    _ENGINE_TOKENS.pop(provider, None)
    state = _load_engine_state()
    state[provider] = {
        "started_at": now_iso(),
        "pid": process.pid,
        "script_path": str(entry_path),
        "running": False,
        "timeout": True,
    }
    _save_engine_state(state)

    return {
        "ok": False,
        "provider": provider,
        "running": False,
        "pid": process.pid,
        "timeout": True,
    }


def ensure_provider_running(provider: str) -> Dict[str, Any]:
    info = is_provider_running(provider)
    if info.get("running", False):
        return {
            "ok": True,
            "provider": provider,
            "running": True,
            "action": "already_running",
        }

    # Internal generation services may observe an engine, never launch one.
    # Process creation is reserved for the authenticated /start API operation.
    return {
        "ok": False,
        "provider": provider,
        "running": False,
        "action": "not_started",
        "reason": "engine_start_requires_authenticated_api",
    }


def stop_provider(provider: str) -> Dict[str, Any]:
    provider = _safe_text(provider)
    state = _load_engine_state()
    provider_state = _safe_dict(state.get(provider, {}))
    pid = provider_state.get("pid")

    if not pid:
        return {
            "ok": False,
            "provider": provider,
            "stopped": False,
            "reason": "pid_not_found",
        }

    try:
        process_id = int(pid)
        if process_id <= 0:
            raise ValueError("pid_invalid")
        os.kill(process_id, signal.SIGTERM)
    except Exception as exc:
        return {
            "ok": False,
            "provider": provider,
            "stopped": False,
            "reason": str(exc),
        }

    _ENGINE_TOKENS.pop(provider, None)
    state[provider] = {
        **provider_state,
        "running": False,
        "stopped_at": now_iso(),
    }
    _save_engine_state(state)

    return {
        "ok": True,
        "provider": provider,
        "stopped": True,
    }


def get_engine_manager_status() -> Dict[str, Any]:
    local_ai = _load_local_ai_status()
    engine_state = _load_engine_state()

    comfy = is_provider_running("stable_diffusion")
    a1111 = is_provider_running("automatic1111")

    return {
        "configured": bool(local_ai),
        "default_provider": _safe_text(local_ai.get("default_provider", "stable_diffusion")) or "stable_diffusion",
        "providers": {
            "stable_diffusion": {
                "running": bool(comfy.get("running", False)),
                "health": comfy,
                "state": _safe_dict(engine_state.get("stable_diffusion", {})),
            },
            "automatic1111": {
                "running": bool(a1111.get("running", False)),
                "health": a1111,
                "state": _safe_dict(engine_state.get("automatic1111", {})),
            },
        },
        "updated_at": now_iso(),
}
