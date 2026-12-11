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
)

LEDGER_RELATIVE_PATH = "story-intake/intake-ledger.jsonl"
EVENT_TYPE = "story_intake_original_import"


class StoryIntakeLedgerError(RuntimeError):
    pass


class StoryIntakeLedgerIntegrityError(StoryIntakeLedgerError):
    pass


def _read_records(root: Path) -> list[Dict[str, Any]]:
    path = _contained_path(root, LEDGER_RELATIVE_PATH)
    if not path.exists():
        return []
    records: list[Dict[str, Any]] = []
    previous_hash = "0" * 64
    try:
        with path.open("r", encoding="utf-8") as handle:
            for line_number, raw in enumerate(handle, start=1):
                if not raw.strip():
                    raise StoryIntakeLedgerIntegrityError(f"story_intake_ledger_blank_line:{line_number}")
                try:
                    record = json.loads(raw)
                except json.JSONDecodeError as exc:
                    raise StoryIntakeLedgerIntegrityError(f"story_intake_ledger_invalid_json:{line_number}") from exc
                if not isinstance(record, dict):
                    raise StoryIntakeLedgerIntegrityError(f"story_intake_ledger_invalid_record:{line_number}")
                supplied_hash = record.pop("record_hash", None)
                if record.get("ledger_version") != LEDGER_VERSION or record.get("event_type") != EVENT_TYPE:
                    raise StoryIntakeLedgerIntegrityError(f"story_intake_ledger_unsupported_record:{line_number}")
                if record.get("previous_record_hash") != previous_hash:
                    raise StoryIntakeLedgerIntegrityError(f"story_intake_ledger_chain_mismatch:{line_number}")
                if _sha256(_canonical_json(record)) != supplied_hash:
                    raise StoryIntakeLedgerIntegrityError(f"story_intake_ledger_hash_mismatch:{line_number}")
                record["record_hash"] = supplied_hash
                records.append(record)
                previous_hash = supplied_hash
    except OSError as exc:
        raise StoryIntakeLedgerError("story_intake_ledger_read_failed") from exc
    return records


def append_story_intake_record(
    storage_root: str | os.PathLike[str],
    payload: Dict[str, Any],
) -> Dict[str, Any]:
    required = (
        "intake_id", "project_id", "source_asset_id", "original_filename",
        "original_sha256", "extracted_text_sha256", "origin_type", "source_platform",
        "language", "actor_id", "actor_role",
    )
    for key in required:
        if not str(payload.get(key, "")).strip():
            raise StoryIntakeLedgerError(f"story_intake_ledger_required:{key}")
    root = _safe_root(storage_root)
    path = _contained_path(root, LEDGER_RELATIVE_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    with _append_lock(root):
        records = _read_records(root)
        if any(item.get("intake_id") == payload["intake_id"] for item in records):
            existing = next(item for item in records if item.get("intake_id") == payload["intake_id"])
            return {key: value for key, value in existing.items() if key != "record_hash"}
        body = {
            "ledger_version": LEDGER_VERSION,
            "event_type": EVENT_TYPE,
            "event_id": str(uuid4()),
            **{key: payload[key] for key in required},
            "rights_basis": str(payload.get("rights_basis", ""))[:500],
            "mime_type": str(payload.get("mime_type", "")),
            "file_size": int(payload.get("file_size", 0)),
            "parser": str(payload.get("parser", "")),
            "character_count": int(payload.get("character_count", 0)),
            "word_count": int(payload.get("word_count", 0)),
            "page_count": int(payload.get("page_count", 0)),
            "chapter_count": int(payload.get("chapter_count", 0)),
            "storage_path": str(payload.get("storage_path", "")),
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
            raise StoryIntakeLedgerError("story_intake_ledger_write_failed") from exc
        finally:
            if descriptor is not None:
                os.close(descriptor)
    return {key: value for key, value in record.items() if key != "record_hash"}


def verify_story_intake_ledger(storage_root: str | os.PathLike[str]) -> Dict[str, Any]:
    root = _safe_root(storage_root)
    with _append_lock(root):
        records = _read_records(root)
    return {
        "ok": True,
        "record_count": len(records),
        "latest_record_hash": records[-1]["record_hash"] if records else "0" * 64,
    }
