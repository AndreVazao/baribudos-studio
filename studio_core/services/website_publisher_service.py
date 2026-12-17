from __future__ import annotations

import hashlib
import ipaddress
import json
import time
import mimetypes
from pathlib import Path
from typing import Any, Dict, List
from urllib import error, request
from urllib.parse import urlsplit, urlunsplit

from studio_core.core.models import now_iso
from studio_core.core.storage import read_json, update_json_item
from studio_core.services.credential_resolver_service import resolve_credential
from studio_core.services.publication_package_service import build_publication_package
from studio_core.services.publication_policy_service import evaluate_project_publication_policy
from studio_core.services.website_control_service import (
    revalidate_website_publication,
    unpublish_website_publication,
)
from studio_core.services.website_contract_payload_service import build_website_payload_from_package

PROJECTS_FILE = "data/projects.json"
DEFAULT_SCHEMA_VERSION = "website_ingest_v1"
MAX_HISTORY_ITEMS = 50
MAX_RETRYABLE_CONFLICT_RETRIES = 3
MAX_RETRY_AFTER_SECONDS = 5.0


class WebsitePublishHTTPError(RuntimeError):
    def __init__(self, status_code: int, details: str) -> None:
        self.status_code = status_code
        self.details = details
        super().__init__(f"website_publish_http_error:{status_code}:{details}")


def _is_retryable_transaction_conflict(status_code: int, response_body: str) -> bool:
    if status_code != 409:
        return False

    try:
        payload = json.loads(response_body)
    except (TypeError, ValueError):
        return False

    return (
        isinstance(payload, dict)
        and payload.get("error") == "retryable_transaction_conflict"
        and payload.get("retryable") is True
    )


def _retry_after_seconds(headers: Any, attempt: int) -> float:
    raw_value = headers.get("Retry-After") if headers is not None else None
    try:
        delay = float(raw_value)
    except (TypeError, ValueError):
        delay = float(2 ** attempt)

    return min(max(delay, 0.0), MAX_RETRY_AFTER_SECONDS)


def _post_frozen_envelope(target_url: str, api_key: str, body: bytes) -> Dict[str, Any]:
    for attempt in range(MAX_RETRYABLE_CONFLICT_RETRIES + 1):
        http_request = request.Request(
            target_url,
            data=body,
            headers={
                "Content-Type": "application/json",
                "x-studio-api-key": api_key,
            },
            method="POST",
        )

        try:
            with request.urlopen(http_request, timeout=30) as response:
                raw = response.read().decode("utf-8")
                return json.loads(raw) if raw else {"ok": True}
        except error.HTTPError as exc:
            details = exc.read().decode("utf-8", errors="ignore")
            retryable = _is_retryable_transaction_conflict(exc.code, details)

            if not retryable or attempt >= MAX_RETRYABLE_CONFLICT_RETRIES:
                raise WebsitePublishHTTPError(exc.code, details) from exc

            time.sleep(_retry_after_seconds(exc.headers, attempt))

    raise RuntimeError("website_publish_retry_exhausted")


def _load_project(project_id: str) -> Dict[str, Any] | None:
    projects = read_json(PROJECTS_FILE, [])
    if not isinstance(projects, list):
        return None
    for project in projects:
        if str(project.get("id", "")) == str(project_id):
            return project
    return None


def _normalize_text(value: Any) -> str:
    return str(value or "").strip()


def _safe_dict(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _safe_list(value: Any) -> List[Any]:
    return value if isinstance(value, list) else []


def _to_int(value: Any, fallback: int = 0) -> int:
    try:
        return int(value)
    except Exception:
        return fallback


def _get_project_public_state(project: Dict[str, Any]) -> str:
    commercial = _safe_dict(project.get("commercial"))
    marketing = _safe_dict(commercial.get("website_marketing") or commercial.get("marketing"))
    return _normalize_text(marketing.get("public_state")) or "private"


def _derive_website_manual_status(project: Dict[str, Any], fallback: str = "draft") -> str:
    public_state = _get_project_public_state(project)
    ready_for_publish = bool(project.get("ready_for_publish"))

    if public_state == "published":
        return "published"
    if public_state in {"prelaunch_public", "teaser_ready", "launch_ready"}:
        return "ready"
    if ready_for_publish:
        return "queued"
    return fallback


def _default_website_channel_state() -> Dict[str, Any]:
    return {
        "enabled": True,
        "manual_status": "",
        "attempts": 0,
        "last_attempt": "",
        "last_success_at": "",
        "last_error": "",
        "notes": "",
    }


def _normalize_distribution_hub(project: Dict[str, Any]) -> Dict[str, Any]:
    commercial = _safe_dict(project.get("commercial"))
    hub = _safe_dict(commercial.get("distribution_hub"))
    channels = _safe_dict(hub.get("channels"))

    return {
        "version": _normalize_text(hub.get("version")) or "v6",
        "project_id": _normalize_text(hub.get("project_id")) or _normalize_text(project.get("id")),
        "primary_channel": _normalize_text(hub.get("primary_channel")) or "website",
        "notes": _normalize_text(hub.get("notes")),
        "channels": {
            "website": {
                **_default_website_channel_state(),
                **_safe_dict(channels.get("website")),
            },
            "amazon": {
                **_default_website_channel_state(),
                **_safe_dict(channels.get("amazon")),
            },
            "youtube": {
                **_default_website_channel_state(),
                **_safe_dict(channels.get("youtube")),
            },
            "audio": {
                **_default_website_channel_state(),
                **_safe_dict(channels.get("audio")),
            },
        },
        "history": _safe_list(hub.get("history")),
        "created_at": _normalize_text(hub.get("created_at")) or now_iso(),
        "updated_at": _normalize_text(hub.get("updated_at")),
        "last_snapshot_at": _normalize_text(hub.get("last_snapshot_at")),
    }


def _build_history_entry(
    *,
    operation: str,
    status: str,
    project_id: str,
    note: str = "",
    publication_id: str = "",
    variant_id: str = "",
    checksum: str = "",
    error_message: str = "",
    payload: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    return {
        "at": now_iso(),
        "channel": "website",
        "operation": _normalize_text(operation),
        "status": _normalize_text(status),
        "project_id": _normalize_text(project_id),
        "publication_id": _normalize_text(publication_id),
        "variant_id": _normalize_text(variant_id),
        "checksum": _normalize_text(checksum),
        "note": _normalize_text(note),
        "error": _normalize_text(error_message),
        "payload": _safe_dict(payload),
    }


def _write_website_operational_state(
    project_id: str,
    *,
    manual_status: str | None = None,
    note: str = "",
    increment_attempt: bool = False,
    clear_error: bool = False,
    error_message: str | None = None,
    set_last_attempt: bool = False,
    set_last_success: bool = False,
    sync_patch: Dict[str, Any] | None = None,
    history_entry: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    def updater(current: Dict[str, Any]) -> Dict[str, Any]:
        commercial = _safe_dict(current.get("commercial"))
        hub = _normalize_distribution_hub(current)
        website_state = {
            **_default_website_channel_state(),
            **_safe_dict(_safe_dict(hub.get("channels")).get("website")),
        }

        timestamp = now_iso()

        if increment_attempt:
            website_state["attempts"] = _to_int(website_state.get("attempts"), 0) + 1
        if set_last_attempt:
            website_state["last_attempt"] = timestamp
        if set_last_success:
            website_state["last_success_at"] = timestamp
        if clear_error:
            website_state["last_error"] = ""
        if error_message is not None:
            website_state["last_error"] = _normalize_text(error_message)
        if manual_status is not None:
            website_state["manual_status"] = _normalize_text(manual_status)
        if note:
            website_state["notes"] = _normalize_text(note)

        history = _safe_list(hub.get("history"))
        if history_entry:
            history = [history_entry, *history][:MAX_HISTORY_ITEMS]

        next_hub = {
            **hub,
            "version": "v6",
            "project_id": _normalize_text(current.get("id")) or project_id,
            "primary_channel": _normalize_text(hub.get("primary_channel")) or "website",
            "channels": {
                **_safe_dict(hub.get("channels")),
                "website": website_state,
            },
            "history": history,
            "updated_at": timestamp,
            "last_snapshot_at": timestamp,
            "created_at": _normalize_text(hub.get("created_at")) or timestamp,
        }

        next_project = {
            **current,
            "commercial": {
                **commercial,
                "distribution_hub": next_hub,
            },
            "updated_at": timestamp,
        }

        if sync_patch is not None:
            next_project["website_sync"] = {
                **_safe_dict(current.get("website_sync")),
                **sync_patch,
            }

        return next_project

    return update_json_item(PROJECTS_FILE, project_id, updater)



def _collect_transfer_assets(project_id: str, package: Dict[str, Any], variant_id: str) -> List[Dict[str, Any]]:
    checks = _safe_dict(package.get("checks"))
    presence = _safe_dict(checks.get("output_presence"))
    validation = _safe_dict(presence.get("artifact_validation"))
    transfer: List[Dict[str, Any]] = []

    def add_asset(path_value: Any, kind: str, role: str, language: str = "") -> None:
        path = _normalize_text(path_value)
        if not path:
            raise ValueError(f"website_asset_source_missing:{role}:{language}")
        from studio_core.services.publication_package_service import _validate_artifact
        verified = _validate_artifact(path, kind)
        if not verified.get("ok"):
            raise ValueError(f"website_asset_source_invalid:{role}:{language}:{verified.get('error', '')}")
        source = Path(verified["path"])
        content = source.read_bytes()
        digest = hashlib.sha256(content).hexdigest()
        if digest != _normalize_text(verified.get("sha256")) or len(content) != int(verified.get("size_bytes") or 0):
            raise ValueError(f"website_asset_changed_after_freeze:{role}:{language}")
        mime = "application/epub+zip" if kind == "epub" else mimetypes.guess_type(source.name)[0]
        if kind == "cover" and mime not in {"image/jpeg", "image/png", "image/webp"}:
            raise ValueError("website_cover_mime_unsupported")
        if kind == "epub":
            mime = "application/epub+zip"
        if kind == "audiobook" and mime in {"audio/x-wav", "audio/wave"}:
            mime = "audio/wav"
        if kind == "audiobook" and mime not in {"audio/mpeg", "audio/wav"}:
            raise ValueError("website_audiobook_mime_unsupported")
        if kind == "video" and mime != "video/mp4":
            raise ValueError("website_video_mime_unsupported")
        if len(content) > 100 * 1024 * 1024:
            raise ValueError("website_asset_exceeds_receiver_limit")
        if not mime:
            raise ValueError(f"website_asset_mime_unknown:{role}:{language}")
        asset_id = hashlib.sha256(f"{project_id}|{variant_id}|{role}|{language}|{digest}".encode("utf-8")).hexdigest()
        transfer.append({
            "manifest": {
                "asset_id": asset_id, "role": role, "sha256": digest,
                "content_type": mime, "size": len(content),
            },
            "source_path": str(source),
        })

    cover = _safe_dict(validation.get("covers"))
    if not cover.get("ok"):
        raise ValueError("website_cover_not_validated")
    add_asset(cover.get("path"), "cover", "PUBLIC_COVER")

    epub_rows = _safe_dict(validation.get("epub"))
    primary_language = _normalize_text(_safe_dict(package.get("website_payload")).get("language")) or "pt-PT"
    primary = _safe_dict(epub_rows.get(primary_language))
    if not primary.get("ok"):
        raise ValueError("website_primary_epub_not_validated")
    for language, item in sorted(epub_rows.items()):
        row = _safe_dict(item)
        if row.get("ok"):
            add_asset(row.get("path"), "epub", "PAID_EBOOK", str(language))

    for group, kind, role in (
        ("audiobook", "audiobook", "PAID_AUDIOBOOK"),
        ("video", "video", "PAID_VIDEO"),
    ):
        for language, item in sorted(_safe_dict(validation.get(group)).items()):
            row = _safe_dict(item)
            if row.get("ok"):
                add_asset(row.get("path"), kind, role, str(language))
    return transfer


def _upload_transfer_assets(target_url: str, api_key: str, transfer: List[Dict[str, Any]]) -> None:
    parsed = urlsplit(target_url)
    host = (parsed.hostname or "").rstrip(".").lower()
    loopback = host == "localhost" or host.endswith(".localhost")
    if host and not loopback:
        try:
            loopback = ipaddress.ip_address(host).is_loopback
        except ValueError:
            loopback = False
    if not parsed.netloc or parsed.username or parsed.password or not host:
        raise ValueError("website_publish_url_invalid")
    if parsed.scheme != "https" and not (parsed.scheme == "http" and loopback):
        raise ValueError("website_publish_https_required")
    for item in transfer:
        manifest = _safe_dict(item.get("manifest"))
        path = Path(_normalize_text(item.get("source_path")))
        content = path.read_bytes()
        digest = hashlib.sha256(content).hexdigest()
        if len(content) != int(manifest.get("size") or 0) or digest != _normalize_text(manifest.get("sha256")):
            raise ValueError(f"website_asset_changed_before_transfer:{manifest.get('asset_id', '')}")
        endpoint = urlunsplit((parsed.scheme, parsed.netloc, f"/api/studio/assets/{manifest['asset_id']}", "", ""))
        upload = request.Request(
            endpoint, data=content, method="PUT",
            headers={
                "Content-Type": "application/octet-stream",
                "x-studio-api-key": api_key,
                "x-asset-content-type": str(manifest["content_type"]),
                "x-asset-size": str(manifest["size"]),
                "x-asset-sha256": str(manifest["sha256"]),
            },
        )
        with request.urlopen(upload, timeout=120) as response:
            result = json.loads(response.read().decode("utf-8") or "{}")
            if response.status not in {200, 201} or not result.get("ok"):
                raise RuntimeError(f"website_asset_upload_rejected:{manifest['asset_id']}")


def _build_publish_envelope(project: Dict[str, Any], package: Dict[str, Any]) -> tuple[Dict[str, Any], List[Dict[str, Any]]]:
    if not bool(package.get("ready_for_publish", False)):
        raise ValueError("derived_publication_readiness_false")
    policy = evaluate_project_publication_policy(project, current_package=package)
    if not bool(policy.get("eligible_for_website_publish", False)):
        raise ValueError(f"project_not_publishable:{','.join(policy.get('reasons', []))}")
    frozen_at = _normalize_text(project.get("publication_package_frozen_at"))
    if not frozen_at:
        raise ValueError("publication_package_missing_freeze_timestamp")

    website_payload = build_website_payload_from_package(package)
    base_variant_id = _normalize_text(website_payload.get("project_id"))
    language = _normalize_text(website_payload.get("language")) or "pt-PT"
    final_variant_id = _normalize_text(website_payload.get("variant_id")) or f"{base_variant_id}:website:{language}:default"
    transfer = _collect_transfer_assets(_normalize_text(project.get("id")), package, final_variant_id)
    cover = next(item["manifest"] for item in transfer if item["manifest"]["role"] == "PUBLIC_COVER")
    website_payload["assets"]["cover"] = f"/api/public/assets/{cover['asset_id']}"
    website_payload["assets"]["downloadable_files"] = []
    website_payload["assets"]["private_downloads"] = [item["manifest"] for item in transfer]

    envelope = {
        "schema_version": DEFAULT_SCHEMA_VERSION,
        "publication_id": f"{base_variant_id}:website",
        "variant_id": final_variant_id,
        "project_id": _normalize_text(project.get("id")),
        "project_version": frozen_at,
        "published_at": now_iso(),
        "payload": website_payload,
        "related_variants": [],
        "related_projects": [],
        "asset_manifest": _safe_dict(_safe_dict(package.get("assets")).get("public")),
        "branding_pack": _safe_dict(_safe_dict(package.get("assets")).get("branding_resolution")),
        "marketplace_visuals": {
            "website": {
                "hero_background": _safe_dict(website_payload.get("assets")).get("hero_background", ""),
                "promo_banners": _safe_dict(website_payload.get("assets")).get("promo_banners", []),
                "social_cards": _safe_dict(website_payload.get("assets")).get("social_cards", []),
                "campaign_visuals": _safe_dict(website_payload.get("assets")).get("campaign_visuals", []),
            }
        },
    }
    envelope_bytes = json.dumps(envelope, ensure_ascii=False, sort_keys=True).encode("utf-8")
    envelope["checksum"] = hashlib.sha256(envelope_bytes).hexdigest()
    return envelope, transfer


def build_publish_envelope(project_id: str) -> Dict[str, Any]:
    project = _load_project(project_id)
    if not project:
        raise ValueError("project_not_found")
    package = build_publication_package(project)
    envelope, _transfer = _build_publish_envelope(project, package)
    return envelope


def publish_project_to_website(project_id: str) -> Dict[str, Any]:
    project = _load_project(project_id)
    if not project:
        raise ValueError("project_not_found")

    target_url = resolve_credential("BARIBUDOS_WEBSITE_PUBLISH_URL", target="website")
    api_key = resolve_credential("BARIBUDOS_WEBSITE_PUBLISH_API_KEY", target="website")

    if not target_url:
        message = "website_publish_url_missing"
        _write_website_operational_state(
            project_id,
            manual_status="failed",
            note="Configuração do endpoint Website em falta.",
            error_message=message,
            history_entry=_build_history_entry(operation="publish", status="failed", project_id=project_id, note="Configuração do endpoint Website em falta.", error_message=message),
        )
        raise ValueError(message)
    if not api_key:
        message = "website_publish_api_key_missing"
        _write_website_operational_state(
            project_id,
            manual_status="failed",
            note="API key do Website em falta.",
            error_message=message,
            history_entry=_build_history_entry(operation="publish", status="failed", project_id=project_id, note="API key do Website em falta.", error_message=message),
        )
        raise ValueError(message)

    try:
        package = build_publication_package(project)
        envelope, transfer_assets = _build_publish_envelope(project, package)
    except ValueError as exc:
        message = str(exc)
        _write_website_operational_state(
            project_id,
            manual_status="failed",
            note="Falha ao preparar envelope de publicação.",
            error_message=message,
            history_entry=_build_history_entry(operation="publish", status="failed", project_id=project_id, note="Falha ao preparar envelope de publicação.", error_message=message),
        )
        raise

    _write_website_operational_state(
        project_id,
        manual_status="queued",
        note="Publicação para Website iniciada pelo Studio.",
        increment_attempt=True,
        clear_error=True,
        set_last_attempt=True,
        history_entry=_build_history_entry(
            operation="publish",
            status="queued",
            project_id=project_id,
            note="Publicação para Website iniciada pelo Studio.",
            publication_id=_normalize_text(envelope.get("publication_id")),
            variant_id=_normalize_text(envelope.get("variant_id")),
            checksum=_normalize_text(envelope.get("checksum")),
            payload={
                "schema_version": envelope.get("schema_version"),
                "project_version": envelope.get("project_version"),
            },
        ),
    )

    body = json.dumps(envelope, ensure_ascii=False).encode("utf-8")

    try:
        _upload_transfer_assets(target_url, api_key, transfer_assets)
        result = _post_frozen_envelope(target_url, api_key, body)
    except WebsitePublishHTTPError as exc:
        message = f"website_publish_http_error:{exc.status_code}:{exc.details}"
        _write_website_operational_state(
            project_id,
            manual_status="failed",
            note="Publicação no Website falhou com erro HTTP.",
            error_message=message,
            history_entry=_build_history_entry(
                operation="publish",
                status="failed",
                project_id=project_id,
                note="Publicação no Website falhou com erro HTTP.",
                publication_id=_normalize_text(envelope.get("publication_id")),
                variant_id=_normalize_text(envelope.get("variant_id")),
                checksum=_normalize_text(envelope.get("checksum")),
                error_message=message,
            ),
        )
        raise ValueError(message) from exc
    except error.URLError as exc:
        message = f"website_publish_connection_error:{exc.reason}"
        _write_website_operational_state(
            project_id,
            manual_status="failed",
            note="Publicação no Website falhou por erro de ligação.",
            error_message=message,
            history_entry=_build_history_entry(
                operation="publish",
                status="failed",
                project_id=project_id,
                note="Publicação no Website falhou por erro de ligação.",
                publication_id=_normalize_text(envelope.get("publication_id")),
                variant_id=_normalize_text(envelope.get("variant_id")),
                checksum=_normalize_text(envelope.get("checksum")),
                error_message=message,
            ),
        )
        raise ValueError(message) from exc

    receipt = {
        "ok": bool(result.get("ok", False)),
        "target_url": target_url,
        "schema_version": envelope.get("schema_version"),
        "publication_id": envelope.get("publication_id"),
        "variant_id": envelope.get("variant_id"),
        "checksum": envelope.get("checksum"),
        "published_at": envelope.get("published_at"),
        "response": result,
        "synced_at": now_iso(),
    }

    updated_project = _write_website_operational_state(
        project_id,
        manual_status=_derive_website_manual_status(project, fallback="ready"),
        note="Website sincronizado com sucesso pelo Studio.",
        clear_error=True,
        set_last_success=True,
        sync_patch=receipt,
        history_entry=_build_history_entry(
            operation="publish",
            status="success",
            project_id=project_id,
            note="Website sincronizado com sucesso pelo Studio.",
            publication_id=_normalize_text(envelope.get("publication_id")),
            variant_id=_normalize_text(envelope.get("variant_id")),
            checksum=_normalize_text(envelope.get("checksum")),
            payload={
                "target_url": target_url,
                "response_ok": bool(result.get("ok", False)),
            },
        ),
    )

    return {
        "ok": True,
        "project_id": project_id,
        "envelope": envelope,
        "receipt": _safe_dict(updated_project.get("website_sync")),
    }


def unpublish_project_on_website(project_id: str) -> Dict[str, Any]:
    project = _load_project(project_id)
    if not project:
        raise ValueError("project_not_found")

    website_sync = _safe_dict(project.get("website_sync"))
    publication_id = _normalize_text(website_sync.get("publication_id"))
    if not publication_id:
        message = "website_publication_id_missing"
        _write_website_operational_state(
            project_id,
            manual_status="failed",
            note="Não existe publication_id para unpublish.",
            error_message=message,
            history_entry=_build_history_entry(operation="unpublish", status="failed", project_id=project_id, note="Não existe publication_id para unpublish.", error_message=message),
        )
        raise ValueError(message)

    _write_website_operational_state(
        project_id,
        manual_status="queued",
        note="Pedido de unpublish enviado ao Website.",
        increment_attempt=True,
        clear_error=True,
        set_last_attempt=True,
        history_entry=_build_history_entry(
            operation="unpublish",
            status="queued",
            project_id=project_id,
            note="Pedido de unpublish enviado ao Website.",
            publication_id=publication_id,
        ),
    )

    try:
        result = unpublish_website_publication(publication_id)
    except ValueError as exc:
        message = str(exc)
        _write_website_operational_state(
            project_id,
            manual_status="failed",
            note="Unpublish no Website falhou.",
            error_message=message,
            history_entry=_build_history_entry(operation="unpublish", status="failed", project_id=project_id, note="Unpublish no Website falhou.", publication_id=publication_id, error_message=message),
        )
        raise

    receipt = {
        **website_sync,
        "unpublished_at": now_iso(),
        "last_unpublish_result": result,
    }

    _write_website_operational_state(
        project_id,
        manual_status="draft",
        note="Conteúdo removido da superfície pública do Website.",
        clear_error=True,
        set_last_success=True,
        sync_patch=receipt,
        history_entry=_build_history_entry(
            operation="unpublish",
            status="success",
            project_id=project_id,
            note="Conteúdo removido da superfície pública do Website.",
            publication_id=publication_id,
            payload={"result": result if isinstance(result, dict) else {"value": str(result)}},
        ),
    )

    return {"ok": True, "project_id": project_id, "publication_id": publication_id, "result": result}


def revalidate_project_on_website(project_id: str) -> Dict[str, Any]:
    project = _load_project(project_id)
    if not project:
        raise ValueError("project_not_found")

    website_sync = _safe_dict(project.get("website_sync"))
    publication_id = _normalize_text(website_sync.get("publication_id"))
    if not publication_id:
        message = "website_publication_id_missing"
        _write_website_operational_state(
            project_id,
            manual_status="failed",
            note="Não existe publication_id para revalidate.",
            error_message=message,
            history_entry=_build_history_entry(operation="revalidate", status="failed", project_id=project_id, note="Não existe publication_id para revalidate.", error_message=message),
        )
        raise ValueError(message)

    _write_website_operational_state(
        project_id,
        manual_status="queued",
        note="Pedido de revalidate enviado ao Website.",
        increment_attempt=True,
        clear_error=True,
        set_last_attempt=True,
        history_entry=_build_history_entry(
            operation="revalidate",
            status="queued",
            project_id=project_id,
            note="Pedido de revalidate enviado ao Website.",
            publication_id=publication_id,
        ),
    )

    try:
        result = revalidate_website_publication(publication_id)
    except ValueError as exc:
        message = str(exc)
        _write_website_operational_state(
            project_id,
            manual_status="failed",
            note="Revalidate no Website falhou.",
            error_message=message,
            history_entry=_build_history_entry(operation="revalidate", status="failed", project_id=project_id, note="Revalidate no Website falhou.", publication_id=publication_id, error_message=message),
        )
        raise

    receipt = {
        **website_sync,
        "last_revalidate_at": now_iso(),
        "last_revalidate_result": result,
    }

    _write_website_operational_state(
        project_id,
        manual_status=_derive_website_manual_status(project, fallback="ready"),
        note="Website revalidado com sucesso.",
        clear_error=True,
        set_last_success=True,
        sync_patch=receipt,
        history_entry=_build_history_entry(
            operation="revalidate",
            status="success",
            project_id=project_id,
            note="Website revalidado com sucesso.",
            publication_id=publication_id,
            payload={"result": result if isinstance(result, dict) else {"value": str(result)}},
        ),
    )

    return {"ok": True, "project_id": project_id, "publication_id": publication_id, "result": result}


def get_project_publish_status(project_id: str) -> Dict[str, Any]:
    project = _load_project(project_id)
    if not project:
        raise ValueError("project_not_found")

    package = _safe_dict(project.get("publication_package"))
    website_sync = _safe_dict(project.get("website_sync"))
    policy = evaluate_project_publication_policy(project)

    return {
        "ok": True,
        "project_id": project_id,
        "has_frozen_package": bool(package),
        "publication_package_frozen_at": project.get("publication_package_frozen_at", ""),
        "website_sync": website_sync,
        "publication_policy": policy,
    }
