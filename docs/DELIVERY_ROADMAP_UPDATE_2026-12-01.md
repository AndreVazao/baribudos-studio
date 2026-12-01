# Baribudos — Atualização operacional 1 de dezembro de 2026

Este registo suplementar atualiza o plano mestre sem substituir o roadmap original. Evidência observada nas PRs e runs de CI em 1/12/2026.

## Validação de CI e branches

### Studio PR #101 — asset registry atómico e concorrente
- Branch: `fix/studio-asset-registry-atomic-lock-2026-11-30`
- Head: `3e72a2e1c0d037cc5d8e3fc6d5dc4649a152a157`
- Run `46476287324`: frontend build success; backend validation success; Tauri Windows success.
- Windows executou explicitamente o step `Test asset registry atomic writes and Windows process lock`, sucesso.
- O backend test step e a pipeline de validação FFmpeg terminaram success; Distribution Hub V6 smoke run `46476287160` success; production story validation run `46476287177` success.
- Artifact `baribudos-story-production-validation` foi gerado, mas não equivale a uma história editorial real aprovada. Validação sintética: fixture_rows=5, canonical stories distintas=false, approvals=0, guide/compilation não gerados, miniseries_count=0 e season_created=false.
- Draft; sem merge.

### Studio PR #100 — política de media externa
- Head `b961075fe09aa48c6fbdddad1b95540e2fadc551`; CI Studio run `46475567565` success.
- Frontend, backend e Tauri Windows confirmados verdes; PR continua Draft.
- Dependência da PR #98, sem merge.

### Website PR #56 — captura PayPal/Stripe e recuperação
- Head atual `33d2a950ea431fea954a05d2bd7daeb19e80a362`.
- Run anterior `46476173406` verde em migrations/schema, PostgreSQL, grants/RLS, typecheck, unit, integração e build no SHA anterior `218ea6f964d5b5031f1dff562015805954d38f6b`.
- Recovery Stripe refatorado para helper testável e testes comportamentais mockados.
- A primeira CI da mudança falhou no TypeScript: tipo do helper não preservava o checkout com `items` e nullable flow. Corrigimos declaration para ser generic, preservando o tipo inferido do Prisma checkout.
- Head novo `33d2a950ea431fea954a05d2bd7daeb19e80a362`: Vercel Preview Comments success; CI principal ainda não foi observado. Não declarar verde até run completa. (CI anterior no head `2a619256026a0d693244751c6daac7cce5599b34` falhou no typecheck e testes/build foram skipped.)
- Draft; sem merge, Sandbox, pagamentos ou alterações em produção.

### PR #98 — storage privado
- Head atual `725829eb6e7839df5234e00b23fe30aa378de157`, incluindo atualização documental.
- CI anterior foi verde em código, mas a atualização documental mais recente não tem evidência de nova run. Não alegar CI no SHA documental exato.
- Draft; sem merge.

### Website PR #47
- Base de #56 e permanece Draft. Revalidar checks no SHA/base exato antes de qualquer integração futura.
- Baseline/migrations/RLS e payments permanecem gates de aprovação/rollout; sem alterações em produção.

## Próximas ações
1. Confirmar CI no head atual #56; se não desencadeou, descobrir trigger e solicitar run por commit novo no branch.
2. Corrigir qualquer falha typecheck/tests/build, validar recovery comportamental e adicionar integração de fulfillment/idempotência.
3. Continuar auditoria das rotas Studio e media, comparar manifesto de rotas com autorização efetiva e rever DTOs/ownership.
4. Executar avaliação visual/funcional dos Outputs media e runtime nativo; CI não substitui verificação manual.
5. Retomar produção narrativa real apenas após autenticação/RBAC, fornecedores configurados, aprovação editorial humana e artefactos reais verificáveis.
6. Website: rever webhook event dedup/reconciliation e fluxo guest, catálogo anon, preço server-owned, erros e recuperação; não executar Sandbox nem pagamentos sem autorização.
7. Manter todas as PRs Draft. Sem merges, deploys, migrações de produção, alterações de secrets, pagamentos ou Sandbox.

## Estados semânticos
CI verde significa apenas os checks executados no SHA. Não significa produto pronto, validação editorial, revisão independente ou autorização operacional.
