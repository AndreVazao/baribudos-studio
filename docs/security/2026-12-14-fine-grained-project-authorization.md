# Fine-grained authorization matrix — issue #26 / #43

**Baseline:** Studio main `2a970a3cfd04d70c6fd7a5e72a8cef34b56934dc`.
**Policy source:** `studio_core/services/operation_authorization.py`.
**Trust model:** family-only local Studio; no organization, tenant, invitation or public signup model is introduced.

## Minimum family roles

| Role | Minimum capability |
|---|---|
| owner | André; full Studio administration, all projects, local engines, credentials, approvals and external publication |
| admin | compatibility role for existing installations; treated as owner until a deliberate account migration removes it |
| editor | read/write and prepare production only on projects created by that same server-authenticated account |
| creator | read/write and prepare production only on projects created by that same server-authenticated account |
| viewer / unknown / missing | deny; no project or operational capability |

The server obtains identity and role from the live server-side session and persisted active user record. Request fields such as `user_id`, `user_name`, `user_role`, `owner_id` and client-supplied membership never grant authority.

## Operation classification

The runtime classifier labels every matched API operation as one of: `read`, `write`, `production`, `publication`, or `administration`. A route must have exactly one registered FastAPI tag and that tag must be present in one of the explicit policy sets. Untagged, multiply-tagged and unknown-tag operations fail closed.

| Route family/tag | Class and minimum capability | Project scope |
|---|---|---|
| health, public-assets | explicit anonymous exception only; public asset handler must independently prove published registry state | none |
| projects | list filtered by server identity; create editor/creator; project mutations require project scope | server-resolved project creator |
| age-badges, audio-cast, audio-cast-preview, audiobooks, project-media, covers, ebooks, editorial-engine, editorial-media, editorial-production, factory, final-media, illustration-assets, illustration-generation, illustration-pipeline, illustration-provider, illustrations, jobs, product-credits, production-pipeline, project-commercial, project-integrity, publication-package, publish-readiness, publishing, story-approvals, story-layout, story-source, story-translation, videos, voice-library, voice-preview, voice-profiles, website-publisher | read/write/production; editor or creator on own project; external publication owner-only | required except explicitly owner-only global listing |
| db-control, deploy-control, diagnostics, local-ai, local-audio, local-audio-engine-manager, local-engine-manager, pairing, secret-control, settings, system-smoke, system-smoke-v1, updater, users, website-admin, website-bundles-reconcile, website-visual-sets-reconcile, website-control, branding-pack, marketplace-visuals, persistent-memory, storefront, website-bundles, website-visual-sets, saga-visual-sets, sagas | administration; owner/admin only | none; global local capability |
| branding-pack, commerce-groups, ip-branding, ip-canons, ip-characters, ip-creator, ip-metadata, ip-palette, marketplace-visuals, persistent-memory, saga-loader, saga-runtime, saga-visual-sets, sagas, sponsors, sponsorship-scopes, storefront, website-bundles, website-contract, website-visual-sets, v1-readiness | family capability; server-side resource-specific handler checks remain mandatory | IP/project/group resource authorization must be verified by its owning service |

## Project possession rule

For project-scoped routes the authorization dependency resolves `project_id` from matched path parameters, query parameters or JSON/form payload and loads the project from server storage. Only owner/admin or the account whose persisted `created_by` equals the authenticated session user ID is admitted. Missing project scope is rejected (400), unknown projects are 404, and foreign projects are 403. The dependency never trusts client identity or role claims.

## Deliberate residuals / not closed by this slice

- IP ownership/membership uses separate IP resource rules; this policy does not infer project ownership from an IP slug.
- Website bundle/group and sponsor/scope resource ownership still requires resource-specific checks in their service handlers; this central matrix does not fabricate a project ID for those resources.
- Branding previews, marketplace visuals, persistent memory, storefront, website bundles and website visual sets are owner-only until dedicated resource-scoped family workflows are proven.
- IP and saga operations rely on dedicated server-side IP ownership/membership checks. The unscoped saga-loader list is owner-only; saga visual-set and saga catalog routes are owner-only because their current list handlers return global data.
- Existing route-level dependencies remain in force; this dependency is an additional outer guard, not a replacement for approval/readiness checks.
- Route inventories generated by CI remain necessary to compare all live method/path/tag entries against the policy sets. Any newly added unknown tag is denied.

## Separate issue #26 work remaining

1. login rate limiting and minimum PIN policy;
2. session revocation and complete session lifecycle hardening;
3. IPC boundaries and local engine isolation;
4. Windows ACLs and filesystem permission verification.

## Safety boundary

This change does not authorize real data, real story providers, live visual generation with canon fidelity, André's audiobook voice, or real website publication. Those remain unproven and require André's configuration and explicit decisions. No real family data, secrets, paid providers, website instance or production publication is touched.
