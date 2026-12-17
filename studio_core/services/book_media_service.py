from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, Dict, List, Tuple

from PIL import Image

from studio_core.core.config import APP_CONFIG


def _safe_dict(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _safe_list(value: Any) -> List[Any]:
    return value if isinstance(value, list) else []


def validate_private_image(file_path: Any) -> Dict[str, Any]:
    raw = str(file_path or "").strip()
    result: Dict[str, Any] = {"ok": False, "path": raw, "sha256": "", "size_bytes": 0, "format": "", "error": ""}
    if not raw:
        result["error"] = "image_path_missing"
        return result
    try:
        root = Path(APP_CONFIG.storage_root).expanduser().resolve()
        candidate = Path(raw).expanduser()
        if not candidate.is_absolute():
            candidate = root / candidate
        resolved = candidate.resolve(strict=True)
        try:
            resolved.relative_to(root)
        except ValueError:
            result["error"] = "image_outside_private_storage"
            return result
        cursor = candidate
        while cursor != cursor.parent:
            if cursor.is_symlink():
                result["error"] = "image_symlink_not_allowed"
                return result
            if cursor == root:
                break
            cursor = cursor.parent
        if not resolved.is_file():
            result["error"] = "image_not_regular_file"
            return result
        size = resolved.stat().st_size
        if size <= 0:
            result["error"] = "image_empty"
            return result
        digest = hashlib.sha256(resolved.read_bytes()).hexdigest()
        with Image.open(resolved) as image:
            image.verify()
        with Image.open(resolved) as image:
            width, height = image.size
            image_format = str(image.format or "").upper()
            if width <= 0 or height <= 0 or image_format not in {"PNG", "JPEG", "WEBP"}:
                result["error"] = "image_dimensions_or_format_invalid"
                return result
        result.update({"ok": True, "path": str(resolved), "sha256": digest, "size_bytes": size, "format": image_format})
        return result
    except FileNotFoundError:
        result["error"] = "image_file_missing"
    except (OSError, ValueError):
        result["error"] = "image_decode_failed"
    return result


def approved_cover(project: Dict[str, Any]) -> Dict[str, Any]:
    outputs = _safe_dict(project.get("outputs"))
    cover = _safe_dict(outputs.get("covers"))
    recorded_path = str(cover.get("file_path") or "").strip()
    project_path = str(project.get("cover_image") or "").strip()
    path = recorded_path or project_path
    if recorded_path and project_path:
        try:
            if Path(recorded_path).expanduser().resolve(strict=False) != Path(project_path).expanduser().resolve(strict=False):
                return {"ok": False, "path": path, "error": "cover_asset_reference_mismatch"}
        except (OSError, ValueError):
            return {"ok": False, "path": path, "error": "cover_asset_reference_mismatch"}
    approval = _safe_dict(cover.get("editorial_approval"))
    if approval.get("status") != "approved":
        return {"ok": False, "path": path, "error": "cover_not_editorially_approved"}
    if not str(approval.get("approved_by") or "").strip() or str(approval.get("approved_role") or "").strip().lower() not in {"owner", "admin", "editor"}:
        return {"ok": False, "path": path, "error": "cover_approval_provenance_missing"}
    validation = validate_private_image(path)
    if not validation["ok"]:
        return validation
    if str(approval.get("sha256") or "") != validation["sha256"]:
        return {**validation, "ok": False, "error": "cover_approval_stale"}
    return {**validation, "approved": True}


def approved_page_illustrations(project: Dict[str, Any], story: Dict[str, Any], language: str = "") -> Tuple[Dict[str, Any], Dict[str, Any]]:
    pages = _safe_list(story.get("pages"))
    pipeline = _safe_dict(project.get("illustration_pipeline"))
    pipeline_language = str(pipeline.get("language") or "").strip()
    requested_language = str(language or story.get("language") or project.get("language") or "").strip()
    frames = [
        _safe_dict(frame) for frame in _safe_list(pipeline.get("frames"))
        if str(_safe_dict(frame).get("frame_type") or "").strip() == "book_page"
        and _safe_dict(frame).get("approved") is True
        and str(_safe_dict(frame).get("status") or "").strip() == "approved"
    ]
    by_page: Dict[int, List[Dict[str, Any]]] = {}
    rejected: List[Dict[str, Any]] = []
    for frame in frames:
        try:
            page_number = int(frame.get("page_number") or 0)
        except (TypeError, ValueError):
            rejected.append({"page_number": 0, "frame_id": frame.get("id", ""), "reason": "illustration_page_number_invalid"})
            continue
        validation = validate_private_image(frame.get("image_path"))
        if not validation["ok"]:
            rejected.append({"page_number": page_number, "frame_id": frame.get("id", ""), "reason": validation["error"]})
            continue
        if str(frame.get("approved_image_sha256") or "") != validation["sha256"]:
            rejected.append({"page_number": page_number, "frame_id": frame.get("id", ""), "reason": "illustration_approval_stale"})
            continue
        if not str(frame.get("approved_by") or "").strip() or str(frame.get("approved_role") or "").strip().lower() not in {"owner", "admin", "editor"}:
            rejected.append({"page_number": page_number, "frame_id": frame.get("id", ""), "reason": "illustration_approval_provenance_missing"})
            continue
        by_page.setdefault(page_number, []).append({**frame, "validated_image": validation})
    enriched = []
    missing: List[Dict[str, Any]] = []
    seen_pages = set()
    for index, raw_page in enumerate(pages, start=1):
        page = _safe_dict(raw_page)
        try:
            page_number = int(page.get("pageNumber") or index)
        except (TypeError, ValueError):
            page_number = index
        if page_number in seen_pages:
            missing.append({"page_number": page_number, "reason": "duplicate_story_page_number"})
            enriched.append({**page, "illustration_path": "", "has_illustration": False})
            continue
        seen_pages.add(page_number)
        matches = by_page.get(page_number, [])
        if len(matches) != 1:
            missing.append({"page_number": page_number, "reason": "illustration_missing_or_ambiguous" if not matches else "multiple_approved_illustrations"})
            enriched.append({**page, "illustration_path": "", "has_illustration": False})
            continue
        frame = matches[0]
        enriched.append({
            **page,
            "illustration_path": frame["validated_image"]["path"],
            "illustration_frame_id": str(frame.get("id") or ""),
            "illustration_frame_type": "book_page",
            "has_illustration": True,
        })
    for page_number, matches in by_page.items():
        if page_number not in seen_pages:
            rejected.extend({"page_number": page_number, "frame_id": frame.get("id", ""), "reason": "illustration_page_not_in_story"} for frame in matches)
    language_ok = bool(requested_language and pipeline_language == requested_language)
    if not pages:
        missing.insert(0, {"page_number": 0, "reason": "story_pages_missing"})
    if not language_ok:
        missing.insert(0, {"page_number": 0, "reason": "illustration_pipeline_language_mismatch"})
    result_story = {**story, "pages": enriched}
    status = {
        "ok": not missing and not rejected and bool(pages),
        "language": requested_language,
        "pipeline_language": pipeline_language,
        "pages_required": len(pages),
        "pages_illustrated": sum(1 for page in enriched if page.get("has_illustration")),
        "missing": missing,
        "rejected": rejected,
    }
    return result_story, status
