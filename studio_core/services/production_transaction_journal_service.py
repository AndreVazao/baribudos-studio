from __future__ import annotations

import hashlib
import json
import os
import stat
import tempfile
from pathlib import Path, PurePosixPath
from typing import Any, Dict, Iterable


JOURNAL_VERSION = 1
JOURNAL_DIRECTORY = Path("temp") / "production-journals"
ARCHIVE_DIRECTORY = JOURNAL_DIRECTORY / "archive"


class ProductionJournalError(RuntimeError):
    """Raised when a production journal cannot be trusted or durably updated."""


def canonical_json_bytes(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def snapshot_sha256(value: Dict[str, Any]) -> str:
    return sha256_bytes(canonical_json_bytes(value))


def _fsync_directory(path: Path) -> bool:
    if os.name == "nt":
        return False
    descriptor = os.open(str(path), os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
    return True


def fsync_directory(path: Path) -> bool:
    return _fsync_directory(path)


def atomic_write_json(path: Path, payload: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=path.name + ".", suffix=".tmp", dir=str(path.parent)
    )
    try:
        if hasattr(os, "fchmod"):
            os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(canonical_json_bytes(payload) + b"\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_name, path)
        try:
            _fsync_directory(path.parent)
        except OSError:
            # The journal records this platform limitation through durability metadata.
            pass
    finally:
        if os.path.exists(temporary_name):
            os.unlink(temporary_name)


def export_tree_manifest(path: Path) -> Dict[str, Any]:
    """Return a deterministic manifest; reject links and non-regular filesystem objects."""
    if path.is_symlink():
        raise ProductionJournalError("production_journal_export_root_is_symlink")
    if not path.exists():
        return {"exists": False, "entries": [], "sha256": sha256_bytes(b"absent")}
    if not path.is_dir():
        raise ProductionJournalError("production_journal_export_root_not_directory")

    entries = []
    for item in sorted(path.rglob("*"), key=lambda entry: entry.relative_to(path).as_posix()):
        relative = item.relative_to(path).as_posix()
        if item.is_symlink():
            raise ProductionJournalError("production_journal_export_symlink:" + relative)
        metadata = item.lstat()
        if stat.S_ISDIR(metadata.st_mode):
            entries.append({"path": relative, "kind": "directory"})
            continue
        if not stat.S_ISREG(metadata.st_mode):
            raise ProductionJournalError("production_journal_export_special_file:" + relative)
        digest = hashlib.sha256()
        with item.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        entries.append({
            "path": relative,
            "kind": "file",
            "size": metadata.st_size,
            "sha256": digest.hexdigest(),
        })
    digest = sha256_bytes(canonical_json_bytes(entries))
    return {"exists": True, "entries": entries, "sha256": digest}


def _journal_digest(payload: Dict[str, Any]) -> str:
    unsigned = {key: value for key, value in payload.items() if key != "journal_sha256"}
    return sha256_bytes(canonical_json_bytes(unsigned))


def seal_journal(payload: Dict[str, Any]) -> Dict[str, Any]:
    sealed = dict(payload)
    sealed["journal_version"] = JOURNAL_VERSION
    sealed["journal_sha256"] = _journal_digest(sealed)
    return sealed


def write_journal(storage_root: Path, payload: Dict[str, Any]) -> Path:
    run_id = str(payload.get("run_id") or "").strip()
    if not run_id or "/" in run_id or "\\" in run_id or run_id in {".", ".."}:
        raise ProductionJournalError("production_journal_invalid_run_id")
    journal_dir = storage_root / JOURNAL_DIRECTORY
    journal_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        os.chmod(journal_dir, 0o700)
    except OSError:
        pass
    path = journal_dir / (run_id + ".json")
    if path.exists():
        raise ProductionJournalError("production_journal_already_exists")
    atomic_write_json(path, seal_journal(payload))
    return path


def read_journal(path: Path) -> Dict[str, Any]:
    if path.is_symlink() or not path.is_file():
        raise ProductionJournalError("production_journal_missing_or_symlink")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ProductionJournalError("production_journal_corrupt_json") from exc
    if not isinstance(payload, dict) or payload.get("journal_version") != JOURNAL_VERSION:
        raise ProductionJournalError("production_journal_unsupported_schema")
    if not isinstance(payload.get("journal_sha256"), str) or payload["journal_sha256"] != _journal_digest(payload):
        raise ProductionJournalError("production_journal_digest_mismatch")
    if not isinstance(payload.get("run_id"), str) or not payload["run_id"]:
        raise ProductionJournalError("production_journal_run_id_missing")
    return payload


def update_journal(path: Path, changes: Dict[str, Any]) -> Dict[str, Any]:
    payload = read_journal(path)
    if "run_id" in changes and changes["run_id"] != payload["run_id"]:
        raise ProductionJournalError("production_journal_run_id_immutable")
    payload.update(changes)
    sealed = seal_journal(payload)
    atomic_write_json(path, sealed)
    return sealed


def list_incomplete_journals(storage_root: Path) -> list[Path]:
    directory = storage_root / JOURNAL_DIRECTORY
    if not directory.exists():
        return []
    if directory.is_symlink() or not directory.is_dir():
        raise ProductionJournalError("production_journal_directory_unsafe")
    return sorted(
        path for path in directory.iterdir()
        if path.suffix == ".json" and path.name != "archive" and not path.is_dir()
    )


def archive_journal(storage_root: Path, path: Path, outcome: str) -> Path:
    if outcome not in {"committed", "rolled-back"}:
        raise ProductionJournalError("production_journal_archive_outcome_invalid")
    payload = read_journal(path)
    archive_dir = storage_root / ARCHIVE_DIRECTORY / outcome
    archive_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        os.chmod(archive_dir, 0o700)
    except OSError:
        pass
    if archive_dir.is_symlink():
        raise ProductionJournalError("production_journal_archive_directory_unsafe")
    destination = archive_dir / path.name
    if destination.exists():
        existing = read_journal(destination)
        if existing.get("journal_sha256") != payload.get("journal_sha256"):
            raise ProductionJournalError("production_journal_archive_collision")
        path.unlink()
        return destination
    os.replace(path, destination)
    try:
        _fsync_directory(archive_dir)
        _fsync_directory(path.parent)
    except OSError:
        pass
    return destination


def resolve_relative_path(storage_root: Path, relative: str, *, expected_prefix: str) -> Path:
    if not isinstance(relative, str) or not relative:
        raise ProductionJournalError("production_journal_relative_path_missing")
    pure = PurePosixPath(relative.replace("\\", "/"))
    if pure.is_absolute() or any(part in {"", ".", ".."} for part in pure.parts):
        raise ProductionJournalError("production_journal_relative_path_unsafe")
    if not pure.parts or pure.parts[0] != expected_prefix:
        raise ProductionJournalError("production_journal_relative_path_outside_root")
    candidate = storage_root.joinpath(*pure.parts)
    try:
        candidate.resolve(strict=False).relative_to(storage_root.resolve())
    except ValueError as exc:
        raise ProductionJournalError("production_journal_path_escape") from exc
    current = storage_root
    for part in pure.parts:
        current = current / part
        if current.is_symlink():
            raise ProductionJournalError("production_journal_path_symlink")
    return candidate
