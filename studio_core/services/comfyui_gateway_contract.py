"""Typed integration boundary for a future authenticated ComfyUI gateway.

This module deliberately contains contracts only. It has no implementation,
network client, process launcher, route registration, or automatic activation.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Protocol


@dataclass(frozen=True)
class ManagedComfyUIProcess:
    pid: int
    process_create_time: float
    entrypoint: Path
    api_url: str


@dataclass(frozen=True)
class ComfyUIOutputReference:
    filename: str
    subfolder: str = ""
    output_type: str = "output"


class AuthenticatedComfyUIGateway(Protocol):
    """Future adapter; callers must be authenticated manager routes only."""

    def start(self, *, install_root: Path, ephemeral_token: str) -> ManagedComfyUIProcess:
        """Launch with fixed argv and return PID/create-time/entrypoint identity."""
        ...

    def stop(self, *, process: ManagedComfyUIProcess) -> None:
        """Stop only after ledger identity has been independently verified."""
        ...

    def submit_workflow(
        self, *, process: ManagedComfyUIProcess, ephemeral_token: str,
        workflow: Mapping[str, Any], project_id: str,
    ) -> str:
        """Submit through the authenticated loopback gateway and return job ID."""
        ...

    def resolve_output(
        self, *, process: ManagedComfyUIProcess, ephemeral_token: str,
        reference: ComfyUIOutputReference, authorized_storage_root: Path,
    ) -> Path:
        """Validate output identity/path and return a file inside private storage."""
        ...
