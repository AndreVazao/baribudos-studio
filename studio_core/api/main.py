from __future__ import annotations

from contextlib import asynccontextmanager
import ipaddress
import os
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from studio_core.api.routes.age_badges import router as age_badges_router
from studio_core.api.routes.assets import router as assets_router
from studio_core.api.routes.audio_cast import router as audio_cast_router
from studio_core.api.routes.audio_cast_preview import router as audio_cast_preview_router
from studio_core.api.routes.audiobooks import router as audiobooks_router
from studio_core.api.routes.branding_pack import router as branding_pack_router
from studio_core.api.routes.commerce_groups import router as commerce_groups_router
from studio_core.api.routes.covers import router as covers_router
from studio_core.api.routes.db_control import router as db_control_router
from studio_core.api.routes.deploy_control import router as deploy_control_router
from studio_core.api.routes.distribution_hub_v6 import router as distribution_hub_v6_router
from studio_core.api.routes.diagnostics import router as diagnostics_router
from studio_core.api.routes.editorial_engine import router as editorial_engine_router
from studio_core.api.routes.editorial_media_pipeline import router as editorial_media_pipeline_router
from studio_core.api.routes.editorial_production import router as editorial_production_router
from studio_core.api.routes.ebooks import router as ebooks_router
from studio_core.api.routes.factory import router as factory_router
from studio_core.api.routes.final_media_render import router as final_media_render_router
from studio_core.api.routes.health import router as health_router
from studio_core.api.routes.illustration_assets import router as illustration_assets_router
from studio_core.api.routes.illustration_generation import router as illustration_generation_router
from studio_core.api.routes.illustration_pipeline import router as illustration_pipeline_router
from studio_core.api.routes.illustration_provider import router as illustration_provider_router
from studio_core.api.routes.illustrations import router as illustrations_router
from studio_core.api.routes.ip_branding import router as ip_branding_router
from studio_core.api.routes.ip_canons import router as ip_canons_router
from studio_core.api.routes.ip_characters import router as ip_characters_router
from studio_core.api.routes.ip_creator import router as ip_creator_router
from studio_core.api.routes.ip_metadata import router as ip_metadata_router
from studio_core.api.routes.ip_palette import router as ip_palette_router
from studio_core.api.routes.jobs import router as jobs_router
from studio_core.api.routes.local_ai_installer import router as local_ai_installer_router
from studio_core.api.routes.local_audio_engine_manager import router as local_audio_engine_manager_router
from studio_core.api.routes.local_audio_installer import router as local_audio_installer_router
from studio_core.api.routes.local_engine_manager import router as local_engine_manager_router
from studio_core.api.routes.marketplace_visuals import router as marketplace_visuals_router
from studio_core.api.routes.pairing import router as pairing_router
from studio_core.api.routes.persistent_memory import router as persistent_memory_router
from studio_core.api.routes.product_credits import router as product_credits_router
from studio_core.api.routes.production_pipeline import router as production_pipeline_router
from studio_core.api.routes.project_commercial import router as project_commercial_router
from studio_core.api.routes.project_integrity import router as project_integrity_router
from studio_core.api.routes.projects import router as projects_router
from studio_core.api.routes.project_media import router as project_media_router
from studio_core.api.routes.public_assets import router as public_assets_router
from studio_core.api.routes.publication_package import router as publication_package_router
from studio_core.api.routes.publish_readiness import router as publish_readiness_router
from studio_core.api.routes.publishing import router as publishing_router
from studio_core.api.routes.saga_loader import router as saga_loader_router
from studio_core.api.routes.saga_runtime import router as saga_runtime_router
from studio_core.api.routes.saga_visual_sets import router as saga_visual_sets_router
from studio_core.api.routes.sagas import router as sagas_router
from studio_core.api.routes.secret_control import router as secret_control_router
from studio_core.api.routes.settings import router as settings_router
from studio_core.api.routes.sponsors import router as sponsors_router
from studio_core.api.routes.sponsorship_scopes import router as sponsorship_scopes_router
from studio_core.api.routes.storefront import router as storefront_router
from studio_core.api.routes.story_layout import router as story_layout_router
from studio_core.api.routes.story_source import router as story_source_router
from studio_core.api.routes.story_approvals import router as story_approvals_router
from studio_core.api.routes.story_translation import router as story_translation_router
from studio_core.api.routes.system_smoke import router as system_smoke_router
from studio_core.api.routes.system_smoke_v1 import router as system_smoke_v1_router
from studio_core.api.routes.updater import router as updater_router
from studio_core.api.routes.users import router as users_router
from studio_core.api.routes.v1_readiness import router as v1_readiness_router
from studio_core.api.routes.videos import router as videos_router
from studio_core.api.routes.voice_library import router as voice_library_router
from studio_core.api.routes.voice_preview import router as voice_preview_router
from studio_core.api.routes.voice_profiles import router as voice_profiles_router
from studio_core.api.routes.website_admin import router as website_admin_router
from studio_core.api.routes.website_bundle_reconcile import router as website_bundle_reconcile_router
from studio_core.api.routes.website_bundles import router as website_bundles_router
from studio_core.api.routes.website_contract import router as website_contract_router
from studio_core.api.routes.website_control import router as website_control_router
from studio_core.api.routes.website_publisher import router as website_publisher_router
from studio_core.api.routes.website_visual_set_reconcile import router as website_visual_set_reconcile_router
from studio_core.api.routes.website_visual_sets import router as website_visual_sets_router
from studio_core.core.config import APP_CONFIG, is_loopback_bind_host, resolve_project_path
from studio_core.services.auth_principal import require_api_auth
from studio_core.services.operation_authorization import require_operation_authorization
from studio_core.services.bootstrap_service import bootstrap_system
from studio_core.services.ai_runtime_bootstrap import observe_runtime
from studio_core.services.local_engine_manager_service import reconcile_managed_engines_after_restart, shutdown_managed_engines
from studio_core.services.persistent_memory_service import initialize_memory_core


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Recover only processes recorded by the manager's PID/create-time/entrypoint
    # ledger. A previous Studio instance must not leave an engine behind.
    reconcile_managed_engines_after_restart()
    bootstrap_system()
    # Resolve interrupted production transactions before any background worker
    # or request handler can observe a mixed export/metadata/ledger state.
    from studio_core.services.production_pipeline_service import reconcile_incomplete_production_transactions

    reconcile_incomplete_production_transactions()
    initialize_memory_core()
    # Startup records runtime presence only. Engine processes may start only
    # through authenticated, operation-authorized manager routes after login.
    app.state.ai_runtime_status = observe_runtime()
    try:
        yield
    finally:
        # A managed engine is part of the Studio lifecycle, not a detached
        # background service. Refuse a silent shutdown if termination is unproven.
        shutdown_managed_engines()


if not is_loopback_bind_host(APP_CONFIG.host):
    raise RuntimeError(
        "Baribudos Studio is local-only: HOST must be localhost or a loopback IP address."
    )


app = FastAPI(
    title=APP_CONFIG.app_name,
    version=APP_CONFIG.app_version,
    lifespan=lifespan,
    dependencies=[Depends(require_api_auth), Depends(require_operation_authorization)],
    # Interactive API documentation and the complete OpenAPI schema are
    # disabled by default; they are not anonymous local network surfaces.
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)

_default_cors_origins = (
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "tauri://localhost",
    "http://tauri.localhost",
    "https://tauri.localhost",
    "https://localhost",
    "capacitor://localhost",
)
_cors_origins = tuple(
    origin.strip()
    for origin in os.getenv("BARIBUDOS_CORS_ORIGINS", ",".join(_default_cors_origins)).split(",")
    if origin.strip()
)
def _is_local_cors_origin(origin: str) -> bool:
    try:
        parsed = urlsplit(origin)
        hostname = (parsed.hostname or "").lower().rstrip(".")
        # An origin is an origin, not a URL path. Credentials and opaque/null
        # origins are never accepted.
        if (
            not parsed.scheme
            or not parsed.netloc
            or parsed.path
            or parsed.query
            or parsed.fragment
            or parsed.username is not None
            or parsed.password is not None
        ):
            return False
        if parsed.port is not None and not (1 <= parsed.port <= 65535):
            return False
        if hostname == "localhost" or hostname.endswith(".localhost"):
            return parsed.scheme in {"http", "https", "tauri", "capacitor"}
        try:
            return ipaddress.ip_address(hostname).is_loopback and parsed.scheme in {"http", "https"}
        except ValueError:
            return False
    except ValueError:
        return False


_invalid_cors_origins = [origin for origin in _cors_origins if not _is_local_cors_origin(origin)]
if _invalid_cors_origins:
    raise RuntimeError(
        "BARIBUDOS_CORS_ORIGINS aceita apenas origens locais explícitas; "
        "wildcards e origens remotas são recusados."
    )

app.add_middleware(
    CORSMiddleware,
    allow_origins=list(_cors_origins),
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Accept"],
    expose_headers=["Content-Disposition"],
    max_age=600,
)


@app.middleware("http")
async def enforce_local_only_network_boundary(request, call_next):
    """Reject remote peers and non-local Host headers, even if a launcher binds wide."""
    client_host = request.client.host if request.client is not None else ""
    # Starlette's in-process TestClient uses this sentinel instead of a socket
    # address. Real ASGI/uvicorn connections always expose the peer IP.
    client_is_local = client_host == "testclient" or is_loopback_bind_host(client_host)
    host_is_local = _is_local_cors_origin(f"http://{request.headers.get('host', '')}")
    if not client_is_local or not host_is_local:
        return JSONResponse(
            status_code=403,
            content={"detail": "Baribudos Studio aceita apenas ligações locais."},
        )
    return await call_next(request)

public_source = APP_CONFIG.project_root / "public"
public_dir = resolve_project_path("public")
try:
    public_dir.relative_to(APP_CONFIG.project_root.resolve())
except ValueError:
    public_dir = None
if public_dir and public_dir.is_dir() and not public_source.is_symlink():
    app.mount("/public", StaticFiles(directory=str(public_dir), follow_symlink=False), name="public")


app.include_router(health_router, prefix="/api")
app.include_router(public_assets_router, prefix="/api")
app.include_router(diagnostics_router, prefix="/api")
app.include_router(distribution_hub_v6_router, prefix="/api")
app.include_router(users_router, prefix="/api")
app.include_router(projects_router, prefix="/api")
app.include_router(project_media_router, prefix="/api")
app.include_router(project_commercial_router, prefix="/api")
app.include_router(project_integrity_router, prefix="/api")
app.include_router(product_credits_router, prefix="/api")
app.include_router(publication_package_router, prefix="/api")
app.include_router(publish_readiness_router, prefix="/api")
app.include_router(settings_router, prefix="/api")
app.include_router(persistent_memory_router, prefix="/api")
app.include_router(sagas_router, prefix="/api")
app.include_router(saga_visual_sets_router, prefix="/api")
app.include_router(sponsors_router, prefix="/api")
app.include_router(sponsorship_scopes_router, prefix="/api")
app.include_router(jobs_router, prefix="/api")
app.include_router(factory_router, prefix="/api")
app.include_router(production_pipeline_router, prefix="/api")
app.include_router(publishing_router, prefix="/api")
app.include_router(ebooks_router, prefix="/api")
app.include_router(audiobooks_router, prefix="/api")
app.include_router(videos_router, prefix="/api")
app.include_router(saga_loader_router, prefix="/api")
app.include_router(saga_runtime_router, prefix="/api")
app.include_router(system_smoke_router, prefix="/api")
app.include_router(system_smoke_v1_router, prefix="/api")
app.include_router(story_layout_router, prefix="/api")
app.include_router(story_source_router, prefix="/api")
app.include_router(story_approvals_router, prefix="/api")
app.include_router(story_translation_router, prefix="/api")
app.include_router(editorial_engine_router, prefix="/api")
app.include_router(editorial_production_router, prefix="/api")
app.include_router(editorial_media_pipeline_router, prefix="/api")
app.include_router(final_media_render_router, prefix="/api")
app.include_router(illustration_pipeline_router, prefix="/api")
app.include_router(illustration_assets_router, prefix="/api")
app.include_router(illustration_generation_router, prefix="/api")
app.include_router(illustration_provider_router, prefix="/api")
app.include_router(local_ai_installer_router, prefix="/api")
app.include_router(local_engine_manager_router, prefix="/api")
app.include_router(local_audio_installer_router, prefix="/api")
app.include_router(local_audio_engine_manager_router, prefix="/api")
app.include_router(voice_library_router, prefix="/api")
app.include_router(voice_preview_router, prefix="/api")
app.include_router(voice_profiles_router, prefix="/api")
app.include_router(audio_cast_router, prefix="/api")
app.include_router(audio_cast_preview_router, prefix="/api")
app.include_router(updater_router, prefix="/api")
app.include_router(v1_readiness_router, prefix="/api")
app.include_router(age_badges_router, prefix="/api")
app.include_router(covers_router, prefix="/api")
app.include_router(ip_creator_router, prefix="/api")
app.include_router(ip_palette_router, prefix="/api")
app.include_router(ip_branding_router, prefix="/api")
app.include_router(ip_characters_router, prefix="/api")
app.include_router(ip_canons_router, prefix="/api")
app.include_router(ip_metadata_router, prefix="/api")
app.include_router(illustrations_router, prefix="/api")
app.include_router(assets_router, prefix="/api")
app.include_router(website_contract_router, prefix="/api")
app.include_router(branding_pack_router, prefix="/api")
app.include_router(marketplace_visuals_router, prefix="/api")
app.include_router(pairing_router, prefix="/api")
app.include_router(website_publisher_router, prefix="/api")
app.include_router(website_control_router, prefix="/api")
app.include_router(website_visual_sets_router, prefix="/api")
app.include_router(website_visual_set_reconcile_router, prefix="/api")
app.include_router(website_bundles_router, prefix="/api")
app.include_router(website_bundle_reconcile_router, prefix="/api")
app.include_router(website_admin_router, prefix="/api")
app.include_router(deploy_control_router, prefix="/api")
app.include_router(db_control_router, prefix="/api")
app.include_router(secret_control_router, prefix="/api")
app.include_router(storefront_router, prefix="/api")
