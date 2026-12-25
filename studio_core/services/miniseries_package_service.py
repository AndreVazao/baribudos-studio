from __future__ import annotations

from typing import Any, Dict

from studio_core.services.book_media_service import approved_page_illustrations
from studio_core.services.miniseries_adaptation_service import (
    MiniseriesAdaptationError,
    build_miniseries_script,
    is_template_source,
)
from studio_core.services.series_audio_ledger_service import (
    SeriesAudioLedgerError,
    resolve_approved_scene_audio,
)
from studio_core.services.story_approval_ledger_service import is_project_story_approved
from studio_core.services.video_service import build_series_episode


class MiniseriesPackageError(ValueError):
    """The approved story cannot be packaged as a final montage or animatic."""


def prepare_miniseries_adaptation(
    project: Dict[str, Any],
    story: Dict[str, Any],
    language: str,
) -> Dict[str, Any]:
    if is_template_source(project, story):
        raise MiniseriesPackageError("template_source_blocked")
    if not is_project_story_approved(project, story, language):
        raise MiniseriesPackageError("approved_story_required")
    enriched_story, media_readiness = approved_page_illustrations(project, story, language)
    if not media_readiness.get("ok"):
        raise MiniseriesPackageError(f"approved_page_illustrations_unavailable:{media_readiness}")
    try:
        return build_miniseries_script(
            project,
            story,
            language=language,
            enriched_story=enriched_story,
        )
    except MiniseriesAdaptationError as exc:
        raise MiniseriesPackageError(str(exc)) from exc


def render_miniseries_package(
    project: Dict[str, Any],
    story: Dict[str, Any],
    language: str,
    adaptation_script: Dict[str, Any],
    *,
    project_title: str | None = None,
    cover_path: str = "",
) -> Dict[str, Any]:
    project_id = str(project.get("id") or "").strip()
    if not project_id:
        raise MiniseriesPackageError("project_id_missing")
    try:
        audio_state = resolve_approved_scene_audio(project_id, language, adaptation_script)
    except SeriesAudioLedgerError as exc:
        # A corrupt or tampered approval ledger must not silently downgrade into
        # an apparently successful silent package.
        raise MiniseriesPackageError(f"series_audio_ledger_unavailable:{exc}") from exc

    sequence_frames = [
        {
            "index": scene["scene_number"],
            "frame_id": scene["illustration"]["frame_id"],
            "page_number": scene["source_page_number"],
            "image_path": scene["illustration"]["image_path"],
            "scene_id": scene["scene_id"],
        }
        for scene in adaptation_script["scenes"]
    ]
    title = str(project_title or project.get("title") or "Projeto")
    result = build_series_episode(
        {**story, "language": language},
        {
            "project_id": project_id,
            "project_title": title,
            "language": language,
            "cover_path": cover_path,
            "scene_audio_tracks": audio_state["tracks"],
            "sequence_frames": sequence_frames,
        },
    )
    result["adaptation_script"] = adaptation_script
    result["scenes"] = [
        {
            "scene_id": scene["scene_id"],
            "scene_number": scene["scene_number"],
            "source_page_number": scene["source_page_number"],
            "narration_text": scene["narration_text"],
            "illustration_frame_id": scene["illustration"]["frame_id"],
            "illustration_sha256": scene["illustration"]["sha256"],
            "audio_status": "approved" if scene["scene_id"] in audio_state["tracks"] else "not_approved",
            "audio_artifact_id": audio_state["tracks"].get(scene["scene_id"], {}).get("artifact_id"),
        }
        for scene in adaptation_script["scenes"]
    ]
    result["audio_approval"] = audio_state
    result["audio_included"] = bool(result.get("audio_included"))
    result["audio_assets_included"] = bool(result.get("audio_assets_included"))
    result["narration_status"] = audio_state["narration_status"]
    is_final = (
        bool(audio_state["all_scenes_approved"])
        and bool(result.get("audio_included"))
        and bool(result.get("finalizable"))
        and result.get("artifact_kind") == "final_miniseries_montage"
    )
    result["narration_included"] = is_final
    result["narration_assets_included"] = bool(result.get("audio_assets_included"))
    result["status"] = "final" if is_final else "animatic_only"
    result["artifact_kind"] = "final_miniseries_montage" if is_final else "animatic"
    result["production_status"] = "final" if is_final else "animatic_only"
    result["finalizable"] = is_final
    result["blocked_reason"] = (
        None if is_final
        else "approved_narration_missing_or_final_media_validation_failed"
    )
    return result
