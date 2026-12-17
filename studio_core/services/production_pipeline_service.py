from __future__ import annotations

import hashlib
from contextlib import nullcontext
import json
import os
import shutil
import socket
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List
from uuid import uuid4

from studio_core.core.config import APP_CONFIG, resolve_storage_path, storage_root_context
from studio_core.core.models import now_iso
from studio_core.core.storage import append_json_item, read_json, update_json_item
from studio_core.services.audiobook_service import build_audiobook
from studio_core.services.ebook_service import build_epub
from studio_core.services.book_media_service import approved_cover, approved_page_illustrations
from studio_core.services.illustration_integration_service import build_video_frame_sequence
from studio_core.services.ip_runtime_service import load_ip_runtime
from studio_core.services.project_factory_engine import run_project_factory_engine
from studio_core.services.saga_runtime_service import load_saga_runtime
from studio_core.services.story_generation_engine import generate_canon_story
from studio_core.services.story_revision_ledger_service import append_story_revision, commit_staged_story_revisions, verify_story_revision_ledger
from studio_core.services.project_write_lock_service import ProjectWriteLockBusy, project_write_lock
from studio_core.services.production_transaction_journal_service import (
    ProductionJournalError,
    archive_journal,
    export_tree_manifest,
    fsync_directory,
    list_incomplete_journals,
    read_journal,
    resolve_relative_path,
    snapshot_sha256,
    update_journal,
    write_journal,
)
from studio_core.services.video_service import build_series_episode, resolve_approved_series_audio

PROJECTS_FILE = "data/projects.json"
PRODUCTION_RUNS_FILE = "data/production_runs.json"

PIPELINE_STATES = [
    "draft",
    "running",
    "story_ready",
    "cover_ready",
    "ebook_ready",
    "audio_ready",
    "video_ready",
    "guide_ready",
    "completed",
    "failed",
]


def _safe_dict(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _safe_list(value: Any) -> List[Any]:
    return value if isinstance(value, list) else []


def _is_explicitly_approved(story: Dict[str, Any]) -> bool:
    return (
        story.get("approved") is True
        or str(story.get("editorial_status", "")).strip().lower() == "approved"
        or str(story.get("approval_state", "")).strip().lower() == "approved"
    )


def _get_project(project_id: str) -> Dict[str, Any] | None:
    projects = read_json(PROJECTS_FILE, [])
    for project in projects:
        if str(project.get("id", "")).strip() == str(project_id).strip():
            return project
    return None


def _resolve_languages(runtime: Dict[str, Any], project: Dict[str, Any], payload: Dict[str, Any]) -> List[str]:
    requested = payload.get("languages")
    if isinstance(requested, list) and requested:
        langs = [str(item).strip() for item in requested if str(item).strip()]
        if langs:
            return langs

    project_langs = project.get("output_languages")
    if isinstance(project_langs, list) and project_langs:
        langs = [str(item).strip() for item in project_langs if str(item).strip()]
        if langs:
            return langs

    runtime_langs = runtime.get("output_languages")
    if isinstance(runtime_langs, list) and runtime_langs:
        langs = [str(item).strip() for item in runtime_langs if str(item).strip()]
        if langs:
            return langs

    return [str(project.get("language") or runtime.get("default_language") or "pt-PT").strip() or "pt-PT"]


def _append_log(logs: List[Dict[str, Any]], message: str, level: str = "info") -> None:
    logs.append({
        "at": now_iso(),
        "level": level,
        "message": str(message).strip(),
    })


def _build_project_outputs_snapshot(
    current: Dict[str, Any],
    *,
    story: Dict[str, Any] | None = None,
    language_variants: Dict[str, Any] | None = None,
    cover: Dict[str, Any] | None = None,
    ebook: Dict[str, Any] | None = None,
    audiobook: Dict[str, Any] | None = None,
    video: Dict[str, Any] | None = None,
    guide: Dict[str, Any] | None = None,
    production: Dict[str, Any] | None = None,
    story_revisions: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    current_outputs = _safe_dict(current.get("outputs", {}))
    next_outputs = {
        **current_outputs,
        "covers": cover if cover is not None else current_outputs.get("covers"),
        "epub": ebook if ebook is not None else current_outputs.get("epub", {}),
        "audiobook": audiobook if audiobook is not None else current_outputs.get("audiobook", {}),
        "video": video if video is not None else current_outputs.get("video", {}),
        "guide": guide if guide is not None else current_outputs.get("guide"),
    }
    return {
        **current,
        "story": story if story is not None else current.get("story", {}),
        "language_variants": language_variants if language_variants is not None else current.get("language_variants", {}),
        "story_revisions": story_revisions if story_revisions is not None else current.get("story_revisions", {}),
        "editorial_status": (
            str(story.get("editorial_status") or "draft")
            if isinstance(story, dict) and story is not None
            else current.get("editorial_status", "draft")
        ),
        "cover_image": (cover or {}).get("file_path", current.get("cover_image", "")),
        "outputs": next_outputs,
        "production": production if production is not None else current.get("production", {}),
        "updated_at": now_iso(),
    }


def _update_project_outputs(
    project_id: str,
    *,
    story: Dict[str, Any] | None = None,
    language_variants: Dict[str, Any] | None = None,
    cover: Dict[str, Any] | None = None,
    ebook: Dict[str, Any] | None = None,
    audiobook: Dict[str, Any] | None = None,
    video: Dict[str, Any] | None = None,
    guide: Dict[str, Any] | None = None,
    production: Dict[str, Any] | None = None,
    story_revisions: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    def updater(current: Dict[str, Any]) -> Dict[str, Any]:
        return _build_project_outputs_snapshot(
            current,
            story=story,
            language_variants=language_variants,
            cover=cover,
            ebook=ebook,
            audiobook=audiobook,
            video=video,
            guide=guide,
            production=production,
            story_revisions=story_revisions,
        )
    return update_json_item(PROJECTS_FILE, project_id, updater)


def _build_story_variants(runtime: Dict[str, Any], project: Dict[str, Any], payload: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    languages = _resolve_languages(runtime, project, payload)
    project_title = str(project.get("title", "Projeto")).strip() or "Projeto"
    base_story = _safe_dict(project.get("story", {}))

    result: Dict[str, Dict[str, Any]] = {}
    for language in languages:
        raw_text = ""
        if language == str(project.get("language", "")).strip():
            raw_text = str(base_story.get("raw_text", "")).strip()

        result[language] = generate_canon_story({
            "saga_id": runtime.get("slug", "baribudos"),
            "title": project_title,
            "language": language,
            "raw_text": raw_text,
            "story_source_notes": _safe_dict(project.get("story_source")).get("story_source_notes", ""),
            "protagonist": payload.get("protagonist", ""),
            "value_theme": payload.get("value_theme", ""),
            "age_range": payload.get("age_range", ""),
            "creative_brief": payload.get("creative_brief") or payload.get("prompt") or payload.get("premise", ""),
        })

    return result


def _persist_story_revisions(project: Dict[str, Any], story_variants: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    project_id = str(project.get("id", "")).strip()
    saga_id = str(project.get("saga_slug", "baribudos")).strip() or "baribudos"
    revisions = dict(project.get("story_revisions", {}) or {})
    for language, story in story_variants.items():
        if not isinstance(story, dict) or not story:
            raise ValueError(f"story_revision_missing_generated_content:{language}")
        snapshot = {
            key: value for key, value in story.items()
            if key not in {"approved", "approval_state", "editorial_status", "status"}
        }
        previous = revisions.get(language, {})
        revision = append_story_revision(
            resolve_storage_path(),
            story=snapshot,
            project_id=project_id,
            saga_id=saga_id,
            story_id=f"{project_id}:{language}",
            language=language,
            prompt_version=f"baribudos-story-contract-v1:{story.get('generation_rework_mode', 'preserve_format')}",
            provider=str(story.get("generation_provider") or "deterministic_prototype"),
            model=str(story.get("generation_model") or "template-v1"),
            parent_revision_id=(
                str(previous.get("revision_id"))
                if isinstance(previous, dict) and previous.get("revision_id") else None
            ),
            actor_id="system:generation",
        )
        revisions[language] = {
            "revision_id": revision["revision_id"],
            "content_sha256": revision["content_sha256"],
            "record_hash": revision["record_hash"],
            "created_at": revision["created_at"],
            "status": "needs_review",
            "rework_mode": str(story.get("generation_rework_mode") or "preserve_format"),
        }
    return revisions


def _build_language_variants(story_variants: Dict[str, Dict[str, Any]], project_title: str) -> Dict[str, Any]:
    return {
        language: {
            **story,
            "language": language,
            "title": str(story.get("title", project_title)).strip() or project_title,
            "status": "generated",
        }
        for language, story in story_variants.items()
    }


def _run_manual_outputs(
    runtime: Dict[str, Any],
    project: Dict[str, Any],
    story_variants: Dict[str, Dict[str, Any]],
    payload: Dict[str, Any],
    logs: List[Dict[str, Any]],
) -> Dict[str, Any]:
    metadata = _safe_dict(runtime.get("metadata", {}))
    project_id = str(project.get("id", "")).strip()
    project_title = str(project.get("title", "Projeto")).strip() or "Projeto"
    project_language = str(project.get("language") or runtime.get("default_language") or "pt-PT").strip() or "pt-PT"
    current_outputs = _safe_dict(project.get("outputs", {}))
    cover_output = _safe_dict(current_outputs.get("covers", {})) or None

    output_story_language = project_language
    main_story = _safe_dict(story_variants.get(output_story_language, {}))
    if not main_story and story_variants:
        output_story_language = next(iter(story_variants.keys()))
        main_story = _safe_dict(story_variants[output_story_language])

    result = {
        "story": main_story,
        "story_variants": story_variants,
        "language_variants": _build_language_variants(story_variants, project_title),
        "cover": cover_output,
        "ebook": _safe_dict(current_outputs.get("epub", {})),
        "audiobook": _safe_dict(current_outputs.get("audiobook", {})),
        "video": _safe_dict(current_outputs.get("video", {})),
        "guide": current_outputs.get("guide"),
    }

    if bool(payload.get("createEpub", False)):
        _append_log(logs, "A gerar EPUB.")
        cover = approved_cover(project)
        if not cover.get("ok"):
            raise ValueError(f"EPUB bloqueado: capa {cover.get('error')}.")
        ebook_outputs: Dict[str, Any] = {}
        for language, story in story_variants.items():
            illustrated_story, illustration_readiness = approved_page_illustrations(project, story, language)
            if not illustration_readiness.get("ok"):
                raise ValueError(f"EPUB bloqueado para {language}: ilustrações aprovadas em falta ou inválidas: {illustration_readiness}.")
            ebook_outputs[language] = build_epub(
                illustrated_story,
                project_id=project_id,
                project_title=project_title,
                language=language,
                author=str(metadata.get("author_default", "")).strip() or "Autor",
                cover_path=cover["path"],
                saga_id=str(runtime.get("slug", "baribudos")),
                require_approved_media=True,
            )
        result["ebook"] = ebook_outputs
        _append_log(logs, "EPUB gerado.")

    if bool(payload.get("createAudiobook", False)):
        _append_log(logs, "A gerar audiobook.")
        result["audiobook"] = build_audiobook(
            story_variants,
            {
                "project_id": project_id,
                "project_title": project_title,
            },
        )
        _append_log(logs, "Audiobook gerado.")

    if bool(payload.get("createSeries", False)):
        _append_log(logs, "A gerar vídeo/série.")
        video_outputs: Dict[str, Any] = {}
        sequence_frames = _safe_list(build_video_frame_sequence(project).get("frames", []))
        for language, story in story_variants.items():
            series_audio_path = resolve_approved_series_audio(project, language) or ""
            video_outputs[language] = build_series_episode(
                story,
                {
                    "project_id": project_id,
                    "project_title": project_title,
                    "language": language,
                    "cover_path": (cover_output or {}).get("file_path") or project.get("cover_image", ""),
                    "series_audio_path": series_audio_path,
                    "sequence_frames": sequence_frames,
                },
            )
        result["video"] = video_outputs
        _append_log(logs, "Vídeo/série gerado.")

    return result


def _prepare_staging_root(staging_root: Path, project_id: str) -> Path:
    storage_root = APP_CONFIG.storage_root.expanduser().resolve()
    staging_root.mkdir(parents=True, exist_ok=False)
    for folder in ("data", "uploads", "assets", "voices", "covers"):
        source = storage_root / folder
        target = staging_root / folder
        if source.is_dir():
            shutil.copytree(source, target, dirs_exist_ok=True)
        else:
            target.mkdir(parents=True, exist_ok=True)
    # The revision ledger is copied into staging and merged atomically only
    # after project metadata and exports have reached their commit point.
    live_ledger = storage_root / "story-revisions.jsonl"
    if live_ledger.is_file():
        shutil.copy2(live_ledger, staging_root / "story-revisions.jsonl")
    staged_exports = staging_root / "exports"
    staged_exports.mkdir(parents=True, exist_ok=True)
    existing_project_exports = resolve_storage_path("exports", project_id)
    if existing_project_exports.is_dir():
        shutil.copytree(existing_project_exports, staged_exports / project_id, dirs_exist_ok=True)
    return staging_root



def _write_staging_manifest(
    staging_root: Path,
    *,
    run_id: str,
    project_id: str,
    state: str,
    error: str = "",
) -> None:
    manifest_path = staging_root / "run-manifest.json"
    payload = {
        "run_id": run_id,
        "project_id": project_id,
        "state": state,
        "pid": os.getpid(),
        "host": socket.gethostname(),
        "created_at_epoch": time.time(),
        "updated_at_epoch": time.time(),
        "error": str(error)[:500],
    }
    if manifest_path.exists():
        try:
            previous = json.loads(manifest_path.read_text(encoding="utf-8"))
            if isinstance(previous, dict):
                payload["created_at_epoch"] = previous.get("created_at_epoch", payload["created_at_epoch"])
        except (OSError, ValueError):
            raise RuntimeError("production_staging_manifest_corrupt")
    temporary = manifest_path.with_name(manifest_path.name + ".tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, sort_keys=True)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, manifest_path)


def collect_abandoned_production_staging(
    *,
    min_age_seconds: float = 24 * 60 * 60,
) -> List[str]:
    """Remove only stale staging runs whose project lock is no longer held."""
    staging_base = resolve_storage_path("temp", "production-staging")
    if not staging_base.is_dir() or staging_base.is_symlink():
        return []
    removed: List[str] = []
    now = time.time()
    protected_run_ids = {path.stem for path in list_incomplete_journals(APP_CONFIG.storage_root.expanduser().resolve())}
    for candidate in sorted(staging_base.iterdir()):
        if candidate.is_symlink() or not candidate.is_dir():
            continue
        try:
            candidate.resolve().relative_to(staging_base.resolve())
            manifest_path = candidate / "run-manifest.json"
            if manifest_path.is_symlink() or not manifest_path.is_file():
                continue
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            if not isinstance(manifest, dict):
                continue
            run_id = str(manifest.get("run_id") or "")
            if run_id in protected_run_ids:
                continue
            project_id = str(manifest.get("project_id") or "").strip()
            created_at = float(manifest.get("created_at_epoch") or 0)
            if run_id != candidate.name or not project_id or created_at <= 0:
                continue
            if now - created_at < max(0.0, min_age_seconds):
                continue
            # The cross-process project lock is the sole liveness authority.
            # Never signal a PID: os.kill(pid, 0) maps to TerminateProcess on Windows.
            try:
                with project_write_lock(project_id, timeout_seconds=0.01):
                    # Re-read identity and age after acquiring the lock.
                    current = json.loads(manifest_path.read_text(encoding="utf-8"))
                    if current.get("run_id") != run_id or current.get("project_id") != project_id:
                        continue
                    if time.time() - float(current.get("created_at_epoch") or 0) < max(0.0, min_age_seconds):
                        continue
                    candidate.resolve().relative_to(staging_base.resolve())
                    shutil.rmtree(candidate)
                    removed.append(run_id)
            except (OSError, ValueError, ProjectWriteLockBusy):
                continue
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            continue
    return removed


def _snapshot_staged_artifacts(staging_root: Path) -> Dict[str, str]:
    baseline: Dict[str, str] = {}
    export_root = staging_root / "exports"
    if not export_root.exists():
        return baseline
    for path in export_root.rglob("*"):
        if path.is_file():
            try:
                baseline[path.relative_to(export_root).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
            except OSError:
                continue
    return baseline


def _staged_artifacts(staging_root: Path, baseline: Dict[str, str] | None = None) -> List[Dict[str, Any]]:
    baseline = baseline or {}
    artifacts: List[Dict[str, Any]] = []
    export_root = staging_root / "exports"
    if export_root.exists():
        for path in sorted(export_root.rglob("*")):
            if not path.is_file():
                continue
            try:
                relative = path.relative_to(export_root).as_posix()
                digest = hashlib.sha256(path.read_bytes()).hexdigest()
                if baseline.get(relative) == digest:
                    continue
                artifacts.append({
                    "staged_path": str(path),
                    "relative_path": f"exports/{relative}",
                    "size_bytes": path.stat().st_size,
                    "sha256": digest,
                })
            except OSError:
                artifacts.append({"staged_path": str(path), "relative_path": "", "size_bytes": 0})
    failed_new = staging_root / "rollback" / "failed-new-project-exports"
    if failed_new.exists():
        for path in sorted(failed_new.rglob("*")):
            if path.is_file():
                try:
                    artifacts.append({
                        "staged_path": str(path),
                        "relative_path": f"rollback/failed-new-project-exports/{path.relative_to(failed_new).as_posix()}",
                        "size_bytes": path.stat().st_size,
                    })
                except OSError:
                    artifacts.append({"staged_path": str(path), "relative_path": "", "size_bytes": 0})
    return artifacts

def _commit_project_exports(staging_root: Path, project_id: str, run_id: str) -> List[tuple[Path, Path | None]]:
    staged = (staging_root / "exports" / project_id).resolve()
    try:
        staged.relative_to((staging_root / "exports").resolve())
    except ValueError as exc:
        raise ValueError("production_staging_project_path_escape") from exc
    if not staged.is_dir():
        return []
    storage_root = APP_CONFIG.storage_root.expanduser().resolve()
    destination = resolve_storage_path("exports", project_id)
    destination.parent.mkdir(parents=True, exist_ok=True)
    backup_root = staging_root / "rollback"
    backup_root.mkdir(parents=True, exist_ok=True)
    backup = backup_root / "project-exports"
    had_previous = destination.exists()
    if had_previous:
        os.replace(destination, backup)
        fsync_directory(destination.parent)
        fsync_directory(backup.parent)
    try:
        os.replace(staged, destination)
        fsync_directory(destination.parent)
        fsync_directory(staged.parent)
    except Exception:
        if had_previous and backup.exists():
            os.replace(backup, destination)
            fsync_directory(destination.parent)
            fsync_directory(backup.parent)
        raise
    return [(destination, backup if had_previous else None)]


def _rollback_committed_exports(committed: List[tuple[Path, Path | None]], staging_root: Path, project_id: str) -> None:
    for destination, backup in reversed(committed):
        if destination.exists():
            restore_staging = staging_root / "rollback" / "failed-new-project-exports"
            restore_staging.parent.mkdir(parents=True, exist_ok=True)
            os.replace(destination, restore_staging)
        if backup and backup.exists():
            os.replace(backup, destination)


def _rewrite_staged_paths(value: Any, staging_root: Path, storage_root: Path) -> Any:
    if isinstance(value, dict):
        rewritten: Dict[str, Any] = {}
        for key, item in value.items():
            if key in {"file_path", "path", "badge_file_path"} and isinstance(item, str) and item:
                try:
                    source = Path(item).resolve()
                    relative = source.relative_to(staging_root.resolve())
                    if relative.parts and relative.parts[0] == "exports":
                        rewritten[key] = str((storage_root / relative).resolve())
                    else:
                        rewritten[key] = item
                except (OSError, ValueError):
                    rewritten[key] = item
            else:
                rewritten[key] = _rewrite_staged_paths(item, staging_root, storage_root)
        return rewritten
    if isinstance(value, list):
        return [_rewrite_staged_paths(item, staging_root, storage_root) for item in value]
    return value


def _run_production_pipeline_locked(project_id: str, payload: Dict[str, Any] | None = None) -> Dict[str, Any]:
    payload = payload or {}
    project = _get_project(project_id)
    if not project:
        raise ValueError("Projeto não encontrado.")

    runtime = load_ip_runtime(str(project.get("saga_slug", "baribudos")).strip() or "baribudos")
    run_id = str(uuid4())
    logs: List[Dict[str, Any]] = []
    state = "running"
    staging_root: Path | None = None
    baseline_artifacts: Dict[str, str] = {}
    committed: List[tuple[Path, Path | None]] = []
    project_metadata_committed = False
    production_run_recorded = False
    revision_ledger_commit_state = "not_started"
    transaction_journal_path: Path | None = None

    mode = str(payload.get("mode", "auto")).strip().lower()
    if mode not in {"auto", "manual"}:
        mode = "auto"

    _append_log(logs, f"Pipeline iniciado em modo '{mode}'.")
    _append_log(logs, f"Runtime carregado: {runtime.get('name', '')} ({runtime.get('slug', '')}).")

    try:
        staging_root = APP_CONFIG.storage_root.expanduser().resolve() / "temp" / "production-staging" / run_id
        _prepare_staging_root(staging_root, project_id)
        _write_staging_manifest(staging_root, run_id=run_id, project_id=project_id, state="running")
        baseline_artifacts = _snapshot_staged_artifacts(staging_root)
        _append_log(logs, "Artefactos direcionados para staging isolado; outputs do projeto permanecem inalterados até ao commit final.")
        with storage_root_context(staging_root):
            if mode == "auto":
                _append_log(logs, "A executar factory engine automática.")
                result = run_project_factory_engine(
                    runtime=runtime,
                    project=project,
                    payload={
                        "createStory": payload.get("createStory", True),
                        "createCover": payload.get("createCover", True),
                        "createEpub": payload.get("createEpub", True),
                        "createAudiobook": payload.get("createAudiobook", True),
                        "createSeries": payload.get("createSeries", True),
                        "createGuide": payload.get("createGuide", True),
                        "languages": payload.get("languages"),
                        "age_range": payload.get("age_range", ""),
                        "protagonist": payload.get("protagonist", ""),
                        "value_theme": payload.get("value_theme", ""),
                        "creative_brief": payload.get("creative_brief") or payload.get("prompt") or payload.get("premise", ""),
                    },
                )
                story_revisions = dict(project.get("story_revisions", {}) or {})
                if bool(payload.get("createStory", True)):
                    story_revisions = _persist_story_revisions(project, _safe_dict(result.get("story_variants")))
                result["story_revisions"] = story_revisions
                state = "story_ready" if bool(_safe_dict(result.get("summary")).get("media_blocked")) else "completed"
                _append_log(
                    logs,
                    "Texto gerado para revisão; produção multimédia bloqueada até aprovação editorial."
                    if state == "story_ready" else "Factory automática concluída."
                )
            else:
                _append_log(logs, "A gerar story variants para modo manual.")
                story_variants = _build_story_variants(runtime, project, payload)
                story_revisions = _persist_story_revisions(project, story_variants)
                project_title = str(project.get("title", "Projeto")).strip() or "Projeto"
                main_language = str(project.get("language") or runtime.get("default_language") or "pt-PT").strip() or "pt-PT"
                main_story = _safe_dict(story_variants.get(main_language, {}))
                if not main_story and story_variants:
                    main_story = _safe_dict(next(iter(story_variants.values())))
                language_variants = _build_language_variants(story_variants, project_title)
                for language, variant in language_variants.items():
                    variant["status"] = "needs_review"
                current_outputs = _safe_dict(project.get("outputs", {}))
                result = {
                    "story": main_story,
                    "story_variants": story_variants,
                    "language_variants": language_variants,
                    "story_revisions": story_revisions,
                    "cover": _safe_dict(current_outputs.get("covers", {})) or None,
                    "ebook": _safe_dict(current_outputs.get("epub", {})),
                    "audiobook": _safe_dict(current_outputs.get("audiobook", {})),
                    "video": _safe_dict(current_outputs.get("video", {})),
                    "guide": current_outputs.get("guide"),
                    "summary": {
                        "media_gate_open": False,
                        "media_blocked": True,
                        "blocked_languages": list(story_variants.keys()),
                        "editorial_status": "needs_review",
                    },
                }
                state = "story_ready"
                _append_log(logs, "Texto disponível para revisão; saídas multimédia não foram geradas por falta de aprovação explícita.")

        # Freeze the exact before/after states and durably journal them before the first live swap.
        storage_root = APP_CONFIG.storage_root.expanduser().resolve()
        live_exports = resolve_storage_path("exports", project_id)
        staged_exports = staging_root / "exports" / project_id
        backup_exports = staging_root / "rollback" / "project-exports"
        old_exports_manifest = export_tree_manifest(live_exports)
        staged_exports_manifest = export_tree_manifest(staged_exports)
        new_exports_manifest = staged_exports_manifest if staged_exports_manifest["exists"] else old_exports_manifest
        result = _rewrite_staged_paths(result, staging_root, storage_root)
        production_summary = {
            "run_id": run_id,
            "mode": mode,
            "state": state,
            "runtime_slug": runtime.get("slug", ""),
            "runtime_name": runtime.get("name", ""),
            "logs": logs,
            "summary": result.get("summary", {}),
            "completed_at": now_iso(),
            "artifact_commit": "committed" if staged_exports_manifest["exists"] else "no_project_artifacts_requested",
            "transaction_journal_id": run_id,
        }
        new_project = _build_project_outputs_snapshot(
            project,
            story=result.get("story"),
            language_variants=result.get("language_variants"),
            cover=result.get("cover"),
            ebook=result.get("ebook"),
            audiobook=result.get("audiobook"),
            video=result.get("video"),
            guide=result.get("guide"),
            production=production_summary,
            story_revisions=result.get("story_revisions"),
        )
        live_ledger_path = storage_root / "story-revisions.jsonl"
        staged_ledger_path = staging_root / "story-revisions.jsonl"
        live_ledger_records = []
        if live_ledger_path.is_file():
            verify_story_revision_ledger(storage_root)
            live_ledger_records = [
                json.loads(line) for line in live_ledger_path.read_text(encoding="utf-8").splitlines() if line.strip()
            ]
        staged_ledger_records = []
        if staged_ledger_path.is_file():
            verify_story_revision_ledger(staging_root)
            staged_ledger_records = [
                json.loads(line) for line in staged_ledger_path.read_text(encoding="utf-8").splitlines() if line.strip()
            ]
        baseline_revision_ids = {item["revision_id"] for item in live_ledger_records}
        expected_revisions = [
            {"revision_id": item["revision_id"], "record_hash": item["record_hash"]}
            for item in staged_ledger_records
            if item.get("project_id") == project_id and item["revision_id"] not in baseline_revision_ids
        ]
        run_record = {
            "id": run_id,
            "project_id": project_id,
            "mode": mode,
            "state": state,
            "runtime_slug": runtime.get("slug", ""),
            "runtime_name": runtime.get("name", ""),
            "logs": logs,
            "artifact_commit": production_summary["artifact_commit"],
            "revision_ledger_commit": "pending",
            "created_at": now_iso(),
        }
        transaction_journal_path = write_journal(storage_root, {
            "run_id": run_id,
            "project_id": project_id,
            "phase": "prepared",
            "intended_state": state,
            "staging_relative_path": (staging_root.relative_to(storage_root)).as_posix(),
            "exports_relative_path": live_exports.relative_to(storage_root).as_posix(),
            "backup_relative_path": backup_exports.relative_to(storage_root).as_posix(),
            "had_previous_exports": old_exports_manifest["exists"],
            "old_exports_manifest": old_exports_manifest,
            "new_exports_manifest": new_exports_manifest,
            "old_project": project,
            "new_project": new_project,
            "old_project_sha256": snapshot_sha256(project),
            "new_project_sha256": snapshot_sha256(new_project),
            "expected_revisions": expected_revisions,
            "run_record": run_record,
            "created_at": now_iso(),
            "directory_fsync_supported": os.name != "nt",
        })
        update_journal(transaction_journal_path, {"phase": "swap_started"})
        committed = _commit_project_exports(staging_root, project_id, run_id)
        actual_exports_manifest = export_tree_manifest(live_exports)
        if actual_exports_manifest["sha256"] != new_exports_manifest["sha256"]:
            raise ProductionJournalError("production_journal_export_swap_hash_mismatch")
        update_journal(transaction_journal_path, {"phase": "exports_swapped"})
        def commit_project_snapshot(current: Dict[str, Any]) -> Dict[str, Any]:
            current_hash = snapshot_sha256(current)
            if current_hash == snapshot_sha256(new_project):
                return current
            if current_hash != snapshot_sha256(project):
                raise ProductionJournalError("production_journal_project_metadata_diverged")
            return new_project
        updated_project = update_json_item(PROJECTS_FILE, project_id, commit_project_snapshot)
        project_metadata_committed = True
        append_json_item(PRODUCTION_RUNS_FILE, run_record)
        production_run_recorded = True
        update_journal(transaction_journal_path, {"phase": "metadata_committed", "production_run_recorded": True})
        revision_ledger_commit_state = "committing"
        commit_staged_story_revisions(storage_root, staging_root, project_id=project_id)
        revision_ledger_commit_state = "committed"
        _verify_expected_revisions(storage_root, expected_revisions)
        update_journal(transaction_journal_path, {"phase": "ledger_committed"})
        update_json_item(
            PRODUCTION_RUNS_FILE,
            run_id,
            lambda current: {**current, "revision_ledger_commit": "committed", "reconciliation": {"outcome": "committed", "journal_id": run_id}, "updated_at": now_iso()},
        )
        update_journal(transaction_journal_path, {"phase": "resolved_commit", "resolved_at": now_iso()})
        archive_journal(storage_root, transaction_journal_path, "committed")
        for _, backup in committed:
            if backup and backup.exists():
                shutil.rmtree(backup, ignore_errors=True)
        if staging_root.exists():
            shutil.rmtree(staging_root, ignore_errors=True)
        return {
            "ok": True,
            "run_id": run_id,
            "mode": mode,
            "state": state,
            "runtime": {
                "slug": runtime.get("slug", ""),
                "name": runtime.get("name", ""),
                "validation": runtime.get("validation", {}),
            },
            "logs": logs,
            "result": result,
            "project": updated_project,
        }

    except Exception as exc:
        if transaction_journal_path is not None:
            if transaction_journal_path.exists():
                try:
                    update_journal(transaction_journal_path, {
                        "last_error": str(exc)[:1000],
                        "last_error_at": now_iso(),
                    })
                    _reconcile_one_production_journal(transaction_journal_path, lock_held=True)
                except Exception as recovery_error:
                    try:
                        if transaction_journal_path.exists():
                            update_journal(transaction_journal_path, {
                                "reconciliation_error": str(recovery_error)[:1000],
                                "reconciliation_error_at": now_iso(),
                            })
                    except Exception:
                        pass
                    _append_log(logs, f"Transação preservada para reconciliação fail-closed: {recovery_error}", level="error")
            raise
        if committed and staging_root:
            try:
                _rollback_committed_exports(committed, staging_root, project_id)
                committed = []
                _append_log(logs, "Commit revertido; os outputs anteriores foram restaurados.", level="warning")
            except Exception as rollback_error:
                _append_log(logs, f"Falha no rollback dos outputs: {rollback_error}", level="error")
        if project_metadata_committed:
            try:
                update_json_item(PROJECTS_FILE, project_id, lambda _current: dict(project))
                _append_log(logs, "Metadados do projeto restaurados após falha no commit transacional.", level="warning")
            except Exception as metadata_rollback_error:
                _append_log(logs, f"Falha ao restaurar metadados do projeto: {metadata_rollback_error}", level="error")
        partial_artifacts = _staged_artifacts(staging_root, baseline_artifacts) if staging_root and staging_root.exists() else []
        state = "failed"
        _append_log(logs, f"Falha no pipeline: {exc}", level="error")
        cleanup_ok = True
        if staging_root and staging_root.exists():
            try:
                _write_staging_manifest(
                    staging_root, run_id=run_id, project_id=project_id, state="failed", error=str(exc)
                )
                shutil.rmtree(staging_root)
            except Exception as cleanup_error:
                cleanup_ok = False
                _append_log(logs, f"Staging retido para recolha posterior: {cleanup_error}", level="warning")
        for item in partial_artifacts:
            item["disposition"] = "discarded_after_failure" if cleanup_ok else "retained_in_staging"
        _append_log(
            logs,
            f"Falha registada; {len(partial_artifacts)} artefacto(s) parcial(is) {'eliminado(s)' if cleanup_ok else 'mantido(s) em staging'}; outputs do projeto não foram atualizados.",
            level="warning",
        )
        failure_record = {
            "id": run_id,
            "project_id": project_id,
            "mode": mode,
            "state": state,
            "runtime_slug": runtime.get("slug", ""),
            "runtime_name": runtime.get("name", ""),
            "logs": logs,
            "partial_artifacts": partial_artifacts,
            "staging_cleanup_ok": cleanup_ok,
            "revision_ledger_commit": "commit_outcome_uncertain" if revision_ledger_commit_state == "committing" else ("failed_or_not_committed" if revision_ledger_commit_state == "not_started" else revision_ledger_commit_state),
            "created_at": now_iso(),
        }
        if production_run_recorded:
            update_json_item(
                PRODUCTION_RUNS_FILE,
                run_id,
                lambda current: {
                    **current,
                    "state": "failed",
                    "logs": logs,
                    "partial_artifacts": partial_artifacts,
                    "staging_cleanup_ok": cleanup_ok,
                    "revision_ledger_commit": "commit_outcome_uncertain" if revision_ledger_commit_state == "committing" else ("failed_or_not_committed" if revision_ledger_commit_state == "not_started" else revision_ledger_commit_state),
                    "updated_at": now_iso(),
                },
            )
        else:
            append_json_item(PRODUCTION_RUNS_FILE, failure_record)
        update_json_item(
            PROJECTS_FILE,
            project_id,
            lambda current: {
                **current,
                "production": {
                    "run_id": run_id,
                    "mode": mode,
                    "state": state,
                    "runtime_slug": runtime.get("slug", ""),
                    "runtime_name": runtime.get("name", ""),
                    "logs": logs,
                    "partial_artifacts": partial_artifacts,
                    "staging_cleanup_ok": cleanup_ok,
                    "updated_at": now_iso(),
                },
                "updated_at": now_iso(),
            },
        )
        raise




def _read_verified_ledger_records(storage_root: Path) -> List[Dict[str, Any]]:
    ledger_path = storage_root / "story-revisions.jsonl"
    if not ledger_path.is_file():
        return []
    verify_story_revision_ledger(storage_root)
    return [
        json.loads(line)
        for line in ledger_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _verify_expected_revisions(storage_root: Path, expected: List[Dict[str, str]]) -> None:
    records = _read_verified_ledger_records(storage_root)
    by_id = {item.get("revision_id"): item for item in records}
    for expected_record in expected:
        actual = by_id.get(expected_record.get("revision_id"))
        if not actual or actual.get("record_hash") != expected_record.get("record_hash"):
            raise ProductionJournalError("production_journal_expected_revision_not_verified")


def _upsert_reconciled_run(record: Dict[str, Any]) -> None:
    run_id = str(record.get("id") or "")
    runs = read_json(PRODUCTION_RUNS_FILE, [])
    if isinstance(runs, list) and any(str(item.get("id")) == run_id for item in runs if isinstance(item, dict)):
        update_json_item(
            PRODUCTION_RUNS_FILE,
            run_id,
            lambda current: {**current, **record},
        )
    else:
        append_json_item(PRODUCTION_RUNS_FILE, record)


def _reconcile_one_production_journal(journal_path: Path, *, lock_held: bool = False) -> Dict[str, Any]:
    storage_root = APP_CONFIG.storage_root.expanduser().resolve()
    if not journal_path.exists():
        return {"run_id": journal_path.stem, "outcome": "already_resolved"}
    journal = read_journal(journal_path)
    run_id = str(journal["run_id"])
    project_id = str(journal.get("project_id") or "").strip()
    if (
        not project_id
        or "/" in project_id
        or "\\" in project_id
        or project_id in {".", ".."}
        or journal_path.name != run_id + ".json"
    ):
        raise ProductionJournalError("production_journal_identity_mismatch")
    expected_staging = f"temp/production-staging/{run_id}"
    expected_exports = f"exports/{project_id}"
    expected_backup = f"{expected_staging}/rollback/project-exports"
    if journal.get("staging_relative_path") != expected_staging or journal.get("exports_relative_path") != expected_exports or journal.get("backup_relative_path") != expected_backup:
        raise ProductionJournalError("production_journal_path_identity_mismatch")
    staging_root = resolve_relative_path(storage_root, expected_staging, expected_prefix="temp")
    live_exports = resolve_relative_path(storage_root, expected_exports, expected_prefix="exports")
    backup_exports = resolve_relative_path(storage_root, expected_backup, expected_prefix="temp")
    old_project = journal.get("old_project")
    new_project = journal.get("new_project")
    if not isinstance(old_project, dict) or not isinstance(new_project, dict):
        raise ProductionJournalError("production_journal_project_snapshot_missing")
    if snapshot_sha256(old_project) != journal.get("old_project_sha256") or snapshot_sha256(new_project) != journal.get("new_project_sha256"):
        raise ProductionJournalError("production_journal_project_snapshot_hash_mismatch")
    if str(old_project.get("id")) != project_id or str(new_project.get("id")) != project_id:
        raise ProductionJournalError("production_journal_project_identity_mismatch")
    old_manifest = journal.get("old_exports_manifest")
    new_manifest = journal.get("new_exports_manifest")
    if not isinstance(old_manifest, dict) or not isinstance(new_manifest, dict):
        raise ProductionJournalError("production_journal_export_manifest_missing")
    expected_revisions = journal.get("expected_revisions")
    if not isinstance(expected_revisions, list) or any(
        not isinstance(item, dict) or not isinstance(item.get("revision_id"), str) or not isinstance(item.get("record_hash"), str)
        for item in expected_revisions
    ):
        raise ProductionJournalError("production_journal_revision_manifest_invalid")

    with (nullcontext() if lock_held else project_write_lock(project_id)):
        if not journal_path.exists():
            return {"run_id": run_id, "outcome": "already_resolved"}
        journal = read_journal(journal_path)
        current_project = _get_project(project_id)
        if not current_project:
            raise ProductionJournalError("production_journal_project_missing")
        current_project_hash = snapshot_sha256(current_project)
        old_project_hash = journal["old_project_sha256"]
        new_project_hash = journal["new_project_sha256"]
        current_production = _safe_dict(current_project.get("production"))
        current_reconciliation = _safe_dict(current_production.get("reconciliation"))
        rollback_marker_present = (
            current_reconciliation.get("journal_id") == run_id
            and current_reconciliation.get("outcome") == "restored_previous_state"
        )
        # A rollback marker is not a substitute for proving the project snapshot.
        # Only production metadata and updated_at may differ from the journal's old snapshot.
        current_project_without_runtime = dict(current_project)
        old_project_without_runtime = dict(old_project)
        current_project_without_runtime.pop("production", None)
        current_project_without_runtime.pop("updated_at", None)
        old_project_without_runtime.pop("production", None)
        old_project_without_runtime.pop("updated_at", None)
        rollback_marker_applied = (
            rollback_marker_present
            and current_project_without_runtime == old_project_without_runtime
        )
        if current_project_hash not in {old_project_hash, new_project_hash} and not rollback_marker_applied:
            raise ProductionJournalError(
                "production_journal_live_project_hash_diverged "
                "(rollback marker does not prove old project fields)"
            )
        live_manifest = export_tree_manifest(live_exports)
        stage_manifest = export_tree_manifest(staging_root / "exports" / project_id) if staging_root.exists() else {"exists": False, "entries": [], "sha256": "absent"}
        backup_manifest = export_tree_manifest(backup_exports)
        live_hash = live_manifest["sha256"]
        old_hash = old_manifest.get("sha256")
        new_hash = new_manifest.get("sha256")
        if not isinstance(old_hash, str) or not isinstance(new_hash, str):
            raise ProductionJournalError("production_journal_export_hash_missing")
        live_records = _read_verified_ledger_records(storage_root)
        live_by_id = {item.get("revision_id"): item for item in live_records}
        expected_present = []
        for item in expected_revisions:
            found = live_by_id.get(item["revision_id"])
            if found and found.get("record_hash") != item["record_hash"]:
                raise ProductionJournalError("production_journal_live_ledger_hash_diverged")
            expected_present.append(found is not None)
        if any(expected_present) and not all(expected_present):
            raise ProductionJournalError("production_journal_partial_ledger_commit")
        ledger_committed = bool(expected_revisions) and all(expected_present)
        if expected_revisions and not ledger_committed and not rollback_marker_applied:
            if not staging_root.exists():
                raise ProductionJournalError("production_journal_staged_ledger_missing")
            staged_records = _read_verified_ledger_records(staging_root)
            staged_by_id = {item.get("revision_id"): item for item in staged_records}
            for item in expected_revisions:
                staged = staged_by_id.get(item["revision_id"])
                if not staged or staged.get("record_hash") != item["record_hash"] or staged.get("project_id") != project_id:
                    raise ProductionJournalError("production_journal_staged_ledger_hash_diverged")

        phase = str(journal.get("phase") or "")
        commit_proven = (
            live_hash == new_hash
            and current_project_hash in {old_project_hash, new_project_hash}
            and (
                ledger_committed
                or not expected_revisions
                or staging_root.exists()
            )
            and (
                old_hash != new_hash
                or current_project_hash == new_project_hash
                or phase in {"exports_swapped", "metadata_committed", "ledger_committed", "resolved_commit"}
            )
        )
        rollback_proven = (
            rollback_marker_applied
            and live_hash == old_hash
            and not ledger_committed
        ) or (
            live_hash == old_hash
            and current_project_hash == old_project_hash
            and not ledger_committed
        ) or (
            not live_manifest["exists"]
            and backup_manifest["sha256"] == old_hash
            and backup_manifest["exists"]
            and stage_manifest["sha256"] == new_hash
            and current_project_hash == old_project_hash
            and not ledger_committed
        )

        if commit_proven:
            if current_project_hash == old_project_hash:
                update_json_item(
                    PROJECTS_FILE,
                    project_id,
                    lambda current: new_project if snapshot_sha256(current) == old_project_hash else (
                        current if snapshot_sha256(current) == new_project_hash
                        else (_ for _ in ()).throw(ProductionJournalError("production_journal_project_changed_during_recovery"))
                    ),
                )
            if expected_revisions and not ledger_committed:
                commit_staged_story_revisions(storage_root, staging_root, project_id=project_id)
            _verify_expected_revisions(storage_root, expected_revisions)
            run_record = dict(journal.get("run_record") or {})
            if not run_record:
                raise ProductionJournalError("production_journal_run_record_missing")
            run_record.update({
                "state": journal.get("intended_state", "completed"),
                "revision_ledger_commit": "committed",
                "reconciliation": {"outcome": "completed_commit", "journal_id": run_id, "reconciled_at": now_iso()},
                "updated_at": now_iso(),
            })
            _upsert_reconciled_run(run_record)
            update_journal(journal_path, {"phase": "resolved_commit", "resolved_at": now_iso(), "reconciliation_outcome": "completed_commit"})
            archive_journal(storage_root, journal_path, "committed")
            if staging_root.exists():
                shutil.rmtree(staging_root, ignore_errors=True)
            return {"run_id": run_id, "outcome": "completed_commit"}

        if rollback_proven:
            if not live_manifest["exists"] and backup_manifest["exists"]:
                live_exports.parent.mkdir(parents=True, exist_ok=True)
                os.replace(backup_exports, live_exports)
                fsync_directory(live_exports.parent)
                fsync_directory(backup_exports.parent)
            restored_manifest = export_tree_manifest(live_exports)
            if restored_manifest["sha256"] != old_hash:
                raise ProductionJournalError("production_journal_rollback_verification_failed")
            run_record = dict(journal.get("run_record") or {})
            if not run_record:
                raise ProductionJournalError("production_journal_run_record_missing")
            run_record.update({
                "state": "failed",
                "revision_ledger_commit": "not_committed",
                "staging_cleanup_ok": True,
                "reconciliation": {"outcome": "restored_previous_state", "journal_id": run_id, "reconciled_at": now_iso()},
                "logs": list(run_record.get("logs") or []) + [{
                    "at": now_iso(), "level": "warning",
                    "message": "Startup reconciliation restored the proven pre-transaction state.",
                }],
                "updated_at": now_iso(),
            })
            _upsert_reconciled_run(run_record)
            if not rollback_marker_applied:
                update_json_item(
                    PROJECTS_FILE,
                    project_id,
                    lambda current: {
                        **current,
                        "production": {
                            "run_id": run_id,
                            "state": "failed",
                            "staging_cleanup_ok": True,
                            "reconciliation": {
                                "outcome": "restored_previous_state",
                                "journal_id": run_id,
                                "reconciled_at": now_iso(),
                            },
                        },
                        "updated_at": now_iso(),
                    } if snapshot_sha256(current) == old_project_hash else (
                        current if (
                            _safe_dict(_safe_dict(current.get("production")).get("reconciliation")).get("journal_id") == run_id
                            and _safe_dict(_safe_dict(current.get("production")).get("reconciliation")).get("outcome") == "restored_previous_state"
                        ) else (_ for _ in ()).throw(ProductionJournalError("production_journal_project_changed_during_rollback"))
                    ),
                )
            # Preserve staging before archive: the collector only sees the disposable root.
            update_journal(journal_path, {
                "phase": "resolved_rollback",
                "resolved_at": journal.get("resolved_at") or now_iso(),
                "reconciliation_outcome": "restored_previous_state",
            })
            evidence_root = storage_root / "temp" / "production-staging-evidence"
            evidence_root.mkdir(parents=True, exist_ok=True, mode=0o700)
            try:
                os.chmod(evidence_root, 0o700)
            except OSError:
                pass
            evidence_path = evidence_root / run_id
            if staging_root.exists():
                if evidence_path.exists():
                    raise ProductionJournalError("production_journal_evidence_collision")
                os.replace(staging_root, evidence_path)
                fsync_directory(evidence_root)
                fsync_directory(staging_root.parent)
            elif evidence_path.exists() and (evidence_path.is_symlink() or not evidence_path.is_dir()):
                raise ProductionJournalError("production_journal_evidence_path_unsafe")
            archive_journal(storage_root, journal_path, "rolled-back")
            return {"run_id": run_id, "outcome": "restored_previous_state"}

        raise ProductionJournalError("production_journal_state_ambiguous_fail_closed")


def reconcile_incomplete_production_transactions() -> List[Dict[str, Any]]:
    storage_root = APP_CONFIG.storage_root.expanduser().resolve()
    outcomes = []
    for journal_path in list_incomplete_journals(storage_root):
        try:
            outcomes.append(_reconcile_one_production_journal(journal_path))
        except ProductionJournalError as exc:
            project_id = "unknown"
            try:
                candidate = json.loads(journal_path.read_text(encoding="utf-8"))
                if isinstance(candidate, dict) and isinstance(candidate.get("project_id"), str):
                    project_id = candidate["project_id"]
            except (OSError, UnicodeError, json.JSONDecodeError):
                pass
            raise ProductionJournalError(
                "production_reconciliation_blocked "
                f"journal={journal_path} project={project_id} reason={exc}. "
                "Action: preserve this journal, project exports, backups and evidence; "
                "inspect the journal and matching hashes, then perform a reviewed recovery. "
                "Do not delete or rewrite evidence automatically."
            ) from exc
    return outcomes



def run_production_pipeline(project_id: str, payload: Dict[str, Any] | None = None) -> Dict[str, Any]:
    """Serialize every production transaction for this project across processes."""
    normalized_project_id = str(project_id or "").strip()
    if not normalized_project_id:
        raise ValueError("project_id_required_for_production")
    reconcile_incomplete_production_transactions()
    collect_abandoned_production_staging()
    with project_write_lock(normalized_project_id):
        # The project snapshot is intentionally loaded only after acquiring the lock.
        return _run_production_pipeline_locked(normalized_project_id, payload)



def list_production_runs() -> List[Dict[str, Any]]:
    runs = read_json(PRODUCTION_RUNS_FILE, [])
    return runs if isinstance(runs, list) else []
    
