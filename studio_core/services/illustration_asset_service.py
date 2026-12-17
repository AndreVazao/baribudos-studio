from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any, Dict, List
from uuid import uuid4

from studio_core.core.config import resolve_storage_path
from studio_core.core.models import now_iso
from studio_core.core.storage import update_json_item
from studio_core.services.illustration_pipeline_service import get_project_illustration_pipeline
from studio_core.services.book_media_service import validate_private_image

PROJECTS_FILE = "data/projects.json"
ALLOWED_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}


def _safe_dict(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _safe_list(value: Any) -> List[Any]:
    return value if isinstance(value, list) else []


def _normalized_ext(filename: str) -> str:
    ext = Path(str(filename or "")).suffix.lower()
    return ext if ext in ALLOWED_EXTENSIONS else ".png"


def _frame_output_dir(project_id: str, frame_type: str) -> Path:
    return resolve_storage_path("exports", project_id, "visuals", frame_type)


def _build_storage_name(frame_id: str, original_filename: str) -> str:
    return f"{frame_id}{_normalized_ext(original_filename)}"


def _find_frame(frames: List[Any], frame_id: str) -> Dict[str, Any]:
    for item in frames:
        frame = _safe_dict(item)
        if str(frame.get("id", "")).strip() == str(frame_id).strip():
            return frame
    raise ValueError("Frame não encontrado.")


def attach_uploaded_frame_image(*, project_id: str, frame_id: str, source_path: str, original_filename: str) -> Dict[str, Any]:
    pipeline = get_project_illustration_pipeline(project_id)
    frames = _safe_list(pipeline.get("frames", []))
    if not frames:
        raise ValueError("Projeto sem pipeline de ilustração.")
    _find_frame(frames, frame_id)
    src = Path(str(source_path or "")).expanduser().resolve()
    if not src.is_file() or src.stat().st_size <= 0:
        raise ValueError("Ficheiro fonte não encontrado ou vazio.")
    selected_frame = _find_frame(frames, frame_id)
    frame_type = str(selected_frame.get("frame_type", "book_page")).strip() or "book_page"
    output_dir = _frame_output_dir(project_id, frame_type)
    output_dir.mkdir(parents=True, exist_ok=True)
    target_path = output_dir / _build_storage_name(frame_id, original_filename)
    shutil.copy2(src, target_path)
    validation = validate_private_image(str(target_path))
    if not validation.get("ok"):
        target_path.unlink(missing_ok=True)
        raise ValueError(f"Imagem inválida para o frame {frame_id}: {validation.get('error')}.")
    image_record = {
        "id": str(uuid4()), "frame_id": frame_id, "frame_type": frame_type,
        "file_name": target_path.name, "file_path": str(target_path), "uploaded_at": now_iso(),
        "approval_state": "pending", "sha256": validation["sha256"],
    }

    def updater(current: Dict[str, Any]) -> Dict[str, Any]:
        pipeline_data = _safe_dict(current.get("illustration_pipeline", {}))
        updated_frames = []
        for item in _safe_list(pipeline_data.get("frames", [])):
            frame = _safe_dict(item)
            if str(frame.get("id", "")).strip() == str(frame_id).strip():
                updated_frames.append({
                    **frame, "status": "uploaded_needs_review", "approval_state": "pending",
                    "approved": False, "approved_image_sha256": "",
                    "uploaded_manually": True, "image_path": str(target_path), "updated_at": now_iso(),
                })
            else:
                updated_frames.append(frame)
        visuals = _safe_dict(current.get("visuals", {}))
        return {
            **current,
            "illustration_pipeline": {**pipeline_data, "frames": updated_frames, "updated_at": now_iso()},
            "visuals": {**visuals, "frame_assets": _safe_list(visuals.get("frame_assets", [])) + [image_record]},
            "updated_at": now_iso(),
        }

    updated_project = update_json_item(PROJECTS_FILE, project_id, updater)
    return {"ok": True, "asset": image_record, "project": updated_project}


def attach_generated_frame_images(*, project_id: str, images: List[Dict[str, str]]) -> Dict[str, Any]:
    """Persist a generated batch as draft assets in one project-record update."""
    frames = _safe_list(get_project_illustration_pipeline(project_id).get("frames", []))
    if not frames:
        raise ValueError("Projeto sem pipeline de ilustração.")
    prepared = []
    seen = set()
    for item in images:
        frame_id = str(item.get("frame_id", "")).strip()
        if not frame_id or frame_id in seen:
            raise ValueError("Frame de geração ausente ou duplicado.")
        seen.add(frame_id)
        frame = _find_frame(frames, frame_id)
        src = Path(str(item.get("source_path", "")).strip()).expanduser().resolve()
        if not src.is_file() or src.stat().st_size <= 0:
            raise ValueError(f"Ficheiro gerado inválido para o frame {frame_id}.")
        frame_type = str(frame.get("frame_type", "book_page")).strip() or "book_page"
        target = _frame_output_dir(project_id, frame_type) / _build_storage_name(
            frame_id, str(item.get("original_filename", src.name))
        )
        prepared.append((frame_id, frame_type, src, target))

    copied: List[Path] = []
    records: List[Dict[str, Any]] = []
    try:
        for frame_id, frame_type, src, target in prepared:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, target)
            copied.append(target)
            records.append({
                "id": str(uuid4()), "frame_id": frame_id, "frame_type": frame_type,
                "file_name": target.name, "file_path": str(target), "uploaded_at": now_iso(),
                "origin": "generated",
            })
        by_frame = {record["frame_id"]: record for record in records}

        def updater(current: Dict[str, Any]) -> Dict[str, Any]:
            pipeline_data = _safe_dict(current.get("illustration_pipeline", {}))
            updated_frames = []
            for item in _safe_list(pipeline_data.get("frames", [])):
                frame = _safe_dict(item)
                record = by_frame.get(str(frame.get("id", "")).strip())
                if record:
                    updated_frames.append({
                        **frame, "status": "generated_needs_review",
                        "generation_status": "generated_needs_review", "approval_state": "pending",
                        "approved": False, "uploaded_manually": False,
                        "image_path": record["file_path"], "updated_at": now_iso(),
                    })
                else:
                    updated_frames.append(frame)
            visuals = _safe_dict(current.get("visuals", {}))
            return {
                **current,
                "illustration_pipeline": {**pipeline_data, "frames": updated_frames, "updated_at": now_iso()},
                "visuals": {**visuals, "frame_assets": _safe_list(visuals.get("frame_assets", [])) + records},
                "updated_at": now_iso(),
            }

        updated_project = update_json_item(PROJECTS_FILE, project_id, updater)
    except Exception:
        for path in copied:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        raise
    return {"ok": True, "assets": records, "project": updated_project}


def list_approved_frames(project: Dict[str, Any]) -> List[Dict[str, Any]]:
    pipeline = _safe_dict(project.get("illustration_pipeline", {}))
    return [
        frame for item in _safe_list(pipeline.get("frames", []))
        if bool((frame := _safe_dict(item)).get("approved", False))
        and str(frame.get("image_path", "")).strip()
    ]


def build_storyboard_manifest(project: Dict[str, Any]) -> Dict[str, Any]:
    entries = [{
        "frame_id": frame.get("id", ""), "page_number": frame.get("page_number", 0),
        "page_title": frame.get("page_title", ""), "frame_type": frame.get("frame_type", ""),
        "image_path": frame.get("image_path", ""), "prompt": frame.get("prompt", ""),
    } for frame in list_approved_frames(project)]
    return {
        "project_id": project.get("id", ""), "project_title": project.get("title", ""),
        "saga_slug": project.get("saga_slug", ""), "frames_count": len(entries),
        "frames": sorted(entries, key=lambda item: (item.get("page_number", 0), item.get("frame_type", ""))),
        "generated_at": now_iso(),
    }
