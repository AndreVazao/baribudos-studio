from __future__ import annotations

import hashlib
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
from studio_core.services.illustration_integration_service import build_video_frame_sequence
from studio_core.services.ip_runtime_service import load_ip_runtime
from studio_core.services.project_factory_engine import run_project_factory_engine
from studio_core.services.saga_runtime_service import load_saga_runtime
from studio_core.services.story_generation_engine import generate_canon_story
from studio_core.services.story_revision_ledger_service import append_story_revision, commit_staged_story_revisions
from studio_core.services.project_write_lock_service import ProjectWriteLockBusy, project_write_lock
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
        ebook_outputs: Dict[str, Any] = {}
        for language, story in story_variants.items():
            ebook_outputs[language] = build_epub(
                story,
                project_id=project_id,
                project_title=project_title,
                language=language,
                author=str(metadata.get("author_default", "")).strip() or "Autor",
                cover_path=(cover_output or {}).get("file_path") or project.get("cover_image") or None,
                saga_id=str(runtime.get("slug", "baribudos")),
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
    try:
        os.replace(staged, destination)
    except Exception:
        if had_previous and backup.exists():
            os.replace(backup, destination)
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

        # The project export directory is swapped only after every requested stage succeeds.
        committed = _commit_project_exports(staging_root, project_id, run_id)
        result = _rewrite_staged_paths(result, staging_root, APP_CONFIG.storage_root.expanduser().resolve())
        production_summary = {
            "run_id": run_id,
            "mode": mode,
            "state": state,
            "runtime_slug": runtime.get("slug", ""),
            "runtime_name": runtime.get("name", ""),
            "logs": logs,
            "summary": result.get("summary", {}),
            "completed_at": now_iso(),
            "artifact_commit": "committed" if committed else "no_project_artifacts_requested",
        }
        updated_project = _update_project_outputs(
            project_id,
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
        project_metadata_committed = True
        append_json_item(PRODUCTION_RUNS_FILE, {
            "id": run_id,
            "project_id": project_id,
            "mode": mode,
            "state": state,
            "runtime_slug": runtime.get("slug", ""),
            "runtime_name": runtime.get("name", ""),
            "logs": logs,
            "artifact_commit": "committed" if committed else "no_project_artifacts_requested",
            "revision_ledger_commit": "pending",
            "created_at": now_iso(),
        })
        production_run_recorded = True
        if staging_root:
            revision_ledger_commit_state = "committing"
            commit_staged_story_revisions(
                APP_CONFIG.storage_root.expanduser().resolve(),
                staging_root,
                project_id=project_id,
            )
            revision_ledger_commit_state = "committed"
        else:
            revision_ledger_commit_state = "not_required"
        try:
            update_json_item(
                PRODUCTION_RUNS_FILE,
                run_id,
                lambda current: {**current, "revision_ledger_commit": "committed", "updated_at": now_iso()},
            )
        except Exception as run_update_error:
            # The project, exports and revision ledger are already committed.
            # Do not roll them back and create a phantom revision because a
            # secondary run-index status update failed.
            _append_log(logs, f"Ledger commit concluído; atualização do índice de runs pendente: {run_update_error}", level="warning")
        for _, backup in committed:
            if backup and backup.exists():
                shutil.rmtree(backup, ignore_errors=True)
        if staging_root.exists():
            _write_staging_manifest(staging_root, run_id=run_id, project_id=project_id, state="completed")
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



def run_production_pipeline(project_id: str, payload: Dict[str, Any] | None = None) -> Dict[str, Any]:
    """Serialize every production transaction for this project across processes."""
    normalized_project_id = str(project_id or "").strip()
    if not normalized_project_id:
        raise ValueError("project_id_required_for_production")
    collect_abandoned_production_staging()
    with project_write_lock(normalized_project_id):
        # The project snapshot is intentionally loaded only after acquiring the lock.
        return _run_production_pipeline_locked(normalized_project_id, payload)



def list_production_runs() -> List[Dict[str, Any]]:
    runs = read_json(PRODUCTION_RUNS_FILE, [])
    return runs if isinstance(runs, list) else []
    
