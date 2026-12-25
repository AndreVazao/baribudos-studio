from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List
from uuid import uuid4

from PIL import Image, ImageDraw, ImageFont

from studio_core.core.config import resolve_storage_path


def _safe_name(value: str) -> str:
    return "".join(ch.lower() if ch.isalnum() else "_" for ch in str(value or "")).strip("_") or "video"


def _has_ffmpeg() -> bool:
    return shutil.which("ffmpeg") is not None


def _has_ffprobe() -> bool:
    return shutil.which("ffprobe") is not None


def _ffmpeg_vfr_args() -> List[str]:
    """Select a VFR option supported by the FFmpeg binary actually installed."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg_required_for_video_render")
    probe = subprocess.run(
        [ffmpeg, "-hide_banner", "-h", "full"],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=30,
        check=False,
    )
    if probe.returncode != 0:
        raise RuntimeError("ffmpeg_capability_probe_failed")
    help_text = probe.stdout or ""
    if "-fps_mode" in help_text:
        return ["-fps_mode", "vfr"]
    if "-vsync" in help_text:
        return ["-vsync", "vfr"]
    raise RuntimeError("ffmpeg_variable_frame_rate_mode_unavailable")


def _get_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf",
        "C:/Windows/Fonts/arialbd.ttf",
        "C:/Windows/Fonts/verdanab.ttf",
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    ]
    for candidate in candidates:
        if Path(candidate).exists():
            try:
                return ImageFont.truetype(candidate, size=size)
            except Exception:
                pass
    return ImageFont.load_default()


def _fit_font(text: str, max_width: int, start_size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    size = start_size
    while size >= 18:
        font = _get_font(size)
        bbox = font.getbbox(text)
        if (bbox[2] - bbox[0]) <= max_width:
            return font
        size -= 2
    return _get_font(18)


def _audio_duration_seconds(audio_path: Path) -> float:
    if not _has_ffprobe():
        return 6.0
    try:
        result = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(audio_path),
            ],
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        return max(1.0, float((result.stdout or "6").strip()))
    except Exception:
        return 6.0



def _probe_media(path: Path) -> Dict[str, Any]:
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        raise RuntimeError("ffprobe_required_for_media_validation")
    result = subprocess.run(
        [ffprobe, "-v", "error", "-show_entries", "format=duration:stream=codec_type",
         "-of", "json", str(path)],
        check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=30,
    )
    try:
        metadata = json.loads(result.stdout or "{}")
        duration = float((metadata.get("format") or {}).get("duration") or 0)
        stream_types = [str(stream.get("codec_type") or "") for stream in metadata.get("streams") or []]
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise RuntimeError("media_probe_metadata_invalid") from exc
    if duration <= 0:
        raise RuntimeError("media_duration_invalid")
    return {"duration_seconds": duration, "stream_types": stream_types}


def _verify_rendered_media(path: Path, *, expected_duration: float, require_audio: bool) -> Dict[str, Any]:
    if not path.is_file() or path.stat().st_size <= 0:
        raise RuntimeError("rendered_video_missing_or_empty")
    metadata = _probe_media(path)
    if "video" not in metadata["stream_types"]:
        raise RuntimeError("rendered_video_stream_missing")
    if require_audio and "audio" not in metadata["stream_types"]:
        raise RuntimeError("rendered_final_video_audio_stream_missing")
    if not require_audio and "audio" in metadata["stream_types"]:
        raise RuntimeError("animatic_must_not_contain_synthetic_audio")
    if abs(metadata["duration_seconds"] - expected_duration) > 0.20:
        raise RuntimeError("rendered_video_duration_mismatch")
    return metadata


def _build_fallback_frame(output_path: Path, title: str, language: str) -> None:
    width, height = 1600, 900
    image = Image.new("RGB", (width, height), (245, 238, 214))
    draw = ImageDraw.Draw(image)

    title_font = _fit_font(title, width - 160, 72)
    lang_font = _fit_font(f"Língua: {language}", width - 160, 34)

    bbox = title_font.getbbox(title)
    title_w = bbox[2] - bbox[0]
    draw.text(((width - title_w) // 2, 320), title, font=title_font, fill=(47, 94, 46))

    lang_text = f"Língua: {language}"
    bbox2 = lang_font.getbbox(lang_text)
    lang_w = bbox2[2] - bbox2[0]
    draw.text(((width - lang_w) // 2, 430), lang_text, font=lang_font, fill=(80, 80, 80))

    output_path.parent.mkdir(parents=True, exist_ok=True)
    image.save(output_path, format="PNG")


def _normalize_sequence_frames(sequence_frames: Any) -> List[str]:
    if not isinstance(sequence_frames, list):
        return []
    result: List[str] = []
    for item in sequence_frames:
        if isinstance(item, dict):
            path = str(item.get("image_path", "")).strip()
        else:
            path = str(item or "").strip()
        if path and Path(path).exists():
            result.append(path)
    return result


def _write_concat_file(frame_paths: List[str], duration_per_frame: float, concat_path: Path) -> None:
    lines: List[str] = []
    for frame_path in frame_paths:
        safe_path = Path(frame_path).resolve().as_posix().replace("'", r"'\''")
        lines.append(f"file '{safe_path}'")
        lines.append(f"duration {duration_per_frame:.3f}")
    if frame_paths:
        safe_last = Path(frame_paths[-1]).resolve().as_posix().replace("'", r"'\''")
        lines.append(f"file '{safe_last}'")
    concat_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _build_video_with_audio_slideshow(
    frame_paths: List[str],
    audio_path: Path,
    output_path: Path,
    temp_dir: Path,
    frame_durations: List[float] | None = None,
) -> None:
    duration = _audio_duration_seconds(audio_path)
    per_frame = max(0.2, duration / max(1, len(frame_paths)))

    concat_path = temp_dir / "frames.txt"
    slideshow_path = temp_dir / "slideshow.mp4"
    if frame_durations and len(frame_durations) == len(frame_paths):
        lines: List[str] = []
        for frame_path, frame_duration in zip(frame_paths, frame_durations):
            safe_path = Path(frame_path).resolve().as_posix().replace("'", r"'\\''")
            lines.append(f"file '{safe_path}'")
            lines.append(f"duration {max(0.2, float(frame_duration)):.3f}")
        if frame_paths:
            safe_last = Path(frame_paths[-1]).resolve().as_posix().replace("'", r"'\\''")
            lines.append(f"file '{safe_last}'")
        concat_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    else:
        _write_concat_file(frame_paths, per_frame, concat_path)

    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(concat_path),
            "-vf",
            "scale=1600:900:force_original_aspect_ratio=decrease,pad=1600:900:(ow-iw)/2:(oh-ih)/2,format=yuv420p",
            *_ffmpeg_vfr_args(),
            "-pix_fmt",
            "yuv420p",
            str(slideshow_path),
        ],
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )

    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-i",
            str(slideshow_path),
            "-i",
            str(audio_path),
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            str(output_path),
        ],
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )


def _build_silent_slideshow(
    frame_paths: List[str],
    output_path: Path,
    temp_dir: Path,
    total_duration: int = 6,
) -> None:
    per_frame = max(1.2, total_duration / max(1, len(frame_paths)))
    concat_path = temp_dir / "frames.txt"
    _write_concat_file(frame_paths, per_frame, concat_path)

    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(concat_path),
            "-vf",
            "scale=1600:900:force_original_aspect_ratio=decrease,pad=1600:900:(ow-iw)/2:(oh-ih)/2,format=yuv420p",
            *_ffmpeg_vfr_args(),
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(output_path),
        ],
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )


def _build_video_with_audio_single(image_path: Path, audio_path: Path, output_path: Path) -> None:
    duration = _audio_duration_seconds(audio_path)
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-loop",
            "1",
            "-i",
            str(image_path),
            "-i",
            str(audio_path),
            "-c:v",
            "libx264",
            "-t",
            str(duration),
            "-pix_fmt",
            "yuv420p",
            "-vf",
            "scale=1600:900:force_original_aspect_ratio=decrease,pad=1600:900:(ow-iw)/2:(oh-ih)/2",
            "-c:a",
            "aac",
            "-shortest",
            str(output_path),
        ],
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )


def _build_silent_single(image_path: Path, output_path: Path, duration: int = 6) -> None:
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-loop",
            "1",
            "-i",
            str(image_path),
            "-c:v",
            "libx264",
            "-t",
            str(duration),
            "-pix_fmt",
            "yuv420p",
            "-vf",
            "scale=1600:900:force_original_aspect_ratio=decrease,pad=1600:900:(ow-iw)/2:(oh-ih)/2",
            str(output_path),
        ],
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )



def resolve_approved_series_audio(project: Dict[str, Any], language: str) -> str | None:
    """Fail closed until an immutable, server-owned editorial approval ledger exists.

    Project JSON fields and client-provided approval claims are not an authoritative
    approval source. No series narration is currently eligible for rendering.
    """
    return None


def _concat_approved_scene_audio(
    scene_audio_tracks: Dict[str, Dict[str, Any]],
    sequence_frames: List[Dict[str, Any]],
    temp_dir: Path,
) -> tuple[Path, List[float]]:
    """Normalize and concatenate scene-bound approved clips in scene order."""
    normalized: List[Path] = []
    durations: List[float] = []
    concat_path = temp_dir / "scene-audio.txt"
    for index, frame in enumerate(sequence_frames, start=1):
        scene_id = str(frame.get("scene_id") or "")
        track = scene_audio_tracks.get(scene_id)
        if not isinstance(track, dict) or not str(track.get("path") or ""):
            raise RuntimeError("approved_scene_audio_missing_during_render")
        source = Path(str(track["path"]))
        if not source.is_file() or source.is_symlink():
            raise RuntimeError("approved_scene_audio_file_missing_or_symlinked_during_render")
        expected_hash = str(track.get("sha256") or "")
        if not expected_hash or hashlib.sha256(source.read_bytes()).hexdigest() != expected_hash:
            raise RuntimeError("approved_scene_audio_checksum_changed_before_render")
        normalized_path = temp_dir / f"scene-audio-{index:04d}.wav"
        subprocess.run(
            [
                "ffmpeg", "-y", "-v", "error", "-i", str(source),
                "-map", "0:a:0", "-ar", "44100", "-ac", "2",
                "-c:a", "pcm_s16le", str(normalized_path),
            ],
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=60,
        )
        normalized.append(normalized_path)
        actual_duration = _probe_media(normalized_path)["duration_seconds"]
        declared_duration = float(track.get("duration_seconds") or 0)
        if declared_duration <= 0 or abs(actual_duration - declared_duration) > 0.10:
            raise RuntimeError("approved_scene_audio_duration_changed_before_render")
        durations.append(actual_duration)
    lines = []
    for path in normalized:
        safe_path = path.resolve().as_posix().replace("'", r"'\\''")
        lines.append(f"file '{safe_path}'")
    concat_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    combined = temp_dir / "approved-scene-narration.wav"
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0",
            "-i", str(concat_path), "-c:a", "pcm_s16le", str(combined),
        ],
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=120,
    )
    return combined, durations


def build_series_episode(
    story: Dict[str, Any],
    payload: Dict[str, Any]
) -> Dict[str, Any]:
    project_id = str(payload.get("project_id", "")).strip()
    project_title = str(payload.get("project_title", "Projeto")).strip()
    language = str(payload.get("language", story.get("language", "pt-PT"))).strip()
    cover_path = str(payload.get("cover_path", "")).strip()
    # Legacy audiobook audio_path and global series_audio_path are not trusted.
    sequence_items = payload.get("sequence_frames", [])
    sequence_frames = _normalize_sequence_frames(sequence_items)
    scene_audio_tracks = payload.get("scene_audio_tracks", {})
    if not isinstance(scene_audio_tracks, dict):
        scene_audio_tracks = {}
    if not isinstance(sequence_items, list):
        sequence_items = []
    scene_ids = [
        str(item.get("scene_id") or "")
        for item in sequence_items if isinstance(item, dict)
    ]
    ordered_tracks = {
        scene_id: scene_audio_tracks[scene_id]
        for scene_id in scene_ids
        if scene_id in scene_audio_tracks
    }
    all_scenes_have_audio = bool(scene_ids) and len(ordered_tracks) == len(scene_ids)

    output_dir = resolve_storage_path("exports", project_id, "videos")
    output_dir.mkdir(parents=True, exist_ok=True)

    file_name = f"{_safe_name(project_title)}_{_safe_name(language)}.mp4"
    file_path = output_dir / file_name

    frame_path = output_dir / f"{_safe_name(project_title)}_{_safe_name(language)}_frame.png"
    temp_dir = output_dir / f".tmp_video_{_safe_name(project_title)}_{_safe_name(language)}"
    temp_dir.mkdir(parents=True, exist_ok=True)

    if cover_path and Path(cover_path).exists():
        fallback_image = Path(cover_path)
    else:
        _build_fallback_frame(frame_path, project_title, language)
        fallback_image = frame_path

    if not _has_ffmpeg() or not _has_ffprobe():
        raise RuntimeError("ffmpeg_and_ffprobe_required_for_video_render")

    if not sequence_frames or len(sequence_frames) != len(sequence_items):
        raise RuntimeError("approved_scene_illustration_missing_or_invalid")
    if any(scene_ids) and (
        len(scene_ids) != len(sequence_items)
        or len(set(scene_ids)) != len(scene_ids)
        or any(not item for item in scene_ids)
    ):
        raise RuntimeError("scene_sequence_identity_invalid")

    package_id = str(uuid4())
    packaged_tracks: Dict[str, Dict[str, Any]] = {}
    expected_total_duration = 0.0
    final_media_validated = False
    try:
        if ordered_tracks:
            audio_package_dir = output_dir / "scene-audio" / package_id
            audio_package_dir.mkdir(parents=True, exist_ok=True)
            for scene_id, track in ordered_tracks.items():
                source = Path(str(track["path"]))
                if not source.is_file() or source.is_symlink():
                    raise RuntimeError("approved_scene_audio_file_missing_or_symlinked_during_package")
                expected_hash = str(track.get("sha256") or "")
                if not expected_hash or hashlib.sha256(source.read_bytes()).hexdigest() != expected_hash:
                    raise RuntimeError("approved_scene_audio_checksum_changed_before_package")
                target = audio_package_dir / f"{_safe_name(scene_id)}{source.suffix.lower() or '.audio'}"
                shutil.copy2(source, target)
                packaged_tracks[scene_id] = {
                    "file_path": str(target),
                    "sha256": str(track.get("sha256") or ""),
                    "duration_seconds": float(track.get("duration_seconds") or 0),
                    "artifact_id": str(track.get("artifact_id") or ""),
                }

        if sequence_frames:
            if all_scenes_have_audio:
                combined_audio, frame_durations = _concat_approved_scene_audio(
                    ordered_tracks, sequence_items, temp_dir
                )
                expected_total_duration = sum(frame_durations)
                _build_video_with_audio_slideshow(
                    sequence_frames, combined_audio, file_path, temp_dir, frame_durations
                )
                _verify_rendered_media(
                    file_path, expected_duration=expected_total_duration, require_audio=True
                )
                final_media_validated = True
                engine = "ffmpeg-scene-montage+approved-scene-audio"
            else:
                _build_silent_slideshow(sequence_frames, file_path, temp_dir, total_duration=6)
                _verify_rendered_media(file_path, expected_duration=6, require_audio=False)
                engine = "ffmpeg-scene-animatic-silent"
        else:
            _build_silent_single(fallback_image, file_path, duration=6)
            _verify_rendered_media(file_path, expected_duration=6, require_audio=False)
            engine = "ffmpeg-single-animatic-silent"
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)

    narration_status = (
        "approved_all_scenes" if final_media_validated
        else ("partial" if ordered_tracks else "silent_animatic")
    )
    return {
        "id": package_id,
        "type": "video",
        "format": "mp4",
        "language": language,
        "title": project_title,
        "file_name": file_name,
        "file_path": str(file_path),
        "engine": engine,
        "frames_used": len(sequence_frames),
        "status": "final" if final_media_validated else "animatic_only",
        "artifact_kind": "final_miniseries_montage" if final_media_validated else "animatic",
        "production_status": "final" if final_media_validated else "animatic_only",
        "finalizable": bool(final_media_validated),
        "blocked_reason": None if final_media_validated else "approved_narration_missing_or_final_media_validation_failed",
        "duration_seconds": expected_total_duration if final_media_validated else 6.0,
        "audio_duration_policy": "sum_of_actual_scene_narration_durations" if final_media_validated else "no_final_duration_claim",
        "audio_source": "approved_scene_audio" if final_media_validated else "none",
        "audio_included": final_media_validated,
        "audio_assets_included": bool(packaged_tracks),
        "scene_audio_tracks": packaged_tracks,
        "narration_status": narration_status,
        }
