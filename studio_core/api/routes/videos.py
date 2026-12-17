from __future__ import annotations

import re
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, UploadFile

from studio_core.core.config import resolve_storage_path
from studio_core.core.models import now_iso
from studio_core.core.storage import read_json, update_json_item
from studio_core.services.auth_principal import AuthenticatedPrincipal, require_roles
from studio_core.services.story_approval_ledger_service import is_project_story_approved
from studio_core.services.book_media_service import approved_page_illustrations
from studio_core.services.miniseries_adaptation_service import (
    MiniseriesAdaptationError,
    build_miniseries_script,
    is_template_source,
)
from studio_core.services.project_authorization import require_project_access
from studio_core.services.series_audio_ledger_service import (
    SeriesAudioLedgerError,
    approve_series_audio_artifact,
    create_series_audio_artifact,
    record_voice_consent,
    revoke_voice_consent,
    revoke_series_audio_artifact,
)
from studio_core.services.miniseries_package_service import MiniseriesPackageError, render_miniseries_package
from studio_core.services.project_write_lock_service import project_write_lock_path_dependency

router = APIRouter(prefix="/videos", tags=["videos"])

PROJECTS_FILE = "data/projects.json"
_ALLOWED_AUDIO_SUFFIXES = {".wav", ".mp3", ".m4a", ".aac", ".ogg", ".flac"}
_MAX_UPLOAD_BYTES = 100 * 1024 * 1024


def _get_project(project_id: str) -> dict | None:
    projects = read_json(PROJECTS_FILE, [])
    for project in projects:
        if str(project.get("id", "")) == str(project_id):
            return project
    return None


def _current_adaptation(project: dict, language: str) -> tuple[dict, dict]:
    story = (project.get("language_variants", {}) or {}).get(language) or project.get("story", {}) or {}
    if not story:
        raise HTTPException(status_code=404, detail="História não encontrada.")
    if is_template_source(project, story):
        raise HTTPException(status_code=409, detail="Minissérie bloqueada: origem de template.")
    if not is_project_story_approved(project, story, language):
        raise HTTPException(status_code=409, detail="Aprovação editorial explícita necessária.")
    enriched_story, media_readiness = approved_page_illustrations(project, story, language)
    if not media_readiness.get("ok"):
        raise HTTPException(
            status_code=409,
            detail={"message": "Ilustrações aprovadas obrigatórias.", "illustrations": media_readiness},
        )
    script = build_miniseries_script(
        project,
        story,
        language=language,
        enriched_story=enriched_story,
    )
    return story, script


def _require_project(project_id: str, principal: AuthenticatedPrincipal) -> dict:
    project = _get_project(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Projeto não encontrado.")
    require_project_access(project, principal)
    return project


def _find_scene(script: dict, scene_id: str) -> dict:
    scene = next((item for item in script.get("scenes", []) if item.get("scene_id") == scene_id), None)
    if scene is None:
        raise HTTPException(status_code=409, detail="scene_not_in_current_approved_script")
    return scene


@router.post("/series-audio/{project_id}/{language}/consent",
             dependencies=[Depends(project_write_lock_path_dependency)])
def grant_series_voice_consent(
    project_id: str,
    language: str,
    payload: dict,
    principal: AuthenticatedPrincipal = Depends(require_roles("owner", "admin")),
) -> dict:
    project = _require_project(project_id, principal)
    try:
        _story, script = _current_adaptation(project, language)
        voice_identity_id = str((payload or {}).get("voice_identity_id") or "").strip()
        consent_reference = str((payload or {}).get("consent_reference") or "").strip()
        if not voice_identity_id or not consent_reference:
            raise HTTPException(status_code=400, detail="voice_identity_id_and_consent_reference_required")
        event = record_voice_consent(
            project_id=project_id,
            story_revision=script["story_revision"],
            language=language,
            voice_identity_id=voice_identity_id,
            consent_reference=consent_reference,
            server_actor=principal.user_id,
        )
        return {"ok": True, "consent": event}
    except HTTPException:
        raise
    except SeriesAudioLedgerError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/series-audio/{project_id}/{language}/consent/{consent_record_id}/revoke",
             dependencies=[Depends(project_write_lock_path_dependency)])
def revoke_series_voice_consent(
    project_id: str,
    language: str,
    consent_record_id: str,
    payload: dict,
    principal: AuthenticatedPrincipal = Depends(require_roles("owner", "admin")),
) -> dict:
    project = _require_project(project_id, principal)
    try:
        _story, script = _current_adaptation(project, language)
        reason = str((payload or {}).get("reason") or "").strip()
        if not reason:
            raise HTTPException(status_code=400, detail="voice_consent_revocation_reason_required")
        event = revoke_voice_consent(
            project_id=project_id,
            story_revision=script["story_revision"],
            language=language,
            consent_record_id=consent_record_id,
            server_actor=principal.user_id,
            reason=reason,
        )
        return {"ok": True, "revocation": event}
    except HTTPException:
        raise
    except SeriesAudioLedgerError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/series-audio/{project_id}/{language}/{scene_id}/upload",
             dependencies=[Depends(project_write_lock_path_dependency)])
async def upload_scene_audio(
    project_id: str,
    language: str,
    scene_id: str,
    file: UploadFile,
    voice_identity_id: str,
    consent_record_id: str,
    principal: AuthenticatedPrincipal = Depends(require_roles("owner", "admin", "editor")),
) -> dict:
    project = _require_project(project_id, principal)
    try:
        _story, script = _current_adaptation(project, language)
        scene = _find_scene(script, scene_id)
        suffix = Path(file.filename or "").suffix.lower()
        if suffix not in _ALLOWED_AUDIO_SUFFIXES:
            raise HTTPException(status_code=415, detail="audio_file_extension_not_supported")
        safe_parts = (project_id, language, scene_id)
        if any(not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value or "") for value in safe_parts):
            raise HTTPException(status_code=400, detail="audio_storage_identity_invalid")
        raw = await file.read(_MAX_UPLOAD_BYTES + 1)
        if not raw:
            raise HTTPException(status_code=400, detail="audio_upload_empty")
        if len(raw) > _MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail="audio_upload_too_large")
        relative_path = Path(
            "uploads", "series-audio", project_id, language, scene_id,
            f"{uuid4().hex}{suffix}",
        ).as_posix()
        destination = resolve_storage_path(*relative_path.split("/"))
        destination.parent.mkdir(parents=True, exist_ok=True)
        with destination.open("xb") as handle:
            handle.write(raw)
            handle.flush()
        artifact = create_series_audio_artifact(
            project_id=project_id,
            story_revision=script["story_revision"],
            language=language,
            script_sha256=script["script_sha256"],
            scene=scene,
            relative_path=relative_path,
            voice_identity_id=voice_identity_id,
            consent_record_id=consent_record_id,
            server_actor=principal.user_id,
            actor_role=principal.role,
        )
        return {
            "ok": True,
            "artifact": {
                "artifact_id": artifact["artifact_id"],
                "scene_id": artifact["scene_id"],
                "script_sha256": artifact["script_sha256"],
                "audio_sha256": artifact["audio_sha256"],
                "duration_seconds": artifact["audio_duration_seconds"],
                "codec": artifact["audio_codec"],
                "status": "pending_editorial_approval",
            },
        }
    except HTTPException:
        raise
    except (OSError, SeriesAudioLedgerError, MiniseriesAdaptationError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    finally:
        await file.close()


@router.post("/series-audio/{project_id}/{language}/{scene_id}/approve",
             dependencies=[Depends(project_write_lock_path_dependency)])
def approve_scene_audio(
    project_id: str,
    language: str,
    scene_id: str,
    payload: dict,
    principal: AuthenticatedPrincipal = Depends(require_roles("owner", "admin", "editor")),
) -> dict:
    project = _require_project(project_id, principal)
    try:
        _story, script = _current_adaptation(project, language)
        scene = _find_scene(script, scene_id)
        artifact_id = str((payload or {}).get("artifact_id") or "").strip()
        if not artifact_id:
            raise HTTPException(status_code=400, detail="artifact_id_required")
        event = approve_series_audio_artifact(
            artifact_id=artifact_id,
            project_id=project_id,
            story_revision=script["story_revision"],
            language=language,
            script_sha256=script["script_sha256"],
            scene=scene,
            reviewer_id=principal.user_id,
            reviewer_role=principal.role,
        )
        return {"ok": True, "approval": event}
    except HTTPException:
        raise
    except SeriesAudioLedgerError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/series-audio/{project_id}/{language}/{scene_id}/revoke",
             dependencies=[Depends(project_write_lock_path_dependency)])
def revoke_scene_audio(
    project_id: str,
    language: str,
    scene_id: str,
    payload: dict,
    principal: AuthenticatedPrincipal = Depends(require_roles("owner", "admin")),
) -> dict:
    project = _require_project(project_id, principal)
    try:
        _story, script = _current_adaptation(project, language)
        _find_scene(script, scene_id)
        artifact_id = str((payload or {}).get("artifact_id") or "").strip()
        reason = str((payload or {}).get("reason") or "").strip()
        if not artifact_id or not reason:
            raise HTTPException(status_code=400, detail="artifact_id_and_revocation_reason_required")
        event = revoke_series_audio_artifact(
            artifact_id=artifact_id,
            project_id=project_id,
            story_revision=script["story_revision"],
            language=language,
            scene_id=scene_id,
            server_actor=principal.user_id,
            reason=reason,
        )
        return {"ok": True, "revocation": event}
    except HTTPException:
        raise
    except SeriesAudioLedgerError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/export/{project_id}", dependencies=[Depends(project_write_lock_path_dependency)])
def export_video(
    project_id: str,
    payload: dict | None = None,
    principal: AuthenticatedPrincipal = Depends(require_roles("owner", "admin", "editor", "creator")),
) -> dict:
    payload = payload or {}
    project = _require_project(project_id, principal)
    try:
        language = str(payload.get("language", project.get("language", "pt-PT"))).strip()
        story, adaptation_script = _current_adaptation(project, language)
        outputs = project.get("outputs", {}) or {}
        cover_output = (outputs.get("covers", {}) or {})
        result = render_miniseries_package(
            project,
            story,
            language,
            adaptation_script,
            project_title=project.get("title", "Projeto"),
            cover_path=cover_output.get("file_path") or project.get("cover_image", ""),
        )

        update_json_item(
            PROJECTS_FILE,
            project_id,
            lambda current: {
                **current,
                "outputs": {
                    **(current.get("outputs", {}) or {}),
                    "video": {
                        **((current.get("outputs", {}) or {}).get("video", {}) or {}),
                        language: result,
                    },
                },
                "updated_at": now_iso(),
            },
        )
        return {"ok": True, "result": result}
    except HTTPException:
        raise
    except (SeriesAudioLedgerError, MiniseriesAdaptationError, MiniseriesPackageError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
