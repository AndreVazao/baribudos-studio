from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import threading
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, List

from studio_core.core.config import APP_CONFIG, resolve_storage_path

_LEDGER_RELATIVE = "data/editorial/series_audio_approval_ledger.jsonl"
_LOCK = threading.Lock()
_MAX_AUDIO_BYTES = 100 * 1024 * 1024
_MAX_AUDIO_SECONDS = 600.0
_ALLOWED_EVENT_TYPES = {
    "adaptation_script_created",
    "script_approved",
    "series_audio_artifact_created",
    "series_audio_approved",
    "series_audio_revoked",
    "consent_granted",
    "consent_revoked",
    "approval_superseded",
}


class SeriesAudioLedgerError(ValueError):
    """Ledger integrity or validation failure; callers must fail closed."""


def _storage_root() -> Path:
    return APP_CONFIG.storage_root.expanduser().resolve()


def _reject_symlink_components(path: Path, root: Path) -> None:
    try:
        relative = path.relative_to(root)
    except ValueError as exc:
        raise SeriesAudioLedgerError("storage_path_outside_root") from exc
    current = root
    if current.is_symlink():
        raise SeriesAudioLedgerError("storage_root_symlink_disallowed")
    for part in relative.parts:
        current = current / part
        if current.is_symlink():
            raise SeriesAudioLedgerError("storage_path_symlink_disallowed")


def _ledger_path() -> Path:
    root = _storage_root()
    lexical_target = root / _LEDGER_RELATIVE
    _reject_symlink_components(lexical_target, root)
    target = resolve_storage_path(_LEDGER_RELATIVE)
    if not target.is_relative_to(root):
        raise SeriesAudioLedgerError("ledger_path_outside_storage_root")
    target.parent.mkdir(parents=True, exist_ok=True)
    return target


def _canonical_json(value: Dict[str, Any]) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _event_hash(event: Dict[str, Any]) -> str:
    return hashlib.sha256(_canonical_json(event).encode("utf-8")).hexdigest()


def _validate_event(event: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(event, dict):
        raise SeriesAudioLedgerError("ledger_event_must_be_object")
    event_type = str(event.get("event_type", "")).strip()
    if event_type not in _ALLOWED_EVENT_TYPES:
        raise SeriesAudioLedgerError("ledger_event_type_invalid")
    if not str(event.get("event_id", "")).strip():
        raise SeriesAudioLedgerError("ledger_event_id_required")
    for key in ("project_id", "story_revision", "language", "server_actor"):
        if not str(event.get(key, "")).strip():
            raise SeriesAudioLedgerError(f"ledger_{key}_required")
    if event_type in {"series_audio_artifact_created", "series_audio_approved", "series_audio_revoked"}:
        for key in ("artifact_id", "scene_id", "script_sha256", "audio_sha256"):
            if not str(event.get(key, "")).strip():
                raise SeriesAudioLedgerError(f"ledger_{key}_required")
    if event_type == "series_audio_artifact_created":
        for key in ("illustration_frame_id", "illustration_sha256", "audio_relative_path", "audio_format", "voice_identity_id", "consent_record_id"):
            if not str(event.get(key, "")).strip():
                raise SeriesAudioLedgerError(f"ledger_{key}_required")
        duration = event.get("audio_duration_seconds")
        if not isinstance(duration, (int, float)) or duration <= 0:
            raise SeriesAudioLedgerError("ledger_audio_duration_invalid")
    if event_type == "series_audio_approved":
        if event.get("decision") != "approved":
            raise SeriesAudioLedgerError("audio_approval_decision_invalid")
        for key in ("illustration_frame_id", "illustration_sha256", "voice_identity_id", "consent_record_id"):
            if not str(event.get(key, "")).strip():
                raise SeriesAudioLedgerError(f"ledger_{key}_required")
        if not str(event.get("reviewer_id", "")).strip():
            raise SeriesAudioLedgerError("audio_reviewer_required")
        if str(event.get("reviewer_role", "")).strip().lower() not in {"owner", "admin", "editor"}:
            raise SeriesAudioLedgerError("audio_reviewer_role_invalid")
    if event_type == "series_audio_revoked" and not str(event.get("reason", "")).strip():
        raise SeriesAudioLedgerError("audio_revocation_reason_required")
    if event_type == "consent_granted":
        for key in ("consent_record_id", "voice_identity_id", "consent_reference", "consent_scope"):
            if not str(event.get(key, "")).strip():
                raise SeriesAudioLedgerError(f"ledger_{key}_required")
        if event.get("consent_scope") != "series_narration":
            raise SeriesAudioLedgerError("voice_consent_scope_invalid")
    if event_type == "consent_revoked":
        if not str(event.get("consent_record_id", "")).strip() or not str(event.get("reason", "")).strip():
            raise SeriesAudioLedgerError("voice_consent_revocation_invalid")
    return dict(event)


@contextmanager
def _interprocess_lock(lock_path: Path):
    """Cross-process exclusive lock for Windows and POSIX workers."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        if os.name == "nt":
            import msvcrt
            if os.fstat(descriptor).st_size == 0:
                os.write(descriptor, b"0")
            os.lseek(descriptor, 0, os.SEEK_SET)
            msvcrt.locking(descriptor, msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(descriptor, fcntl.LOCK_EX)
        yield
    finally:
        if os.name == "nt":
            import msvcrt
            os.lseek(descriptor, 0, os.SEEK_SET)
            try:
                msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
        else:
            import fcntl
            fcntl.flock(descriptor, fcntl.LOCK_UN)
        os.close(descriptor)


def _read_ledger_unlocked(path: Path) -> List[Dict[str, Any]]:
    if not path.exists():
        return []
    events: List[Dict[str, Any]] = []
    previous_hash = ""
    chain_started = False
    try:
        for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if not line.strip():
                raise SeriesAudioLedgerError(f"ledger_blank_line_at_{line_number}")
            wrapper = json.loads(line)
            event = wrapper["event"]
            recorded_hash = str(wrapper["event_sha256"])
            if _event_hash(event) != recorded_hash:
                raise SeriesAudioLedgerError(f"ledger_integrity_mismatch_at_{line_number}")
            # New records form a hash chain. Legacy primitive records without a
            # chain remain readable only as a contiguous legacy prefix.
            if "previous_event_sha256" in wrapper:
                chain_started = True
                if str(wrapper["previous_event_sha256"]) != previous_hash:
                    raise SeriesAudioLedgerError(f"ledger_chain_mismatch_at_{line_number}")
            elif chain_started:
                raise SeriesAudioLedgerError(f"ledger_chain_missing_at_{line_number}")
            _validate_event(event)
            events.append(event)
            previous_hash = recorded_hash
    except SeriesAudioLedgerError:
        raise
    except Exception as exc:
        raise SeriesAudioLedgerError("ledger_corrupt_or_unreadable") from exc
    return events


def _ledger_lock_path(path: Path) -> Path:
    lock_path = path.with_suffix(path.suffix + ".lock")
    _reject_symlink_components(lock_path, _storage_root())
    return lock_path


def read_ledger_events() -> List[Dict[str, Any]]:
    path = _ledger_path()
    with _LOCK, _interprocess_lock(_ledger_lock_path(path)):
        return _read_ledger_unlocked(path)


def append_ledger_event(event: Dict[str, Any]) -> Dict[str, Any]:
    """Append a server-created, hash-chained event under an interprocess lock."""
    validated = _validate_event(event)
    path = _ledger_path()
    with _LOCK, _interprocess_lock(_ledger_lock_path(path)):
        existing = _read_ledger_unlocked(path)
        if any(str(item.get("event_id")) == str(validated["event_id"]) for item in existing):
            raise SeriesAudioLedgerError("ledger_event_id_duplicate")
        previous_hash = ""
        if path.exists() and path.read_text(encoding="utf-8").splitlines():
            last_wrapper = json.loads(path.read_text(encoding="utf-8").splitlines()[-1])
            previous_hash = str(last_wrapper.get("event_sha256", ""))
        wrapper = {
            "event": validated,
            "event_sha256": _event_hash(validated),
            "previous_event_sha256": previous_hash,
        }
        encoded = (_canonical_json(wrapper) + "\n").encode("utf-8")
        prior = path.read_bytes() if path.exists() else b""
        fd, temp_name = tempfile.mkstemp(prefix="ledger-", suffix=".tmp", dir=str(path.parent))
        try:
            with os.fdopen(fd, "wb") as temp_file:
                temp_file.write(prior)
                temp_file.write(encoded)
                temp_file.flush()
                os.fsync(temp_file.fileno())
            os.replace(temp_name, path)
        finally:
            if os.path.exists(temp_name):
                os.unlink(temp_name)
    return validated


def validate_audio_artifact(relative_path: str, expected_sha256: str | None = None) -> Dict[str, Any]:
    """Re-hash and fully decode a private audio file; metadata alone never passes."""
    root = _storage_root()
    try:
        lexical_candidate = root / str(relative_path or "")
        _reject_symlink_components(lexical_candidate, root)
        candidate = resolve_storage_path(str(relative_path or ""))
    except ValueError as exc:
        reason = str(exc)
        if "outside_root" in reason:
            reason = "series_audio_path_outside_storage_root"
        raise SeriesAudioLedgerError(reason or "series_audio_path_invalid") from exc
    except OSError as exc:
        raise SeriesAudioLedgerError("series_audio_path_invalid") from exc
    if not candidate.is_relative_to(root):
        raise SeriesAudioLedgerError("series_audio_path_outside_storage_root")
    if not candidate.is_file():
        raise SeriesAudioLedgerError("series_audio_artifact_missing")
    size = candidate.stat().st_size
    if size <= 0:
        raise SeriesAudioLedgerError("series_audio_artifact_empty")
    if size > _MAX_AUDIO_BYTES:
        raise SeriesAudioLedgerError("series_audio_artifact_too_large")
    digest = hashlib.sha256(candidate.read_bytes()).hexdigest()
    if expected_sha256 and digest != expected_sha256:
        raise SeriesAudioLedgerError("series_audio_checksum_mismatch")
    ffprobe = shutil.which("ffprobe")
    ffmpeg = shutil.which("ffmpeg")
    if not ffprobe or not ffmpeg:
        raise SeriesAudioLedgerError("audio_decode_toolchain_unavailable")
    try:
        probe = subprocess.run(
            [ffprobe, "-v", "error", "-select_streams", "a:0", "-show_entries",
             "stream=codec_name,sample_rate,channels:format=duration,format_name", "-of", "json", str(candidate)],
            check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=30,
        )
        metadata = json.loads(probe.stdout or "{}")
        streams = metadata.get("streams") or []
        duration = float((metadata.get("format") or {}).get("duration") or 0)
        if not streams:
            raise SeriesAudioLedgerError("audio_stream_missing")
        if duration <= 0 or duration > _MAX_AUDIO_SECONDS:
            raise SeriesAudioLedgerError("audio_duration_out_of_range")
        subprocess.run(
            [ffmpeg, "-v", "error", "-i", str(candidate), "-map", "0:a:0", "-f", "null", "-"],
            check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60,
        )
        codec = str(streams[0].get("codec_name") or "")
        if not codec:
            raise SeriesAudioLedgerError("audio_codec_missing")
        return {
            "path": str(candidate),
            "relative_path": str(candidate.relative_to(root).as_posix()),
            "sha256": digest,
            "size_bytes": size,
            "duration_seconds": duration,
            "codec": codec,
            "format": str((metadata.get("format") or {}).get("format_name") or ""),
        }
    except SeriesAudioLedgerError:
        raise
    except subprocess.TimeoutExpired as exc:
        raise SeriesAudioLedgerError("audio_decode_timeout") from exc
    except subprocess.CalledProcessError as exc:
        raise SeriesAudioLedgerError("audio_decode_failed") from exc
    except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
        raise SeriesAudioLedgerError("audio_metadata_invalid") from exc


def record_voice_consent(
    *, project_id: str, story_revision: str, language: str,
    voice_identity_id: str, consent_reference: str, server_actor: str,
) -> Dict[str, Any]:
    events = read_ledger_events()
    event = {
        "event_id": str(uuid.uuid4()),
        "event_type": "consent_granted",
        "project_id": project_id,
        "story_revision": story_revision,
        "language": language,
        "server_actor": server_actor,
        "consent_record_id": str(uuid.uuid4()),
        "voice_identity_id": voice_identity_id,
        "consent_reference": consent_reference,
        "consent_scope": "series_narration",
        "created_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
    }
    append_ledger_event(event)
    return event


def revoke_voice_consent(
    *, project_id: str, language: str,
    consent_record_id: str, server_actor: str, reason: str,
) -> Dict[str, Any]:
    events = read_ledger_events()
    grant = next((item for item in events if item.get("event_type") == "consent_granted"
                  and item.get("consent_record_id") == consent_record_id
                  and item.get("project_id") == project_id
                  and item.get("language") == language), None)
    if grant is None:
        raise SeriesAudioLedgerError("voice_consent_record_not_found")
    event = {
        "event_id": str(uuid.uuid4()),
        "event_type": "consent_revoked",
        "project_id": project_id,
        "story_revision": str(grant.get("story_revision") or "unknown"),
        "language": language,
        "server_actor": server_actor,
        "consent_record_id": consent_record_id,
        "reason": reason,
        "created_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
    }
    append_ledger_event(event)
    return event


def _require_active_voice_consent(
    events: List[Dict[str, Any]], project_id: str, language: str,
    voice_identity_id: str, consent_record_id: str,
) -> Dict[str, Any]:
    grant = next((item for item in events if item.get("event_type") == "consent_granted"
                  and item.get("consent_record_id") == consent_record_id
                  and item.get("project_id") == project_id
                  and item.get("language") == language
                  and item.get("voice_identity_id") == voice_identity_id
                  and item.get("consent_scope") == "series_narration"), None)
    if grant is None:
        raise SeriesAudioLedgerError("voice_consent_missing_or_mismatched")
    if any(item.get("event_type") == "consent_revoked"
           and item.get("consent_record_id") == consent_record_id for item in events):
        raise SeriesAudioLedgerError("voice_consent_revoked")
    return grant


def create_series_audio_artifact(
    *,
    project_id: str,
    story_revision: str,
    language: str,
    script_sha256: str,
    scene: Dict[str, Any],
    relative_path: str,
    voice_identity_id: str,
    consent_record_id: str,
    server_actor: str,
    actor_role: str,
) -> Dict[str, Any]:
    events = read_ledger_events()
    consent = _require_active_voice_consent(
        events, project_id, language, voice_identity_id, consent_record_id
    )
    audio = validate_audio_artifact(relative_path)
    event = {
        "event_id": str(uuid.uuid4()),
        "event_type": "series_audio_artifact_created",
        "project_id": project_id,
        "story_revision": story_revision,
        "language": language,
        "server_actor": server_actor,
        "actor_role": actor_role,
        "voice_identity_id": voice_identity_id,
        "consent_record_id": consent_record_id,
        "artifact_id": str(uuid.uuid4()),
        "scene_id": str(scene["scene_id"]),
        "script_sha256": script_sha256,
        "illustration_frame_id": str(scene["illustration"]["frame_id"]),
        "illustration_sha256": str(scene["illustration"]["sha256"]),
        "audio_relative_path": audio["relative_path"],
        "audio_sha256": audio["sha256"],
        "audio_duration_seconds": audio["duration_seconds"],
        "audio_codec": audio["codec"],
        "audio_format": audio["format"],
        "created_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
    }
    append_ledger_event(event)
    return {**event, "audio": audio}


def approve_series_audio_artifact(
    *,
    artifact_id: str,
    project_id: str,
    story_revision: str,
    language: str,
    script_sha256: str,
    scene: Dict[str, Any],
    reviewer_id: str,
    reviewer_role: str,
) -> Dict[str, Any]:
    events = read_ledger_events()
    artifact = next((item for item in events if item.get("event_type") == "series_audio_artifact_created"
                     and item.get("artifact_id") == artifact_id), None)
    if artifact is None:
        raise SeriesAudioLedgerError("series_audio_artifact_not_registered")
    for key, expected in (
        ("project_id", project_id), ("story_revision", story_revision), ("language", language),
        ("script_sha256", script_sha256), ("scene_id", scene["scene_id"]),
        ("illustration_frame_id", scene["illustration"]["frame_id"]),
        ("illustration_sha256", scene["illustration"]["sha256"]),
    ):
        if str(artifact.get(key, "")) != str(expected):
            raise SeriesAudioLedgerError(f"series_audio_{key}_binding_mismatch")
    validate_audio_artifact(str(artifact["audio_relative_path"]), str(artifact["audio_sha256"]))
    _require_active_voice_consent(
        events,
        project_id,
        language,
        str(artifact.get("voice_identity_id") or ""),
        str(artifact.get("consent_record_id") or ""),
    )
    if str(artifact.get("server_actor") or "") == reviewer_id:
        raise SeriesAudioLedgerError("series_audio_self_approval_not_allowed")
    if any(item.get("event_type") == "series_audio_revoked" and item.get("artifact_id") == artifact_id for item in events):
        raise SeriesAudioLedgerError("series_audio_artifact_revoked")
    approval = {
        "event_id": str(uuid.uuid4()),
        "event_type": "series_audio_approved",
        "project_id": project_id,
        "story_revision": story_revision,
        "language": language,
        "server_actor": reviewer_id,
        "reviewer_id": reviewer_id,
        "reviewer_role": reviewer_role,
        "artifact_id": artifact_id,
        "scene_id": str(scene["scene_id"]),
        "script_sha256": script_sha256,
        "illustration_frame_id": str(scene["illustration"]["frame_id"]),
        "illustration_sha256": str(scene["illustration"]["sha256"]),
        "audio_sha256": str(artifact["audio_sha256"]),
        "voice_identity_id": str(artifact["voice_identity_id"]),
        "consent_record_id": str(artifact["consent_record_id"]),
        "decision": "approved",
        "created_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
    }
    append_ledger_event(approval)
    return approval


def revoke_series_audio_artifact(
    *, artifact_id: str, project_id: str, language: str,
    scene_id: str, server_actor: str, reason: str,
) -> Dict[str, Any]:
    events = read_ledger_events()
    artifact = next((item for item in events if item.get("event_type") == "series_audio_artifact_created"
                     and item.get("artifact_id") == artifact_id), None)
    if (
        artifact is None
        or artifact.get("project_id") != project_id
        or artifact.get("language") != language
        or artifact.get("scene_id") != scene_id
    ):
        raise SeriesAudioLedgerError("series_audio_artifact_not_found_for_scene")
    event = {
        "event_id": str(uuid.uuid4()),
        "event_type": "series_audio_revoked",
        "project_id": project_id,
        "story_revision": str(artifact.get("story_revision") or "unknown"),
        "language": language,
        "server_actor": server_actor,
        "artifact_id": artifact_id,
        "scene_id": str(artifact["scene_id"]),
        "script_sha256": str(artifact["script_sha256"]),
        "audio_sha256": str(artifact["audio_sha256"]),
        "reason": reason,
        "created_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
    }
    append_ledger_event(event)
    return event


def resolve_approved_scene_audio(
    project_id: str,
    language: str,
    script: Dict[str, Any],
) -> Dict[str, Any]:
    """Resolve only current, approved, non-revoked scene audio with matching lineage."""
    events = read_ledger_events()
    current_story_revision = str(script.get("story_revision") or "")
    script_sha256 = str(script.get("script_sha256") or "")
    tracks: Dict[str, Dict[str, Any]] = {}
    blockers: List[Dict[str, str]] = []
    for scene in script.get("scenes", []):
        scene_id = str(scene.get("scene_id") or "")
        candidates = [
            item for item in events
            if item.get("event_type") == "series_audio_artifact_created"
            and item.get("project_id") == project_id
            and item.get("language") == language
            and item.get("scene_id") == scene_id
        ]
        if not candidates:
            blockers.append({"scene_id": scene_id, "reason": "scene_audio_missing"})
            continue
        artifact = candidates[-1]
        if artifact.get("story_revision") != current_story_revision or artifact.get("script_sha256") != script_sha256:
            blockers.append({"scene_id": scene_id, "reason": "scene_audio_script_revision_stale"})
            continue
        if artifact.get("illustration_frame_id") != scene["illustration"]["frame_id"] or artifact.get("illustration_sha256") != scene["illustration"]["sha256"]:
            blockers.append({"scene_id": scene_id, "reason": "scene_audio_illustration_binding_mismatch"})
            continue
        approval = next((item for item in reversed(events)
                         if item.get("event_type") == "series_audio_approved"
                         and item.get("artifact_id") == artifact.get("artifact_id")), None)
        if approval is None or approval.get("audio_sha256") != artifact.get("audio_sha256"):
            blockers.append({"scene_id": scene_id, "reason": "scene_audio_not_editorially_approved"})
            continue
        approval_bindings = (
            ("project_id", project_id),
            ("story_revision", current_story_revision),
            ("language", language),
            ("scene_id", scene_id),
            ("script_sha256", script_sha256),
            ("illustration_frame_id", scene["illustration"]["frame_id"]),
            ("illustration_sha256", scene["illustration"]["sha256"]),
            ("voice_identity_id", artifact.get("voice_identity_id", "")),
            ("consent_record_id", artifact.get("consent_record_id", "")),
        )
        if any(str(approval.get(key, "")) != str(expected) for key, expected in approval_bindings):
            blockers.append({"scene_id": scene_id, "reason": "scene_audio_approval_binding_mismatch"})
            continue
        try:
            _require_active_voice_consent(
                events,
                project_id,
                language,
                str(artifact.get("voice_identity_id") or ""),
                str(artifact.get("consent_record_id") or ""),
            )
        except SeriesAudioLedgerError as exc:
            blockers.append({"scene_id": scene_id, "reason": str(exc)})
            continue
        if any(item.get("event_type") == "series_audio_revoked" and item.get("artifact_id") == artifact.get("artifact_id") for item in events):
            blockers.append({"scene_id": scene_id, "reason": "scene_audio_approval_revoked"})
            continue
        try:
            audio = validate_audio_artifact(str(artifact["audio_relative_path"]), str(artifact["audio_sha256"]))
        except SeriesAudioLedgerError as exc:
            blockers.append({"scene_id": scene_id, "reason": str(exc)})
            continue
        tracks[scene_id] = {
            "artifact_id": artifact["artifact_id"],
            "path": audio["path"],
            "relative_path": audio["relative_path"],
            "sha256": audio["sha256"],
            "duration_seconds": audio["duration_seconds"],
            "codec": audio["codec"],
        }
    scene_count = len(script.get("scenes", []))
    all_approved = scene_count > 0 and len(tracks) == scene_count and not blockers
    return {
        "tracks": tracks,
        "blockers": blockers,
        "approved_scene_count": len(tracks),
        "scene_count": scene_count,
        "all_scenes_approved": all_approved,
        "narration_status": "approved_all_scenes" if all_approved else ("partial" if tracks else "silent_animatic"),
    }


def verify_approved_audio_artifact(relative_path: str, expected_sha256: str) -> Path:
    audio = validate_audio_artifact(relative_path, expected_sha256)
    return Path(audio["path"])


def resolve_approved_series_audio(project: Dict[str, Any], language: str) -> str | None:
    """Legacy global-audio resolver intentionally remains fail-closed."""
    return None
