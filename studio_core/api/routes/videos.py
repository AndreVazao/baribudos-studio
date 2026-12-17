from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from studio_core.core.models import now_iso
from studio_core.core.storage import read_json, update_json_item
from studio_core.services.auth_principal import AuthenticatedPrincipal, require_roles
from studio_core.services.story_approval_ledger_service import is_project_story_approved
from studio_core.services.illustration_integration_service import build_video_frame_sequence
from studio_core.services.book_media_service import approved_page_illustrations
from studio_core.services.miniseries_adaptation_service import (
    MiniseriesAdaptationError,
    build_miniseries_script,
    is_template_source,
)
from studio_core.services.project_authorization import require_project_access
from studio_core.services.video_service import build_series_episode, resolve_approved_series_audio
from studio_core.services.project_write_lock_service import project_write_lock_path_dependency

router = APIRouter(prefix="/videos", tags=["videos"])

PROJECTS_FILE = "data/projects.json"


def _get_project(project_id: str) -> dict | None:
    projects = read_json(PROJECTS_FILE, [])
    for project in projects:
        if str(project.get("id", "")) == str(project_id):
            return project
    return None


@router.post("/export/{project_id}", dependencies=[Depends(project_write_lock_path_dependency)])
def export_video(
    project_id: str,
    payload: dict | None = None,
    principal: AuthenticatedPrincipal = Depends(require_roles("owner", "admin", "editor", "creator")),
) -> dict:
    payload = payload or {}
    project = _get_project(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Projeto não encontrado.")
    require_project_access(project, principal)

    try:
        language = str(payload.get("language", project.get("language", "pt-PT"))).strip()
        story = (project.get("language_variants", {}) or {}).get(language) or project.get("story", {}) or {}
        if not story:
            raise HTTPException(status_code=400, detail="Story não encontrada.")
        if is_template_source(project, story):
            raise HTTPException(status_code=409, detail="Minissérie bloqueada: origem de template não é uma história editorial aprovada.")
        if not is_project_story_approved(project, story, language):
            raise HTTPException(status_code=409, detail="Aprovação editorial explícita necessária antes de gerar a minissérie.")

        enriched_story, media_readiness = approved_page_illustrations(project, story, language)
        if not media_readiness.get("ok"):
            raise HTTPException(
                status_code=409,
                detail={
                    "message": "Animatic bloqueado: cada página necessita da sua ilustração aprovada e validada.",
                    "illustrations": media_readiness,
                },
            )
        adaptation_script = build_miniseries_script(
            project,
            story,
            language=language,
            enriched_story=enriched_story,
        )
        sequence_frames = [
            {
                "index": scene["scene_number"],
                "frame_id": scene["illustration"]["frame_id"],
                "page_number": scene["source_page_number"],
                "image_path": scene["illustration"]["image_path"],
                "scene_id": scene["scene_id"],
            }
            for scene in adaptation_script["scenes"]
        ]

        outputs = project.get("outputs", {}) or {}
        series_audio_path = resolve_approved_series_audio(project, language) or ""
        cover_output = (outputs.get("covers", {}) or {})
        result = build_series_episode(
            {
                **story,
                "language": language,
            },
            {
                "project_id": project_id,
                "project_title": project.get("title", "Projeto"),
                "language": language,
                "cover_path": cover_output.get("file_path") or project.get("cover_image", ""),
                "series_audio_path": series_audio_path,
                "sequence_frames": sequence_frames,
            },
        )

        # The renderer may only receive audio returned by the server-side approval
        # resolver. Until a scene-bound approved track exists, output remains silent.
        result["adaptation_script"] = adaptation_script
        result["scenes"] = [
            {
                "scene_id": scene["scene_id"],
                "scene_number": scene["scene_number"],
                "source_page_number": scene["source_page_number"],
                "narration_text": scene["narration_text"],
                "illustration_frame_id": scene["illustration"]["frame_id"],
                "audio_status": "not_approved",
            }
            for scene in adaptation_script["scenes"]
        ]
        result["narration_status"] = "silent_animatic"
        result["audio_included"] = False
        result["status"] = "animatic_only"
        result["artifact_kind"] = "animatic"
        result["production_status"] = "animatic_only"
        result["finalizable"] = False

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
    except MiniseriesAdaptationError as exc:
        raise HTTPException(status_code=409, detail=f"Adaptação bloqueada: {exc}") from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
