from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from studio_core.core.models import now_iso
from studio_core.core.storage import read_json, update_json_item
from studio_core.services.auth_principal import AuthenticatedPrincipal, require_roles
from studio_core.services.illustration_integration_service import build_video_frame_sequence
from studio_core.services.project_authorization import require_project_access
from studio_core.services.video_service import build_series_episode, resolve_approved_series_audio

router = APIRouter(prefix="/videos", tags=["videos"])

PROJECTS_FILE = "data/projects.json"


def _get_project(project_id: str) -> dict | None:
    projects = read_json(PROJECTS_FILE, [])
    for project in projects:
        if str(project.get("id", "")) == str(project_id):
            return project
    return None



def _story_is_approved(project: dict, story: dict, language: str) -> bool:
    if any(key in story for key in ("approved", "editorial_status", "approval_state")):
        return (
            story.get("approved") is True
            or str(story.get("editorial_status", "")).strip().lower() == "approved"
            or str(story.get("approval_state", "")).strip().lower() == "approved"
        )
    return (
        language == str(project.get("language", "")).strip()
        and (
            project.get("approved") is True
            or str(project.get("editorial_status", "")).strip().lower() == "approved"
        )
    )

@router.post("/export/{project_id}")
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
        if not _story_is_approved(project, story, language):
            raise HTTPException(status_code=409, detail="Aprovação editorial explícita necessária antes de gerar a minissérie.")
        outputs = project.get("outputs", {}) or {}
        series_audio_path = resolve_approved_series_audio(project, language) or ""
        cover_output = (outputs.get("covers", {}) or {})
        sequence_frames = build_video_frame_sequence(project).get("frames", [])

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
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
