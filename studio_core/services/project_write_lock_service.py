from __future__ import annotations

import hashlib
import os
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from fastapi import Form, HTTPException, Path as FastAPIPath, Request

from studio_core.core.config import APP_CONFIG, resolve_storage_path


class ProjectWriteLockBusy(RuntimeError):
    """Raised when a project is already being mutated by another operation."""


def _lock_path(project_id: str) -> Path:
    normalized = str(project_id or "").strip()
    if not normalized:
        raise ValueError("project_id_required_for_write_lock")
    digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
    path = resolve_storage_path("temp", "project-write-locks", digest + ".lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


@contextmanager
def project_write_lock(project_id: str, *, timeout_seconds: float = 30.0) -> Iterator[None]:
    """Cross-process project lock; lock files are stable and are never unlinked."""
    path = _lock_path(project_id)
    deadline = time.monotonic() + max(0.0, timeout_seconds)
    with path.open("a+b") as handle:
        if os.name == "nt":
            import msvcrt

            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0:
                handle.write(b"0")
                handle.flush()
            acquired = False
            while not acquired:
                try:
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    acquired = True
                except OSError as exc:
                    if time.monotonic() >= deadline:
                        raise ProjectWriteLockBusy("project_write_lock_busy:" + str(project_id)) from exc
                    time.sleep(0.05)
            try:
                yield
            finally:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            acquired = False
            while not acquired:
                try:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    acquired = True
                except BlockingIOError as exc:
                    if time.monotonic() >= deadline:
                        raise ProjectWriteLockBusy("project_write_lock_busy:" + str(project_id)) from exc
                    time.sleep(0.05)
            try:
                yield
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def project_write_lock_dependency(project_id: str | None = Form(default=None)):
    """FastAPI dependency used by multipart project-write endpoints."""
    if not str(project_id or "").strip():
        # Dependencies containing yield must yield even when locking is optional.
        # Otherwise FastAPI raises RuntimeError("generator didn't yield").
        yield
        return
    try:
        with project_write_lock(str(project_id), timeout_seconds=0.25):
            yield
    except ProjectWriteLockBusy as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


def project_write_lock_path_dependency(project_id: str = FastAPIPath(...)):
    """FastAPI dependency for project write routes whose ID is in the URL."""
    try:
        with project_write_lock(str(project_id), timeout_seconds=0.25):
            yield
    except ProjectWriteLockBusy as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


async def project_write_lock_payload_dependency(request: Request):
    """Lock a project identified in a JSON request body, before route execution."""
    try:
        payload = await request.json()
    except (ValueError, TypeError):
        raise HTTPException(status_code=400, detail="JSON payload inválido.")
    project_id = str(payload.get("project_id") or "").strip() if isinstance(payload, dict) else ""
    if not project_id:
        raise HTTPException(status_code=400, detail="project_id é obrigatório.")
    try:
        with project_write_lock(project_id, timeout_seconds=0.25):
            yield
    except ProjectWriteLockBusy as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
