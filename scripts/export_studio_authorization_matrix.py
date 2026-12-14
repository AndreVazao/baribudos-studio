"""Export a complete per-method FastAPI authorization matrix for CI evidence."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from fastapi.routing import APIRoute

from studio_core.api.main import app
from studio_core.services.operation_authorization import (
    FAMILY_TAGS,
    OWNER_ACTION_TAGS,
    OWNER_ONLY_TAGS,
    PROJECT_TAGS,
    PUBLIC_TAGS,
    classify_operation,
)


def classify_policy(method: str, path: str, tag: str, operation: str) -> dict[str, str]:
    if tag == "health" or (tag == "public-assets" and path.endswith("/file")):
        return {"policy_family": "explicit-public", "minimum_role": "anonymous", "resource_scope": "none"}
    if tag == "public-assets" or tag in OWNER_ONLY_TAGS:
        return {"policy_family": "administration", "minimum_role": "owner|admin", "resource_scope": "global"}
    if tag in PROJECT_TAGS:
        if tag == "projects" and path.rstrip("/") == "/api/projects":
            if method == "POST":
                return {"policy_family": "project-create", "minimum_role": "editor|creator|owner|admin", "resource_scope": "new-project"}
            if method == "GET":
                return {"policy_family": "project-list", "minimum_role": "editor|creator|owner|admin", "resource_scope": "server-filtered-list"}
        if operation == "publication" and tag in OWNER_ACTION_TAGS:
            return {"policy_family": "publication", "minimum_role": "owner|admin", "resource_scope": "project"}
        return {"policy_family": operation, "minimum_role": "owner|admin|editor|creator", "resource_scope": "server-verified-project"}
    if tag in FAMILY_TAGS:
        if tag == "saga-loader" and path.rstrip("/") == "/api/saga-loader":
            return {"policy_family": "read", "minimum_role": "owner|admin", "resource_scope": "global-list"}
        return {"policy_family": operation, "minimum_role": "owner|admin|editor|creator", "resource_scope": "server-verified-ip-membership"}
    raise RuntimeError(f"Unclassified route: {method} {path} [{tag}]")


def build_matrix() -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for route in app.routes:
        if not isinstance(route, APIRoute) or not route.path.startswith("/api/"):
            continue
        tags = list(route.tags or [])
        if not tags and route.path == "/api/health":
            tags = ["health"]
        if len(tags) != 1:
            raise RuntimeError(f"Expected exactly one policy tag: {route.path} -> {tags!r}")
        tag = str(tags[0]).strip().lower()
        for method in sorted(route.methods or []):
            if method in {"OPTIONS", "HEAD"} and method == "OPTIONS":
                continue
            operation = classify_operation(method, route.path, tag)
            policy = classify_policy(method, route.path, tag, operation)
            rows.append({
                "method": method,
                "path": route.path,
                "tag": tag,
                "operation_class": operation,
                **policy,
            })
    return sorted(rows, key=lambda row: (row["path"], row["method"]))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json-output", required=True)
    parser.add_argument("--markdown-output", required=True)
    args = parser.parse_args()
    rows = build_matrix()
    Path(args.json_output).write_text(json.dumps(rows, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    lines = [
        "# Live Studio API authorization matrix",
        "",
        f"Registered API operations: **{len(rows)}** (one row per HTTP method/path).",
        "",
        "| Method | Path | Tag | Class | Policy family | Minimum role | Resource scope |",
        "|---|---|---|---|---|---|---|",
    ]
    for row in rows:
        path = row["path"].replace("|", "\\|")
        lines.append(
            f"| {row['method']} | {path} | {row['tag']} | {row['operation_class']} | "
            f"{row['policy_family']} | {row['minimum_role']} | {row['resource_scope']} |"
        )
    Path(args.markdown_output).write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
