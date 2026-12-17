from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Dict, List, Tuple

from studio_core.services.book_media_service import validate_private_image


class MiniseriesAdaptationError(ValueError):
    """The source story cannot be safely adapted into a miniseries script."""


def _mapping(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _pages(value: Any) -> List[Dict[str, Any]]:
    if not isinstance(value, list):
        return []
    return [_mapping(item) for item in value]


def _canonical_hash(value: Any) -> str:
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def is_template_source(project: Dict[str, Any], story: Dict[str, Any]) -> bool:
    """Reject template lineage even when mutable approval flags claim success."""
    markers = (
        project.get("is_template"),
        project.get("template"),
        project.get("template_id"),
        story.get("is_template"),
        story.get("template"),
        story.get("template_id"),
    )
    if any(value is True or (value is not None and value is not False and value != "") for value in markers):
        return True
    for value in (
        project.get("source_type"),
        project.get("source_kind"),
        project.get("origin_type"),
        story.get("source_type"),
        story.get("source_kind"),
        story.get("origin_type"),
    ):
        if str(value or "").strip().lower() in {"template", "story_template", "template_seed"}:
            return True
    return False


def build_miniseries_script(
    project: Dict[str, Any],
    story: Dict[str, Any],
    *,
    language: str,
    enriched_story: Dict[str, Any],
) -> Dict[str, Any]:
    """Create one scene per approved story page, preserving its exact page text.

    No dialogue, transitions, voice-over, or connective prose is invented here.
    The narration_text is a byte-for-byte-equivalent Python string copy of the
    approved page text after normalizing the source field to a string.
    """
    if is_template_source(project, story):
        raise MiniseriesAdaptationError("template_source_blocked")
    pages = _pages(enriched_story.get("pages"))
    if not pages:
        raise MiniseriesAdaptationError("approved_story_pages_missing")

    project_id = str(project.get("id") or "").strip()
    if not project_id:
        raise MiniseriesAdaptationError("project_id_missing")
    revision = _mapping(_mapping(project.get("story_revisions")).get(language))
    revision_id = str(revision.get("revision_id") or "").strip()
    revision_hash = str(revision.get("content_sha256") or "").strip()
    if not revision_id or len(revision_hash) != 64:
        raise MiniseriesAdaptationError("approved_story_revision_binding_missing")

    scenes: List[Dict[str, Any]] = []
    seen_pages = set()
    for index, page in enumerate(pages, start=1):
        try:
            page_number = int(page.get("pageNumber") or index)
        except (TypeError, ValueError) as exc:
            raise MiniseriesAdaptationError("story_page_number_invalid") from exc
        if page_number <= 0 or page_number in seen_pages:
            raise MiniseriesAdaptationError("story_page_number_duplicate_or_invalid")
        seen_pages.add(page_number)
        text = page.get("text")
        if not isinstance(text, str) or not text.strip():
            raise MiniseriesAdaptationError(f"story_page_text_missing:{page_number}")
        image_path = str(page.get("illustration_path") or "").strip()
        frame_id = str(page.get("illustration_frame_id") or "").strip()
        if page.get("has_illustration") is not True or not image_path or not frame_id:
            raise MiniseriesAdaptationError(f"approved_page_illustration_missing:{page_number}")
        image_validation = validate_private_image(image_path)
        if not image_validation.get("ok"):
            raise MiniseriesAdaptationError(
                f"approved_page_illustration_invalid:{page_number}:{image_validation.get('error', 'unknown')}"
            )
        illustration_sha256 = str(image_validation.get("sha256") or "")
        if len(illustration_sha256) != 64:
            raise MiniseriesAdaptationError(f"approved_page_illustration_hash_missing:{page_number}")
        scene_material = {
            "project_id": project_id,
            "story_revision": revision_id,
            "language": language,
            "page_number": page_number,
            "source_text": text,
            "illustration_frame_id": frame_id,
        }
        scenes.append({
            "scene_id": f"scene-{page_number:04d}-{_canonical_hash(scene_material)[:12]}",
            "scene_number": index,
            "source_page_number": page_number,
            "source_story_revision": revision_id,
            "source_story_sha256": revision_hash,
            "narration_text": text,
            "illustration": {
                "frame_id": frame_id,
                "image_path": image_path,
                "sha256": illustration_sha256,
                "approval_required": True,
            },
        })

    script_body = {
        "project_id": project_id,
        "language": language,
        "story_revision": revision_id,
        "story_sha256": revision_hash,
        "scenes": scenes,
    }
    return {
        "format": "baribudos.miniseries-script.v1",
        **script_body,
        "script_sha256": _canonical_hash(script_body),
        "narration_policy": "exact_approved_page_text_only",
        "audio_status": "not_approved",
        "status": "adaptation_script",
    }
