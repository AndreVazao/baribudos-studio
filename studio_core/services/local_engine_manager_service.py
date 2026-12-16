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
_PROCESS_STOP_TIMEOUT_SECONDS = 8.0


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
        with urllib.request.urlopen(req, timeout=3) as response:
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
    return 200 <= valid_status < 400 and invalid_status == 401


def _provider_runtime_url(provider: str, status: Dict[str, Any]) -> str:
    providers = _safe_dict(status.get("providers", {}))
    if provider == "automatic1111":
        return validate_loopback_api_url(_safe_text(_safe_dict(providers.get("automatic1111", {})).get("api_url", "http://127.0.0.1:7860")))
    return ""


def _provider_health_path(provider: str) -> str:
    if provider == "automatic1111":
        return "/sdapi/v1/progress"
    return ""


def is_provider_running(provider: str) -> Dict[str, Any]:
    provider = _safe_text(provider)
    if provider == "stable_diffusion":
        return {
            "ok": False, "provider": provider, "supported": False, "running": False,
            "reason": "not_supported_gateway_integration_deferred",
        }
    if provider != "automatic1111":
        return {"ok": False, "provider": provider, "supported": False, "running": False, "reason": "provider_not_supported"}
    status = _load_local_ai_status()
    base_url = _provider_runtime_url(provider, status)
    health_path = _provider_health_path(provider)
    if not base_url or not health_path:
        return {"ok": False, "provider": provider, "running": False, "reason": "provider_not_configured"}
    running = _check_http(f"{base_url.rstrip('/')}{health_path}", provider)
    return {"ok": True, "provider": provider, "running": running, "url": f"{base_url.rstrip('/')}{health_path}"}


def _process_create_time(pid: int) -> float:
    import psutil
    return float(psutil.Process(int(pid)).create_time())


def _process_identity(pid: int, expected_script: str, expected_create_time: float) -> bool:
    """Fail closed unless PID, process creation time and entrypoint all match our ledger."""
    try:
        import psutil
        process = psutil.Process(int(pid))
        if not process.is_running() or process.status() == psutil.STATUS_ZOMBIE:
            return False
        if abs(float(process.create_time()) - float(expected_create_time)) > 0.02:
            return False
        command = process.cmdline()
        if ":app" in expected_script:
            return expected_script in command
        expected = os.path.normcase(os.path.abspath(expected_script))
        return any(os.path.normcase(os.path.abspath(item)) == expected for item in command if item)
    except Exception:
        return False


def _terminate_managed_process(provider_state: Dict[str, Any], timeout: float = _PROCESS_STOP_TIMEOUT_SECONDS) -> Dict[str, Any]:
    pid = provider_state.get("pid")
    script_path = _safe_text(provider_state.get("script_path"))
    create_time = provider_state.get("process_create_time")
    if not pid:
        if provider_state.get("running"):
            return {"ok": False, "stopped": False, "reason": "managed_process_pid_missing"}
        return {"ok": True, "stopped": True, "already_stopped": True}
    if not script_path or create_time is None:
        return {"ok": False, "stopped": False, "reason": "managed_process_identity_missing"}
    try:
        import psutil
        try:
            process = psutil.Process(int(pid))
        except psutil.NoSuchProcess:
            return {"ok": True, "stopped": True, "already_stopped": True}
        if not _process_identity(int(pid), script_path, float(create_time)):
            if not process.is_running() or process.status() == psutil.STATUS_ZOMBIE:
                return {"ok": True, "stopped": True, "already_stopped": True}
            return {"ok": False, "stopped": False, "reason": "managed_process_identity_mismatch"}
        targets = process.children(recursive=True)
        targets.append(process)
        for target in targets:
            try:
                target.terminate()
            except psutil.NoSuchProcess:
                pass
        _gone, alive = psutil.wait_procs(targets, timeout=max(0.1, float(timeout)))
        for target in alive:
            try:
                target.kill()
            except psutil.NoSuchProcess:
                pass
        _gone, survivors = psutil.wait_procs(alive, timeout=max(0.1, float(timeout)))
        if survivors:
            return {"ok": False, "stopped": False, "reason": "managed_process_did_not_exit"}
        return {"ok": True, "stopped": True}
    except Exception as exc:
        return {"ok": False, "stopped": False, "reason": f"managed_process_stop_failed:{type(exc).__name__}"}


def _mark_stopped(state: Dict[str, Any], provider: str, provider_state: Dict[str, Any]) -> None:
    state[provider] = {
        **provider_state,
        "last_pid": provider_state.get("pid") or provider_state.get("last_pid"),
        "pid": None,
        "process_create_time": None,
        "running": False,
        "starting": False,
        "stopped_at": now_iso(),
        "orphaned": False,
    }
    _save_engine_state(state)
    _ENGINE_TOKENS.pop(provider, None)


def stop_provider(provider: str) -> Dict[str, Any]:
    provider = _safe_text(provider)
    if provider == "stable_diffusion":
        raise ValueError("ComfyUI não é suportado nesta versão; a integração futura exige gateway IPC autenticado.")
    if provider != "automatic1111":
        raise ValueError("Provider inválido para paragem local.")
    state = _load_engine_state()
    provider_state = _safe_dict(state.get(provider, {}))
    result = _terminate_managed_process(provider_state)
    _ENGINE_TOKENS.pop(provider, None)
    if not result.get("ok"):
        state[provider] = {**provider_state, "orphaned": True, "stop_error": result.get("reason", "unknown")}
        _save_engine_state(state)
        return {"ok": False, "provider": provider, "stopped": False, "reason": result.get("reason")}
    _mark_stopped(state, provider, provider_state)
    return {"ok": True, "provider": provider, "stopped": True, "already_stopped": bool(result.get("already_stopped", False))}


def reconcile_managed_engines_after_restart() -> Dict[str, Any]:
    """Stop only processes proven by the persisted PID/create-time/entrypoint ledger."""
    state = _load_engine_state()
    results: Dict[str, Any] = {}
    for provider in ("automatic1111",):
        provider_state = _safe_dict(state.get(provider, {}))
        if not provider_state.get("running") and not provider_state.get("pid"):
            _ENGINE_TOKENS.pop(provider, None)
            continue
        result = _terminate_managed_process(provider_state)
        _ENGINE_TOKENS.pop(provider, None)
        if not result.get("ok"):
            state[provider] = {**provider_state, "orphaned": True, "stop_error": result.get("reason", "unknown")}
            _save_engine_state(state)
            raise RuntimeError(f"Não foi possível reconciliar o motor {provider}: {result.get('reason')}")
        _mark_stopped(state, provider, provider_state)
        results[provider] = {"stopped": True}
    from studio_core.services.local_audio_engine_manager_service import reconcile_audio_engines_after_restart
    results["audio"] = reconcile_audio_engines_after_restart()
    return results


def shutdown_managed_engines() -> Dict[str, Any]:
    """Stop every ledgered engine before the Studio process exits."""
    state = _load_engine_state()
    results: Dict[str, Any] = {}
    for provider in ("automatic1111",):
        provider_state = _safe_dict(state.get(provider, {}))
        if not provider_state.get("running") and not provider_state.get("pid"):
            _ENGINE_TOKENS.pop(provider, None)
            continue
        result = _terminate_managed_process(provider_state)
        _ENGINE_TOKENS.pop(provider, None)
        if not result.get("ok"):
            state[provider] = {**provider_state, "orphaned": True, "stop_error": result.get("reason", "unknown")}
            _save_engine_state(state)
            raise RuntimeError(f"Fecho recusado: motor {provider} não parou de forma comprovada ({result.get('reason')}).")
        _mark_stopped(state, provider, provider_state)
        results[provider] = {"stopped": True}
    from studio_core.services.local_audio_engine_manager_service import shutdown_audio_engines
    results["audio"] = shutdown_audio_engines()
    return results


def start_provider(provider: str, timeout_seconds: int = 60) -> Dict[str, Any]:
    provider = _safe_text(provider)
    if provider == "stable_diffusion":
        raise ValueError("ComfyUI não é suportado nesta versão; a integração futura exige gateway IPC autenticado.")
    if provider != "automatic1111":
        raise ValueError("Provider inválido para arranque local.")

    state = _load_engine_state()
    previous = _safe_dict(state.get(provider, {}))
    if previous.get("pid") or previous.get("running"):
        # A previous Studio instance may have died before its shutdown hook.
        # Reconcile its ledgered process before issuing a fresh in-memory token.
        old = _terminate_managed_process(previous)
        _ENGINE_TOKENS.pop(provider, None)
        if not old.get("ok"):
            state[provider] = {**previous, "orphaned": True, "stop_error": old.get("reason", "unknown")}
            _save_engine_state(state)
            raise RuntimeError(f"Motor anterior não foi parado com segurança: {old.get('reason')}")
        _mark_stopped(state, provider, previous)

    status = _load_local_ai_status()
    if not status:
        raise ValueError("Local AI ainda não foi configurada.")
    paths = _safe_dict(status.get("paths", {}))
    root_value = _safe_text(paths.get("root", ""))
    if not root_value:
        raise ValueError("Raiz privada de motores não configurada.")
    secure_engine_directory(validate_engine_install_root(root_value))
    provider_root = _safe_text(paths.get("automatic1111_root", ""))
    if not provider_root:
        raise ValueError("Raiz do motor local não configurada.")
    python_path = resolve_engine_path(provider_root, "venv", "Scripts" if _is_windows() else "bin", "python.exe" if _is_windows() else "python")
    entry_path = resolve_engine_path(provider_root, "launch.py")
    token = secrets.token_urlsafe(32)
    argv = [str(python_path), str(entry_path), "--api", "--listen", "127.0.0.1", "--port", "7860", "--api-auth", f"baribudos:{token}"]
    _ENGINE_TOKENS[provider] = token
    try:
        process = spawn_fixed_process(argv, cwd=Path(provider_root).resolve(), env_overrides={})
        process_create_time = _process_create_time(process.pid)
    except Exception:
        _ENGINE_TOKENS.pop(provider, None)
        try:
            process.terminate()
            process.wait(timeout=2)
        except Exception:
            pass
        raise

    state = _load_engine_state()
    state[provider] = {
        "pid": process.pid,
        "process_create_time": process_create_time,
        "script_path": str(entry_path.resolve()),
        "running": True,
        "starting": True,
        "orphaned": False,
    }
    # Persist ownership immediately after spawn, before health polling. If the
    # Studio exits mid-startup, its next lifetime can still identify and stop it.
    try:
        _save_engine_state(state)
    except Exception:
        _ENGINE_TOKENS.pop(provider, None)
        _terminate_managed_process(state[provider])
        raise

    started = time.time()
    while time.time() - started < timeout_seconds:
        time.sleep(1)
        if is_provider_running(provider).get("running", False):
            state = _load_engine_state()
            state[provider] = {
                "started_at": now_iso(),
                "pid": process.pid,
                "process_create_time": process_create_time,
                "script_path": str(entry_path.resolve()),
                "running": True,
                "starting": False,
                "orphaned": False,
            }
            _save_engine_state(state)
            return {"ok": True, "provider": provider, "already_running": False, "running": True, "pid": process.pid}

        if process.poll() is not None:
            break

    timeout_state = {"pid": process.pid, "process_create_time": process_create_time, "script_path": str(entry_path.resolve()), "running": True}
    stopped = _terminate_managed_process(timeout_state)
    _ENGINE_TOKENS.pop(provider, None)
    state = _load_engine_state()
    state[provider] = {**timeout_state, "running": False, "timeout": True, "orphaned": not stopped.get("ok"), "stop_error": stopped.get("reason")}
    _save_engine_state(state)
    return {"ok": False, "provider": provider, "running": False, "pid": process.pid, "timeout": True, "stopped": bool(stopped.get("ok"))}


def ensure_provider_running(provider: str) -> Dict[str, Any]:
    provider = _safe_text(provider)
    if provider == "stable_diffusion":
        return {
            "ok": False, "provider": provider, "supported": False, "running": False,
            "action": "refused", "reason": "not_supported_gateway_integration_deferred",
        }
    if provider != "automatic1111":
        return {
            "ok": False, "provider": provider, "supported": False, "running": False,
            "action": "refused", "reason": "provider_not_supported",
        }
    info = is_provider_running(provider)
    if info.get("running", False):
        return {"ok": True, "provider": provider, "running": True, "action": "already_running"}
    return {"ok": False, "provider": provider, "running": False, "action": "not_started", "reason": "engine_start_requires_authenticated_api"}


def get_engine_manager_status() -> Dict[str, Any]:
    local_ai = _load_local_ai_status()
    engine_state = _load_engine_state()
    a1111 = is_provider_running("automatic1111")
    default_provider = _safe_text(local_ai.get("default_provider", "automatic1111")) or "automatic1111"
    if default_provider == "stable_diffusion":
        default_provider = "automatic1111"
    return {
        "configured": bool(local_ai),
        "default_provider": default_provider,
        "providers": {
            "comfyui": {
                "supported": False, "enabled": False, "running": False,
                "reason": "not_supported_gateway_integration_deferred",
            },
            "automatic1111": {"supported": True, "enabled": True, "running": bool(a1111.get("running", False)), "health": a1111, "state": _safe_dict(engine_state.get("automatic1111", {}))},
        },
        "updated_at": now_iso(),
    }
