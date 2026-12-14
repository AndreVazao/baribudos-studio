from __future__ import annotations

import os
import shutil
import platform
import shutil
import subprocess
import time
import urllib.request
from pathlib import Path
from uuid import uuid4
from urllib.parse import urlsplit
from typing import Any, Dict

from studio_core.core.config import APP_CONFIG, resolve_storage_path
from studio_core.core.models import now_iso
from studio_core.core.storage import read_json, write_json
from studio_core.services.local_engine_auth import bearer_auth_headers, get_engine_token
from studio_core.services.local_engine_security import require_authenticated_engine_request, resolve_engine_path, spawn_fixed_argv, _assert_no_reparse_components
from studio_core.services.secure_media_stream import _open_beneath

LOCAL_AUDIO_STATUS_FILE = "data/local_audio_status.json"
LOCAL_AUDIO_ENGINE_STATE_FILE = "data/local_audio_engine_state.json"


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
        req = urllib.request.Request(url, headers=bearer_auth_headers(provider), method="GET")
        with urllib.request.urlopen(req, timeout=5) as res:
            return 200 <= getattr(res, "status", 200) < 300
    except Exception:
        return False


def _provider_health_url(provider: str, status: Dict[str, Any]) -> str:
    expected_port = {"coqui_tts": 8020, "xtts": 8030}.get(provider)
    if expected_port is None:
        return ""
    providers = _safe_dict(status.get("providers", {}))
    entry = _safe_dict(providers.get(provider, {}))
    raw_url = _safe_text(entry.get("api_url"))
    try:
        parsed = urlsplit(raw_url)
        if (
            parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost"}
            or parsed.port != expected_port or parsed.username is not None
            or parsed.password is not None or parsed.path not in {"", "/"}
            or parsed.query or parsed.fragment
        ):
            return ""
    except ValueError:
        return ""
    return raw_url


def _provider_health_path(provider: str) -> str:
    if provider == "coqui_tts":
        return "/docs"
    if provider == "xtts":
        return "/docs"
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


def _audio_engine_command(provider: str, status: Dict[str, Any]) -> tuple[list[str], Path, dict[str, str]]:
    paths = _safe_dict(status.get("paths", {}))
    root_raw = _safe_text(paths.get("root", ""))
    if not root_raw:
        raise ValueError("Raiz de instalação de áudio inválida.")
    root = Path(root_raw).expanduser()
    if provider not in {"coqui_tts", "xtts"}:
        raise ValueError("Provider de áudio inválido para arranque local.")
    engine_root = resolve_engine_path(root, provider)
    python = resolve_engine_path(engine_root, "venv", "Scripts" if _is_windows() else "bin", "python.exe" if _is_windows() else "python")
    module_name = "server_coqui:app" if provider == "coqui_tts" else "server_xtts:app"
    port = "8020" if provider == "coqui_tts" else "8030"
    env = os.environ.copy()
    env["BARIBUDOS_ENGINE_BEARER_TOKEN"] = get_engine_token(provider)
    env["BARIBUDOS_AUDIO_MODELS_ROOT"] = str(resolve_engine_path(root, "models"))
    env["BARIBUDOS_AUDIO_OUTPUTS_ROOT"] = str(resolve_engine_path(root, "outputs"))
    if provider == "xtts":
        env["BARIBUDOS_AUDIO_VOICES_ROOT"] = str(resolve_engine_path(root, "voices"))
    argv = [str(python), "-m", "uvicorn", module_name, "--host", "127.0.0.1", "--port", port]
    return argv, engine_root, env


def prepare_engine_speaker_wav(source_path: str) -> str:
    """Copy an approved Studio voice sample into the engine's private voice root."""
    require_authenticated_engine_request()
    status = _load_status()
    paths = _safe_dict(status.get("paths", {}))
    root_raw = _safe_text(paths.get("root", ""))
    if not root_raw:
        raise ValueError("Raiz de instalação de áudio inválida.")
    raw_source_root = resolve_storage_path("voice_library").expanduser()
    _assert_no_reparse_components(raw_source_root)
    source_root = raw_source_root.resolve(strict=True)
    raw_source = Path(_safe_text(source_path)).expanduser()
    if not raw_source.is_absolute() or any(part == ".." for part in raw_source.parts):
        raise ValueError("Voice sample path is invalid.")
    absolute_source = Path(os.path.abspath(os.fspath(raw_source)))
    try:
        relative = absolute_source.relative_to(source_root)
    except ValueError as exc:
        raise ValueError("Voice sample is outside the approved Studio voice library.") from exc
    if not relative.parts:
        raise ValueError("Voice sample path is invalid.")
    source_fd, metadata = _open_beneath(source_root, tuple(relative.parts))
    if metadata.st_size <= 0:
        os.close(source_fd)
        raise ValueError("Voice sample is empty.")
    voices_root = resolve_engine_path(Path(root_raw).expanduser(), "voices")
    extension = Path(relative.name).suffix.lower()
    if extension not in {".wav", ".mp3", ".m4a", ".ogg", ".flac"}:
        extension = ".wav"
    target = voices_root / f"voice_{uuid4().hex}{extension}"
    temporary = voices_root / f".{target.name}.tmp"
    _assert_no_reparse_components(voices_root)
    try:
        with os.fdopen(source_fd, "rb") as source, temporary.open("xb") as destination:
            shutil.copyfileobj(source, destination, length=1024 * 1024)
        _assert_no_reparse_components(temporary)
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
    return str(resolve_engine_path(Path(root_raw).expanduser(), "voices", target.name))


def move_engine_output_to_studio(source_path: str, destination_path: str | Path) -> str:
    """Move a TTS result from the engine output root into Studio-owned storage."""
    require_authenticated_engine_request()
    status = _load_status()
    paths = _safe_dict(status.get("paths", {}))
    root_raw = _safe_text(paths.get("root", ""))
    if not root_raw:
        raise ValueError("Raiz de instalação de áudio inválida.")
    engine_root = Path(root_raw).expanduser()
    output_root = resolve_engine_path(engine_root, "outputs")
    raw_source = Path(_safe_text(source_path)).expanduser()
    if not raw_source.is_absolute() or any(part == ".." for part in raw_source.parts):
        raise ValueError("Engine output path is invalid.")
    absolute_source = Path(os.path.abspath(os.fspath(raw_source)))
    try:
        relative_source = absolute_source.relative_to(output_root)
    except ValueError as exc:
        raise ValueError("TTS output is outside the approved engine output root.") from exc
    source_fd, metadata = _open_beneath(output_root, tuple(relative_source.parts))
    if metadata.st_size <= 0:
        os.close(source_fd)
        raise ValueError("TTS output is empty.")
    _assert_no_reparse_components(APP_CONFIG.storage_root.expanduser())
    storage_root = APP_CONFIG.storage_root.expanduser().resolve(strict=True)
    raw_destination = Path(destination_path).expanduser()
    if not raw_destination.is_absolute() or any(part == ".." for part in raw_destination.parts):
        os.close(source_fd)
        raise ValueError("Studio destination path is invalid.")
    destination = Path(os.path.abspath(os.fspath(raw_destination)))
    try:
        destination.relative_to(storage_root)
    except ValueError as exc:
        os.close(source_fd)
        raise ValueError("TTS destination is outside Studio storage.") from exc
    _assert_no_reparse_components(destination.parent)
    destination.parent.mkdir(parents=True, exist_ok=True)
    _assert_no_reparse_components(destination.parent)
    temporary = destination.with_name(f".{destination.name}.{uuid4().hex}.tmp")
    try:
        with os.fdopen(source_fd, "rb") as source, temporary.open("xb") as target:
            shutil.copyfileobj(source, target, length=1024 * 1024)
        _assert_no_reparse_components(temporary)
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)
    return str(destination)


def start_audio_provider(provider: str, timeout_seconds: int = 60) -> Dict[str, Any]:
    require_authenticated_engine_request()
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

    argv, working_directory, environment = _audio_engine_command(provider, status)
    process = spawn_fixed_argv(argv, cwd=working_directory, env=environment)

    started = time.time()
    while time.time() - started < timeout_seconds:
        time.sleep(2)
        check = get_local_audio_engine_status()
        provider_check = _safe_dict(_safe_dict(check.get("providers", {})).get(provider, {}))
        if bool(provider_check.get("running", False)):
            state = _load_state()
            state[provider] = {
                "started_at": now_iso(),
                "pid": process.pid,
                "working_directory": str(working_directory),
                "running": True,
            }
            _save_state(state)
            return {
                "ok": True,
                "provider": provider,
                "already_running": False,
                "running": True,
                "pid": process.pid,
            }

    state = _load_state()
    state[provider] = {
        "started_at": now_iso(),
        "pid": process.pid,
        "working_directory": str(working_directory),
        "running": False,
        "timeout": True,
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
    require_authenticated_engine_request()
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

    started = start_audio_provider(provider)
    return {
        "ok": bool(started.get("ok", False)),
        "provider": provider,
        "running": bool(started.get("running", False)),
        "action": "started",
        "details": started,
    }


def stop_audio_provider(provider: str) -> Dict[str, Any]:
    require_authenticated_engine_request()
    provider = _safe_text(provider)
    if provider not in {"coqui_tts", "xtts", "system_tts"}:
        raise ValueError("Provider de áudio inválido para paragem local.")
    state = _load_state()
    provider_state = _safe_dict(state.get(provider, {}))
    try:
        pid = int(provider_state.get("pid", 0))
    except (TypeError, ValueError):
        pid = 0

    if pid < 1:
        return {
            "ok": False,
            "provider": provider,
            "stopped": False,
            "reason": "pid_not_found",
        }

    try:
        if _is_windows():
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                shell=False,
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        else:
            os.kill(int(pid), 15)
    except Exception as exc:
        return {
            "ok": False,
            "provider": provider,
            "stopped": False,
            "reason": str(exc),
        }

    state[provider] = {
        **provider_state,
        "running": False,
        "stopped_at": now_iso(),
    }
    _save_state(state)

    return {
        "ok": True,
        "provider": provider,
        "stopped": True,
}
