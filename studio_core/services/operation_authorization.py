"""Fine-grained, server-side authorization for every registered Studio API operation.

The route tag is the policy key. Unknown/missing tags fail closed. Project scope is
resolved from matched path parameters, query parameters, or request payload; client
identity/role fields are never consulted.
"""
from __future__ import annotations

from urllib.parse import parse_qs

from fastapi import Depends, HTTPException, Request, status

from studio_core.services.auth_principal import AuthenticatedPrincipal, require_api_auth, set_current_request_authorization, set_current_request_principal
from studio_core.services.project_route_auth import assert_project_access

# Every registered API tag is deliberately assigned to one policy family. The
# families describe the capability boundary, not a corporate organization.
OWNER_ONLY_TAGS = frozenset({
    "commerce-groups", "sponsors", "sponsorship-scopes", "website-contract",
    "branding-pack", "marketplace-visuals", "persistent-memory", "storefront",
    "website-bundles", "website-visual-sets", "saga-visual-sets", "sagas",
    "db-control", "deploy-control", "diagnostics", "local-ai",
    "local-audio", "local-audio-engine-manager", "local-engine-manager",
    "pairing", "secret-control", "settings", "system-smoke",
    "system-smoke-v1", "updater", "users", "website-admin",
    "website-bundles-reconcile", "website-visual-sets-reconcile",
    "website-control",
})
PROJECT_TAGS = frozenset({
    "projects", "v1-readiness", "age-badges", "audio-cast", "audio-cast-preview", "audiobooks",
    "assets", "project-media", "covers", "distribution-hub", "ebooks", "editorial-engine",
    "editorial-media", "editorial-production", "factory", "final-media",
    "illustration-assets", "illustration-generation", "illustration-pipeline",
    "illustration-provider", "illustrations", "jobs", "product-credits",
    "production-pipeline", "project-commercial", "project-integrity",
    "publication-package", "publish-readiness", "publishing", "story-approvals", "story-layout",
    "story-source", "story-translation", "videos", "voice-library",
    "voice-preview", "voice-profiles", "website-publisher",
})
FAMILY_TAGS = frozenset({
    "ip-branding", "ip-canons",
    "ip-characters", "ip-creator", "ip-metadata", "ip-palette",
    "saga-loader",
    "saga-runtime",
})
PUBLIC_TAGS = frozenset({"health"})

# Global publication actions are deliberately owner-only. Editors/creators may
# prepare, generate and review their own project, but cannot publish externally.
PUBLISH_ACTIONS = ("publish", "unpublish", "publish-all", "publish-success", "publish-failed")
OWNER_ACTION_TAGS = frozenset({
    "publishing", "website-publisher", "website-bundles", "website-visual-sets",
    "distribution-hub",
})
PROJECT_READ_METHODS = frozenset({"GET", "HEAD"})
FAMILY_ROLES = frozenset({"owner", "admin", "editor", "creator"})
PROJECT_ROLES = frozenset({"owner", "admin", "editor", "creator"})


def classify_operation(method: str, path: str, tag: str) -> str:
    """Return a stable audit class: read, write, production, publication, administration."""
    method = str(method or "").upper()
    lowered = str(path or "").lower()
    if tag == "users" and method == "GET" and lowered.rstrip("/") == "/api/users/me":
        return "read"
    if tag == "users" and method == "POST" and lowered.rstrip("/") == "/api/users/logout":
        return "write"
    if tag in OWNER_ONLY_TAGS:
        return "administration"
    path_segments = {segment for segment in lowered.strip("/").split("/") if segment}
    if path_segments.intersection(PUBLISH_ACTIONS):
        return "publication"
    if any(token in lowered for token in (
        "generate", "production", "pipeline", "render", "build", "preview",
        "translate", "freeze", "export", "rebuild", "repair", "record",
    )):
        return "production"
    if method not in PROJECT_READ_METHODS and tag in {
        "age-badges", "audio-cast-preview", "audiobooks", "covers", "ebooks",
        "editorial-media", "editorial-production", "factory", "final-media",
        "illustration-generation", "illustration-provider", "videos", "voice-preview",
    }:
        return "production"
    if method in PROJECT_READ_METHODS:
        return "read"
    return "write"


def _project_id_from_request(request: Request) -> str:
    for source in (request.path_params, request.query_params):
        value = source.get("project_id")
        if value:
            return str(value).strip()
    return ""


async def _resolve_project_id(request: Request) -> str:
    found = _project_id_from_request(request)
    if found:
        return found
    content_type = request.headers.get("content-type", "").lower()
    try:
        if "application/json" in content_type:
            payload = await request.json()
            if isinstance(payload, dict):
                value = payload.get("project_id")
                if value:
                    return str(value).strip()
        elif "application/x-www-form-urlencoded" in content_type:
            raw = (await request.body()).decode("utf-8", errors="strict")
            value = parse_qs(raw, keep_blank_values=False).get("project_id", [""])[0]
            return str(value).strip()
        elif "multipart/form-data" in content_type:
            form = await request.form()
            value = form.get("project_id")
            return str(value).strip() if value is not None else ""
    except (ValueError, UnicodeDecodeError, RuntimeError):
        return ""
    return ""


async def require_operation_authorization(
    request: Request,
    principal: AuthenticatedPrincipal | None = Depends(require_api_auth),
) -> None:
    """Enforce operation class, minimum family role and server-verified project ownership."""
    route = request.scope.get("route")
    tags = getattr(route, "tags", None) or ()
    method = request.method.upper()
    path = request.url.path

    # Anonymous access is possible only when require_api_auth explicitly allowed
    # the exact health/login/bootstrap/published-asset operation.
    if principal is None:
        return
    set_current_request_principal(principal)

    if not tags and method == "GET" and path == "/api/health":
        return
    if len(tags) != 1:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Operação sem política de autorização.")
    tag = str(tags[0]).strip().lower()
    operation_class = classify_operation(method, path, tag)
    request.state.authorization_class = operation_class
    set_current_request_authorization(tag, operation_class, path)

    if tag in PUBLIC_TAGS:
        return
    if tag == "public-assets":
        if path.startswith("/api/public/assets/") and path.endswith("/file"):
            return
        if principal.role.strip().lower() not in {"owner", "admin"}:
            raise HTTPException(status_code=403, detail="Acesso ao registo de assets reservado ao proprietário.")
        return
    if tag == "users" and (
        (method == "GET" and path.rstrip("/") == "/api/users/me")
        or (method == "POST" and path.rstrip("/") == "/api/users/logout")
    ):
        return
    if tag in OWNER_ONLY_TAGS:
        if principal.role.strip().lower() not in {"owner", "admin"}:
            raise HTTPException(status_code=403, detail="Operação reservada ao proprietário.")
        return
    if tag not in PROJECT_TAGS and tag not in FAMILY_TAGS:
        raise HTTPException(status_code=403, detail="Operação sem política explícita; acesso recusado.")

    role = principal.role.strip().lower()
    if role not in FAMILY_ROLES:
        raise HTTPException(status_code=403, detail="Papel familiar sem permissões para esta operação.")
    if tag == "saga-loader" and method in PROJECT_READ_METHODS and path.rstrip("/") == "/api/saga-loader" and role not in {"owner", "admin"}:
        raise HTTPException(status_code=403, detail="A listagem global de sagas é reservada ao proprietário.")

    if operation_class == "publication" and tag in OWNER_ACTION_TAGS and role not in {"owner", "admin"}:
        raise HTTPException(status_code=403, detail="Publicação externa reservada ao proprietário.")

    if tag in PROJECT_TAGS:
        # Project creation and project listing are the only project-tag operations
        # that intentionally have no existing project scope.
        if tag == "projects" and method == "POST" and path.rstrip("/") == "/api/projects":
            return
        if tag == "projects" and method in PROJECT_READ_METHODS and path.rstrip("/") == "/api/projects":
            return
        project_id = await _resolve_project_id(request)
        if not project_id:
            # A global listing is not a project-scoped read. It is owner-only.
            if method in PROJECT_READ_METHODS and role in {"owner", "admin"}:
                return
            raise HTTPException(status_code=400, detail="project_id obrigatório para esta operação.")
        assert_project_access(project_id, principal)
