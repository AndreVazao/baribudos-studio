from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from studio_core.core.models import now_iso
from studio_core.core.storage import read_json, update_json_item, write_json
from studio_core.services.illustration_provider_service import generate_illustration
from studio_core.services.illustration_generation_service import list_illustration_jobs
from studio_core.services.illustration_asset_service import attach_generated_frame_images
from studio_core.services.local_engine_manager_service import ensure_provider_running
from studio_core.services.saga_runtime_service import load_saga_runtime

PROJECTS_FILE = "data/projects.json"
ILLUSTRATION_JOBS_FILE = "data/illustration_jobs.json"


def _safe_dict(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _safe_list(value: Any) -> List[Any]:
    return value if isinstance(value, list) else []


def _get_project(project_id: str) -> Dict[str, Any] | None:
    for project in read_json(PROJECTS_FILE, []):
        if str(project.get("id", "")).strip() == str(project_id).strip():
            return project
    return None


def _build_saga_style(runtime: Dict[str, Any]) -> Dict[str, Any]:
    canons = _safe_dict(runtime.get("canons", {}))
    visual = _safe_dict(canons.get("visual", {}))
    characters = _safe_dict(canons.get("characters", {}))
    return {
        "palette": _safe_dict(runtime.get("palette", {})),
        "visual": {
            "style": str(visual.get("style", "")).strip(),
            "environment": str(_safe_dict(visual.get("environment_rules", {})).get("world", "")).strip(),
            "lighting": str(_safe_dict(visual.get("lighting_rules", {})).get("type", "")).strip(),
            "tone": ", ".join(str(item).strip() for item in _safe_list(visual.get("emotional_tone", [])) if str(item).strip()),
        },
        "character_rules": str(_safe_dict(characters.get("visual_dna", {}))).strip(),
    }


def _persist_project_job_results(project_id: str, project_jobs: List[Dict[str, Any]]) -> None:
    all_jobs = read_json(ILLUSTRATION_JOBS_FILE, [])
    if not isinstance(all_jobs, list):
        all_jobs = []
    replacement_by_id = {
        str(_safe_dict(job).get("id", "")).strip(): _safe_dict(job)
        for job in project_jobs
    }
    merged = []
    seen = set()
    for item in all_jobs:
        job = _safe_dict(item)
        job_id = str(job.get("id", "")).strip()
        if str(job.get("project_id", "")).strip() == str(project_id).strip():
            replacement = replacement_by_id.get(job_id)
            if replacement is not None:
                merged.append(replacement)
                seen.add(job_id)
        else:
            merged.append(job)
    merged.extend(job for job_id, job in replacement_by_id.items() if job_id not in seen)
    write_json(ILLUSTRATION_JOBS_FILE, merged)


def run_local_illustration_generation(project_id: str, payload: Dict[str, Any] | None = None) -> Dict[str, Any]:
    payload = payload or {}
    provider = str(payload.get("provider", "automatic1111")).strip() or "automatic1111"
    if provider == "stable_diffusion":
        raise ValueError("ComfyUI não é suportado nesta versão; a integração futura exige gateway IPC autenticado.")
    auto_start = bool(payload.get("auto_start", True))
    project = _get_project(project_id)
    if not project:
        raise ValueError("Projeto não encontrado.")
    jobs = list_illustration_jobs(project_id)
    if not jobs:
        raise ValueError("Projeto sem jobs de ilustração.")

    runtime = load_saga_runtime(str(project.get("saga_slug", "baribudos")).strip() or "baribudos")
    saga_style = _build_saga_style(runtime)
    candidates = [
        _safe_dict(job) for job in jobs
        if str(_safe_dict(job).get("state", "")).strip() in {"queued", "failed"}
    ]
    if not candidates:
        return {"ok": True, "provider": provider, "generated_count": 0, "failed_count": 0, "generated": [], "project": project}

    generated = []
    failure = None
    try:
        if provider in {"stable_diffusion", "automatic1111"} and auto_start:
            ensure_provider_running(provider)
        for job in candidates:
            job_id = str(job.get("id", "")).strip()
            frame_id = str(job.get("frame_id", "")).strip()
            prompt = str(job.get("prompt", "")).strip()
            if not prompt or not frame_id:
                failure = {"job_id": job_id, "error": "job_missing_prompt_or_frame_id"}
                break
            result = generate_illustration(prompt=prompt, provider=provider, saga_style=saga_style)
            file_path = str(result.get("file_path", "")).strip()
            generated_path = Path(file_path).expanduser() if file_path else None
            if (
                not bool(result.get("ok"))
                or generated_path is None
                or not generated_path.is_file()
                or generated_path.stat().st_size <= 0
            ):
                failure = {
                    "job_id": job_id,
                    "error": str(result.get("error") or "illustration_provider_failed_or_invalid_file"),
                }
                break
            generated.append({
                "job_id": job_id, "frame_id": frame_id, "provider": result.get("provider", provider),
                "source_path": file_path, "original_filename": Path(file_path).name or "generated.png",
                "fallback_used": bool(result.get("fallback_used", False)),
            })
        if failure:
            raise RuntimeError(str(failure["error"]))
        if generated:
            generated_by_id = {item["job_id"]: item for item in generated}
            staged_jobs = []
            for item in jobs:
                job = _safe_dict(item)
                generated_item = generated_by_id.get(str(job.get("id", "")).strip())
                if generated_item:
                    staged_jobs.append({
                        **job, "state": "generated", "provider": generated_item["provider"],
                        "generated_file_path": generated_item["source_path"], "approved": False,
                        "updated_at": now_iso(),
                    })
                else:
                    staged_jobs.append(job)
            _persist_project_job_results(project_id, staged_jobs)
            attach_generated_frame_images(project_id=project_id, images=generated)
    except Exception as exc:
        error = str(exc) or exc.__class__.__name__
        candidate_ids = {str(job.get("id", "")).strip() for job in candidates}
        failed_jobs = []
        for item in jobs:
            job = _safe_dict(item)
            job_id = str(job.get("id", "")).strip()
            if job_id in candidate_ids:
                job_error = error
                if failure and job_id != failure["job_id"]:
                    job_error = f"batch_aborted_due_to_job_failure:{failure['job_id']}:{error}"
                failed_jobs.append({**job, "state": "failed", "error": job_error, "approved": False, "updated_at": now_iso()})
            else:
                failed_jobs.append(job)
        _persist_project_job_results(project_id, failed_jobs)
        updated_project = update_json_item(
            PROJECTS_FILE, project_id,
            lambda current: {
                **current,
                "illustration_generation": {
                    **_safe_dict(current.get("illustration_generation", {})), "provider": provider,
                    "state": "failed", "generated_count": 0, "failed_count": len(candidates),
                    "error": error, "auto_start": auto_start, "updated_at": now_iso(),
                },
                "updated_at": now_iso(),
            },
        )
        return {"ok": False, "provider": provider, "generated_count": 0, "failed_count": len(candidates),
                "error": error, "generated": [], "project": updated_project}

    updated_project = update_json_item(
        PROJECTS_FILE, project_id,
        lambda current: {
            **current,
            "illustration_generation": {
                **_safe_dict(current.get("illustration_generation", {})), "provider": provider,
                "state": "generated", "generated_count": len(generated), "failed_count": 0,
                "auto_start": auto_start, "updated_at": now_iso(),
            },
            "updated_at": now_iso(),
        },
    )
    return {
        "ok": True, "provider": provider, "generated_count": len(generated), "failed_count": 0,
        "generated": [{
            "job_id": item["job_id"], "frame_id": item["frame_id"], "provider": item["provider"],
            "file_path": item["source_path"], "fallback_used": item["fallback_used"], "ok": True,
        } for item in generated],
        "project": updated_project,
    }
