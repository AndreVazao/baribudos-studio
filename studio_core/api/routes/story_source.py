from __future__ import annotations

import difflib
import hashlib

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile

from studio_core.core.config import APP_CONFIG
from studio_core.core.storage import read_json
from studio_core.services.project_route_auth import require_project_path_access
from studio_core.services.auth_principal import AuthenticatedPrincipal

from studio_core.services.story_intake_service import MAX_UPLOAD_BYTES, StoryIntakeError, extract_story_text, import_story_file
from studio_core.services.story_revision_ledger_service import StoryRevisionLedgerError, get_story_revision

from studio_core.services.project_write_lock_service import project_write_lock_path_dependency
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


@router.post("/{project_id}", dependencies=[Depends(project_write_lock_path_dependency)])
def write_story_source(project_id: str, payload: dict | None = None, principal: AuthenticatedPrincipal = Depends(require_project_path_access)) -> dict:
    if principal.role.lower() not in {"owner", "admin", "creator", "editor"}:
        raise HTTPException(status_code=403, detail="Sem permissão para editar o texto original.")
    try:
        return save_story_source(project_id, payload or {})
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{project_id}/lock", dependencies=[Depends(project_write_lock_path_dependency)])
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


@router.post("/{project_id}/preview")
async def preview_story_source(
    project_id: str,
    file: UploadFile = File(...),
    principal: AuthenticatedPrincipal = Depends(require_project_path_access),
) -> dict:
    if principal.role.lower() not in {"owner", "admin", "creator", "editor"}:
        await file.close()
        raise HTTPException(status_code=403, detail="Sem permissão para analisar uma obra.")
    try:
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = await file.read(1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_UPLOAD_BYTES:
                raise HTTPException(status_code=413, detail="Ficheiro excede o limite de 50 MB.")
            chunks.append(chunk)
        parsed = extract_story_text(str(file.filename or ""), b"".join(chunks))
        return {
            "ok": True,
            "project_id": project_id,
            "preview": {
                "filename": parsed["filename"],
                "extension": parsed["extension"],
                "mime_type": parsed["mime_type"],
                "file_size": parsed["file_size"],
                "original_sha256": parsed["original_sha256"],
                "extracted_text_sha256": parsed["extracted_text_sha256"],
                "character_count": parsed["character_count"],
                "word_count": parsed["word_count"],
                "page_count": parsed["page_count"],
                "chapter_count": parsed["chapter_count"],
                "parser": parsed["parser"],
                "text_preview": parsed["extracted_text"][:12000],
                "preview_truncated": len(parsed["extracted_text"]) > 12000,
                "persisted": False,
            },
        }
    except StoryIntakeError as exc:
        message = str(exc)
        status = 415 if message == "story_intake_file_type_not_supported" else 413 if message == "story_intake_file_size_invalid" else 400
        raise HTTPException(status_code=status, detail=message) from exc
    finally:
        await file.close()


@router.post("/{project_id}/import", dependencies=[Depends(project_write_lock_path_dependency)])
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
        await file.close()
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


@router.get("/{project_id}/revision-diff")
def get_story_revision_diff(
    project_id: str,
    language: str = "pt-PT",
    principal: AuthenticatedPrincipal = Depends(require_project_path_access),
) -> dict:
    projects = read_json("data/projects.json", [])
    project = next(
        (
            item for item in projects
            if isinstance(item, dict) and str(item.get("id", "")).strip() == project_id
        ),
        None,
    )
    if not project:
        raise HTTPException(status_code=404, detail="Projeto não encontrado.")
    revision_ref = (project.get("story_revisions", {}) or {}).get(language, {})
    if not isinstance(revision_ref, dict) or not revision_ref.get("revision_id"):
        raise HTTPException(status_code=404, detail="Ainda não existe uma edição de trabalho para este idioma.")
    try:
        revision = get_story_revision(APP_CONFIG.storage_root, str(revision_ref["revision_id"]))
    except StoryRevisionLedgerError as exc:
        raise HTTPException(status_code=409, detail="Não foi possível validar a revisão imutável.") from exc
    if (
        revision.get("project_id") != project_id
        or revision.get("saga_id") != str(project.get("saga_slug", ""))
        or revision.get("language") != language
        or revision.get("content_sha256") != revision_ref.get("content_sha256")
    ):
        raise HTTPException(status_code=409, detail="A revisão não corresponde à versão atual do projeto.")

    source = (project.get("story_source", {}) or {}).get("story_source_text", "")
    story = revision.get("story", {}) if isinstance(revision.get("story"), dict) else {}
    working = str(story.get("raw_text", "")).strip()
    if not working:
        pages = story.get("pages", []) if isinstance(story.get("pages"), list) else []
        working = "\n\n".join(
            str(page.get("text", "")).strip()
            for page in pages
            if isinstance(page, dict) and str(page.get("text", "")).strip()
        )
    source_text = str(source or "")
    diff_lines = list(difflib.unified_diff(
        source_text.splitlines(),
        working.splitlines(),
        fromfile="original-importado",
        tofile="edicao-de-trabalho",
        lineterm="",
        n=3,
    ))
    truncated = len(diff_lines) > 5000
    diff_text = "\n".join(diff_lines[:5000])
    added = sum(1 for line in diff_lines if line.startswith("+") and not line.startswith("+++"))
    removed = sum(1 for line in diff_lines if line.startswith("-") and not line.startswith("---"))
    return {
        "ok": True,
        "project_id": project_id,
        "language": language,
        "revision_id": revision.get("revision_id"),
        "revision_status": revision_ref.get("status", "needs_review"),
        "rework_mode": story.get("generation_rework_mode", revision_ref.get("rework_mode", "preserve_format")),
        "source_sha256": (project.get("story_source", {}) or {}).get("extracted_text_sha256") or hashlib.sha256(source_text.encode("utf-8")).hexdigest(),
        "working_sha256": revision.get("content_sha256"),
        "source_word_count": len(source_text.split()),
        "working_word_count": len(working.split()),
        "added_lines": added,
        "removed_lines": removed,
        "diff": diff_text,
        "diff_truncated": truncated,
        "approval_required": True,
    }
