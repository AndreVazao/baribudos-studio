from __future__ import annotations

import mimetypes
import re
from pathlib import Path, PurePosixPath, PureWindowsPath

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from studio_core.core.config import APP_CONFIG
from studio_core.core.storage import read_json
from studio_core.services.project_route_auth import require_project_path_access
from studio_core.services.secure_media_stream import secure_storage_file_response
from studio_core.services.project_write_lock_service import project_write_lock

router = APIRouter(prefix="/projects", tags=["project-media"])

_ALLOWED_EXTENSIONS = {
    ".avif", ".epub", ".gif", ".jpeg", ".jpg", ".m4a", ".m4v",
    ".md", ".mkv", ".mov", ".mp3", ".mp4", ".ogg", ".pdf", ".png",
    ".wav", ".webm", ".webp",
}


def _relative_storage_path(value: object) -> str | None:
    raw = str(value or "").strip().replace("\\", "/")
    if not raw:
        return None

    lower = raw.lower()
    marker = "/storage/"
    if marker in lower:
        raw = raw[lower.rfind(marker) + len(marker):]
    elif lower.startswith("storage/"):
        raw = raw[len("storage/"):]

    if not raw or raw.startswith("/") or re.match(r"^[a-zA-Z]:", raw):
        return None

    parts = PurePosixPath(raw).parts
    if not parts or any(part in {"", ".", ".."} for part in parts):
        return None
    if PureWindowsPath(raw).drive or PureWindowsPath(raw).root:
        return None
    return "/".join(parts)


def _add_media_path(paths: set[str], value: object) -> None:
    if isinstance(value, str):
        normalized = _relative_storage_path(value)
        if normalized:
            paths.add(normalized)


def _add_localized_file_paths(paths: set[str], value: object) -> None:
    if not isinstance(value, dict):
        return
    for localized in value.values():
        if isinstance(localized, dict):
            _add_media_path(paths, localized.get("file_path"))


def _project_media_paths(project: dict) -> set[str]:
    """Collect only media paths emitted by known, versioned project producers."""
    paths: set[str] = set()
    _add_media_path(paths, project.get("cover_image"))
    _add_media_path(paths, project.get("illustration_path"))

    story = project.get("story")
    if isinstance(story, dict):
        pages = story.get("pages")
        if isinstance(pages, list):
            for page in pages:
                if isinstance(page, dict):
                    _add_media_path(paths, page.get("illustration_path"))

    illustration_pipeline = project.get("illustration_pipeline")
    if isinstance(illustration_pipeline, dict):
        frames = illustration_pipeline.get("frames")
        if isinstance(frames, list):
            for frame in frames:
                if isinstance(frame, dict):
                    _add_media_path(paths, frame.get("image_path"))

    story_layout = project.get("story_layout")
    if isinstance(story_layout, dict):
        pages = story_layout.get("pages")
        if isinstance(pages, list):
            for page in pages:
                if isinstance(page, dict):
                    _add_media_path(paths, page.get("illustration_path"))

    outputs = project.get("outputs")
    if isinstance(outputs, dict):
        covers = outputs.get("covers")
        if isinstance(covers, dict):
            _add_media_path(paths, covers.get("file_path"))
            _add_media_path(paths, covers.get("badge_file_path"))
        for output_key in ("epub", "audiobook", "video", "epub_editorial"):
            _add_localized_file_paths(paths, outputs.get(output_key))
        guide = outputs.get("guide")
        if isinstance(guide, dict):
            _add_media_path(paths, guide.get("file_path"))
        final_video = outputs.get("final_video")
        if isinstance(final_video, dict):
            _add_media_path(paths, final_video.get("file_path"))

    storyboard = project.get("video_storyboard_package")
    if isinstance(storyboard, dict):
        slides = storyboard.get("slides")
        if isinstance(slides, list):
            for slide in slides:
                if isinstance(slide, dict):
                    _add_media_path(paths, slide.get("image_path"))

    return paths


def _resolve_project_media(project_id: str, requested_path: str) -> str:
    projects = read_json("data/projects.json", [])
    project = next(
        (item for item in projects if isinstance(item, dict) and str(item.get("id", "")).strip() == project_id),
        None,
    )
    if not isinstance(project, dict):
        raise HTTPException(status_code=404, detail="Projeto não encontrado.")

    normalized = _relative_storage_path(requested_path)
    if not normalized or normalized not in _project_media_paths(project):
        raise HTTPException(status_code=404, detail="Ficheiro não associado ao projeto.")

    if PurePosixPath(normalized).suffix.lower() not in _ALLOWED_EXTENSIONS:
        raise HTTPException(status_code=404, detail="Tipo de ficheiro não permitido.")
    return normalized


@router.get("/{project_id}/media")
def get_project_media(
    project_id: str,
    request: Request,
    path: str = Query(..., min_length=1, max_length=2048),
    principal=Depends(require_project_path_access),
) -> StreamingResponse:
    try:
        with project_write_lock(project_id, timeout_seconds=0.25):
            relative_path = _resolve_project_media(project_id, path)
            filename = PurePosixPath(relative_path).name
            media_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
            inline = media_type.startswith(("image/", "audio/", "video/"))
            safe_name = "".join(char for char in filename if char.isalnum() or char in "._-") or "media"
            disposition = "inline" if inline else "attachment"
            # secure_storage_file_response pins the file descriptor before the lock is released.
            return secure_storage_file_response(
                relative_path,
                media_type=media_type,
                storage_root=APP_CONFIG.storage_root,
                range_header=request.headers.get("range"),
                headers={
                    "Cache-Control": "private, no-store",
                    "X-Content-Type-Options": "nosniff",
                    "Content-Disposition": f'{disposition}; filename="{safe_name}"',
                },
            )
    except Exception as exc:
        from studio_core.services.project_write_lock_service import ProjectWriteLockBusy
        if isinstance(exc, ProjectWriteLockBusy):
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        raise
