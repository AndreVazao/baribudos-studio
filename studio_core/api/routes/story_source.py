from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from studio_core.services.project_route_auth import require_project_path_access
from studio_core.services.auth_principal import AuthenticatedPrincipal

from studio_core.services.story_intake_service import MAX_UPLOAD_BYTES, StoryIntakeError, import_story_file

from studio_core.services.story_source_service import (
    get_story_source,
    get_story_source_gate,
    lock_story_text,
    save_story_source,
)

router = APIRouter(prefix="/story-source", tags=["story-source"])


@router.get("/{project_id}")
def read_story_source(project_id: str, _principal=Depends(require_project_path_access)) -> dict:
    try:
        return {"ok": True, "story_source": get_story_source(project_id)}
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{project_id}")
def write_story_source(project_id: str, payload: dict | None = None, _principal=Depends(require_project_path_access)) -> dict:
    try:
        return save_story_source(project_id, payload or {})
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{project_id}/lock")
def lock_text(project_id: str, approved: bool = False, principal: AuthenticatedPrincipal = Depends(require_project_path_access)) -> dict:
    if principal.role.lower() not in {"owner", "admin", "creator"}:
        raise HTTPException(status_code=403, detail="Sem permissão para bloquear ou aprovar o texto.")
    try:
        return lock_story_text(project_id, approved=approved)
    except ValueError as exc:
        status = 404 if str(exc) == "Projeto não encontrado." else 400
        raise HTTPException(status_code=status, detail=str(exc)) from exc


@router.get("/{project_id}/gate")
def read_story_source_gate(project_id: str, _principal=Depends(require_project_path_access)) -> dict:
    try:
        return get_story_source_gate(project_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{project_id}/import")
async def import_story_source(
    project_id: str,
    file: UploadFile = File(...),
    language: str = Form(""),
    origin_type: str = Form("baribudos_cross_conversation"),
    source_platform: str = Form("ChatGPT"),
    rights_basis: str = Form(""),
    notes: str = Form(""),
    principal: AuthenticatedPrincipal = Depends(require_project_path_access),
) -> dict:
    if principal.role.lower() not in {"owner", "admin", "creator", "editor"}:
        raise HTTPException(status_code=403, detail="Sem permissão para importar uma obra.")
    chunks: list[bytes] = []
    total = 0
    try:
        while True:
            chunk = await file.read(1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_UPLOAD_BYTES:
                raise HTTPException(status_code=413, detail="Ficheiro excede o limite de 50 MB.")
            chunks.append(chunk)
        data = b"".join(chunks)
        return import_story_file(
            project_id,
            file_name=str(file.filename or ""),
            data=data,
            language=language,
            origin_type=origin_type,
            source_platform=source_platform,
            rights_basis=rights_basis,
            notes=notes,
            actor_id=principal.user_id,
            actor_role=principal.role,
        )
    except StoryIntakeError as exc:
        message = str(exc)
        if message == "project_not_found":
            status = 404
        elif message == "story_intake_file_type_not_supported":
            status = 415
        elif message == "story_intake_file_size_invalid":
            status = 413
        else:
            status = 400
        raise HTTPException(status_code=status, detail=message) from exc
    finally:
        await file.close()
