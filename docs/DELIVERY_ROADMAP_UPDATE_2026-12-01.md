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


## Correção de estado — 4 de dezembro de 2026

Esta secção prevalece sobre os SHAs e estados temporais anteriores deste documento.

### Heads e CI confirmados nesta revisão

- Studio PR #98: head `0e27b58a7035b529758bc8945cd9fa876f58963e`; Studio CI run `46763843672` success; Story Production Cloud Validation run `46763843664` success; Distribution Hub V6 Smoke run `46763843701` success.
- Studio PR #100: head `b961075fe09aa48c6fbdddad1b95540e2fadc551`; CI run `46475567565` success no seu head, mas anterior à atualização da base #98.
- Studio PR #101: head `3e72a2e1c0d037cc5d8e3fc6d5dc4649a152a157`; CI run `46476287324` success no seu head, incluindo Windows process lock, mas anterior à atualização da base #98.
- Website PR #56: head `7a6e52204f5f6364ab562dcac99817937730e82a`; Website CI run `46763943427` success; Repository Visibility Only run `46763943385` success.

### Divergência das branches Studio

- PR #100 aponta para a branch de #98 como base. O compare registado na descrição da PR indica 16 commits ahead e 7 behind; a CI verde de #100 não valida a combinação com o head atual #98.
- PR #101 aponta para a branch de #98 como base. O compare registado na descrição indica 13 commits ahead e 7 behind; a CI verde de #101 não valida a combinação com o head atual #98.
- Ambas continuam Draft e não integradas. É obrigatório reconciliar cada ramo sem perder os seus ficheiros, testes ou passos de CI e executar novamente CI completa no head combinado. Não fazer force-push.

### Auditoria adicional de autorização/media

Revisão de código em #98 confirmou:
- O principal autenticado é resolvido por Bearer contra sessão server-side; o user é relido de `data/users.json` e só autentica se `is_active is True`.
- A rota de media do projeto depende de autorização de projeto e a autorização limita editor/creator a projetos cujo `created_by` corresponde ao user autenticado; owner/admin têm acesso global.
- A rota de assets verifica acesso ao projeto e, quando aplicável, à IP; DTOs filtram caminhos físicos.
- A rota pública de ficheiro exige estado `published`, valida extensão e resolve o caminho dentro do storage root.
- A rota de media do projeto limita os caminhos aos campos reconhecidos no documento do projeto, rejeita traversal/extensões não permitidas e responde com `private, no-store` e `nosniff`.

Limitações encontradas nesta revisão:
- Os testes de media confirmam isolamento básico, mas ainda falta uma matriz explícita de integração para symlinks em cada rota de download (projeto, asset privado e asset público), incluindo symlink criado após o registo do asset.
- A recolha recursiva de caminhos do projeto aceita qualquer campo reconhecido em qualquer subdocumento; deve ser avaliado se a allowlist deve ser restringida a secções de output/media com schema explícito.
- As rotas de manifestos públicos por projeto/contexto/IP são deliberadamente públicas; confirmar que os serviços subjacentes filtram sempre por `published` e não expõem assets draft/archived.
- A revisão é estática e parcial; não constitui auditoria independente nem validação visual/nativa.

### Website Stripe — limite de evidência

- O webhook valida assinatura Stripe antes de processar o evento, verifica provider/mode/metadata e só faz fulfillment quando `payment_status === paid` e montante/moeda correspondem.
- A recuperação de referência órfã tem testes comportamentais mockados para estado, valor, moeda, metadata, corrida e idempotência.
- Os testes atuais não exercitam o handler HTTP completo com Stripe SDK, assinatura, eventos duplicados, transação Prisma e concessão de biblioteca. Criar testes handler-level antes de considerar o fluxo pronto.
- A função de fulfillment faz transição condicional PENDING → PAID e concede biblioteca na mesma transação; rever explicitamente retries/eventos concorrentes e casos de checkout guest/capability no contexto Stripe.

### Próximas ações prioritárias

1. Reconciliar #100 e #101 individualmente com o head #98 atual, preservando todos os ficheiros e workflows; CI Linux/Windows completa em cada head combinado.
2. Criar testes handler-level do webhook Stripe, cobrindo assinatura inválida/válida, metadata/mode, tipos de evento, estado não pago, amount/currency mismatch, corrida de providerRef, duplicados, falha transacional e idempotência de fulfillment.
3. Acrescentar testes de symlink/traversal para downloads de projeto, assets privados e assets publicados; verificar a filtragem de status nos serviços dos manifestos públicos.
4. Validar outputs e fluxos nativos com artefactos reais, não apenas smoke tests sintéticos.
5. Manter todas as PRs Draft até gates técnicos, funcionais e editoriais fechados.

### Restrições operacionais mantidas

Sem merge, deploy, migrações de produção, alterações de secrets, pagamentos reais ou Sandbox. CI verde é evidência apenas dos checks executados no SHA indicado; não equivale a produto pronto nem a autorização operacional.


## Correção de estado — 4 de dezembro de 2026, revisão das 16:35 UTC

Esta secção prevalece sobre todos os SHAs e estados temporais anteriores deste documento.

### Studio PR #98 — storage privado e media delivery
- Branch: `security/studio-private-storage-serving-2026-11-26`.
- Head confirmado: `8cc6696eef9bda4279723521f6240feb6f43036d`.
- Studio CI run `47286636581`: **success** nos três jobs — backend validation, frontend build e Tauri Windows check.
- Story Production Cloud Validation run `47286636533`: **success**.
- Distribution Hub V6 Smoke run `47286636757`: **success**.
- Foram acrescentados três testes de integração contra symlink escape nas rotas de download de media do projeto, asset privado e asset público publicado. Os testes confirmam 404 e ausência de bytes secretos; fazem skip apenas quando o sistema operativo não suporta criação de symlinks.
- PR permanece Draft e não integrada. Os testes cobrem symlinks presentes no momento do pedido; não provam, por si só, resistência a TOCTOU com troca de symlink entre validação e abertura do ficheiro.

### Website PR #56 — Stripe/PayPal
- Head confirmado após correção: `fa8449c9676c36bfee090c2c19abc8d986e3e233`.
- A CI anterior no head `5541da3a4e2253929cd3ef96e910db7788f14788`, run `47286829025`, falhou em três testes unitários. Typecheck, migration ledger/schema e Supabase grants/RLS passaram; PostgreSQL integration e build foram skipped por falha na etapa unit.
- Causa: testes estáticos continuavam a procurar a lógica interna na rota HTTP Stripe depois de esta ter sido extraída para `src/lib/stripe-webhook-handler.mjs`. Os três testes não identificavam uma falha funcional do handler; estavam acoplados à localização antiga da implementação.
- Correção aplicada em dois commits:
  - `32c26a78f00d623105e51947d8d920275f37af12`: adapta os testes de erro para validar o wrapper e o handler delegado.
  - `fa8449c9676c36bfee090c2c19abc8d986e3e233`: adapta a verificação de recovery para inspecionar o handler que contém efetivamente a lógica.
- No SHA `fa8449c...`, a Vercel Preview Comments passou; a validação principal `47377463689` estava **in_progress** às 16:35 UTC. Não declarar CI verde até conclusão de migrations/schema, RLS/grants, typecheck, unit, PostgreSQL integration e build no SHA exato.
- A PR continua Draft; sem Sandbox capture, pagamentos reais, deploy ou alterações de produção.

### Divergência atual das branches Studio
Comparação recalculada contra o head #98 `8cc6696...`:
- PR #100: 16 commits ahead / 9 behind; merge-base `49db9c7f927c97eba6188a275c29da743aec53b8`. Alterações relevantes: workflow Studio CI, política `safeExternalMediaUrl`, OutputsPanel e testes de media.
- PR #101: 13 commits ahead / 9 behind; mesmo merge-base. Alterações relevantes: workflow Studio CI, asset registry atómico e testes concorrentes.
- As CI verdes anteriores de #100 e #101 não validam a combinação atual com #98. Ambas permanecem Draft. Reconciliar cada branch separadamente, sem force-push, preservando workflows e testes e exigindo CI completa no novo head.

### Prioridades técnicas em aberto
1. Confirmar a conclusão da CI #56 no SHA `fa8449c...`; corrigir qualquer falha funcional que surja, sem enfraquecer os testes.
2. Reconciliar #100 e #101 separadamente com #98 e validar CI Linux/Windows no head combinado.
3. Prosseguir auditoria de TOCTOU, schema explícito dos campos de media e filtragem published/draft/archived nos manifestos públicos do Studio.
4. Adicionar testes de integração Stripe para eventos duplicados, retries, concorrência real de fulfillment e concessão de biblioteca, incluindo checkout guest/capability.
5. Validar o pipeline Studio com uma história editorial real — texto, ilustração, voz, EPUB, audiobook e vídeo — com aprovação humana e artefactos verificáveis. Smoke sintético não é prova de produção editorial.

### Restrições
Todas as PRs continuam Draft. Sem merge, deploy, migrações de produção, alterações de secrets, pagamentos reais ou Sandbox. CI verde representa apenas os checks executados no SHA indicado; não equivale a produto pronto nem a autorização operacional.


## Atualização de validação — 4 de dezembro de 2026, após conclusão das CI

Esta atualização prevalece sobre estados "in progress" registados acima.

### Resultados confirmados
- **Studio PR #98, SHA documental `fc63bea91e611a6c5f811e141c93ecf93877a4b4`:** run `47377599833` concluído com sucesso nos três jobs: backend-validate, frontend-build e tauri-windows-check. O backend executou também a validação FFmpeg/video pipeline e gerou os manifestos/inventários de autorização.
- **Website PR #56, SHA `fa8449c9676c36bfee090c2c19abc8d986e3e233`:** run `47377463689` concluído com sucesso. Passaram secret hygiene, Prisma generate, migrações em PostgreSQL isolado, ledger, schema, Supabase roles/RLS/grants, TypeScript, unit tests, PostgreSQL integration tests e build.
- A correção dos três testes acoplados à antiga localização da lógica Stripe está, portanto, validada por uma CI completa no novo head. Isto não substitui testes com Stripe real nem valida pagamentos reais.
- A documentação foi atualizada depois da adição dos testes de symlink e da correção dos testes Stripe. A CI do Studio foi executada no commit documental exato.

### Divergência recalculada após atualização documental
Base #98: `fc63bea91e611a6c5f811e141c93ecf93877a4b4`; merge-base comum: `49db9c7f927c97eba6188a275c29da743aec53b8`.
- **PR #100:** 16 commits exclusivos na branch e 10 commits da base ainda não incorporados. Alterações exclusivas identificadas: workflow CI, package scripts, OutputsPanel, utilitário de política URL e testes. O compare API reporta branches divergentes; a PR não está pronta para merge.
- **PR #101:** 13 commits exclusivos e 10 commits da base ainda não incorporados. Alterações exclusivas identificadas: workflow CI, serviço asset registry e testes de concorrência/atomicidade. Também divergente e não pronta para merge.
- Os dois trabalhos tocam `.github/workflows/studio-ci.yml`; isto exige reconciliação explícita para preservar os passos de ambas as branches. Não foi feita integração automática nem force-push.
- As PRs #100 e #101 continuam Draft. A indicação `mergeable=false` devolvida pelo GitHub reforça que não se deve tentar merge; é necessário reconciliar e voltar a validar.

### Próximo ciclo
1. Preparar branchs de integração independentes a partir do head #98 atual e reaplicar os commits funcionais de #100 e #101 com revisão de conflitos, sem sobrescrever o workflow.
2. Em #100, validar URLs externas, comportamento fallback privado, OutputsPanel e política de domínios; executar CI completa e validação visual.
3. Em #101, validar lock POSIX/Windows, atomic replace, crash safety e concorrência multiprocesso; executar CI completa em Linux e Windows.
4. Retomar auditoria do storage (TOCTOU, schema de media e manifestos) e testes de ponta a ponta editorial/comercial.
5. Manter as PRs Draft até gates técnicos, funcionais, de segurança e editoriais; sem merge/deploy/produção/migrações/pagamentos reais sem autorização expressa.


## Atualização de auditoria — 4 de dezembro de 2026, após CI #102/#103

### Resultados finais confirmados
- **Studio PR #102**, head `1317d74e9ca8d44bbbc9daafcec4f06df27cde3c`: frontend-build, backend-validate e tauri-windows-check concluídos com sucesso. A execução frontend inclui `test:auth`, `test:media` e build.
- **Studio PR #103**, head `deb5bae99cea99be6dee1c4c18994b4d381d109a`: frontend-build, backend-validate, tauri-windows-check, Distribution Hub V6 Smoke e EPUB/audiobook/mini-series/five-story bundle concluídos com sucesso.
- #102 e #103 permanecem Draft, não integradas. `mergeable=true` é apenas a indicação de ausência de conflito de merge pelo GitHub, não aprovação de segurança ou autorização para integrar.
- #103 contém a correção fail-closed do asset registry: JSON inválido, estrutura inválida e falhas de leitura já não são convertidos em lista vazia. Testes verificam que uma mutação perante conteúdo corrompido preserva os bytes originais.

### Auditoria aprofundada do storage — novos achados
1. **TOCTOU confirmado como risco residual:** as rotas privadas e públicas resolvem/canonicalizam o caminho e verificam `is_file()`, mas devolvem um `FileResponse(path)` que abre o caminho posteriormente. A validação e a abertura não são uma operação atómica. Uma troca de symlink entre esses momentos pode invalidar a garantia da validação anterior. Os testes atuais cobrem symlink já presente, não a troca concorrente entre validação e abertura.
2. **Autorização de media de projeto demasiado abrangente:** `_project_media_paths()` percorre recursivamente todo o documento e aceita qualquer string sob chaves genéricas como `file_path`, `storage_path`, `cover_image`, `illustration_path`, `thumbnail_path` ou `preview_path`, em qualquer profundidade. Isto pode transformar campos não destinados a serving numa autorização implícita de media. O modelo `Project` confirma campos top-level `cover_image` e `illustration_path`, além de `story` e `outputs` dinâmicos; não há ainda schema fechado que justifique aceitar qualquer ocorrência recursiva.
3. **Manifestos públicos:** os builders do asset registry aplicam filtros `status=published` nas consultas para IP, contexto e projeto; o endpoint raw também filtra published. O sanitizer remove caminhos físicos e só constrói URL pública para status published. Manter testes que provem estas propriedades no nível HTTP, não apenas unitário.
4. **Media externa:** #102 valida a política no cliente e só permite HTTPS/hosts aprovados pelo helper; isto não constitui uma barreira de segurança server-side nem proteção geral contra SSRF/DNS rebinding para futuros fetches efetuados pelo backend.

### Ações obrigatórias antes de fechar segurança
- Substituir serving por caminho por abertura segura de ficheiro e streaming a partir do handle já aberto; no POSIX, percorrer diretórios relativamente a um descritor de root com `O_DIRECTORY`/`O_NOFOLLOW` quando suportados e abrir o ficheiro final com `O_NOFOLLOW`. Definir implementação e testes Windows equivalentes, sem alegar garantia cross-platform antes de os validar.
- Criar testes determinísticos de corrida: trocar symlink depois da validação mas antes da leitura e provar que bytes fora do storage root nunca são enviados.
- Trocar a recolha recursiva por extratores de caminhos explícitos, versionados e testados para os campos reais do modelo de projeto e outputs suportados. Campos desconhecidos não concedem acesso.
- Adicionar testes HTTP dos manifestos com assets draft, archived e published, incluindo nested output manifests.
- Não alterar nem integrar automaticamente #98/#102/#103 enquanto estas alterações não forem implementadas e validadas.

### Próximo ciclo de trabalho
1. Criar uma branch de hardening de serving seguro baseada no head mais recente da #98 e manter o contrato HTTP existente.
2. Implementar open-handle streaming com testes de corrida em Linux e Windows.
3. Fechar schema explícito de media e validar compatibilidade com os formatos de output existentes.
4. Validar manifestos públicos por HTTP e garantir exclusão de draft/archived.
5. Reexecutar CI completa Studio, Story Production, Distribution Hub e Tauri Windows no SHA final.
