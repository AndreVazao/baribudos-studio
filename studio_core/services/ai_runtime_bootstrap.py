from __future__ import annotations

"""Observation-only bootstrap for optional local AI runtimes.

This module deliberately never creates subprocesses. Engine lifecycle changes
belong to authenticated and operation-authorized API routes.
"""

import os
from pathlib import Path
from typing import Any

RUNTIME_DIR = Path("ai_runtime")


def _log(message: str) -> None:
    print(f"[AI_RUNTIME] {message}")


def ensure_runtime() -> None:
    """Observe the configured runtime directory without creating it."""
    if RUNTIME_DIR.is_dir():
        _log("Diretório de runtime local disponível")
    else:
        _log("Runtime local ainda não configurado")


def _is_process_running(name: str) -> bool:
    """Read-only process observation; failures are treated as unknown/offline."""
    try:
        import psutil
        target = name.casefold()
        for process in psutil.process_iter(["name", "cmdline"]):
            command = " ".join(process.info.get("cmdline") or []).casefold()
            process_name = (process.info.get("name") or "").casefold()
            if target in command or target == process_name:
                return True
    except Exception:
        return False
    return False


def observe_runtime() -> dict[str, Any]:
    """Return runtime presence without starting, stopping or modifying processes."""
    ensure_runtime()
    return {
        "configured": RUNTIME_DIR.is_dir(),
        "stable_diffusion_running": _is_process_running("launch.py"),
        "whisper_running": _is_process_running("whisper"),
        "tts_running": _is_process_running("tts"),
    }


def start_all() -> dict[str, Any]:
    """Backward-compatible name; intentionally observation-only."""
    _log("Bootstrap IA em modo apenas observação; nenhum processo será iniciado")
    return observe_runtime()
