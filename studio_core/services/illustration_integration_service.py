from __future__ import annotations

from typing import Any, Dict, List

from studio_core.services.illustration_asset_service import build_storyboard_manifest, list_approved_frames
from studio_core.services.book_media_service import approved_page_illustrations


def _safe_dict(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _safe_list(value: Any) -> List[Any]:
    return value if isinstance(value, list) else []


def build_page_illustration_map(project: Dict[str, Any], language: str = "") -> Dict[int, Dict[str, Any]]:
    story_variants = _safe_dict(project.get("language_variants"))
    story = _safe_dict(story_variants.get(language)) if language else {}
    if not story:
        story = _safe_dict(project.get("story"))
    enriched, _status = approved_page_illustrations(project, story, language)
    result: Dict[int, Dict[str, Any]] = {}
    for index, page in enumerate(_safe_list(enriched.get("pages")), start=1):
        item = _safe_dict(page)
        if not item.get("has_illustration"):
            continue
        try:
            page_number = int(item.get("pageNumber") or index)
        except (TypeError, ValueError):
            continue
        result[page_number] = {
            "id": item.get("illustration_frame_id", ""),
            "page_number": page_number,
            "frame_type": "book_page",
            "image_path": item.get("illustration_path", ""),
            "approved": True,
            "status": "approved",
        }
    return result


def enrich_story_pages_with_illustrations(project: Dict[str, Any], story: Dict[str, Any]) -> Dict[str, Any]:
    enriched, _status = approved_page_illustrations(
        project, _safe_dict(story), str(_safe_dict(story).get("language") or project.get("language") or "")
    )
    return enriched

def build_video_frame_sequence(project: Dict[str, Any]) -> Dict[str, Any]:
    manifest = build_storyboard_manifest(project)
    frames = _safe_list(manifest.get("frames", []))

    sequence = []
    for index, raw_frame in enumerate(frames, start=1):
        frame = _safe_dict(raw_frame)
        image_path = str(frame.get("image_path", "")).strip()
        if not image_path:
            continue

        sequence.append({
            "index": index,
            "frame_id": str(frame.get("frame_id", "")).strip(),
            "page_number": int(frame.get("page_number", 0) or 0),
            "page_title": str(frame.get("page_title", "")).strip(),
            "frame_type": str(frame.get("frame_type", "")).strip(),
            "image_path": image_path,
            "prompt": str(frame.get("prompt", "")).strip(),
        })

    return {
        "project_id": project.get("id", ""),
        "project_title": project.get("title", ""),
        "frames_count": len(sequence),
        "frames": sequence,
}
