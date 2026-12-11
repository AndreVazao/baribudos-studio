from __future__ import annotations

from typing import Any, Dict

from studio_core.core.config import APP_CONFIG
from studio_core.core.models import now_iso
from studio_core.core.storage import read_json, update_json_item
from studio_core.services.project_factory_engine import run_project_factory_engine
from studio_core.services.saga_runtime_service import load_saga_runtime
from studio_core.services.story_source_service import get_story_source, get_story_source_gate
from studio_core.services.story_generation_provider import is_story_provider_configured
from studio_core.services.story_revision_ledger_service import append_story_revision

PROJECTS_FILE = "data/projects.json"


def get_factory_capabilities() -> Dict[str, Any]:
    return {
        "engine": "project-factory-engine-v2",
        "story": True,
        "cover": True,
        "epub": True,
        "audiobook": True,
        "video": True,
        "guide": True,
        "runtime_canon_aware": True,
        "text_first_gate": True,
        "provider_backed_story_generation": is_story_provider_configured(),
        "generation_mode": "provider_backed" if is_story_provider_configured() else "deterministic_prototype",
        "miniseries_mode": "animatic_only",
        "final_character_animation": False,
    }


def _get_project(project_id: str) -> Dict[str, Any] | None:
    projects = read_json(PROJECTS_FILE, [])
    for project in projects:
        if str(project.get("id", "")) == str(project_id):
            return project
    return None


def run_factory(project_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    project = _get_project(project_id)
    if not project:
        raise ValueError("Projeto não encontrado.")

    payload = payload or {}
    create_story = bool(payload.get("createStory", True))
    story_gate = get_story_source_gate(project_id).get("story_source_gate", {})
    story_source = get_story_source(project_id)

    provider_configured = is_story_provider_configured()
    rework_mode = str(payload.get("rework_mode") or "preserve_format").strip()
    if rework_mode not in {"preserve_format", "light_revision", "deep_revision", "canon_adaptation", "full_rebuild"}:
        raise ValueError("story_rework_mode_invalid")
    if create_story and not provider_configured and rework_mode != "preserve_format":
        raise ValueError("story_rework_provider_required_for_selected_mode")
    payload["rework_mode"] = rework_mode
    creative_brief = str(
        payload.get("creative_brief") or payload.get("prompt") or payload.get("premise") or ""
    ).strip()
    source_ready = bool(story_gate.get("ready_for_text_first_pipeline", False))
    if create_story and not source_ready and not (provider_configured and creative_brief):
        raise ValueError(
            "story_generation_requires_locked_source_or_configured_provider_with_creative_brief"
        )

    project_for_engine = {
        **project,
        "story": {
            **(project.get("story", {}) or {}),
            "raw_text": str(story_source.get("story_source_text", "")).strip() or str((project.get("story", {}) or {}).get("raw_text", "")).strip(),
        },
    }

    saga_id = str(project.get("saga_slug", "baribudos")).strip() or "baribudos"
    runtime = load_saga_runtime(saga_id)

    result = run_project_factory_engine(
        runtime=runtime,
        project=project_for_engine,
        payload=payload,
    )

    story = result.get("story", {}) or {}
    language_variants = result.get("language_variants", {}) or {}
    cover_output = result.get("cover")
    ebook_outputs = result.get("ebook", {}) or {}
    audiobook_outputs = result.get("audiobook", {}) or {}
    video_outputs = result.get("video", {}) or {}
    guide_output = result.get("guide")
    summary = result.get("summary", {}) or {}
    story_variants = result.get("story_variants", {}) or {}
    story_revisions = dict(project.get("story_revisions", {}) or {})
    if create_story:
        for language, generated_story in story_variants.items():
            if not isinstance(generated_story, dict) or not generated_story:
                raise ValueError(f"story_revision_missing_generated_content:{language}")
            snapshot = {
                key: value for key, value in generated_story.items()
                if key not in {"approved", "approval_state", "editorial_status", "status"}
            }
            previous = story_revisions.get(language, {})
            revision = append_story_revision(
                APP_CONFIG.storage_root,
                story=snapshot,
                project_id=project_id,
                saga_id=saga_id,
                story_id=f"{project_id}:{language}",
                language=language,
                prompt_version=f"baribudos-story-contract-v1:{generated_story.get('generation_rework_mode', 'preserve_format')}",
                provider=str(generated_story.get("generation_provider") or "deterministic_prototype"),
                model=str(generated_story.get("generation_model") or "template-v1"),
                parent_revision_id=(
                    str(previous.get("revision_id"))
                    if isinstance(previous, dict) and previous.get("revision_id") else None
                ),
                actor_id="system:generation",
            )
            story_revisions[language] = {
                "revision_id": revision["revision_id"],
                "story_id": revision["story_id"],
                "content_sha256": revision["content_sha256"],
                "record_hash": revision["record_hash"],
                "created_at": revision["created_at"],
                "status": "needs_review",
            "rework_mode": str(generated_story.get("generation_rework_mode") or "preserve_format"),
            }

    update_json_item(
        PROJECTS_FILE,
        project_id,
        lambda current: {
            **current,
            "story": story,
            "language_variants": language_variants,
            "story_revisions": story_revisions,
            "editorial_status": (
                str(story.get("editorial_status") or "draft")
                if isinstance(story, dict) and story
                else current.get("editorial_status", "draft")
            ),
            "cover_image": (cover_output or {}).get("file_path", current.get("cover_image", "")),
            "outputs": {
                **(current.get("outputs", {}) or {}),
                "covers": cover_output or (current.get("outputs", {}) or {}).get("covers"),
                "epub": ebook_outputs,
                "audiobook": audiobook_outputs,
                "video": video_outputs,
                "guide": guide_output,
            },
            "factory": {
                "summary": {
                    **summary,
                    "completed_at": now_iso(),
                }
            },
            "updated_at": now_iso(),
        },
    )

    return {
        "story": story,
        "language_variants": language_variants,
        "story_revisions": story_revisions,
        "cover": cover_output,
        "ebook": ebook_outputs,
        "audiobook": audiobook_outputs,
        "video": video_outputs,
        "guide": guide_output,
        "summary": {
            **summary,
            "completed_at": now_iso(),
            "text_first_gate": story_gate,
        },
    }
