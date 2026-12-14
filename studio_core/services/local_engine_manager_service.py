from __future__ import annotations

import os
import platform
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit
from typing import Any, Dict

from studio_core.core.models import now_iso
from studio_core.core.storage import read_json, write_json
from studio_core.services.local_engine_auth import basic_auth_headers, bearer_auth_headers, get_engine_token
from studio_core.services.local_engine_security import require_authenticated_engine_request, resolve_engine_path, spawn_fixed_argv, write_engine_guard_file

LOCAL_AI_STATUS_FILE = "data/local_ai_status.json"
LOCAL_ENGINE_STATE_FILE = "data/local_engine_state.json"

_COMFY_AUTH_LAUNCHER = """from __future__ import annotations

import hmac
import os
import runpy
import sys
from pathlib import Path

from aiohttp import web
import server

token = os.environ.get("BARIBUDOS_COMFYUI_TOKEN", "")
if not token:
    raise RuntimeError("ComfyUI bearer token is required.")

@web.middleware
async def baribudos_auth_middleware(request, handler):
    supplied = request.headers.get("Authorization", "")
    if not hmac.compare_digest(supplied, f"Bearer {token}"):
        return web.json_response({"error": "unauthorized"}, status=401)
    return await handler(request)

_original_init = server.PromptServer.__init__

def _authenticated_init(self, *args, **kwargs):
    _original_init(self, *args, **kwargs)
    middleware_stack = getattr(self.app, "_middlewares", None)
    if not isinstance(middleware_stack, list):
        raise RuntimeError("ComfyUI middleware stack cannot be secured.")
    middleware_stack.insert(0, baribudos_auth_middleware)

server.PromptServer.__init__ = _authenticated_init
main_path = Path(__file__).with_name("main.py")
sys.argv = [str(main_path), *sys.argv[1:]]
runpy.run_path(str(main_path), run_name="__main__")
"""

_A1111_AUTH_LAUNCHER = """from __future__ import annotations

import os
import runpy
import sys
from pathlib import Path

from modules import cmd_args

credential = os.environ.get("BARIBUDOS_A1111_API_AUTH", "")
if not credential or ":" not in credential:
    raise RuntimeError("Automatic1111 API authentication is required.")
cmd_args.parser.set_defaults(api_auth=credential, gradio_auth=credential)
launch_path = Path(__file__).with_name("launch.py")
sys.argv = [str(launch_path), *sys.argv[1:]]
runpy.run_path(str(launch_path), run_name="__main__")
"""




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


def _check_http(url: str, provider: str) -> bool:
    try:
        headers = basic_auth_headers(provider) if provider == "automatic1111" else bearer_auth_headers(provider)
        req = urllib.request.Request(url, headers=headers, method="GET")
        with urllib.request.urlopen(req, timeout=5) as res:
            return 200 <= getattr(res, "status", 200) < 300
    except Exception:
        return False


def _provider_runtime_url(provider: str, status: Dict[str, Any]) -> str:
    providers = _safe_dict(status.get("providers", {}))

    expected_port = {"automatic1111": 7860, "stable_diffusion": 8188}.get(provider)
    if expected_port is None:
        return ""
    entry = "automatic1111" if provider == "automatic1111" else "comfyui"
    raw_url = _safe_text(_safe_dict(providers.get(entry, {})).get("api_url", f"http://127.0.0.1:{expected_port}"))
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

    running = _check_http(f"{base_url.rstrip('/')}{health_path}", "automatic1111" if provider == "automatic1111" else "comfyui")
    return {
        "ok": True,
        "provider": provider,
        "running": running,
        "url": f"{base_url.rstrip('/')}{health_path}",
    }


def _engine_command(provider: str, status: Dict[str, Any]) -> tuple[list[str], Path, dict[str, str]]:
    paths = _safe_dict(status.get("paths", {}))
    root_raw = _safe_text(paths.get("root", ""))
    if not root_raw:
        raise ValueError("Raiz de instalação local inválida.")
    root = Path(root_raw).expanduser()
    if provider == "stable_diffusion":
        engine_root = resolve_engine_path(root, "comfyui")
        python = resolve_engine_path(engine_root, "venv", "Scripts" if _is_windows() else "bin", "python.exe" if _is_windows() else "python")
        outputs = resolve_engine_path(root, "outputs")
        token = get_engine_token("comfyui")
        env = os.environ.copy()
        env["COMFYUI_OUTPUT_DIRECTORY"] = str(outputs)
        env["BARIBUDOS_COMFYUI_TOKEN"] = token
        launcher = write_engine_guard_file(engine_root, ("baribudos_comfy_launcher.py",), _COMFY_AUTH_LAUNCHER)
        return [str(python), str(launcher), "--listen", "127.0.0.1", "--port", "8188"], engine_root, env
    if provider == "automatic1111":
        engine_root = resolve_engine_path(root, "automatic1111")
        python = resolve_engine_path(engine_root, "venv", "Scripts" if _is_windows() else "bin", "python.exe" if _is_windows() else "python")
        token = get_engine_token("automatic1111")
        env = os.environ.copy()
        env["BARIBUDOS_A1111_API_AUTH"] = f"baribudos:{token}"
        launcher = write_engine_guard_file(engine_root, ("baribudos_a1111_launcher.py",), _A1111_AUTH_LAUNCHER)
        return [str(python), str(launcher), "--api", "--port", "7860"], engine_root, env
    raise ValueError("Provider inválido para arranque local.")


def start_provider(provider: str, timeout_seconds: int = 60) -> Dict[str, Any]:
    require_authenticated_engine_request()
    provider = _safe_text(provider)
    if provider not in {"stable_diffusion", "automatic1111"}:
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

    argv, working_directory, environment = _engine_command(provider, status)
    process = spawn_fixed_argv(argv, cwd=working_directory, env=environment)

    started = time.time()
    while time.time() - started < timeout_seconds:
        time.sleep(2)
        check = is_provider_running(provider)
        if check.get("running", False):
            state = _load_engine_state()
            state[provider] = {
                "started_at": now_iso(),
                "pid": process.pid,
                "working_directory": str(working_directory),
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

    state = _load_engine_state()
    state[provider] = {
        "started_at": now_iso(),
        "pid": process.pid,
        "working_directory": str(working_directory),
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
    require_authenticated_engine_request()
    info = is_provider_running(provider)
    if info.get("running", False):
        return {
            "ok": True,
            "provider": provider,
            "running": True,
            "action": "already_running",
        }

    started = start_provider(provider)
    return {
        "ok": bool(started.get("ok", False)),
        "provider": provider,
        "running": bool(started.get("running", False)),
        "action": "started",
        "details": started,
    }


def stop_provider(provider: str) -> Dict[str, Any]:
    require_authenticated_engine_request()
    provider = _safe_text(provider)
    if provider not in {"stable_diffusion", "automatic1111"}:
        raise ValueError("Provider inválido para paragem local.")
    state = _load_engine_state()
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
