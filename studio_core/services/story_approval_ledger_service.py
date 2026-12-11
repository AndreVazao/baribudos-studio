"""Authenticated, append-only editorial decisions bound to immutable story revisions.

Mutable project JSON flags are never authoritative for media production.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict
from uuid import uuid4

from studio_core.services.story_revision_ledger_service import (
    LEDGER_VERSION,
    StoryRevisionLedgerError,
    _append_lock,
    _canonical_json,
    _contained_path,
    _safe_root,
    _sha256,
    _utc_now,
    get_story_revision,
)

APPROVALS_FILENAME = "story-approvals.jsonl"
APPROVAL_EVENT_TYPE = "story_approval_decision"
APPROVAL_DECISIONS = {"approve", "reject", "revoke"}
NON_AUTHORITATIVE_FIELDS = {"approved", "approval_state", "editorial_status", "status"}


class StoryApprovalLedgerError(RuntimeError):
    """Approval ledger or revision-binding failure."""


class StoryApprovalLedgerIntegrityError(StoryApprovalLedgerError):
    """Approval ledger integrity verification failed."""


def _story_snapshot(story: Dict[str, Any]) -> Dict[str, Any]:
    return {key: value for key, value in story.items() if key not in NON_AUTHORITATIVE_FIELDS}


def is_project_story_approved(project: Dict[str, Any], story: Dict[str, Any], language: str) -> bool:
    from studio_core.core.config import APP_CONFIG

    project_id = str(project.get("id", "")).strip()
    saga_id = str(project.get("saga_slug", "")).strip()
    revision = (project.get("story_revisions", {}) or {}).get(language, {})
    if not isinstance(revision, dict):
        return False
    return is_story_revision_approved(
        APP_CONFIG.storage_root,
        revision_id=str(revision.get("revision_id", "")).strip(),
        project_id=project_id,
        saga_id=saga_id,
        language=language,
        content_sha256=str(revision.get("content_sha256", "")).strip(),
        current_story=story,
    )


def _read_approval_records(root: Path) -> list[Dict[str, Any]]:
    path = _contained_path(root, APPROVALS_FILENAME)
    if not path.exists():
        return []
    records: list[Dict[str, Any]] = []
    previous_hash = "0" * 64
    try:
        with path.open("r", encoding="utf-8") as handle:
            for line_number, raw in enumerate(handle, start=1):
                if not raw.strip():
                    raise StoryApprovalLedgerIntegrityError(f"story_approval_blank_line:{line_number}")
                try:
                    record = json.loads(raw)
                except json.JSONDecodeError as exc:
                    raise StoryApprovalLedgerIntegrityError(f"story_approval_invalid_json:{line_number}") from exc
                if not isinstance(record, dict):
                    raise StoryApprovalLedgerIntegrityError(f"story_approval_invalid_record:{line_number}")
                supplied_hash = record.pop("record_hash", None)
                if record.get("ledger_version") != LEDGER_VERSION or record.get("event_type") != APPROVAL_EVENT_TYPE:
                    raise StoryApprovalLedgerIntegrityError(f"story_approval_unsupported_record:{line_number}")
                if record.get("previous_record_hash") != previous_hash:
                    raise StoryApprovalLedgerIntegrityError(f"story_approval_chain_mismatch:{line_number}")
                if _sha256(_canonical_json(record)) != supplied_hash:
                    raise StoryApprovalLedgerIntegrityError(f"story_approval_record_hash_mismatch:{line_number}")
                if record.get("decision") not in APPROVAL_DECISIONS:
                    raise StoryApprovalLedgerIntegrityError(f"story_approval_decision_invalid:{line_number}")
                for key in ("decision_id", "revision_id", "project_id", "saga_id", "language", "content_sha256", "actor_id", "actor_role", "created_at"):
                    if not isinstance(record.get(key), str) or not record[key].strip():
                        raise StoryApprovalLedgerIntegrityError(f"story_approval_metadata_invalid:{key}:{line_number}")
                record["record_hash"] = supplied_hash
                records.append(record)
                previous_hash = supplied_hash
    except OSError as exc:
        raise StoryApprovalLedgerError("story_approval_ledger_read_failed") from exc
    return records


def verify_story_approval_ledger(storage_root: str | os.PathLike[str]) -> Dict[str, Any]:
    root = _safe_root(storage_root)
    with _append_lock(root):
        records = _read_approval_records(root)
    return {
        "ok": True,
        "record_count": len(records),
        "latest_record_hash": records[-1]["record_hash"] if records else "0" * 64,
    }


def append_story_approval(
    storage_root: str | os.PathLike[str],
    *,
    revision_id: str,
    project_id: str,
    saga_id: str,
    language: str,
    content_sha256: str,
    decision: str,
    actor_id: str,
    actor_role: str,
    note: str = "",
) -> Dict[str, Any]:
    normalized_decision = str(decision or "").strip().lower()
    if normalized_decision not in APPROVAL_DECISIONS:
        raise StoryApprovalLedgerError("story_approval_decision_invalid")
    if normalized_decision == "revoke" and not str(note or "").strip():
        raise StoryApprovalLedgerError("story_approval_revocation_note_required")
    revision = get_story_revision(storage_root, revision_id)
    expected = {
        "project_id": str(project_id).strip(),
        "saga_id": str(saga_id).strip(),
        "language": str(language).strip(),
        "content_sha256": str(content_sha256).strip(),
    }
    for key, value in expected.items():
        if revision.get(key) != value:
            raise StoryApprovalLedgerError(f"story_approval_revision_scope_mismatch:{key}")
    if not actor_id.strip() or not actor_role.strip():
        raise StoryApprovalLedgerError("story_approval_authenticated_actor_required")

    root = _safe_root(storage_root)
    path = _contained_path(root, APPROVALS_FILENAME)
    with _append_lock(root):
        records = _read_approval_records(root)
        latest = next((item for item in reversed(records) if item.get("revision_id") == revision_id), None)
        if (
            latest
            and latest.get("decision") == normalized_decision
            and latest.get("actor_id") == actor_id
            and latest.get("content_sha256") == content_sha256
            and latest.get("note", "") == str(note or "").strip()
        ):
            return {key: value for key, value in latest.items() if key != "record_hash"}

        body: Dict[str, Any] = {
            "ledger_version": LEDGER_VERSION,
            "event_type": APPROVAL_EVENT_TYPE,
            "decision_id": str(uuid4()),
            "revision_id": revision_id,
            "project_id": expected["project_id"],
            "saga_id": expected["saga_id"],
            "language": expected["language"],
            "content_sha256": expected["content_sha256"],
            "decision": normalized_decision,
            "actor_id": actor_id.strip(),
            "actor_role": actor_role.strip().lower(),
            "note": str(note or "").strip()[:1000],
            "created_at": _utc_now(),
            "previous_record_hash": records[-1]["record_hash"] if records else "0" * 64,
        }
        record_hash = _sha256(_canonical_json(body))
        record = {**body, "record_hash": record_hash}
        descriptor: int | None = None
        try:
            flags = os.O_CREAT | os.O_APPEND | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0)
            descriptor = os.open(path, flags, 0o600)
            with os.fdopen(descriptor, "ab") as handle:
                descriptor = None
                handle.write(_canonical_json(record) + b"\n")
                handle.flush()
                os.fsync(handle.fileno())
        except OSError as exc:
            raise StoryApprovalLedgerError("story_approval_ledger_write_failed") from exc
        finally:
            if descriptor is not None:
                os.close(descriptor)
    return {key: value for key, value in record.items() if key != "record_hash"}


def is_story_revision_approved(
    storage_root: str | os.PathLike[str],
    *,
    revision_id: str,
    project_id: str,
    saga_id: str,
    language: str,
    content_sha256: str,
    current_story: Dict[str, Any] | None = None,
) -> bool:
    try:
        revision = get_story_revision(storage_root, revision_id)
        if (
            revision.get("project_id") != project_id
            or revision.get("saga_id") != saga_id
            or revision.get("language") != language
            or revision.get("content_sha256") != content_sha256
        ):
            return False
        if current_story is not None:
            if _sha256(_canonical_json(_story_snapshot(current_story))) != content_sha256:
                return False
        root = _safe_root(storage_root)
        with _append_lock(root):
            records = _read_approval_records(root)
        latest = next((item for item in reversed(records) if item.get("revision_id") == revision_id), None)
        return bool(
            latest
            and latest.get("decision") == "approve"
            and latest.get("content_sha256") == content_sha256
            and latest.get("project_id") == project_id
            and latest.get("saga_id") == saga_id
            and latest.get("language") == language
        )
    except (StoryRevisionLedgerError, StoryApprovalLedgerError, OSError, ValueError, TypeError):
        return False


def get_story_revision_approval(
    storage_root: str | os.PathLike[str],
    *,
    revision_id: str,
    project_id: str,
    saga_id: str,
    language: str,
    content_sha256: str,
) -> Dict[str, Any]:
    approved = is_story_revision_approved(
        storage_root,
        revision_id=revision_id,
        project_id=project_id,
        saga_id=saga_id,
        language=language,
        content_sha256=content_sha256,
    )
    root = _safe_root(storage_root)
    with _append_lock(root):
        records = _read_approval_records(root)
    latest = next((item for item in reversed(records) if item.get("revision_id") == revision_id), None)
    if not latest or latest.get("project_id") != project_id or latest.get("content_sha256") != content_sha256:
        return {"approved": False, "decision": "pending", "decision_id": None}
    return {
        "approved": approved,
        "decision": latest.get("decision", "pending"),
        "decision_id": latest.get("decision_id"),
        "actor_id": latest.get("actor_id"),
        "created_at": latest.get("created_at"),
    }
