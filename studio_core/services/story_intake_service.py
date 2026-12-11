from __future__ import annotations

import hashlib
import html
import io
import os
import posixpath
import re
import stat
import unicodedata
import uuid
import zipfile
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, Dict
from xml.etree import ElementTree as ET

from studio_core.core.config import APP_CONFIG, resolve_storage_path
from studio_core.core.models import now_iso
from studio_core.core.storage import read_json, update_json_item
from studio_core.services.asset_registry_service import register_asset
from studio_core.services.story_revision_ledger_service import _append_lock
from studio_core.services.story_intake_ledger_service import append_story_intake_record

PROJECTS_FILE = "data/projects.json"
MAX_UPLOAD_BYTES = 50 * 1024 * 1024
MAX_EXTRACTED_CHARS = 500_000
MAX_ZIP_ENTRIES = 1_000
MAX_ZIP_UNCOMPRESSED_BYTES = 80 * 1024 * 1024
MAX_ZIP_RATIO = 100
MAX_PDF_PAGES = 500
ALLOWED_EXTENSIONS = {".txt", ".md", ".docx", ".epub", ".pdf"}
ALLOWED_ORIGINS = {
    "baribudos_cross_conversation",
    "baribudos_external_edition",
    "third_party_source",
}
MIME_TYPES = {
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".epub": "application/epub+zip",
    ".pdf": "application/pdf",
}


class StoryIntakeError(ValueError):
    """Invalid or unsafe story intake input."""


class _VisibleTextExtractor(HTMLParser):
    _SKIP_TAGS = {"script", "style", "svg", "nav", "aside", "noscript", "head"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        normalized = tag.lower()
        if normalized in self._SKIP_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth == 0 and normalized in {
            "p", "br", "div", "section", "article", "h1", "h2", "h3", "h4", "h5", "h6", "li", "tr"
        }:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        normalized = tag.lower()
        if normalized in self._SKIP_TAGS and self._skip_depth:
            self._skip_depth -= 1
            return
        if self._skip_depth == 0 and normalized in {
            "p", "div", "section", "article", "h1", "h2", "h3", "h4", "h5", "h6", "li", "tr"
        }:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0 and data:
            self.parts.append(data)

    def text(self) -> str:
        return "".join(self.parts)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _normalize_text(value: str) -> str:
    normalized = unicodedata.normalize("NFC", value.replace("\r\n", "\n").replace("\r", "\n"))
    normalized = normalized.replace("\x00", "")
    lines = [re.sub(r"[\t\f\v ]+", " ", line).strip() for line in normalized.split("\n")]
    compact: list[str] = []
    blank_count = 0
    for line in lines:
        if not line:
            blank_count += 1
            if blank_count <= 1:
                compact.append("")
            continue
        blank_count = 0
        compact.append(line)
    return "\n".join(compact).strip()


def _safe_filename(value: str) -> tuple[str, str]:
    raw = str(value or "").replace("\\", "/")
    name = PureWindowsPath(raw).name
    name = Path(name).name.strip()
    if not name or len(name) > 180 or any(ord(char) < 32 for char in name):
        raise StoryIntakeError("story_intake_filename_invalid")
    extension = Path(name).suffix.lower()
    if extension not in ALLOWED_EXTENSIONS:
        raise StoryIntakeError("story_intake_file_type_not_supported")
    return name, extension


def _validate_zip(archive: zipfile.ZipFile) -> list[zipfile.ZipInfo]:
    infos = archive.infolist()
    if not infos or len(infos) > MAX_ZIP_ENTRIES:
        raise StoryIntakeError("story_intake_archive_entry_limit")
    total_size = 0
    for info in infos:
        name = info.filename
        path = PurePosixPath(name)
        mode = (info.external_attr >> 16) & 0o170000
        if (
            not name
            or path.is_absolute()
            or ".." in path.parts
            or "\\" in name
            or ":" in name
            or mode == stat.S_IFLNK
            or (info.flag_bits & 0x1)
        ):
            raise StoryIntakeError("story_intake_archive_path_or_link_rejected")
        total_size += int(info.file_size)
        if total_size > MAX_ZIP_UNCOMPRESSED_BYTES:
            raise StoryIntakeError("story_intake_archive_uncompressed_limit")
        compressed = max(1, int(info.compress_size))
        if info.file_size / compressed > MAX_ZIP_RATIO:
            raise StoryIntakeError("story_intake_archive_compression_ratio_limit")
    return infos


def _extract_docx(data: bytes) -> tuple[str, int, int]:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            _validate_zip(archive)
            names = set(archive.namelist())
            if "[Content_Types].xml" not in names or "word/document.xml" not in names:
                raise StoryIntakeError("story_intake_docx_structure_invalid")
            if any(name.lower().endswith("vbaproject.bin") for name in names):
                raise StoryIntakeError("story_intake_macro_document_rejected")
            root = ET.fromstring(archive.read("word/document.xml"))
    except StoryIntakeError:
        raise
    except (zipfile.BadZipFile, ET.ParseError, KeyError, OSError) as exc:
        raise StoryIntakeError("story_intake_docx_invalid") from exc

    namespace = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    paragraphs: list[str] = []
    for paragraph in root.findall(".//w:p", namespace):
        value = "".join(node.text or "" for node in paragraph.findall(".//w:t", namespace))
        if value.strip():
            paragraphs.append(value.strip())
    text = _normalize_text("\n\n".join(paragraphs))
    return text, 1, len(paragraphs)


def _extract_epub(data: bytes) -> tuple[str, int, int]:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            infos = _validate_zip(archive)
            if infos[0].filename != "mimetype" or infos[0].compress_type != zipfile.ZIP_STORED:
                raise StoryIntakeError("story_intake_epub_mimetype_position_invalid")
            if archive.read("mimetype").strip() != b"application/epub+zip":
                raise StoryIntakeError("story_intake_epub_mimetype_invalid")
            container = ET.fromstring(archive.read("META-INF/container.xml"))
            rootfile = container.find(".//{*}rootfile")
            if rootfile is None:
                raise StoryIntakeError("story_intake_epub_package_missing")
            package_path = str(rootfile.attrib.get("full-path", "")).strip()
            package = PurePosixPath(package_path)
            if not package_path or package.is_absolute() or ".." in package.parts or "\\" in package_path:
                raise StoryIntakeError("story_intake_epub_package_path_invalid")
            opf = ET.fromstring(archive.read(package_path))
            manifest: dict[str, str] = {}
            for item in opf.findall(".//{*}manifest/{*}item"):
                item_id = str(item.attrib.get("id", "")).strip()
                href = str(item.attrib.get("href", "")).split("#", 1)[0].split("?", 1)[0]
                if item_id and href:
                    joined = posixpath.normpath(posixpath.join(str(package.parent), href))
                    safe = PurePosixPath(joined)
                    if safe.is_absolute() or ".." in safe.parts or "\\" in joined:
                        raise StoryIntakeError("story_intake_epub_item_path_invalid")
                    manifest[item_id] = joined
            spine_paths = [
                manifest[item.attrib.get("idref", "")]
                for item in opf.findall(".//{*}spine/{*}itemref")
                if item.attrib.get("idref", "") in manifest
            ]
            if not spine_paths:
                spine_paths = sorted(
                    name for name in archive.namelist()
                    if name.lower().endswith((".xhtml", ".html", ".htm"))
                )
            chapters: list[str] = []
            for item_path in spine_paths:
                if item_path not in archive.namelist():
                    continue
                parser = _VisibleTextExtractor()
                parser.feed(archive.read(item_path).decode("utf-8-sig", errors="strict"))
                chapter_text = _normalize_text(html.unescape(parser.text()))
                if chapter_text:
                    chapters.append(chapter_text)
    except StoryIntakeError:
        raise
    except (zipfile.BadZipFile, ET.ParseError, KeyError, UnicodeDecodeError, OSError) as exc:
        raise StoryIntakeError("story_intake_epub_invalid") from exc

    text = _normalize_text("\n\n".join(chapters))
    return text, 0, len(chapters)


def _extract_pdf(data: bytes) -> tuple[str, int, int]:
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise StoryIntakeError("story_intake_pdf_parser_unavailable") from exc
    try:
        reader = PdfReader(io.BytesIO(data), strict=False)
        if reader.is_encrypted:
            raise StoryIntakeError("story_intake_encrypted_pdf_rejected")
        if len(reader.pages) > MAX_PDF_PAGES:
            raise StoryIntakeError("story_intake_pdf_page_limit")
        pages = [page.extract_text() or "" for page in reader.pages]
    except StoryIntakeError:
        raise
    except Exception as exc:
        raise StoryIntakeError("story_intake_pdf_invalid") from exc
    text = _normalize_text("\n\n".join(pages))
    return text, len(pages), 0


def extract_story_text(file_name: str, data: bytes) -> Dict[str, Any]:
    safe_name, extension = _safe_filename(file_name)
    if not data or len(data) > MAX_UPLOAD_BYTES:
        raise StoryIntakeError("story_intake_file_size_invalid")
    if extension in {".txt", ".md"}:
        if b"\x00" in data[:8192]:
            raise StoryIntakeError("story_intake_text_file_contains_binary_data")
        try:
            extracted = data.decode("utf-8-sig", errors="strict")
        except UnicodeDecodeError as exc:
            raise StoryIntakeError("story_intake_text_encoding_unsupported") from exc
        page_count, chapter_count = 1, 0
    elif extension == ".docx":
        extracted, page_count, chapter_count = _extract_docx(data)
    elif extension == ".epub":
        extracted, page_count, chapter_count = _extract_epub(data)
    elif extension == ".pdf":
        if not data.startswith(b"%PDF-"):
            raise StoryIntakeError("story_intake_pdf_signature_invalid")
        extracted, page_count, chapter_count = _extract_pdf(data)
    else:
        raise StoryIntakeError("story_intake_file_type_not_supported")

    text = _normalize_text(extracted)
    if not text:
        raise StoryIntakeError("story_intake_no_extractable_text")
    if len(text) > MAX_EXTRACTED_CHARS:
        raise StoryIntakeError("story_intake_extracted_text_limit")
    return {
        "filename": safe_name,
        "extension": extension,
        "mime_type": MIME_TYPES[extension],
        "original_sha256": _sha256(data),
        "file_size": len(data),
        "extracted_text": text,
        "extracted_text_sha256": _sha256(text.encode("utf-8")),
        "character_count": len(text),
        "word_count": len(re.findall(r"\b[\w'-]+\b", text, flags=re.UNICODE)),
        "page_count": page_count,
        "chapter_count": chapter_count,
        "parser": f"{extension[1:]}-safe-extractor-v1",
    }


def _get_project(project_id: str) -> Dict[str, Any] | None:
    projects = read_json(PROJECTS_FILE, [])
    return next(
        (
            item for item in projects
            if isinstance(item, dict) and str(item.get("id", "")).strip() == str(project_id).strip()
        ),
        None,
    )


def import_story_file(
    project_id: str,
    *,
    file_name: str,
    data: bytes,
    language: str,
    origin_type: str,
    source_platform: str,
    rights_basis: str,
    notes: str,
    actor_id: str,
    actor_role: str,
) -> Dict[str, Any]:
    project = _get_project(project_id)
    if not project:
        raise StoryIntakeError("project_not_found")
    if not actor_id.strip() or not actor_role.strip():
        raise StoryIntakeError("story_intake_authenticated_actor_required")
    if origin_type not in ALLOWED_ORIGINS:
        raise StoryIntakeError("story_intake_origin_type_invalid")
    if origin_type == "third_party_source" and not rights_basis.strip():
        raise StoryIntakeError("story_intake_third_party_rights_basis_required")

    parsed = extract_story_text(file_name, data)
    language = str(language or project.get("language") or "pt-PT").strip()[:20]
    source_platform = str(source_platform or "ChatGPT").strip()[:100]
    notes = str(notes or "").strip()[:1000]
    rights_basis = str(rights_basis or "").strip()[:500]
    intake_id = str(uuid.uuid4())
    project_folder = hashlib.sha256(project_id.encode("utf-8")).hexdigest()[:20]
    relative_path = f"story-intake/originals/{project_folder}/{intake_id}{parsed['extension']}"
    absolute_path = resolve_storage_path(relative_path)
    absolute_path.parent.mkdir(parents=True, exist_ok=True)

    descriptor: int | None = None
    try:
        flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(absolute_path, flags, 0o600)
        with os.fdopen(descriptor, "wb") as handle:
            descriptor = None
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
    except OSError as exc:
        if absolute_path.exists():
            absolute_path.unlink(missing_ok=True)
        raise StoryIntakeError("story_intake_original_storage_failed") from exc
    finally:
        if descriptor is not None:
            os.close(descriptor)

    asset: Dict[str, Any] | None = None
    try:
        asset = register_asset({
            "project_id": project_id,
            "ip_slug": str(project.get("saga_slug", "")).strip(),
            "asset_type": "story_source_original",
            "context": "immutable-original",
            "language": language,
            "mime_type": parsed["mime_type"],
            "original_filename": parsed["filename"],
            "file_size": parsed["file_size"],
            "url": "",
            "storage_path": relative_path,
            "status": "draft",
            "is_primary": False,
        })
        now = now_iso()
        provenance = {
            "origin_type": origin_type,
            "source_platform": source_platform,
            "rights_basis": rights_basis or ("user_declared_baribudos_original" if origin_type != "third_party_source" else ""),
            "declared_by": actor_id,
            "declared_by_role": actor_role.lower(),
            "collaboration_context": (
                "User and ChatGPT co-developed this Baribudos work in another conversation."
                if origin_type == "baribudos_cross_conversation"
                else "Existing Baribudos edition imported for official Studio rework."
                if origin_type == "baribudos_external_edition"
                else "Third-party source declared by the importing account."
            ),
        }
        ledger_record = append_story_intake_record(
            APP_CONFIG.storage_root,
            {
                "intake_id": intake_id,
                "project_id": project_id,
                "source_asset_id": str(asset.get("asset_id", "")),
                "original_filename": parsed["filename"],
                "original_sha256": parsed["original_sha256"],
                "extracted_text_sha256": parsed["extracted_text_sha256"],
                "origin_type": origin_type,
                "source_platform": source_platform,
                "language": language,
                "actor_id": actor_id,
                "actor_role": actor_role,
                "rights_basis": provenance["rights_basis"],
                "mime_type": parsed["mime_type"],
                "file_size": parsed["file_size"],
                "parser": parsed["parser"],
                "character_count": parsed["character_count"],
                "word_count": parsed["word_count"],
                "page_count": parsed["page_count"],
                "chapter_count": parsed["chapter_count"],
                "storage_path": relative_path,
            },
        )
        source_record = {
            "intake_id": intake_id,
            "source_asset_id": str(asset.get("asset_id", "")),
            "original_filename": parsed["filename"],
            "original_sha256": parsed["original_sha256"],
            "extracted_text_sha256": parsed["extracted_text_sha256"],
            "source_platform": source_platform,
            "origin_type": origin_type,
            "rights_basis": provenance["rights_basis"],
            "ledger_record_hash": ledger_record.get("record_hash"),
            "created_at": now,
        }
        provenance["intake_ledger_hash"] = ledger_record.get("record_hash")
        story_source = {
            "story_source_text": parsed["extracted_text"],
            "story_source_language": language,
            "story_source_type": "external_chat_origin" if origin_type == "baribudos_cross_conversation" else "imported_text",
            "story_source_notes": notes,
            "text_locked": True,
            "text_approved": False,
            "intake_id": intake_id,
            "source_asset_id": str(asset.get("asset_id", "")),
            "original_filename": parsed["filename"],
            "original_sha256": parsed["original_sha256"],
            "extracted_text_sha256": parsed["extracted_text_sha256"],
            "intake_ledger_hash": ledger_record.get("record_hash"),
            "provenance": provenance,
            "extraction": {
                "parser": parsed["parser"],
                "file_size": parsed["file_size"],
                "character_count": parsed["character_count"],
                "word_count": parsed["word_count"],
                "page_count": parsed["page_count"],
                "chapter_count": parsed["chapter_count"],
            },
            "updated_at": now,
        }
        with _append_lock(APP_CONFIG.storage_root):
            latest = _get_project(project_id)
            if not latest:
                raise StoryIntakeError("project_not_found")
            previous = latest.get("story_source", {})
            history = list(latest.get("story_source_history", []) or [])
            if isinstance(previous, dict) and previous.get("intake_id"):
                history.append({
                    key: previous.get(key)
                    for key in ("intake_id", "source_asset_id", "original_filename", "original_sha256", "intake_ledger_hash", "origin_type", "source_platform", "updated_at")
                })
            updated = update_json_item(
                PROJECTS_FILE,
                project_id,
                lambda current: {
                    **current,
                    "story_source": story_source,
                    "story_source_history": history[-50:],
                    "updated_at": now_iso(),
                },
            )
    except Exception:
        try:
            if asset and asset.get("asset_id"):
                # The registry entry remains auditable; the private original is not deleted.
                pass
            else:
                absolute_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise

    return {
        "ok": True,
        "intake": source_record,
        "story_source": {
            key: value for key, value in story_source.items()
            if key != "story_source_text"
        },
        "preview": {
            "text": parsed["extracted_text"][:12_000],
            "character_count": parsed["character_count"],
            "word_count": parsed["word_count"],
            "page_count": parsed["page_count"],
            "chapter_count": parsed["chapter_count"],
        },
        "asset": {
            "asset_id": str(asset.get("asset_id", "")),
            "file_url": f"/api/assets/{asset.get('asset_id', '')}/file",
            "status": str(asset.get("status", "draft")),
        },
        "project": updated,
    }
