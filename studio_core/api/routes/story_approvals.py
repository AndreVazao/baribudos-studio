from __future__ import annotations

from studio_core.services.project_write_lock_service import project_write_lock_path_dependency
from fastapi import APIRouter, Depends, HTTPException

from studio_core.core.config import APP_CONFIG
from studio_core.core.storage import read_json, update_json_item
from studio_core.services.auth_principal import AuthenticatedPrincipal, require_roles
from studio_core.services.project_authorization import require_project_access
from studio_core.services.story_approval_ledger_service import (
    StoryApprovalLedgerError,
    append_story_approval,
    get_story_revision_approval,
)
from studio_core.services.story_revision_ledger_service import (
    StoryRevisionLedgerError,
    get_story_revision,
)

router = APIRouter(prefix="/story-approvals", tags=["story-approvals"])
PROJECTS_FILE = "data/projects.json"


def _get_project(project_id: str) -> dict | None:
    projects = read_json(PROJECTS_FILE, [])
    return next(
        (
            item for item in projects
            if isinstance(item, dict) and str(item.get("id", "")).strip() == str(project_id).strip()
        ),
        None,
    )


@router.post("/{project_id}/{language}", dependencies=[Depends(project_write_lock_path_dependency)])
def decide_story_revision(
    project_id: str,
    language: str,
    payload: dict,
    principal: AuthenticatedPrincipal = Depends(require_roles("owner", "admin")),
) -> dict:
    project = _get_project(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Projeto não encontrado.")
    require_project_access(project, principal)

    revision_id = str((payload or {}).get("revision_id", "")).strip()
    decision = str((payload or {}).get("decision", "approve")).strip().lower()
    note = str((payload or {}).get("note", "")).strip()
    if not revision_id:
        raise HTTPException(status_code=400, detail="revision_id obrigatório.")

    saga_id = str(project.get("saga_slug", "")).strip()
    revision_ref = (project.get("story_revisions", {}) or {}).get(language, {})
    if not isinstance(revision_ref, dict) or str(revision_ref.get("revision_id", "")).strip() != revision_id:
        raise HTTPException(status_code=409, detail="A revisão já não é a versão de trabalho atual deste idioma.")

    try:
        revision = get_story_revision(APP_CONFIG.storage_root, revision_id)
        if (
            revision.get("project_id") != project_id
            or revision.get("saga_id") != saga_id
            or revision.get("language") != language
            or revision.get("content_sha256") != revision_ref.get("content_sha256")
        ):
            raise HTTPException(status_code=404, detail="Revisão não encontrada neste projeto.")
        event = append_story_approval(
            APP_CONFIG.storage_root,
            revision_id=revision_id,
            project_id=project_id,
            saga_id=saga_id,
            language=language,
            content_sha256=str(revision.get("content_sha256", "")),
            decision=decision,
            actor_id=principal.user_id,
            actor_role=principal.role,
            note=note,
        )
        status = get_story_revision_approval(
            APP_CONFIG.storage_root,
            revision_id=revision_id,
            project_id=project_id,
            saga_id=saga_id,
            language=language,
            content_sha256=str(revision.get("content_sha256", "")),
        )
    except StoryRevisionLedgerError as exc:
        raise HTTPException(status_code=409, detail="A revisão não pôde ser validada.") from exc
    except StoryApprovalLedgerError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    update_json_item(
        PROJECTS_FILE,
        project_id,
        lambda current: {
            **current,
            "story_revisions": {
                **(current.get("story_revisions", {}) or {}),
                language: {
                    **((current.get("story_revisions", {}) or {}).get(language, {}) or {}),
                    "status": status.get("decision", "pending"),
                    "decision_id": status.get("decision_id"),
                    "decided_at": status.get("created_at"),
                },
            },
        },
    )
    return {"ok": True, "decision": event, "approval": status}
