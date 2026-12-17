from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from studio_core.core.models import now_iso
from studio_core.core.storage import read_json, update_json_item
from studio_core.services.auth_principal import AuthenticatedPrincipal, require_roles
from studio_core.services.story_approval_ledger_service import is_project_story_approved
from studio_core.services.ebook_service import build_epub
from studio_core.services.ip_runtime_service import load_ip_runtime
from studio_core.services.project_authorization import require_project_access
from studio_core.services.project_write_lock_service import project_write_lock_path_dependency
from studio_core.services.book_media_service import approved_cover, approved_page_illustrations

router = APIRouter(prefix="/ebooks", tags=["ebooks"])

PROJECTS_FILE = "data/projects.json"


def _get_project(project_id: str) -> dict | None:
    projects = read_json(PROJECTS_FILE, [])
    for project in projects:
        if str(project.get("id", "")) == str(project_id):
            return project
    return None


@router.post("/export/{project_id}", dependencies=[Depends(project_write_lock_path_dependency)])
def export_ebook(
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
        saga_id = str(project.get("saga_slug", "baribudos")).strip()
        runtime = load_ip_runtime(saga_id)
        metadata = runtime.get("metadata", {}) or {}

        language = str(payload.get("language", project.get("language", "pt-PT"))).strip()
        story = (project.get("language_variants", {}) or {}).get(language) or project.get("story", {}) or {}
        if not story:
            raise HTTPException(status_code=400, detail="Story não encontrada.")
        if not is_project_story_approved(project, story, language):
            raise HTTPException(status_code=409, detail="Aprovação editorial explícita necessária antes de gerar o EPUB.")

        cover = approved_cover(project)
        if not cover.get("ok"):
            raise HTTPException(status_code=409, detail=f"EPUB bloqueado: capa {cover.get('error')}.")
        illustrated_story, illustration_readiness = approved_page_illustrations(project, story, language)
        if not illustration_readiness.get("ok"):
            raise HTTPException(
                status_code=409,
                detail={"message": "EPUB bloqueado: faltam ilustrações aprovadas e válidas.", "illustrations": illustration_readiness},
            )
        result = build_epub(
            illustrated_story,
            project_id=project_id,
            project_title=project.get("title", "Projeto"),
            language=language,
            author=str(metadata.get("author_default") or "Autor").strip(),
            cover_path=cover["path"],
            saga_id=saga_id,
            require_approved_media=True,
        )

        update_json_item(
            PROJECTS_FILE,
            project_id,
            lambda current: {
                **current,
                "outputs": {
                    **(current.get("outputs", {}) or {}),
                    "epub": {
                        **((current.get("outputs", {}) or {}).get("epub", {}) or {}),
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
