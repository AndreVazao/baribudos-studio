from __future__ import annotations

from pathlib import Path
import hashlib
import io
import json
import math
import posixpath
import shutil
import subprocess
import zipfile
import xml.etree.ElementTree as ET
from typing import Any, Dict, List

from PIL import Image

from studio_core.core.config import APP_CONFIG
from studio_core.services.story_approval_ledger_service import is_story_revision_approved
from studio_core.services.story_intake_ledger_service import _read_records as _read_intake_records
from studio_core.services.story_revision_ledger_service import _append_lock, get_story_revision

from studio_core.core.models import now_iso
from studio_core.services.asset_registry_service import get_assets
from studio_core.services.branding_resolver_service import resolve_brand_assets
from studio_core.services.saga_runtime_service import load_saga_runtime
from studio_core.services.saga_service import list_sagas
from studio_core.services.voice_profile_service import get_voice_profile
from studio_core.services.book_media_service import approved_cover, approved_page_illustrations, validate_private_image

REQUIRED_COMMERCIAL_FIELDS = ["internal_code", "price", "currency", "commercial_status"]
RECOMMENDED_COMMERCIAL_FIELDS = ["isbn", "asin", "subtitle", "blurb"]
REQUIRED_OUTPUT_GROUPS = ["covers", "illustrations", "epub"]
OPTIONAL_OUTPUT_GROUPS = ["audiobook", "video"]


def _normalize_str(value: Any) -> str:
    return str(value or "").strip()


def _safe_dict(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _safe_list(value: Any) -> List[Any]:
    return value if isinstance(value, list) else []


def _has_value(value: Any) -> bool:
    if isinstance(value, list):
        return len(value) > 0
    if isinstance(value, dict):
        return len(value) > 0
    return bool(_normalize_str(value))


def _resolve_typography(project: Dict[str, Any]) -> Dict[str, Any]:
    saga_slug = _normalize_str(project.get("saga_slug"))
    saga = next((item for item in list_sagas() if _normalize_str(item.get("slug")) == saga_slug), {})
    saga_typography = _safe_dict(_safe_dict(saga).get("typography", {}))
    project_typography = _safe_dict(_safe_dict(project.get("front_matter", {})).get("typography", {}))
    continuity = _safe_dict(project.get("continuity", {}))

    use_inherited = project_typography.get("use_inherited", True) is not False
    inherited_font = _normalize_str(saga_typography.get("font_family")) or "Georgia"
    project_font = _normalize_str(project_typography.get("font_family"))
    applied_font = inherited_font if use_inherited or not project_font else project_font
    preview_text = _normalize_str(project_typography.get("preview_text")) or _normalize_str(saga_typography.get("preview_text")) or _normalize_str(project.get("title")) or _normalize_str(continuity.get("hidden_universe_name"))

    return {
        "use_inherited": use_inherited,
        "saga_font_family": inherited_font,
        "project_font_family": project_font,
        "applied_font_family": applied_font,
        "preview_text": preview_text,
        "scope": "project" if not use_inherited and project_font else "saga",
    }


def _resolve_audio_credits(project: Dict[str, Any]) -> Dict[str, Any]:
    audio_cast = _safe_dict(project.get("audio_cast", {}))
    narrator = _safe_dict(audio_cast.get("narrator", {}))
    characters = _safe_list(audio_cast.get("characters", []))
    contributors: List[Dict[str, Any]] = []

    def add_contributor(profile_id: str, role: str, character_name: str = ""):
        profile = get_voice_profile(profile_id)
        if not profile:
            return
        owner_key = _normalize_str(profile.get("owner_person_id")) or _normalize_str(profile.get("owner_person_name")) or _normalize_str(profile.get("id"))
        if not owner_key:
            return
        credited_name = _normalize_str(profile.get("credited_name")) or _normalize_str(profile.get("owner_person_name")) or _normalize_str(profile.get("display_name"))
        existing = next((item for item in contributors if _normalize_str(item.get("owner_key")) == owner_key), None)
        role_entry = {
            "role": role,
            "character_name": character_name,
            "voice_profile_id": _normalize_str(profile.get("id")),
            "display_name": _normalize_str(profile.get("display_name")),
            "variation_policy": _safe_dict(profile.get("voice_variation_policy", {})),
        }
        if existing:
            existing["voice_roles"].append(role_entry)
            return
        contributors.append({
            "owner_key": owner_key,
            "owner_person_id": _normalize_str(profile.get("owner_person_id")),
            "owner_person_name": _normalize_str(profile.get("owner_person_name")),
            "credited_name": credited_name,
            "credit_visibility": _normalize_str(profile.get("credit_visibility")) or "product_and_website",
            "voice_roles": [role_entry],
        })

    narrator_profile_id = _normalize_str(narrator.get("voice_profile_id"))
    if narrator_profile_id:
        add_contributor(narrator_profile_id, "narrator")

    for row in characters:
        item = _safe_dict(row)
        profile_id = _normalize_str(item.get("voice_profile_id"))
        if profile_id:
            add_contributor(profile_id, "character", _normalize_str(item.get("name")))

    return {
        "audio_cast": audio_cast,
        "audio_contributors": contributors,
        "audio_credit_lines": [
            {
                "credited_name": item.get("credited_name"),
                "roles": [
                    {"role": role.get("role"), "character_name": role.get("character_name", "")}
                    for role in _safe_list(item.get("voice_roles"))
                ],
            }
            for item in contributors
        ],
    }


def _check_required_fields(commercial: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [{"field": field, "required": True, "ok": _has_value(commercial.get(field)), "value": commercial.get(field)} for field in REQUIRED_COMMERCIAL_FIELDS]


def _check_recommended_fields(commercial: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [{"field": field, "required": False, "ok": _has_value(commercial.get(field)), "value": commercial.get(field)} for field in RECOMMENDED_COMMERCIAL_FIELDS]


def _validate_artifact(file_path: Any, artifact_kind: str = "file") -> Dict[str, Any]:
    raw_path = _normalize_str(file_path)
    result: Dict[str, Any] = {
        "ok": False,
        "path": raw_path,
        "kind": artifact_kind,
        "size_bytes": 0,
        "sha256": "",
        "error": "",
    }
    if not raw_path:
        result["error"] = "artifact_path_missing"
        return result

    try:
        candidate = Path(raw_path).expanduser()
        if not candidate.is_absolute():
            candidate = APP_CONFIG.storage_root / candidate
        root = Path(APP_CONFIG.storage_root).expanduser().resolve()
        resolved = candidate.resolve(strict=True)
        try:
            resolved.relative_to(root)
        except ValueError:
            result["error"] = "artifact_outside_private_storage"
            return result

        cursor = candidate
        while cursor != cursor.parent:
            if cursor.is_symlink():
                result["error"] = "artifact_symlink_not_allowed"
                return result
            if cursor == root:
                break
            cursor = cursor.parent

        if not resolved.is_file():
            result["error"] = "artifact_not_regular_file"
            return result
        size = resolved.stat().st_size
        if size <= 0:
            result["error"] = "artifact_empty"
            return result

        digest = hashlib.sha256()
        with resolved.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)

        if artifact_kind == "cover":
            with Image.open(resolved) as image:
                image.verify()
        elif artifact_kind in {"audiobook", "video"}:
            ffprobe = shutil.which("ffprobe")
            if not ffprobe:
                raise ValueError("media_probe_unavailable")
            probe = subprocess.run([ffprobe, "-v", "error", "-show_entries", "format=duration:stream=codec_type", "-of", "json", str(resolved)], capture_output=True, text=True, timeout=30, check=False)
            if probe.returncode != 0:
                raise ValueError("media_decode_failed")
            metadata = json.loads(probe.stdout or "{}")
            duration = float(_safe_dict(metadata.get("format")).get("duration") or 0)
            streams = _safe_list(metadata.get("streams"))
            required_stream = "audio" if artifact_kind == "audiobook" else "video"
            if not math.isfinite(duration) or duration <= 0 or not any(_safe_dict(stream).get("codec_type") == required_stream for stream in streams):
                raise ValueError(f"{artifact_kind}_stream_or_duration_invalid")
            ffmpeg = shutil.which("ffmpeg")
            if not ffmpeg:
                raise ValueError("media_decoder_unavailable")
            stream_specifier = "a" if required_stream == "audio" else "v"
            decode = subprocess.run([ffmpeg, "-v", "error", "-i", str(resolved), "-map", f"0:{stream_specifier}:0", "-f", "null", "-"], capture_output=True, text=True, timeout=120, check=False)
            if decode.returncode != 0:
                raise ValueError("media_decode_failed")
        elif artifact_kind == "epub":
            with zipfile.ZipFile(resolved, "r") as archive:
                names = archive.namelist()
                if not names or names[0] != "mimetype":
                    raise ValueError("epub_mimetype_must_be_first")
                if archive.read("mimetype") != b"application/epub+zip":
                    raise ValueError("epub_mimetype_invalid")
                if "META-INF/container.xml" not in names:
                    raise ValueError("epub_container_missing")
                container = ET.fromstring(archive.read("META-INF/container.xml"))
                rootfiles = [
                    node.attrib.get("full-path", "")
                    for node in container.iter()
                    if node.tag.rsplit("}", 1)[-1] == "rootfile"
                ]
                package_paths = [
                    name for name in rootfiles
                    if name.endswith(".opf")
                    and name in names
                    and not name.startswith("/")
                    and ".." not in Path(name).parts
                ]
                if not package_paths:
                    raise ValueError("epub_package_document_missing")
                package_root = ET.fromstring(archive.read(package_paths[0]))
                if package_root.tag.rsplit("}", 1)[-1] != "package":
                    raise ValueError("epub_package_document_invalid")
                package_children = {
                    node.tag.rsplit("}", 1)[-1]
                    for node in package_root
                }
                if not {"metadata", "manifest", "spine"}.issubset(package_children):
                    raise ValueError("epub_package_structure_incomplete")
                if archive.testzip() is not None:
                    raise ValueError("epub_zip_crc_invalid")

        result.update({
            "ok": True,
            "path": str(resolved),
            "size_bytes": size,
            "sha256": digest.hexdigest(),
        })
        return result
    except FileNotFoundError:
        result["error"] = "artifact_file_missing"
    except (OSError, ValueError, zipfile.BadZipFile, ET.ParseError) as exc:
        result["error"] = f"artifact_invalid:{type(exc).__name__}"
    except Exception as exc:
        result["error"] = f"artifact_validation_failed:{type(exc).__name__}"
    return result


def _story_origin_validation(project: Dict[str, Any]) -> Dict[str, Any]:
    """Require verified positive provenance and a revision-bound editorial approval."""
    from studio_core.core.config import APP_CONFIG

    candidates: List[tuple[str, Dict[str, Any]]] = []
    primary_language = _normalize_str(project.get("language")) or "pt-PT"
    story = project.get("story")
    if isinstance(story, dict) and story:
        candidates.append((primary_language, story))
    candidates.extend((str(language), item) for language, item in _safe_dict(project.get("language_variants")).items() if isinstance(item, dict) and item)
    if not candidates:
        return {"ok": False, "error": "story_origin_missing", "blocked_stories": []}

    blocked: List[Dict[str, str]] = []
    forbidden = {"deterministic_template_fallback", "deterministic_prototype", "template-v1", "prototype_needs_editorial_review"}
    source = _safe_dict(project.get("story_source"))
    provenance = _safe_dict(source.get("provenance"))
    intake_record: Dict[str, Any] = {}
    intake_id = _normalize_str(source.get("intake_id"))
    intake_hash = _normalize_str(source.get("intake_ledger_hash"))
    if intake_id and intake_hash:
        try:
            intake_root = Path(APP_CONFIG.storage_root).expanduser().resolve()
            with _append_lock(intake_root):
                records = _read_intake_records(intake_root)
            intake_record = next((item for item in records if item.get("intake_id") == intake_id and item.get("project_id") == _normalize_str(project.get("id")) and item.get("record_hash") == intake_hash and item.get("original_sha256") == _normalize_str(source.get("original_sha256")) and item.get("extracted_text_sha256") == _normalize_str(source.get("extracted_text_sha256")) and item.get("source_asset_id") == _normalize_str(source.get("source_asset_id"))), {})
            if intake_record and (intake_record.get("origin_type") not in {"baribudos_cross_conversation", "baribudos_external_edition"} or _normalize_str(provenance.get("intake_ledger_hash")) != intake_hash):
                intake_record = {}
            if intake_record:
                original_validation = _validate_artifact(intake_record.get("storage_path"), "file")
                if not original_validation.get("ok") or original_validation.get("sha256") != intake_record.get("original_sha256"):
                    intake_record = {}
        except Exception:
            intake_record = {}

    revisions = _safe_dict(project.get("story_revisions"))
    for index, (language, candidate) in enumerate(candidates):
        markers = {_normalize_str(candidate.get(key)).lower() for key in ("generation_engine", "generation_provider", "generation_model", "generation_status")}
        if markers & forbidden:
            blocked.append({"index": str(index), "language": language, "error": "prototype_story_origin_not_publishable"})
            continue
        revision_meta = _safe_dict(revisions.get(language))
        revision_id = _normalize_str(revision_meta.get("revision_id"))
        content_hash = _normalize_str(revision_meta.get("content_sha256"))
        if not revision_id or not content_hash:
            blocked.append({"index": str(index), "language": language, "error": "story_revision_provenance_missing"})
            continue
        try:
            revision = get_story_revision(APP_CONFIG.storage_root, revision_id)
        except Exception:
            blocked.append({"index": str(index), "language": language, "error": "story_revision_ledger_unverified"})
            continue
        if revision.get("project_id") != _normalize_str(project.get("id")) or revision.get("saga_id") != _normalize_str(project.get("saga_slug")) or revision.get("language") != language or revision.get("content_sha256") != content_hash:
            blocked.append({"index": str(index), "language": language, "error": "story_revision_scope_or_content_mismatch"})
            continue
        if not is_story_revision_approved(APP_CONFIG.storage_root, revision_id=revision_id, project_id=_normalize_str(project.get("id")), saga_id=_normalize_str(project.get("saga_slug")), language=language, content_sha256=content_hash, current_story=candidate):
            blocked.append({"index": str(index), "language": language, "error": "editorial_approval_ledger_missing_or_stale"})
            continue
        provider = _normalize_str(revision.get("provider")).lower()
        model = _normalize_str(revision.get("model")).lower()
        provider_backed = bool(provider and model and provider not in forbidden | {"deterministic", "template", "fallback", "none"} and model not in forbidden | {"deterministic", "template", "fallback", "none"})
        imported_origin = bool(intake_record and language == _normalize_str(intake_record.get("language")))
        if not (provider_backed or imported_origin):
            blocked.append({"index": str(index), "language": language, "error": "positive_story_provenance_missing"})

    return {"ok": not blocked, "error": blocked[0]["error"] if blocked else "", "blocked_stories": blocked, "provenance_verified": not blocked}


def _validate_epub_book_media(file_path: Any, expected_page_count: int) -> Dict[str, Any]:
    validation = _validate_artifact(file_path, "epub")
    if not validation.get("ok"):
        return validation
    try:
        with zipfile.ZipFile(validation["path"], "r") as archive:
            names = set(archive.namelist())
            container = ET.fromstring(archive.read("META-INF/container.xml"))
            rootfiles = [node.attrib.get("full-path", "") for node in container.iter() if node.tag.rsplit("}", 1)[-1] == "rootfile"]
            opf_path = next((name for name in rootfiles if name in names), "")
            if not opf_path:
                raise ValueError("epub_package_document_missing")
            package = ET.fromstring(archive.read(opf_path))
            base = str(Path(opf_path).parent).replace("\\", "/")
            manifest = [node for node in package.iter() if node.tag.rsplit("}", 1)[-1] == "item"]
            by_id = {str(node.attrib.get("id", "")): node for node in manifest}
            cover_items = [node for node in manifest if "cover-image" in str(node.attrib.get("properties", "")).split()]
            image_items = [node for node in manifest if str(node.attrib.get("media-type", "")).startswith("image/")]
            page_items = [node for node in image_items if str(node.attrib.get("id", "")).startswith("pageimg")]
            if len(cover_items) != 1:
                raise ValueError("epub_cover_manifest_missing_or_ambiguous")
            if len(page_items) != expected_page_count:
                raise ValueError("epub_page_illustrations_count_mismatch")
            for item in image_items:
                href = str(item.attrib.get("href", "")).strip()
                href_path = Path(href)
                if not href or href_path.is_absolute() or ".." in href_path.parts:
                    raise ValueError("epub_manifest_image_path_invalid")
                image_path = posixpath.normpath(posixpath.join(base, href))
                if image_path not in names:
                    raise ValueError("epub_manifest_image_missing")
                with Image.open(io.BytesIO(archive.read(image_path))) as image:
                    image.verify()

            cover_page = by_id.get("coverpage")
            cover_image = cover_items[0]
            if cover_page is None:
                raise ValueError("epub_cover_page_missing")
            cover_xhtml_path = posixpath.normpath(posixpath.join(base, str(cover_page.attrib.get("href", ""))))
            cover_xhtml = ET.fromstring(archive.read(cover_xhtml_path))
            cover_images = [node for node in cover_xhtml.iter() if node.tag.rsplit("}", 1)[-1] == "img"]
            if len(cover_images) != 1:
                raise ValueError("epub_cover_page_image_missing")
            cover_src = str(cover_images[0].attrib.get("src", "")).strip()
            resolved_cover_src = posixpath.normpath(posixpath.join(base, cover_src))
            expected_cover_src = posixpath.normpath(posixpath.join(base, str(cover_image.attrib.get("href", ""))))
            if resolved_cover_src != expected_cover_src:
                raise ValueError("epub_cover_page_image_reference_mismatch")

            for index in range(1, expected_page_count + 1):
                page_item = by_id.get(f"page{index}")
                image_item = by_id.get(f"pageimg{index}")
                if page_item is None or image_item is None:
                    raise ValueError("epub_page_manifest_entry_missing")
                page_href = str(page_item.attrib.get("href", "")).strip()
                page_path = posixpath.normpath(posixpath.join(base, page_href))
                page_xhtml = ET.fromstring(archive.read(page_path))
                page_images = [node for node in page_xhtml.iter() if node.tag.rsplit("}", 1)[-1] == "img"]
                if len(page_images) != 1:
                    raise ValueError(f"epub_page_{index}_illustration_missing")
                src = str(page_images[0].attrib.get("src", "")).strip()
                actual_image_path = posixpath.normpath(posixpath.join(base, posixpath.dirname(page_href), src))
                expected_image_path = posixpath.normpath(posixpath.join(base, str(image_item.attrib.get("href", ""))))
                if actual_image_path != expected_image_path or actual_image_path not in names:
                    raise ValueError(f"epub_page_{index}_illustration_reference_mismatch")
    except (KeyError, OSError, ValueError, zipfile.BadZipFile, ET.ParseError) as exc:
        return {**validation, "ok": False, "error": str(exc) or "epub_embedded_media_invalid"}
    return {**validation, "ok": True, "embedded_cover": True, "embedded_illustrations": expected_page_count}


def _extract_output_presence(outputs: Dict[str, Any], primary_language: str, project: Dict[str, Any] | None = None) -> Dict[str, Any]:
    covers = _safe_dict(outputs.get("covers", {}))
    epub = _safe_dict(outputs.get("epub", {}))
    audiobook = _safe_dict(outputs.get("audiobook", {}))
    video = _safe_dict(outputs.get("video", {}))
    cover_validation = approved_cover(project) if project is not None else _validate_artifact(covers.get("file_path"), "cover")
    epub_validation = {str(language): _validate_artifact(_safe_dict(item).get("file_path"), "epub") for language, item in epub.items()}
    illustration_validation: Dict[str, Any] = {"ok": False, "error": "project_media_context_missing"}
    if project is not None:
        story_variants = _safe_dict(project.get("language_variants"))
        primary_story = _safe_dict(story_variants.get(primary_language)) or _safe_dict(project.get("story"))
        _illustrated_story, illustration_validation = approved_page_illustrations(project, primary_story, primary_language)
        primary_epub = _safe_dict(epub.get(primary_language))
        if illustration_validation.get("ok") and primary_epub.get("file_path"):
            epub_validation[primary_language] = _validate_epub_book_media(primary_epub.get("file_path"), int(illustration_validation.get("pages_required", 0)))
    audiobook_validation = {}
    for language, raw_item in audiobook.items():
        item = _safe_dict(raw_item)
        final_voice_eligible = item.get("final_voice_eligible") is True
        development_fallback = _normalize_str(item.get("voice_quality_class")).lower() == "development_fallback"
        provider = _normalize_str(item.get("provider")).lower()
        if not final_voice_eligible or development_fallback or provider == "system_tts":
            audiobook_validation[str(language)] = {
                "ok": False,
                "path": _normalize_str(item.get("file_path")),
                "kind": "audiobook",
                "size_bytes": 0,
                "sha256": "",
                "error": "audiobook_voice_not_final_eligible",
            }
            continue
        audiobook_validation[str(language)] = _validate_artifact(item.get("file_path"), "audiobook")
    video_validation = {str(language): _validate_artifact(_safe_dict(item).get("file_path"), "video") for language, item in video.items()}
    return {
        "covers": bool(cover_validation["ok"]),
        "illustrations": bool(illustration_validation.get("ok")),
        "epub": bool(_safe_dict(epub_validation.get(primary_language)).get("ok")),
        "audiobook": any(item["ok"] for item in audiobook_validation.values()),
        "video": any(item["ok"] for item in video_validation.values()),
        "guide": False,
        "artifact_validation": {"covers": cover_validation, "illustrations": illustration_validation, "epub": epub_validation, "audiobook": audiobook_validation, "video": video_validation, "guide": {"ok": False, "error": "guide_format_not_announced_until_verified"}},
    }


def _build_readiness(required_checks: List[Dict[str, Any]], recommended_checks: List[Dict[str, Any]], output_presence: Dict[str, Any], story_origin: Dict[str, Any]) -> Dict[str, Any]:
    required_fields_ok = all(item["ok"] for item in required_checks)
    required_outputs_ok = all(bool(output_presence.get(name)) for name in REQUIRED_OUTPUT_GROUPS)
    story_origin_ok = bool(story_origin.get("ok"))
    missing_required_fields = [item["field"] for item in required_checks if not item["ok"]]
    missing_required_outputs = [name for name in REQUIRED_OUTPUT_GROUPS if not output_presence.get(name)]
    missing_recommended_fields = [item["field"] for item in recommended_checks if not item["ok"]]
    required_ok = required_fields_ok and required_outputs_ok and story_origin_ok
    recommended_ok = len(missing_recommended_fields) == 0
    status = "green" if required_ok and recommended_ok else "yellow" if required_ok else "red"
    label = "Pronto para publicar" if status == "green" else "Quase pronto" if status == "yellow" else "Não pronto"
    score = 0
    total = len(required_checks) + len(recommended_checks) + len(REQUIRED_OUTPUT_GROUPS) + len(OPTIONAL_OUTPUT_GROUPS)
    for item in required_checks:
        if item["ok"]:
            score += 1
    for item in recommended_checks:
        if item["ok"]:
            score += 1
    for name in REQUIRED_OUTPUT_GROUPS:
        if output_presence.get(name):
            score += 1
    for name in OPTIONAL_OUTPUT_GROUPS:
        if output_presence.get(name):
            score += 1
    percent = round((score / total) * 100) if total else 0
    return {
        "ready": status == "green",
        "status": status,
        "label": label,
        "score_percent": percent,
        "required_fields_ok": required_fields_ok,
        "required_outputs_ok": required_outputs_ok,
        "story_origin_ok": story_origin_ok,
        "story_origin_error": story_origin.get("error", ""),
        "artifact_validation": output_presence.get("artifact_validation", {}),
        "missing_required_fields": missing_required_fields,
        "missing_required_outputs": missing_required_outputs,
        "missing_recommended_fields": missing_recommended_fields,
    }


def _build_public_assets(project_id: str | None, ip_slug: str | None) -> Dict[str, Any]:
    def _first(query: Dict[str, Any]) -> Dict[str, Any] | None:
        items = get_assets(query)
        return items[0] if items else None
    def _many(query: Dict[str, Any]) -> List[Dict[str, Any]]:
        return get_assets(query)
    def _url(asset: Dict[str, Any] | None) -> str | None:
        if not asset:
            return None
        asset_id = _normalize_str(asset.get("asset_id"))
        if not asset_id or _normalize_str(asset.get("status")).lower() != "published":
            return None
        return f"/api/public/assets/{asset_id}/file"
    def _urls(items: List[Dict[str, Any]]) -> List[str]:
        return [
            f"/api/public/assets/{item.get('asset_id')}/file"
            for item in items
            if item.get("storage_path") and item.get("asset_id") and _normalize_str(item.get("status")).lower() == "published"
        ]

    studio_logo = _first({"asset_type": "studio_logo", "status": "published", "is_primary": True})
    ip_primary_logo = _first({"ip_slug": ip_slug, "asset_type": "ip_logo", "status": "published", "is_primary": True})
    ip_secondary_logos = _many({"ip_slug": ip_slug, "asset_type": "ip_logo", "status": "published"})
    cover = _first({"project_id": project_id, "asset_type": "cover", "status": "published", "is_primary": True})
    hero = _first({"ip_slug": ip_slug, "asset_type": "hero_background", "status": "published", "is_primary": True})
    gallery = _many({"project_id": project_id, "asset_type": "gallery_image", "status": "published"})
    ornaments = _many({"ip_slug": ip_slug, "asset_type": "ornament", "status": "published"})
    badges = _many({"ip_slug": ip_slug, "asset_type": "badge", "status": "published"})
    promo = _many({"project_id": project_id, "asset_type": "promo_banner", "status": "published"})
    trailer_thumbnail = _first({"project_id": project_id, "asset_type": "trailer_thumbnail", "status": "published", "is_primary": True})
    character_cards = _many({"ip_slug": ip_slug, "asset_type": "character_card", "status": "published"})
    background_textures = _many({"ip_slug": ip_slug, "asset_type": "background_texture", "status": "published"})
    social_cards = _many({"project_id": project_id, "asset_type": "social_card", "status": "published"})
    campaign_visuals = _many({"ip_slug": ip_slug, "asset_type": "campaign_visual", "status": "published"})

    return {
        "studio_logo": _url(studio_logo),
        "primary_logo": _url(ip_primary_logo),
        "secondary_logos": _urls(ip_secondary_logos),
        "cover": _url(cover),
        "hero_background": _url(hero),
        "gallery": _urls(gallery),
        "ornaments": _urls(ornaments),
        "badges": _urls(badges),
        "promo_banners": _urls(promo),
        "trailer_thumbnail": _url(trailer_thumbnail),
        "character_cards": _urls(character_cards),
        "background_textures": _urls(background_textures),
        "social_cards": _urls(social_cards),
        "campaign_visuals": _urls(campaign_visuals),
    }


def build_publication_package(project: Dict[str, Any]) -> Dict[str, Any]:
    saga_id = _normalize_str(project.get("saga_slug", "baribudos")) or "baribudos"
    runtime = load_saga_runtime(saga_id)
    metadata = _safe_dict(runtime.get("metadata", {}))
    resolved = _safe_dict(runtime.get("resolved", {}))
    commercial = _safe_dict(project.get("commercial", {}))
    outputs = _safe_dict(project.get("outputs", {}))
    continuity = _safe_dict(project.get("continuity", {}))
    typography = _resolve_typography(project)
    audio_credit_block = _resolve_audio_credits(project)

    required_checks = _check_required_fields(commercial)
    recommended_checks = _check_recommended_fields(commercial)
    primary_language = _normalize_str(project.get("language")) or _normalize_str(runtime.get("default_language")) or "pt-PT"
    output_presence = _extract_output_presence(outputs, primary_language, project)
    story_origin = _story_origin_validation(project)
    readiness = _build_readiness(required_checks, recommended_checks, output_presence, story_origin)

    project_id = _normalize_str(project.get("id"))
    ip_slug = _normalize_str(project.get("saga_slug")) or saga_id
    language = _normalize_str(project.get("language")) or runtime.get("default_language", "pt-PT")

    public_assets = _build_public_assets(project_id=project_id or None, ip_slug=ip_slug or None)
    branding_resolution = resolve_brand_assets(context="product_page", ip_slug=ip_slug or None, project_id=project_id or None, language=language or None, channel="website")

    website_contract = {
        "project_id": project_id,
        "project_slug": _normalize_str(project.get("slug")) or project_id,
        "ip_slug": ip_slug,
        "ip_name": _normalize_str(project.get("saga_name")) or runtime.get("name", ""),
        "series_name": metadata.get("series_name", ""),
        "language": language,
        "title": _normalize_str(project.get("title")),
        "description": metadata.get("description", ""),
        "formats": [name for name in REQUIRED_OUTPUT_GROUPS + OPTIONAL_OUTPUT_GROUPS if output_presence.get(name)],
        "price": commercial.get("price", ""),
        "currency": commercial.get("currency", "EUR"),
        "variant_id": f"{project_id}:website:{language}:default" if project_id else "",
        "channel": "website",
        "seo": {
            "title": _normalize_str(project.get("title")),
            "description": commercial.get("blurb") or metadata.get("description", ""),
            "keywords": _safe_list(commercial.get("keywords", [])),
            "canonical_url": "",
            "og_image": public_assets.get("cover") or public_assets.get("hero_background") or "",
        },
        "assets": public_assets,
        "characters": _safe_list(runtime.get("main_characters", [])),
        "themes": _safe_list(metadata.get("themes", [])),
        "values": _safe_list(metadata.get("values", [])),
        "authors": [metadata.get("author_default")] if metadata.get("author_default") else [],
        "badges": _safe_list(public_assets.get("badges", [])),
        "video_trailer": public_assets.get("trailer_thumbnail", ""),
        "buy_links": [],
        "typography": typography,
        "continuity": continuity,
        "audio_credits": audio_credit_block.get("audio_credit_lines", []),
    }

    return {
        "generated_at": now_iso(),
        "ready_for_publish": bool(readiness.get("ready", False)),
        "project": {
            "id": project.get("id"),
            "title": project.get("title"),
            "slug": project.get("slug", ""),
            "language": project.get("language"),
            "output_languages": project.get("output_languages", []),
            "saga_slug": project.get("saga_slug"),
            "saga_name": project.get("saga_name"),
            "created_by": project.get("created_by"),
            "created_by_name": project.get("created_by_name"),
            "status": project.get("status"),
            "editorial_status": project.get("editorial_status"),
            "ready_for_publish": bool(readiness.get("ready", False)),
            "project_mode": project.get("project_mode", "official"),
            "hidden_universe_name": project.get("hidden_universe_name", ""),
            "hidden_saga_name": project.get("hidden_saga_name", ""),
        },
        "runtime": {
            "slug": runtime.get("slug", ""),
            "name": runtime.get("name", ""),
            "default_language": runtime.get("default_language", "pt-PT"),
            "output_languages": runtime.get("output_languages", []),
            "validation": runtime.get("validation", {}),
        },
        "editorial": {
            "author_default": metadata.get("author_default", ""),
            "producer": metadata.get("producer", ""),
            "tagline": metadata.get("tagline", ""),
            "mission": metadata.get("mission", ""),
            "target_age": metadata.get("target_age", ""),
            "series_name": metadata.get("series_name", ""),
            "genre": metadata.get("genre", ""),
            "description": metadata.get("description", ""),
            "resolved_series_name": resolved.get("series_name", ""),
            "resolved_final_phrase": resolved.get("final_phrase_rule", ""),
            "typography": typography,
            "continuity": continuity,
            "audio_cast": audio_credit_block.get("audio_cast", {}),
            "audio_contributors": audio_credit_block.get("audio_contributors", []),
            "audio_credit_lines": audio_credit_block.get("audio_credit_lines", []),
        },
        "commercial": {
            "internal_code": commercial.get("internal_code", ""),
            "isbn": commercial.get("isbn", ""),
            "asin": commercial.get("asin", ""),
            "price": commercial.get("price", ""),
            "currency": commercial.get("currency", "EUR"),
            "collection_seal": commercial.get("collection_seal", ""),
            "marketplaces": commercial.get("marketplaces", []),
            "commercial_status": commercial.get("commercial_status", "draft"),
            "channels": commercial.get("channels", []),
            "keywords": commercial.get("keywords", []),
            "subtitle": commercial.get("subtitle", ""),
            "blurb": commercial.get("blurb", ""),
        },
        "assets": {
            "cover_image": project.get("cover_image", ""),
            "illustration_path": project.get("illustration_path", ""),
            "brand_assets": runtime.get("brand_assets", {}),
            "palette": runtime.get("palette", {}),
            "public": public_assets,
            "branding_resolution": branding_resolution,
        },
        "outputs": outputs,
        "checks": {
            "required_fields": required_checks,
            "recommended_fields": recommended_checks,
            "output_presence": output_presence,
            "readiness": readiness,
        },
        "website_payload": website_contract,
    }
