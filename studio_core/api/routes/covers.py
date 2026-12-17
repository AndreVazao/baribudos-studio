from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from studio_core.core.models import now_iso
from studio_core.core.storage import read_json, update_json_item
from studio_core.services.auth_principal import AuthenticatedPrincipal, require_roles
from studio_core.services.project_route_auth import assert_project_access
from studio_core.services.cover_service import build_cover
from studio_core.services.story_approval_ledger_service import is_project_story_approved
from studio_core.services.project_write_lock_service import project_write_lock_payload_dependency, project_write_lock_path_dependency
from studio_core.services.book_media_service import validate_private_image

router = APIRouter(prefix="/covers", tags=["covers"])
PROJECTS_FILE = "data/projects.json"


def _get_project(project_id: str) -> dict | None:
    projects = read_json(PROJECTS_FILE, [])
    return next(
        (item for item in projects if isinstance(item, dict) and str(item.get("id", "")).strip() == project_id),
        None,
    )


@router.post("/build", dependencies=[Depends(project_write_lock_payload_dependency)])
def create_cover(
    payload: dict,
    principal: AuthenticatedPrincipal = Depends(require_roles("owner", "admin", "editor", "creator")),
) -> dict:
    project_id = str(payload.get("project_id", "")).strip()
    if not project_id:
        raise HTTPException(status_code=400, detail="project_id é obrigatório.")
    assert_project_access(project_id, principal)
    project = _get_project(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Projeto não encontrado.")
    language = str(payload.get("language", project.get("language", "pt-PT"))).strip() or "pt-PT"
    story = (project.get("language_variants", {}) or {}).get(language) or project.get("story", {})
    if not is_project_story_approved(project, story if isinstance(story, dict) else {}, language):
        raise HTTPException(status_code=409, detail="Aprovação editorial explícita necessária antes de gerar a capa oficial.")
    saga_id = str(payload.get("saga_id", "baribudos")).strip()
    if not saga_id or any(ch not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-" for ch in saga_id):
        raise HTTPException(status_code=400, detail="saga_id inválido.")

    try:
        result = build_cover(
            saga_id=saga_id,
            project_id=project_id,
            title=str(payload.get("title", "Nova História")).strip(),
            age_range=str(payload.get("age_range", "4-10")).strip(),
            language=str(payload.get("language", "pt-PT")).strip(),
            illustration_path=str(payload.get("illustration_path", "")).strip(),
            producer="Baribudos Studio",
            output_name=payload.get("output_name"),
        )
        update_json_item(
            PROJECTS_FILE,
            project_id,
            lambda current: {
                **current,
                "cover_image": result.get("file_path", ""),
                "outputs": {**(current.get("outputs", {}) or {}), "covers": result},
                "updated_at": now_iso(),
            },
        )
        return {"ok": True, "result": result}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/approve/{project_id}", dependencies=[Depends(project_write_lock_path_dependency)])
def approve_cover(
    project_id: str,
    principal: AuthenticatedPrincipal = Depends(require_roles("owner", "admin", "editor")),
) -> dict:
    assert_project_access(project_id, principal)
    project = _get_project(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Projeto não encontrado.")
    outputs = project.get("outputs") if isinstance(project.get("outputs"), dict) else {}
    cover = outputs.get("covers") if isinstance(outputs.get("covers"), dict) else {}
    cover_path = str(cover.get("file_path") or project.get("cover_image") or "").strip()
    validation = validate_private_image(cover_path)
    if not validation.get("ok"):
        raise HTTPException(status_code=409, detail=f"Capa não pode ser aprovada: {validation.get('error')}.")
    approval = {
        "status": "approved",
        "sha256": validation["sha256"],
        "approved_at": now_iso(),
        "approved_by": principal.user_id,
        "approved_role": principal.role,
    }
    updated = update_json_item(
        PROJECTS_FILE,
        project_id,
        lambda current: {
            **current,
            "outputs": {
                **(current.get("outputs", {}) or {}),
                "covers": {
                    **((current.get("outputs", {}) or {}).get("covers", {}) or {}),
                    "file_path": validation["path"],
                    "editorial_approval": approval,
                },
            },
            "cover_image": validation["path"],
            "updated_at": now_iso(),
        },
    )
    return {"ok": True, "cover_approval": approval, "project": updated}
