# Baribudos — Plano Mestre de Entrega do Studio e Website

**Versão:** 1.0  
**Data de referência:** 25 de novembro de 2026  
**Estado:** plano de execução vivo; atualizar em cada PR relevante  
**Âmbito:** `AndreVazao/baribudos-studio` e `AndreVazao/baribudos-studio-website`

Este documento é o plano de trabalho de referência para levar o Baribudos Studio e o Baribudos Website a um estado operacional, seguro, editorialmente correto e comercialmente utilizável. Deve permanecer versionado no repositório, ser atualizado através de PRs pequenos e ser revisto antes de cada ciclo de trabalho.

Não confundir código integrado com funcionalidade operacional: uma rota protegida não prova que o cliente usa corretamente sessões; um build READY não prova que a loja pública funciona; um pipeline de produção validado por smoke tests não prova que existe geração real por fornecedores; uma referência de ficheiro não prova que o binário está armazenado e acessível.

---

## 1. Objetivo final e definição de pronto

### 1.1 Studio

O Studio só será considerado pronto quando:

- autenticação segura, sessão opaca, expiração, revogação e recuperação estejam completas;
- PINs estejam armazenados apenas como hashes fortes e as credenciais legadas conhecidas tenham sido tratadas;
- o primeiro owner seja criado por bootstrap único e controlado, sem credenciais previsíveis;
- todas as rotas privadas tenham autorização server-side baseada no utilizador persistido, com matriz de papéis explícita;
- o frontend use Bearer tokens de forma consistente, restaure sessão com `/users/me`, faça logout e trate 401/403/503;
- operações editoriais, produção, publicação, distribuição, assets e controlos administrativos tenham permissões e auditoria adequadas;
- a geração narrativa e audiovisual real esteja ligada a fornecedores configurados, com estados honestos, retries, limites, custos e rastreabilidade;
- os cânones editoriais sejam aplicados no backend e na interface;
- os artefactos produzidos sejam reais, verificáveis, armazenados e recuperáveis;
- CI, testes negativos, segurança, build e validação de produção estejam verdes no commit exato candidato a merge.

### 1.2 Website

O Website só será considerado pronto quando:

- catálogo público, páginas de produto, variantes e assets sejam consistentes e navegáveis anonimamente;
- checkout, criação de encomenda, pagamento, captura, webhooks e reconciliação sejam idempotentes e seguros;
- nenhuma confirmação de pagamento seja inferida do frontend ou de dados não verificados no servidor;
- a integração PayPal esteja validada em Sandbox, incluindo falhas, duplicados, timeouts e estados desconhecidos;
- a gestão de publicação e disponibilidade esteja sincronizada com o Studio sem expor dados administrativos;
- políticas RLS, grants, constraints e migrações estejam documentados, testados e aplicados apenas por processo aprovado;
- emails, recibos, estados de encomenda, cancelamentos e reembolsos tenham comportamento definido e testado;
- experiência mobile, acessibilidade, SEO, desempenho, observabilidade e tratamento de erros estejam verificados;
- CI, Preview e smoke tests de fluxos públicos e comerciais estejam verdes.

### 1.3 Critério transversal

Não declarar o projeto concluído enquanto houver P0 aberto, fluxo crítico sem teste de ponta a ponta, dependência externa sem validação, estado comercial ambíguo ou discrepância entre o que a interface promete e o que o backend efetivamente executa.

---

## 2. Regras de execução e controlo de risco

1. Trabalhar em branches dedicadas, com PRs pequenos e focados.
2. Cada PR deve indicar objetivo, risco, ficheiros afetados, testes, limitações e dependências.
3. Não integrar PR com CI pendente ou vermelho.
4. Não fazer merge, deploy, migração de produção, alteração de secrets ou operação financeira sem autorização explícita.
5. Preferir validações read-only para auditorias de infraestrutura e dados.
6. Nunca imprimir, descodificar ou copiar secrets para logs, documentação, comentários ou testes.
7. Não enfraquecer autenticação para manter compatibilidade; migrar os clientes e contratos de forma explícita.
8. Separar ambientes local, CI, Preview, Sandbox e produção.
9. Cada correção de segurança deve incluir teste negativo (sem sessão, sessão expirada, papel insuficiente, utilizador inativo, recurso inexistente).
10. Nunca apresentar slideshow, animatic ou audiobook como minissérie animada produzida.
11. Atualizar este roadmap com estado real, commit/PR e evidência; não marcar tarefas como concluídas por inferência.

### Estados

- **TODO** — ainda não iniciado.
- **IN PROGRESS** — implementação em curso.
- **BLOCKED** — depende de decisão, fornecedor, infraestrutura ou credencial.
- **VERIFY** — implementação existe, falta evidência suficiente.
- **DONE** — implementação, testes e critérios de aceitação verificados.
- **ACCEPTED RISK** — risco explicitamente aceite pelo responsável, com justificação e prazo.

---

## 3. Studio — plano por fases

### ST-0 — Fundação de identidade e sessões

**Objetivo:** garantir identidade verificável no servidor.

- [x] ST-001 — armazenamento de sessões opacas, hash-only, expiração e revogação (PR #76, integrado segundo relatório de 25/11).
- [x] ST-002 — DTOs de Secret Vault com allowlist/masking e hardening de traversal (PR #78, integrado segundo relatório de 25/11).
- [ ] ST-003 — principal server-side e dependência de papéis (PR #79, Draft; CI a revalidar no stack final).
- [ ] ST-004 — inicialização SQLite concorrente e permissões de ficheiro (PR #80, Draft; integrada nas branches #84–#86; decidir integração sem duplicar commits).
- [ ] ST-005 — hashing PBKDF2-SHA256, migração de PIN legado no login e sessão no login (PR #81, Draft).
- [ ] ST-006 — bootstrap único do owner, sem owner previsível criado automaticamente (PR #82, Draft).
- [ ] ST-007 — endpoint `GET /api/users/me` com DTO seguro e revogação de sessão de conta inativa (PR #83, Draft).
- [ ] ST-008 — RBAC em gestão de utilizadores (PR #84, Draft).
- [ ] ST-009 — RBAC em operações editoriais e pipeline de produção (PR #85, Draft).
- [ ] ST-010 — RBAC em controlos administrativos, deployment, DB, vault e updater (PR #86, Draft).

**Aceitação:** testes de token inválido/expirado/revogado, user inexistente/inativo, papel insuficiente, falha do armazenamento e concorrência; segredo de bootstrap removível após uso; nenhuma rota protegida aceita identidade fornecida pelo cliente.

### ST-1 — Fecho de RBAC e superfície API

**Prioridade:** P0.

- [ ] ST-101 — inventariar todas as rotas FastAPI e classificá-las como públicas, autenticadas, editoriais, administrativas ou internas. (IN PROGRESS — auditoria confirmou rotas de produção ainda sem dependência server-side; ver registo de 25/11)
- [ ] ST-102 — proteger CRUD de projetos e operações de escrita; definir leitura por papel e isolamento por projeto quando aplicável. (IN PROGRESS — PR #87 protege list/create/update com principal server-side e ownership; falta inventário/coverage total)
- [ ] ST-103 — proteger publicação, despublicação, aprovação editorial e alterações de catálogo. (IN PROGRESS — PR #87 protege website-publisher; PR #89 cobre publishing e Distribution Hub V6; catálogo e restantes reconciliações ainda por auditar)
- [ ] ST-104 — proteger upload, substituição, eliminação, listagem privada e download de assets; validar ownership, MIME, tamanho e path. (IN PROGRESS — PR #87 exige papel autenticado owner/admin/editor nas rotas /assets; limites/MIME/ownership por objeto ainda por fechar)
- [ ] ST-105 — rever rotas de capas, vídeos, ebooks, audiobooks, vozes, previews e distribuição.
- [ ] ST-106 — proteger diagnósticos e rotas operacionais que revelem estado interno; manter apenas health/readiness estritamente públicos.
- [ ] ST-107 — aplicar autorização por objeto, não apenas por papel, onde existam projetos, assets ou encomendas pertencentes a diferentes utilizadores.
- [ ] ST-108 — acrescentar rate limiting/lockout progressivo a login e bootstrap; não permitir enumeração de utilizadores.
- [ ] ST-109 — adicionar auditoria de ações sensíveis (ator, ação, recurso, resultado, timestamp), sem tokens, PINs ou secrets.
- [ ] ST-110 — criar teste automatizado que percorra a lista de rotas e falhe perante novas rotas privadas sem política declarada.

**Aceitação:** matriz de permissões aprovada; testes 401/403/404; endpoints públicos documentados; nenhuma operação mutável ou dado sensível acessível anonimamente.

### ST-2 — Migração do frontend para sessões

**Prioridade:** P0.

- [ ] ST-201 — localizar todos os fluxos de login, estado de utilizador e chamadas API.
- [ ] ST-202 — guardar token opaco apenas em mecanismo adequado ao modelo de ameaça; nunca em URL, logs ou localStorage sem avaliação explícita.
- [ ] ST-203 — centralizar cliente HTTP e adicionar `Authorization: Bearer` às rotas privadas.
- [ ] ST-204 — restaurar sessão via `/api/users/me` ao iniciar/recarregar.
- [ ] ST-205 — tratar 401 (limpar sessão e pedir login), 403 (sem permissão) e 503 (indisponibilidade) sem loops.
- [ ] ST-206 — integrar logout e revogação no servidor.
- [ ] ST-207 — remover dependências de identidade/role vindas apenas do estado local ou payload do browser.
- [ ] ST-208 — testar navegação direta, refresh, múltiplos separadores, expiração e revogação.

**Aceitação:** todos os fluxos privados funcionam apenas com sessão válida; nenhuma UI concede permissões que o servidor não reconhece.

### ST-3 — Motor editorial e geração narrativa real

**Prioridade:** P0/P1 conforme dependências externas.

- [ ] ST-301 — separar claramente planeamento, geração textual, revisão, aprovação e produção.
- [ ] ST-302 — implementar validação server-side dos cânones editoriais e duração.
- [ ] ST-303 — uma obra = uma história canónica = uma minissérie individual.
- [ ] ST-304 — episódio individual com alvo de 5 minutos, mínimo de 4:30 e sem máximo rígido.
- [ ] ST-305 — volume com cinco livros aprovados da mesma IP/saga/idioma, cinco episódios e compilação real com durações e transições reais.
- [ ] ST-306 — sexto livro inicia novo volume.
- [ ] ST-307 — audiobook é produto separado; slideshow/animatic não é animação final.
- [ ] ST-308 — idades 4–5, 6–7 e 8–10; segurança emocional, autonomia e pensamento crítico; uma virtude principal, secundária opcional e três perguntas familiares.
- [ ] ST-309 — bloquear medo, vergonha, humilhação ou punição como resolução narrativa.
- [ ] ST-310 — consentimento explícito para vozes; proibir clonagem sem consentimento verificável.
- [ ] ST-311 — integrar fornecedores reais de texto/voz/imagem/vídeo, com credenciais por ambiente, timeouts, retries, limites e custos.
- [ ] ST-312 — mostrar estado real por etapa e impedir que mocks sejam apresentados como produção.
- [ ] ST-313 — manter BB-001 e BB-002 como drafts não aprovados até aprovação editorial formal.

**Aceitação:** geração ponta a ponta com fornecedor configurado em ambiente controlado; artefactos e durações verificáveis; falhas recuperáveis; sem simular sucesso.

### ST-4 — Assets e cadeia de produção

- [ ] ST-401 — decidir e documentar armazenamento privado/público, provider, lifecycle e retenção.
- [ ] ST-402 — eliminar referências de ficheiro sem objeto físico correspondente.
- [ ] ST-403 — upload assinado ou backend streaming, verificação de MIME/tamanho/hash e nomes não previsíveis.
- [ ] ST-404 — autorização por asset e URLs temporárias para conteúdos privados.
- [ ] ST-405 — transcodificação, thumbnails, validação de áudio/vídeo e retries.
- [ ] ST-406 — política de backup, restauração, retenção e eliminação.
- [ ] ST-407 — provar exportação e reprodução dos artefactos finais.

**Estado de referência 25/11:** auditoria anterior indicou Supabase Storage sem buckets/objetos e referências `PublicationAsset.fileUrl` sem prova de armazenamento binário próprio; issue #30 continua a exigir resolução. Confirmar novamente antes de decidir provider.

### ST-5 — Operação, qualidade e lançamento

- [ ] ST-501 — observabilidade estruturada e correlação por request/job.
- [ ] ST-502 — alertas para falhas de jobs, armazenamento, providers e sessões.
- [ ] ST-503 — backup/restore testado e runbooks de incidentes.
- [ ] ST-504 — testes de carga e limites de concorrência.
- [ ] ST-505 — hardening CORS, headers, cookies/tokens, CSP e configuração de produção.
- [ ] ST-506 — revisão de permissões de secrets e variáveis Vercel; nunca expor valores.
- [ ] ST-507 — staging/Preview E2E e checklist de release.
- [ ] ST-508 — revisão final de acessibilidade e UX.

---

## 4. Website — plano por fases

### WB-0 — Integridade de dados e catálogo

- [x] WB-001 — proteção RLS e grants de `system_metadata` (PR #51, integrado segundo relatório de 25/11).
- [x] WB-002 — unicidade de produto por variante de publicação (PR #53, integrado segundo relatório de 25/11).
- [ ] WB-003 — rever todas as tabelas, RLS, grants anon/authenticated/service role e funções SECURITY DEFINER.
- [ ] WB-004 — validar catálogo público anonimamente, sem sessão administrativa.
- [ ] WB-005 — validar variantes, disponibilidade, preço, idioma, idade, formatos e assets.
- [ ] WB-006 — garantir que dados internos, metadados, tokens e estados de fornecedor nunca são expostos ao público.

### WB-1 — Checkout e pagamentos

**Prioridade:** P0 comercial.

- [ ] WB-101 — fechar desenho de estados da encomenda e máquina de estados do pagamento.
- [ ] WB-102 — validar preço, moeda, variante, stock/disponibilidade e total exclusivamente no servidor.
- [ ] WB-103 — PayPal create order e capture server-side, com autorização e validação de ownership.
- [ ] WB-104 — idempotência por operação e proteção contra replay/duplicação.
- [ ] WB-105 — validar assinatura e origem dos webhooks; deduplicar eventos.
- [ ] WB-106 — reconciliar timeouts e resultados desconhecidos sem repetir captura cegamente.
- [ ] WB-107 — suportar falha, cancelamento, expiração, reembolso e disputa.
- [ ] WB-108 — concluir guest checkout de forma segura ou exigir conta; nunca confiar num identificador de browser.
- [ ] WB-109 — testar Sandbox com cenários positivos, negativos e concorrentes.
- [ ] WB-110 — manter produção sem transações reais até aprovação explícita e checklist de lançamento.

**Estado de referência 25/11:** PR #47 PayPal permanece Draft; não há confirmação de capturas Sandbox/produção, reconciliação de resultados desconhecidos nem conclusão do checkout legado guest. PR #26 está obsoleta/fechada sem merge. Confirmar estado antes de retomar.

### WB-2 — Publicação e sincronização com Studio

- [ ] WB-201 — definir contrato versionado Studio → Website.
- [ ] WB-202 — sincronização idempotente de produtos, variantes, assets e estados editoriais.
- [ ] WB-203 — impedir publicação de obra não aprovada ou artefacto inexistente.
- [ ] WB-204 — validar consistência entre catálogo, páginas e checkout.
- [ ] WB-205 — reconciliação periódica e fila de erros recuperáveis.
- [ ] WB-206 — garantir que despublicação/retirada não quebra encomendas existentes nem histórico.

### WB-3 — Experiência e confiança

- [ ] WB-301 — rever UX mobile e desktop de catálogo, produto, carrinho e checkout.
- [ ] WB-302 — acessibilidade WCAG, navegação por teclado e mensagens de erro.
- [ ] WB-303 — SEO, metadados, dados estruturados e indexação correta.
- [ ] WB-304 — páginas legais, privacidade, cookies, termos, entrega e reembolso.
- [ ] WB-305 — emails transacionais, recibos e notificações sem divulgar dados sensíveis.
- [ ] WB-306 — performance, imagens responsivas, caching e Core Web Vitals.

### WB-4 — Operação e lançamento

- [ ] WB-401 — monitorização de checkout, pagamentos, webhooks e erros de catálogo.
- [ ] WB-402 — backup/restore e retenção de encomendas.
- [ ] WB-403 — runbook de reconciliação manual e incidentes de pagamento.
- [ ] WB-404 — teste E2E anónimo do catálogo até checkout Sandbox.
- [ ] WB-405 — checklist de lançamento e aprovação explícita antes de ativar pagamentos reais.

---

## 5. Bloqueios e riscos conhecidos a revalidar

| ID | Risco/bloqueio | Prioridade | Evidência/ação necessária |
|---|---|---|---|
| R-01 | Stack de autenticação/RBAC ainda em PRs Draft | P0 | Integrar em ordem segura e testar cliente |
| R-02 | Rotas privadas ainda não classificadas/protegidas | P0 | Inventário total e teste automático |
| R-03 | PIN legado previsível em contas existentes | P0 | Identificar sem expor; forçar rotação/reset controlado |
| R-04 | Frontend pode ainda não usar Bearer sessions | P0 | Migração cliente e E2E |
| R-05 | Assets binários sem storage comprovado | P1 | Decidir provider e provar upload/download |
| R-06 | Providers de geração ainda não comprovados em produção | P1 | E2E com credenciais de ambiente controlado |
| R-07 | PayPal sem ciclo Sandbox/reconciliação completo | P0 comercial | Fechar PR #47 e testes |
| R-08 | Acesso anónimo à loja ainda por validar | P0 comercial | Teste anon de catálogo e checkout |
| R-09 | Secrets Vercel não auditáveis por leitura simples | P1 | Rever nomes/flags sem descodificar valores |
| R-10 | Storage e retenção/backup indefinidos | P1 | Decisão arquitetural e runbook |

Os riscos são hipóteses de trabalho baseadas no último relatório conhecido, não afirmações de estado atual. Revalidar antes de cada decisão.

---

## 6. Sequência recomendada de execução

A sequência é orientadora e pode ser ajustada quando CI ou dependências revelarem bloqueios:

1. **Fechar autenticação base:** PRs #79–#83 e dependências SQLite/PIN/bootstrap/sessão.
2. **Fechar autorização server-side:** PRs #84–#86, seguida de inventário total de rotas e proteção de projetos/publicação/assets.
3. **Migrar frontend do Studio:** token, `/me`, Bearer wrapper, logout e testes E2E.
4. **Resolver contas legadas e segurança operacional:** rotação de PINs previsíveis, rate limiting, auditoria e hardening.
5. **Fechar o Website comercial:** catálogo anónimo, PayPal Sandbox, idempotência, webhooks e reconciliação.
6. **Fechar produção editorial real:** providers, cânones, assets, estados honestos e outputs verificáveis.
7. **Fechar sincronização e experiência:** Studio → Website, UX, acessibilidade, SEO, emails e observabilidade.
8. **Auditoria de lançamento:** threat model, regressões, backup/restore, E2E e aprovação formal.

Não iniciar uma fase dependente enquanto a anterior tiver bloqueios P0 que comprometam a segurança ou integridade dos dados.

---

## 7. Política de PR e merge

Cada PR deve conter:

- [ ] escopo pequeno e único;
- [ ] ligação aos IDs deste plano;
- [ ] testes unitários e de integração;
- [ ] testes negativos de autorização quando aplicável;
- [ ] CI verde no SHA exato;
- [ ] análise de migrações e impacto de dados;
- [ ] notas de deploy/configuração sem valores secretos;
- [ ] riscos remanescentes e plano de rollback;
- [ ] documentação atualizada.

**Ordem de merge:** respeitar dependências reais do grafo de commits. Antes de cada merge, confirmar base/head SHA, conflitos, checks obrigatórios, estado Draft/Ready e efeito de incluir commits ancestrais. Nunca fazer merge automático apenas porque `mergeable=true`.

---

## 8. Cadência e atualização do plano

- Em cada sessão: escolher uma tarefa P0/P1, confirmar estado real, implementar, testar e atualizar este documento.
- Em cada PR: atualizar checkboxes apenas com evidência do commit e checks.
- No fim de cada ciclo: registar PR, SHA, workflows, resultados e bloqueios.
- Não apagar tarefas concluídas; preservar histórico de decisões e datas.
- Quando uma tarefa for bloqueada, documentar dependência, responsável/decisão necessária e alternativa segura.
- Reavaliar prioridades após cada integração e auditoria.

### Registo de execução

| Data UTC | Repositório | PR/Commit | Trabalho/evidência | Estado |
|---|---|---|---|---|
| 2026-11-25 | Studio | PR #84 — `a315955077231afeecd075ff40d928a7418bd1db` | RBAC user management; Studio CI, Distribution Hub V6 Smoke e Story Production Cloud Validation verdes | VERIFY — Draft |
| 2026-11-25 | Studio | PR #85 — `83a3caab1b13f68b14818036e6a901f6a80dfa5f` | RBAC editorial/production; três workflows verdes | VERIFY — Draft |
| 2026-11-25 | Studio | PR #86 — `c6eaa1178d32dde6ec5e897d60e9cbd693bc6ee6` | RBAC administrativo; três workflows verdes | VERIFY — Draft |
| 2026-11-25 | Studio | PR #84–#86 | Dependência `httpx==0.27.2` adicionada aos workflows de testes; correção de concorrência SQLite propagada | DONE — CI confirmado |
| 2026-11-25 | Studio | PR #86 | Inclusão deste plano mestre no branch de trabalho | IN PROGRESS — aguarda merge |
| 2026-11-25 | Studio | PR #87 — branch `security/project-assets-publisher-rbac-2026-11-25` | Projetos: identidade/owner derivado da sessão e isolamento de edição; assets e Website Publisher protegidos por RBAC; três workflows verdes no SHA exato `23ac545ff775abaaf226eb11795b1e90b0aaaee5` | VERIFY — Draft, não integrado |
| 2026-11-25 | Studio | PR #87 — `23ac545ff775abaaf226eb11795b1e90b0aaaee5` | Projetos, assets e Website Publisher protegidos; smoke test usa principal owner server-side; três workflows concluídos com sucesso no SHA exato | VERIFY — 3/3 CI verdes; Draft, não integrado |
| 2026-11-25 | Studio | PR #88 — `f8e1a5e638b05f05d0799c344870027c9131ef67` | project-commercial e exportações EPUB/audiobook/vídeo protegidos por sessão server-side e ownership; corrigido teste legado que invocava a rota de vídeo diretamente sem principal autenticado | VERIFY — 3/3 workflows verdes no SHA exato; Draft, não integrado |
| 2026-11-25 | Studio | PR #89 — `4a051c0af6541563566ccd4afda6b2824db6f641` | Publishing e Distribution Hub V6 exigem sessão server-side, ownership por projeto e autoria da publicação derivada da sessão; listagem editorial filtrada por projetos próprios | VERIFY — 3/3 workflows verdes no SHA exato; Draft, não integrado |
| 2026-11-25 | Studio | PR #90 — `f10686887bf68683e9046be45cf5a956fd800d76` | Corrige compatibilidade com o papel `creator` existente no modelo: criadores autenticados podem aceder aos próprios projetos; continuam impedidos de aceder a projetos alheios; RBAC atualizado nos routers de projeto/comercial/exportação/publicação/distribuição | VERIFY — 3/3 workflows verdes no SHA exato; Draft, não integrado |
| 2026-11-25 | Studio | PR #87 — `5474bd83ac8df0d7c8b955e2d33da1a478b5288f` | Projetos/assets/Website Publisher; Studio CI, Distribution Hub V6 Smoke e Story Production Cloud Validation verdes no SHA exato | VERIFY — 3/3 verdes; Draft |
| 2026-11-25 | Studio | PR #88 — `f8e1a5e638b05f05d0799c344870027c9131ef67` | project-commercial e exportações EPUB/audiobook/vídeo; três workflows verdes no SHA exato | VERIFY — 3/3 verdes; Draft |
| 2026-11-25 | Studio | PR #89 — `4a051c0af6541563566ccd4afda6b2824db6f641` | Publishing e Distribution Hub; três workflows verdes no SHA exato | VERIFY — 3/3 verdes; Draft |
| 2026-11-25 | Studio | PR #90 — `03b06f5fac38958636f91b3d4f0ab3a8c273723e` | Compatibilidade do papel creator; três workflows verdes no SHA exato | VERIFY — 3/3 verdes; Draft |
| 2026-11-25 | Studio | PR #91 — `c27cafe20d6806817ef662c218b0704fb7712540` | Voice Library/Preview/Profiles protegidos por papel server-side; Audio Cast, Editorial/Final Media e Illustration Pipeline/Provider com ownership por projeto; testes negativos e dependência reutilizável | VERIFY — Studio CI, Distribution Hub V6 Smoke e Story Production Cloud Validation verdes no SHA exato; Draft, não integrado |
| 2026-11-25 | Website | PR #47 — `263b46d302d838d7621af4a4fdded1caba4cfbfc` | Website CI e Repository Visibility passaram no SHA exato; PayPal capture capability/owner binding implementados | VERIFY — Draft; provider concurrency, adapter cookie tests, migration baseline e guest legacy pendentes |

---

## 9. Condições para declarar Baribudos pronto

A declaração final exige evidência de todos os pontos:

- [ ] Studio P0 de autenticação, RBAC e frontend fechado.
- [ ] Studio geração editorial real e cadeia de assets validadas.
- [ ] Studio outputs finais verificáveis, com estados e durações verdadeiros.
- [ ] Website catálogo público anónimo validado.
- [ ] Website pagamentos Sandbox e reconciliação validados.
- [ ] Website publicação/sincronização consistente com Studio.
- [ ] RLS, grants, secrets e rotas revistos.
- [ ] CI integral verde nos commits finais.
- [ ] E2E dos fluxos críticos verdes.
- [ ] Backup/restore, observabilidade e runbooks disponíveis.
- [ ] Nenhum P0 aberto ou risco crítico sem aceitação explícita.
- [ ] Aprovação humana explícita para deploy/ativação comercial.

**Princípio final:** avançar continuamente, mas só promover para DONE aquilo que foi implementado, testado e comprovado. O objetivo não é acumular commits; é entregar dois produtos seguros, coerentes e utilizáveis na realidade.


### Atualização de execução — 25/11/2026

- PR #87 integrada na `main`: `ca74a924c1a6698e6acf8bab6b5f1cc6e918b588` (base de autenticação, bootstrap, sessão atual e RBAC base).
- PRs empilhadas #88–#91 consolidadas na PR #92, integrada na `main`: `b89b5f0e15b3b097fc4af18a9d04a62890fd0854`. A nova PR passou Studio CI, Distribution Hub V6 Smoke e Story Production Cloud Validation no SHA `671874dc9056bec6ca9940e3790381a5fffe23eb`. PRs antigas #88–#91 fechadas como substituídas pela consolidação.
- Nova fase em curso na branch `security/studio-illustration-assets-ip-jobs-rbac-2026-11-25`: proteção por sessão e ownership de projeto nas rotas Illustration Assets e Illustration Generation; jobs globais limitados a owner/admin; atualização e import de jobs verificam projeto proprietário; uploads temporários removidos em `finally`.
- Testes novos cobrem 401 anónimo, 403 viewer, acesso a projeto próprio, bloqueio de projeto alheio e listagem global owner-only. CI pendente para a nova PR.
- Auditoria identificou como próximas superfícies: legacy Illustrations upload, Covers, Jobs globais, IP canons/characters/metadata/branding e Diagnostics. As rotas IP ainda confiam em identidade/role fornecidos por query/form/payload e em comparações por nome; não considerar esta área resolvida.
- Website: PR #47 continua Draft. PR #54 adiciona política comum e testes dos cookies de captura guest, empilhada sobre #47. Não resolve baseline de migrações, concorrência distribuída PayPal, guest legacy nem revogação de sessões JWT.


### Atualização de execução — 26/11/2026

- Studio PR #93 integrada na `main`: `acf32b2053af46f2ba248c6deb8da8c7fe187dc`. Illustration Assets e Illustration Generation passaram a validar sessão, papel e ownership de projeto; jobs globais limitados a owner/admin; importações limpam ficheiros temporários em `finally`. Os três workflows passaram no SHA exato antes do merge.
- Nova branch `security/legacy-ip-covers-jobs-diagnostics-rbac-2026-11-26` em execução: rotas antigas de ilustrações, capas, jobs, diagnostics, branding pack, factory, age badges e IP Creator passam a exigir principal de sessão e autorização por projeto/IP.
- Canons, personagens, metadados, branding e paletas deixam de confiar em `user_id`, `user_name` ou `user_role` enviados pelo cliente. O acesso privado a IP usa o ID autenticado, listas de editores autorizados e papéis permitidos; comparações por nome não são usadas como prova de identidade.
- Jobs passam a exigir projeto para editor/creator e listagem global apenas para owner/admin. Criação de jobs deriva `created_by` da sessão. Diagnostics passa a owner/admin.
- Testes negativos adicionados para impersonação por query, acesso anónimo, isolamento por projeto, diagnostics e criação de IP com owner forjado. PR ainda não aberta/CI não validada; não marcar como concluído até workflows verdes no SHA exato.
- Website PR #54: primeira validação encontrou dois testes de contrato obsoletos após a extração da política de cookies para helper. Foram ajustados para testar o resultado efetivo do helper (HttpOnly, Secure, SameSite, path e expiração), sem enfraquecer as garantias. Novo SHA `6be0dda339066b8ff6e8c86bd737a122028b3dbc`; CI pendente.
- Website PR #47 continua bloqueada por concorrência distribuída PayPal, recuperação de checkout órfão, baseline de migrações e reconciliação de checkouts guest antigos. Sem pagamentos Sandbox/produção ou migrações.


### Atualização de execução — 26/11/2026 (fase seguinte)

- Nova branch empilhada sobre a PR #94: `security/studio-private-admin-surfaces-2026-11-26`.
- Protegidos endpoints de settings, memória persistente AndreOS, diagnostics/smoke, instalação e gestão dos motores locais de IA/áudio, gestão de sagas, saga loader/runtime, visual sets e pairing administrativo.
- Endpoint público de health reduzido a liveness mínima; removidos host, porta, ambiente e caminhos locais.
- `saga-loader/{id}/can-edit/{user_role}` mantém compatibilidade do URL, mas ignora o papel enviado pelo cliente e calcula a autorização a partir da sessão e da política de IP.
- Pairing: listar/criar/revogar exige owner/admin; resolução mantém-se como capability pública com código aleatório e expiração de 72 horas para permitir o emparelhamento de dispositivos.
- Public asset manifests continuam públicos apenas para assets publicados e deixam de devolver `storage_path` interno.
- Testes negativos adicionados para anónimo, viewer, role spoofing, pairing, health e exposição de caminhos privados. CI ainda não validada.
- A auditoria total continua em curso; não declarar Studio fechado até analisar os manifests automáticos de autorização, as rotas restantes e os fluxos E2E.


### Atualização de execução — 26/11/2026 (rotas de produção e comercial)

- Nova branch `security/studio-project-production-routes-rbac-2026-11-26`, empilhada sobre a fase de superfícies administrativas.
- Story Layout, Story Source, Story Translation, Editorial Engine, Editorial Production, Product Credits, Project Integrity, Publication Package, Publish Readiness, V1 Readiness e distribuição legada passam a validar sessão e ownership do projeto.
- Foram removidas verificações de autorização baseadas em `user_name`/`user_role` enviados por query. A distribuição legada usa o principal autenticado; mutações de publicação ficam limitadas a owner/admin/creator.
- Commerce Groups e Sponsors ficam sob administração; Sponsorship Scopes separa leitura autenticada, mutação owner/admin e resolução com ownership de projeto.
- Website Bundles, Website Visual Sets, Website Contract e endpoints de reconciliação exigem papel apropriado; publicar bundles/visual sets e validar todos os contratos são operações owner/admin.
- Testes negativos cobrem anónimo, viewer, tentativa de spoofing por query, projeto próprio vs projeto alheio e mutações comerciais/publicação.
- CI pendente. A auditoria continua a tratar como P0 a montagem estática integral de `/storage`, migração completa dos clientes para bearer sessions e revisão final de todas as rotas e ficheiros servidos.


### Atualização de execução — 26/11/2026 (migração do cliente para Bearer)

- Nova branch `security/studio-client-bearer-session-2026-11-26`, PR #97 em preparação sobre `main`.
- O cliente centraliza o cabeçalho `Authorization: Bearer` em GET/POST/PUT/PATCH/DELETE; respostas 401 limpam a sessão local e notificam a aplicação.
- Login valida a presença do token opaco devolvido em `session.token`; foram removidos os valores predefinidos de utilizador e PIN.
- O arranque deixa de restaurar o perfil a partir de localStorage e valida a sessão com `GET /users/me`; logout chama `POST /users/logout` e limpa o estado local mesmo quando a rede falha.
- O perfil público fica apenas em memória; o token é mantido em memória durante a execução e persistido apenas nos cofres nativos: Android Keystore/iOS Keychain via Capacitor Secure Storage 7.1.6 e cofre de credenciais do sistema via Rust keyring no Tauri. O adaptador web não persiste token. O cliente revalida sempre com `GET /users/me` antes de restaurar o perfil.
- Testes Node nativos adicionados para bearer em GET/POST, ausência de perfil em localStorage e limpeza após 401; CI executa `npm run test:auth` antes do build.
- A resolução de media ainda constrói URLs diretas `/storage/`; a separação entre assets públicos e downloads privados autenticados permanece bloqueio P0.
- Não existe deploy, alteração de produção, instalação de plugin nativo ou migração de dados nesta fase.


#### Revisão adicional do transporte e identidade no cliente

- A pesquisa do código encontrou chamadas `fetch()` diretas fora do helper central, incluindo uploads multipart de assets, ilustrações, voz e branding. Todas passaram a usar `apiFetch()`, que injeta Bearer sem definir Content-Type manualmente para FormData.
- Removidos `user_id`, `user_name` e `user_role` dos módulos de API do cliente (projetos, IP e distribuição); o servidor é agora a única fonte de identidade/autorização.
- Pesquisa estática após alteração: 19 módulos API; a única chamada direta a `fetch()` é o próprio `apiFetch()` central. Nenhum campo de identidade cliente foi encontrado nesses módulos.
- A CI foi atualizada para correr os testes de contrato Node antes do build. O primeiro run completo na versão anterior passou; a revisão adicional aguarda validação no novo SHA.


#### Armazenamento nativo de sessão — implementação adicionada

- Capacitor: dependência `@aparajita/capacitor-secure-storage@^7.1.6`, compatível com a linha Capacitor 7 existente; usa Android Keystore e iOS Keychain, com acessibilidade iOS `whenUnlockedThisDeviceOnly`.
- Tauri desktop: comandos nativos `secure_session_get/set/clear` usam a crate Rust `keyring` para o cofre de credenciais do sistema operativo (Windows Credential Manager no target desktop atual).
- O token só é restaurado após ligação à API e é validado por `/users/me`; o perfil nunca é usado como prova de autenticação.
- O cliente web não persiste tokens. O armazenamento nativo só é chamado quando a runtime é Capacitor nativa ou Tauri; falhas do cofre bloqueiam a persistência e não provocam fallback para localStorage.
- Pendente: validação real de compilação/execução Android e Windows, incluindo instalação/sync Capacitor, cargo check/build e ensaio de logout/expiração/reinício em dispositivos. Até essa evidência, a persistência nativa está implementada mas ainda não certificada.


### Atualização de execução — 26/11/2026 (contenção da exposição de storage)

- Nova branch `security/studio-private-storage-serving-2026-11-26`, PR #98 em preparação sobre `main`.
- Removida a montagem estática da raiz privada em `/storage`. O inventário FastAPI e a CI passam agora a falhar se essa rota reaparecer.
- Criado `GET /api/projects/{project_id}/media?path=...`: exige sessão e ownership do projeto, só aceita ficheiros explicitamente referenciados nos campos de caminho do próprio projeto, rejeita traversal e extensões não permitidas, e devolve `private, no-store` + `nosniff`.
- Criado `GET /api/public/assets/{asset_id}/file`: só serve registos do asset registry em estado `published`; drafts/arquivados são 404. Manifestos públicos passam a usar este endpoint.
- Respostas da API de assets deixaram de devolver caminhos `/storage`; URLs de assets não publicados ficam vazias.
- Outputs do projeto passaram a ser descarregados/visualizados via fetch autenticado com Bearer; URLs `/storage` deixaram de ser convertidas em URLs diretas.
- CORS deixou de aceitar wildcard com credenciais: origins explícitas configuráveis por `BARIBUDOS_CORS_ORIGINS`, sem cookies, com Authorization/Content-Type e métodos limitados.
- Testes adicionados para acesso anónimo, ownership, paths não referenciados, traversal, extensões, assets published vs draft e CORS.
- Pendente: migrar os previews de voz/audio, updater e restantes consumidores de media para endpoints específicos autorizados; validação CI no SHA final. Nenhum ficheiro de produção foi alterado nem movido.


#### Media privado — previews de voz e updater

- Voice Preview passa a emitir um identificador UUID opaco e `file_url` em vez de expor `file_path`; o endpoint `GET /api/voice-preview/{preview_id}/file` exige sessão e papel owner/admin/editor/creator e só resolve o ficheiro com nome derivado do UUID.
- Audio Cast e Voice Cloning carregam o preview como blob autenticado, sem URL direta para storage.
- Updater deixa de devolver `file_path`/ `storage_url`; valida o basename e a extensão do instalador, devolve `file_url` e serve-o em `GET /api/updater/files/{file_name}`, limitado a owner/admin e a extensões de instalador permitidas.
- O cliente faz fetch same-origin com Bearer e rejeita destinos externos para impedir fuga do token.
- Testes acrescentados para preview autenticado, updater admin-only, traversal, media same-origin e rejeição de encaminhamento de Bearer para outro domínio.
- Continuam por auditar todos os restantes campos/consumidores de media e validar a compatibilidade de assets publicados em todos os ecrãs; CI final ainda pendente.


#### Assets privados e aprovação de publicação

- Assets com projecto/IP têm agora `GET /api/assets/{asset_id}/file`, Bearer obrigatório e autorização por ownership do projeto ou acesso de leitura à IP; assets globais ficam owner/admin-only.
- DTOs de assets incluem `file_url` autenticada e mantêm `url` pública apenas para assets já publicados.
- Upload e registo forçam estado `draft`, ignorando qualquer tentativa do cliente de definir `published`.
- Publicação, arquivo e rollback foram limitados a owner/admin. Só o endpoint de publicação explícita pode promover um asset para `published`.
- Testes cobrem tentativa de self-publish por editor e isolamento do ficheiro privado por projeto.


#### Isolamento de amostras de voz

- Upload de amostra associa `owner_user_id` à sessão autenticada.
- Listagem de editor/creator fica limitada às próprias amostras; owner/admin mantém visão administrativa.
- Consulta individual e geração de preview verificam a titularidade da amostra; amostras legadas sem owner ficam restritas a owner/admin até reconciliação/consentimento.
- Audio Cast preview aplica a mesma verificação; respostas públicas de voz deixam de incluir caminhos físicos.
- Testes cobrem isolamento entre utilizadores e bloqueio de preview de amostra alheia.


#### Fecho de superfícies estáticas e DTOs

- O mount `/public` também deixa de seguir symlinks para fora da raiz do projeto; apenas diretório físico dentro de `APP_CONFIG.project_root` pode ser montado.
- CORS rejeita explicitamente `*` em `BARIBUDOS_CORS_ORIGINS`, além de usar `allow_credentials=False`.
- DTOs privados de assets removem `storage_path`, `file_path`, `absolute_path` e `source_path`; o manifest sanitiza os mesmos campos recursivamente.
- Upload de assets não aceita estado de publicação vindo do cliente; a promoção pública continua reservada a owner/admin.


#### Ownership transversal da API de assets

- Listagem e consulta de assets filtram/verificam acesso ao projeto e à IP; assets globais são reservados a owner/admin.
- Upload e registo exigem autorização de edição do projeto e, quando indicado, também da IP. Não basta ter acesso a um projeto para escrever assets numa IP diferente.
- Downloads privados repetem a verificação de ownership, independentemente da autorização usada na listagem.
- Testes atualizados para exigir simultaneamente acesso ao projeto e à IP quando o asset está associado a ambos.


#### Isolamento do ficheiro de preview de voz

- Cada preview cria sidecar privado com owner_user_id e timestamp; o endpoint de download exige o mesmo utilizador (ou owner/admin) e aplica TTL de 15 minutos.
- O payload deixou de devolver `speaker_wav` ou caminhos físicos da amostra usada.
- Audio Cast propaga o principal autenticado para o serviço de preview; a titularidade é verificada antes de sintetizar e antes de descarregar.


#### Certificação CI — 26/11/2026, 09:49–09:54 UTC (SHA final desta revisão)

- SHA testado: `c4ec9ae25ad5b872d143faa93d1cfcbcabd609b8`.
- `Studio CI`: frontend build + contract bearer, backend validate, Windows Tauri credential-vault check — 3 jobs concluídos com sucesso.
- `Distribution Hub V6 Smoke`: concluído com sucesso.
- `Story Production Cloud Validation`: integração EPUB + audiobook + minissérie + bundle de cinco histórias concluída com sucesso.
- As 3 falhas anteriores de testes não aparecem nesta execução do SHA acima; todos os workflows ligados ao commit estão verdes.
- PR #98 permanece Draft e **não é merge-ready**: falta validação funcional manual/visual de media em todos os ecrãs e runtime nativo, revisão de compatibilidade/legacy voice samples, e auditoria final independente de rotas/ownership. CI verde não equivale a certificação de produto.



#### Revalidação da branch após atualização documental — 27/11/2026

- SHA final: `37b416d893736ea5fd81411f8ae7bd576c1832e9`.
- Checks concluídos com sucesso: backend-validate, frontend-build, tauri-windows-check.
- Workflows adicionais também concluídos com sucesso: Distribution Hub V6 Smoke e EPUB + audiobook + mini-series + five-story bundle.
- PR #98 continua aberta e Draft. O CI está verde; a validação visual/funcional e a revisão independente de segurança continuam pendentes. Não promover a Ready for review nem integrar apenas com base no CI.


## 10. Atualização de execução — 28 de novembro de 2026

### Evidência CI confirmada

- Studio PR #98, commit `f573fef7c2e478f41a98059ab85faf86c3bb494d`: Studio CI, Distribution Hub V6 Smoke e Story Production Cloud Validation concluíram com sucesso. O estado verde é evidência de testes/build, não de produção editorial real.
- Website PR #56, commit `4c17377c203bc286d21b07392d54c0f4f0fcd1e7`: Website CI e Repository Visibility concluíram com sucesso.
- Website PR #56 recebeu novas alterações após esse SHA e os pipelines correspondentes ainda estão em execução; não declarar o head atual verde até confirmação.

### Correções adicionais Website PR #56

- CSRF same-origin guard para PayPal create-order, antes da leitura do JSON.
- Checkouts PayPal órfãos: marcar FAILED quando a criação do provider falha, com atualização condicional somente em estado PENDING sem providerRef.
- Validar URL de aprovação PayPal: HTTPS e host paypal.com ou subdomínio real; rejeitar URL inválido/não confiável.
- **Novo risco descoberto:** Stripe checkout creation também é mutável e não tinha guard same-origin. Adicionada proteção same-origin antes do JSON parsing.
- Stripe checkout: tracking do checkout local e cleanup condicional para falhas de provider; resposta Stripe malformada/incompleta devolve 502 e marca checkout como FAILED.
- Testes de regressão source-level para guard CSRF, cleanup de órfãos e validação de approval URL. Stripe tests em `tests/stripe-checkout-security.test.mjs`.

### Segurança Studio — backlog de revisão

- Continuar auditoria de media/upload; o limite de tamanho, streaming e cleanup seguro estão implementados. Próximo hardening: validação MIME por conteúdo/magic bytes e política de formatos permitidos, garantindo que ficheiros não são publicados com tipo declarado enganador.
- Revalidar DTOs e URLs entregues ao frontend para confirmar que downloads privados usam autenticação e que nenhum path de storage é exposto.

### Produção narrativa — gate permanece bloqueado

- Smokes sintéticos verdes não demonstram histórias canónicas distintas, aprovações editoriais humanas, ilustrações/audio final reais, temporada compilada ou minissérie final.
- Não declarar Studio operacional end-to-end até executar e documentar uma produção real, com aprovação editorial e artefactos verificáveis em cada etapa.

### Próximos gates

1. Confirmar CI no head mais recente da PR #56; corrigir falhas sem enfraquecer checks.
2. Revisão Stripe/PayPal: same-origin, ownership/guest capability, provider-state recovery, idempotency, concorrência, compensação e estados de falha.
3. Auditar Webhooks e fulfillment (Stripe/PayPal), se presentes, quanto a assinatura, idempotência e transições de estado.
4. Studio: validação de conteúdo de uploads e auditoria de media URLs/DTOs.
5. Criar uma produção editorial real controlada e registar outputs, aprovações, custos, retries e artefactos; não usar fixtures como prova.
6. Manter PRs Draft e sem merge enquanto gates de segurança/produção/schema e dependências não estiverem resolvidos.

**Restrições mantidas:** sem merge, deploy, migração de produção, pagamento real, sandbox de pagamento ou alteração de infraestrutura sem autorização explícita.


### Atualização incremental — hardening de uploads e Stripe

- Studio assets: introduzida validação de assinatura do conteúdo (magic bytes) contra extensão para PNG, JPEG, GIF, WEBP, AVIF, PDF, MP3, WAV, OGG, M4A, MP4, WebM e EPUB; mismatch responde 415 e elimina apenas o ficheiro criado pelo upload.
- Studio: testes para assinaturas conhecidas, extensões desconhecidas, mismatch e cleanup.
- Website: Stripe checkout creation recebeu same-origin guard antes do JSON parsing, compensação condicional para checkouts órfãos e validação de sessão Stripe antes de devolver URL.
- Website: testes em `tests/stripe-checkout-security.test.mjs`.
- CI de Studio e Website para estas alterações está em execução; não declarar checks verdes até terminar no head de cada branch.

- Website Stripe checkout: added validation of the returned hosted checkout URL; only HTTPS `checkout.stripe.com` is accepted, with regression test. Latest Website CI must validate this commit before considering the branch green.

- Studio illustration imports: manual image import now validates actual PNG/JPEG/WEBP signature before service attaches and auto-approves the frame. Invalid/mismatched content is rejected with 415 and temporary files are cleaned. Added regression helper tests.


### Atualização incremental — 28 Nov 2026 (hardening de uploads e validação)

- Identificado e corrigido erro de comparação de magic bytes: os testes e validadores agora comparam bytes binários reais, não escapes literais.
- Corrigido teste de upload mismatch que estava a receber 404 por não isolar a dependência de ownership; o cenário testa agora especificamente a rejeição 415 de conteúdo inválido.
- Voice Library: upload agora valida assinaturas WAV (RIFF/WAVE), MP3 (ID3 ou frame MPEG), M4A (ftyp), OGG (OggS) e FLAC (fLaC) antes de registar/guardar amostra; mismatch responde 415.
- Adicionados testes para rejeição de voice sample inválida e formatos permitidos.
- Studio CI e Cloud Validation no SHA atual estão pendentes/em execução. A última execução anterior falhou no teste por isolamento incompleto; correção foi aplicada e os novos checks ainda não concluíram.
- Website PR #56: revisão read-only da Stripe webhook confirmou verificação da assinatura, correspondência provider/session/checkout, modo payment, estado paid, amount/currency e fulfillment idempotente por transição condicional. Falha de pagamento só marca checkout PENDING como FAILED; não ressuscita checkout falhado. Não foram efetuados pagamentos nem testes live.
- Bloqueios continuam: prova editorial real end-to-end, visual/manual media-flow, compatibilidade nativa, reconcilição de pagamentos/produção, revisão de baseline de schema e autorização de rollout.
- Sem merge, deploy, migrações de produção, pagamentos ou sandbox.


### 28 nov 2026 — falha CI na validação de assinatura Voice Library

- Studio PR #98 SHA `b45ddb91`: CI e Story Production Cloud Validation falharam porque a rota de upload de Voice Library não chamava o validador de assinatura; o teste existente revelou que ficheiros WAV falsos eram aceites.
- Correção aplicada em `c61e4da2`: rejeita extensões não permitidas e valida a assinatura do conteúdo antes de registar o sample (HTTP 415); o teste existente confirma que `add_voice_sample` não é chamado quando o conteúdo é inválido. A CI do novo SHA está pendente.
- CI FFmpeg/Tauri e frontend permanecem bem; Smoke Distribution Hub V6 passou. Website PR #56 CI e visibility checks passaram no SHA `01a4bddf`.
- Smoke de produção narrativa continua sintético: aprovação editorial 0, bundle de 5 histórias não aprovado, guia/compilação/temporada não gerados. Não equivale a produção real.


### 28 nov 2026 — auditoria Voice Preview: falha silenciosa corrigida

- O serviço de preview ainda produzia WAV silencioso quando o motor eSpeak estava ausente, enquanto a API devolvia `ok: true`; isto podia induzir a equipa editorial em erro.
- Corrigido: ausência/falha do motor TTS local agora levanta erro explícito, não cria ficheiro silencioso nem reporta sucesso. Fallback remoto indisponível também não deve gerar um preview falso.
- Adicionados testes negativos para engine ausente e preview que não é criado. CI será usada para validar no SHA final.


### 29 nov 2026 — revalidação CI e revisão de media frontend

- Studio PR #98, head SHA `fe8b7c30bba6a5f2778e5c56e6f5e1ca408b0ec2`: `Studio CI` run 46204095356 concluído com sucesso nos 3 jobs (`frontend-build`, `tauri-windows-check`, `backend-validate`). `Story Production Cloud Validation` run 46204095311 e `Distribution Hub V6 Smoke` run 46204095312 também concluídos com sucesso. Todos confirmados no SHA exato.
- Website PR #56, head SHA `01a4bddf15ad196084bfb1886c2df9f3bb0f5ba3`: `Website CI` run 46113303515 e `Repository Visibility Only` run 46113303531 verdes. A validação PostgreSQL efémera, Prisma migration deploy/status/diff, roles/RLS/grants, typecheck, unit/integration tests e build concluíram.
- Website PR #47, SHA `5dbea06fce0675418b6cdc7ab20bba0afbb73114`: CI e visibility checks continuam verdes; permanece base da cadeia de pagamentos e Draft.
- Revisão frontend Studio confirma downloads e previews de outputs locais via endpoint project-media com Bearer; voice previews e updater usam endpoints privados dedicados. O endpoint project-media limita os paths aos campos explicitamente referenciados no JSON do projeto, canonicaliza paths e aplica allowlist.
- Follow-up de privacidade/segurança identificado: OutputsPanel ainda permite abrir diretamente URLs HTTP(S) externas guardadas nos outputs e carregar imagens remotas sem referrer-policy explícita. Avaliar origem legítima desses links e restringir/mediar por política antes da certificação visual; não usar URLs externas como substituto de media privada autenticada.
- CI verde não substitui runtime nativo Android/iOS, testes visuais de todos os media flows, revisão independente das rotas, nem produção editorial real. Cloud validation continua sintética; nenhuma aprovação editorial humana ou temporada real demonstrada.
- Restrições mantidas: PRs Draft, sem merge/deploy, produção, migrações, pagamentos ou sandbox.

### 29 nov 2026 — PR #100 concluída pela CI e follow-up de política de media

- Studio PR #100 (security/studio-remote-media-policy-2026-11-29), head SHA 6915114cde29f0e12b4ed6fb1854fcb1037bbecd: Studio CI run 46282375024 terminou com sucesso nos três jobs: backend-validate, frontend-build e tauri-windows-check.
- O frontend executou npm run test:media e passou os testes de política URL; build Vite e artefacto frontend foram produzidos. O build Tauri Windows e validação backend também passaram no mesmo run.
- A política permite apenas HTTPS externo sem credenciais, rejeita hosts locais, IPv4 privados/reservados, IPv6, esquemas não HTTP(S), e normaliza trailing-dot em hostnames antes de verificar. OutputsPanel aplica esta validação a previews e links externos; media não aprovada segue pelo endpoint autenticado de media do projeto e falha fechada se não existir autorização.
- PR #100 continua Draft e empilhada sobre PR #98; não foi integrada. O teste client-side reduz navegação/embedding acidental, mas não é uma fronteira de segurança server-side nem substitui CSP, allowlist de domínios de negócio ou validação de origem de media no backend. URLs externas permitidas ainda requerem decisão editorial/produto sobre domínios autorizados.
- A PR #98 mantém head SHA b50415e91c8834ea1e6c6a745ca3df47b8336712; a validação de CI completa previamente confirmada continua aplicável a esse commit.
- Bloqueios de produto continuam: smoke narrativo é sintético; falta gerar uma obra real e validar manualmente texto, ilustrações, vozes, EPUB, audiobook e vídeo/minissérie. Também faltam testes runtime nativos e revisão independente de segurança.
- Sem merge, deploy, migrações de produção, pagamentos ou sandbox.


### 29 nov 2026 — revalidação dos heads, cadeia PR #100 e auditoria de concorrência

- Studio PR #98 head atualizado para `fbf44b4f79a85d77b64970565b5d51e61f4e80e2`. Workflows deste SHA: Studio CI run 46287881407, Story Production Cloud Validation run 46287881377 e Distribution Hub V6 Smoke run 46287881465 — os três concluídos com sucesso. PR continua Draft/open, mergeable reportado true.
- Studio PR #100 head `6915114cde29f0e12b4ed6fb1854fcb1037bbecd`: Studio CI run 46282375024 success. O compare atual entre branch #98 e #100 reporta diverged: base (#98) ahead_by=2 e head (#100) behind_by=2, total_commits=13, merge-base b50415e91. Antes de integrar qualquer PR, reconciliar a branch #100 com os dois commits recentes de documentação da #98 e executar CI novamente no head reconciliado. Não fazer force-push.
- Website PR #56 head `01a4bddf15ad196084bfb1886c2df9f3bb0f5ba3`: Website CI run 46113303515 e Repository Visibility Only run 46113303531 success.
- Website PR #47 head `5dbea06fce0675418b6cdc7ab20bba0afbb73114`: Website CI run 45776324141 e Repository Visibility Only run 45776324143 success.
- Revisão read-only adicional do asset registry: manifests IP/context/project consultados filtram status=published, e raw-assets também filtra published; não foi observado leak de draft através destes manifestos nesta revisão. File-serving público valida status published.
- Follow-up de integridade: `asset_registry_service.py` lê o JSON registry, altera listas e grava o ficheiro inteiro sem lock nem escrita atómica. Chamadas concorrentes (register/update/publish/archive/rollback) podem intercalar e perder alterações ou deixar JSON truncado em crash. Não é exposição direta de segurança, mas risco de integridade/editorial. Abrir follow-up de serialização (lock interprocess + temp-file/atomic replace, testes concorrentes/crash) antes de carga multi-worker.
- Confirmado: todas as quatro PRs continuam abertas e Draft; nenhum merge, deploy, migration, pagamento ou sandbox foi executado.
- Gates de produto continuam bloqueados: produção narrativa real/editorial, testes manuais/visuais de media e runtime nativo, revisão independente e reconciliação/rollout de pagamentos.


### 30 nov 2026 — Asset Registry atomicity follow-up PR #101

- Criada PR #101 Draft: https://github.com/AndreVazao/baribudos-studio/pull/101, branch `fix/studio-asset-registry-atomic-lock-2026-11-30`, empilhada sobre #98.
- Commit inicial `6e9690b444dc920acd2454827e7513eff482c83a`: introduz lock interprocess (fcntl POSIX e fallback msvcrt Windows) nas mutações register/update/publish/archive/rollback e escrita JSON por temp-file no mesmo diretório, flush/fsync e replace atómico.
- CI no commit 6e9690b está em execução; check-runs observados in_progress. Não declarar verde até conclusão.
- Limitação/pendência: adicionar testes concorrentes multi-process e testes de falha/recuperação da escrita atómica; validar comportamento Windows lock e integração runtime. Draft não pode ser removida até estes gates.
- Nenhuma merge/deploy/produção/migration/payment/sandbox executada.


## Atualização de execução — 30/11/2026, 16:40 UTC

### Studio PR #101 — asset registry
- Head atual: `2731ce6b3a6a2a3628c6621f27c39e73b080c23` (branch `fix/studio-asset-registry-atomic-lock-2026-11-30`).
- Corrigida a estrutura do fallback Windows: captura de `ImportError` fica fora do bloco que contém o `yield`, para impedir uma segunda execução da mutação em caso de ImportError interno.
- Escrita atómica mantém tempfile no mesmo diretório, flush/fsync e replace; acrescenta fsync do diretório best-effort.
- Novos testes unittest: replace falhado preserva conteúdo antigo e remove temporário; replacements verificam JSON íntegro; 8 processos independentes exercitam register, IDs únicos e versões consecutivas.
- CI Windows passa a executar o teste de registry dedicado para cobrir o lock msvcrt.
- CI deste SHA: runs iniciados, ainda pendentes no momento desta atualização. Não considerar validado até conclusão.

### Dependências
- PR #100 CI concluída com sucesso no head `6915114cde29f0e12b4ed6fb1854fcb1037bbecd`, mas base/head divergidos e branch não reconciliada com a versão mais recente da PR #98. Continua Draft.
- PR #98 roadmap commit `c4a2dc40e7aab7923fbe5779dea99b0a54c54d0d`: Distribution Hub, Story Production Cloud Validation e Studio CI concluíram com sucesso.
- Website PR #56: Website CI e Repository Visibility Only concluíram com sucesso no SHA `01a4bddf15ad196084bfb1886c2df9f3bb0f5ba3`; PR #47 também tem checks verdes no SHA previamente validado.

### Gates ainda ativos
- PRs continuam Draft; sem merges, deploys, migrações ou operações de produção.
- #101 precisa CI completa e validação runtime Windows do lock; os testes de concorrência devem provar sem perdas de updates.
- #100 precisa reconciliação de branch e reexecução de CI no head reconciliado.
- Produção editorial real permanece bloqueada; smoke tests não são histórias aprovadas nem outputs editoriais reais.


### Reconciliation de branches — 30/11/2026, 16:43 UTC
- PR #100 reconciliada com a base atual da PR #98 (merge commit `21f4cb35dd8b08566bdbb8d643f2ed56a536c8cf`). Compare base/head confirma `ahead`, `behind=0`; CI run 1500 está em progresso.
- PR #101 reconciliada com a base atual da PR #98 (merge commit `0cb9de3ed8c9c4d7e8bfdfb27edf890b1a776f31`). Compare confirma `ahead`, `behind=0`; CI nova está queued/in_progress.
- Windows CI inicial de #101 falhou apenas no comando de descoberta unittest (diretório tests não é package importável no Windows). Corrigido comando para executar script diretamente; ainda aguarda novo runtime Windows do lock.
- Linux backend-validate no SHA `2731ce6b3a6a2a3628c6621f27c39e73b080c23` terminou success; os 3 testes asset registry atomic/concurrency constam como `ok` nos logs. SHA mais recente reconciliado precisa repetir CI.
- PR #100/#101 continuam Draft e sem merge para main; reconciliação foi feita apenas nas branches dependentes, sem force-push.


### Estado de validação atualizado — 30/11/2026, 16:46 UTC
- PR #100 reconciliada e CI verde no merge commit `21f4cb35dd8b08566bdbb8d643f2ed56a536c8cf`: frontend build + testes bearer/media, backend, Tauri Windows. Compare base e head está `ahead`, `behind=0`; mergeability confirmada true, mas mantém Draft.
- PR #101: Linux backend-validate/frontend-build/produção narrativa smoke/Distribution Hub passaram nos SHAs anteriores. Windows runtime test falhou duas vezes por problemas no comando de execução (unittest discovery e working-directory relativo), não por lock; correções aplicadas e CI no head `28e1f88dde1789901517a630c3a7d72d9b47f8a0` está em progresso. Não afirmar validação Windows.
- Website PR #56 recebe correção de checkout Stripe: idempotency key baseada no checkout; expira sessão Stripe se a referência local falhar; se expiração não puder ser confirmada, mantém checkout PENDING e grava providerRef para permitir webhook/reconciliação. Teste estático adicionado. CI no SHA `ae02e09b1d09c41f09465934de712eee0921f7a6` está queued/in_progress.
- Todos os PRs mantêm Draft; sem merge, sandbox, produção, pagamentos ou migrations.


### Checks concluídos — 30/11/2026, 16:47 UTC
- Studio PR #100 CI verde no head reconciliado: frontend-build (incl. bearer + 18 casos media policy), backend-validate e tauri-windows-check. Base/head compare está ahead 15/behind 0; PR mergeable=true, Draft.
- Website PR #56 CI verde no SHA `ae02e09b1d09c41f09465934de712eee0921f7a6`: visibility, validate (migration ledger/schema, Supabase grants/RLS, typecheck, unit, PostgreSQL integration, build), Vercel Preview Comments. Draft.
- Studio PR #101: Linux frontend e backend success, bundle smoke success. Windows check continua em progresso no head reconciliado, antes de executar o teste lock Windows; duas falhas anteriores foram de localização do comando, já corrigidas. Aguardar resultado Windows.


### Asset Registry Windows runtime — 30/11/2026, 16:49 UTC
- PR #101 head `ecd5ff9c0ca1db0f135527df1678706430d9dccc`: backend-validate e frontend-build success; bundle and Distribution Hub smoke success.
- Windows job passou o step `Test asset registry atomic writes and Windows process lock` (3 testes: replace fail recovery, atomic JSON replacement, 8 processos concorrentes) após corrigir PYTHONPATH. Tauri Windows cargo check ainda está in_progress; não declarar CI completa.
- PR #101 branch está reconciliada com base atual: compare e5... -> ecd... ahead 10, behind 0; PR mergeable=true, Draft.


### Reconciliação após avanço da base — 30/11/2026
- PR #98 head `49db9c7f927c97eba6188a275c29da743aec53b8`: checks anteriores completos e verdes (backend, frontend, Windows/Tauri, production bundle e Distribution Hub smoke).
- A base avançou quatro commits desde a última reconciliação de #100 e #101. Ambas as branches foram atualizadas por merge commits (sem force-push), com o head atual #98 como primeiro parent.
- PR #100 novo head `b961075fe09aa48c6fbdddad1b95540e2fadc551`; compare com #98: ahead 16, behind 0. Código de media policy foi reaplicado sobre outputs atuais e workflow/package reconciliados. CI recomeçou, ainda in_progress.
- PR #101 novo head `82ad59a35cb1d090a70a6b0e173cb5ed4c59c99c`; compare com #98: ahead 11, behind 0. Workflow de lock tests Windows preserva as novas etapas de CI base. CI recomeçou, ainda in_progress.
- Website PR #56 head `ae02e09b1d09c41f09465934de712eee0921f7a6`: visibility, validation e preview checks anteriormente success. Stripe orphan session idempotency/expiry/recovery hardening coberto por CI.
- PRs permanecem Draft. Não houve merge, deploy, migrações de produção, Sandbox payments ou alterações de produção.


### Auditoria de recuperação de pagamentos e falha de reconciliação — 30/11/2026
- Website #56: detetado cenário de sessão Stripe criada no provider mas providerRef local ausente quando a gravação falha e expiração não pode ser confirmada. Checkout permanece PENDING e referência é tentada.
- Novo recovery no webhook Stripe: evento com assinatura validada e metadata checkoutId pode ligar providerRef atomicamente apenas a checkout Stripe PENDING, providerRef=null e valor/moeda exatos; faz refetch e valida referência antes fulfillment. Teste estático de guard adicionado. CI ainda in_progress no head `71e3e34cca08916e03e43387c22cf6cc7db2bac7`.
- PR #101 branch reconciliação omitiu inicialmente o asset registry service/test file ao construir a merge tree; CI Windows confirmou erro file-not-found (não falha do lock). Restaurados os dois ficheiros num commit corretivo `91b742b6263f2b16d87db2b89d345f200e2635fd`; CI rerun.
- PR #100 CI: frontend e backend success; Windows/Tauri ainda in_progress no head `b961075fe09aa48c6fbdddad1b95540e2fadc551`.
- PR #101 CI no head corrigido: queued/in_progress. Não considerar completa até Windows tests e Tauri check pass.


### Validação final deste ciclo — 30/11/2026
- PR #100 reconciliada no head `b961075fe09aa48c6fbdddad1b95540e2fadc551`: backend, frontend/media tests e Tauri Windows todos success. Compare com PR #98 head `49db9c7f927c97eba6188a275c29da743aec53b8`: ahead 16 / behind 0.
- PR #101 head corrigido `91b742b6263f2b16d87db2b89d345f200e2635fd`: service + tests restaurados depois da omissão no merge tree; frontend e backend success, Windows/Tauri ainda in progress.
- Website #56: recovery webhook Stripe e teste corrigido após assertion excessivamente específica. CI rerun no SHA `218ea6f964d5b5031f1dff562015805954d38f6b` in_progress; a falha anterior foi exclusivamente assertion textual (93/94 tests pass), corrigida para validar o predicate multiline.
- PRs continuam Draft; não merge, deploy, sandbox, pagamentos nem migrations de produção.


### Última correção da CI #101 — 30/11/2026
- O commit corretivo anterior restaurou os ficheiros service/test, mas a tree merge retirou o step dedicado Windows. Job confirmou que o step não estava no workflow. Restaurado novamente no head `3e72a2e1c0d037cc5d8e3fc6d5dc4649a152a157`.
- CI do #101 foi reiniciada e está queued. Confirmar explicitamente que o job Windows executa o step `Test asset registry atomic writes and Windows process lock`, depois aguardar Tauri check.
- #100 CI verde: backend/frontend/Tauri Windows concluídos success no head reconciliado.
- Website #56 CI ainda in_progress após corrigir assertion do webhook recovery; aguardamos novo resultado.


### 7 dez 2026 — open-handle media serving: CI final e gates Windows

- Studio PR #105, head `ed52df4679c77f2aeb834d2ce4b71a8ebb1f8c3c`: Studio CI run `47640819677` terminou `success` nos três jobs:
  - `backend-validate`: compile/import, suite backend + FFmpeg, inventário de rotas e manifestos concluídos.
  - `frontend-build`: bearer-session contract tests e build concluídos.
  - `tauri-windows-check`: build frontend Tauri e verificação Rust/credential vault concluídos.
- No mesmo SHA, Story Production Cloud Validation run `47640819633` e Distribution Hub V6 Smoke run `47640819641` concluíram `success`.
- Backend reportou 217 testes passados. Isto valida a implementação POSIX e os contratos de build; **não valida serving de media no Windows**.
- `secure_media_stream.py` usa POSIX dir-fd traversal com `O_DIRECTORY`/`O_NOFOLLOW`, abre o ficheiro final uma única vez e transmite o mesmo descriptor. Testes cobrem substituição de symlink do ficheiro, substituição de diretório pai, symlink pré-existente, traversal e ficheiros não regulares.
- Windows continua deliberadamente fail-closed. O job Tauri Windows valida compilação desktop/credential vault, não executa nem certifica o backend Python media-serving no Windows.
- A implementação Windows fica como gate P0 para release cross-platform. Não usar `Path.resolve/is_file/lstat` seguido de open como substituto. Exigir abertura relativa a handle de diretório (ou mecanismo nativo equivalente com garantias documentadas contra reparse points), verificação de tipo/atributos do handle final, streaming do handle já aberto e testes de race executados num runner Windows real.
- Antes de declarar o schema explícito concluído, inventariar produtores de media atuais e legados e testar fixtures representativas de projetos antigos. A allowlist atual não deve ser alargada por descoberta recursiva arbitrária.
- Permanecem pendentes: revisão independente de segurança, testes HTTP de todos os manifests/contextos, playback funcional de media em runtime suportado e verificação de headers/range/abort em clientes reais.
- Website PR #57 permanece Draft; CI do head `5d7dd01317078e462ee64afd3bdf594960e443c9` passou (Website CI run `47513106090`, Repository Visibility Only run `47513106134`). Sandbox e revisão funcional independente continuam pendentes; não foram usados credentials/provider calls.
- Nenhuma PR foi integrada. Sem deploy, migrações, produção, alteração de secrets, pagamentos reais ou Sandbox.


### 7 dez 2026 — auditoria de produtores e validação final da PR #105

- Studio PR #105 head atual: `1e7f21d72e121c4167161ad2723934ddf5d3ebcd`, Draft/open.
- Studio CI run `47803053386`: três jobs concluídos com sucesso — backend-validate, frontend-build e tauri-windows-check.
- Story Production Cloud Validation run `47803053143`: success.
- Distribution Hub V6 Smoke run `47803053136`: success.
- Backend log no head intermédio da mesma sequência confirmou `Ran 217 tests ... OK`, incluindo os cinco testes de race/open-handle. O head final acrescentou testes de autorização de media gerada e download de guia Markdown; CI final passou nos três jobs.
- Auditoria aos produtores do repositório encontrou paths que a allowlist anterior não servia: `illustration_pipeline.frames[].image_path`, `outputs.covers.badge_file_path` e `outputs.guide.file_path`. Os três campos foram acrescentados explicitamente e cobertos por regressões. A extensão Markdown foi adicionada à allowlist de media; guia é entregue como attachment autenticado.
- A documentação da PR #105 foi atualizada com estes campos e com o estado de CI final.
- Windows continua fail-closed no Python media serving. O sucesso de `tauri-windows-check` é apenas compilação/verificação desktop, não prova de serving seguro no Windows. Native handle traversal e race tests num runner Windows permanecem P0 para release Windows.
- Ainda pendente: inventário sistemático de todos os produtores e formatos legados, testes HTTP de manifests restantes, Range/abort/playback no runtime suportado e revisão independente de segurança. Não alargar schema por recursão arbitrária.
- Website PR #56 mantém head `fa8449c9676c36bfee090c2c19abc8d986e3e233`, Draft/open; Website CI run `47377463689` e visibility run `47377463684` success.
- Website PR #57 mantém head `5d7dd01317078e462ee64afd3bdf594960e443c9`, Draft/open; Website CI run `47513106090` e visibility run `47513106134` success.
- #56 e #57 continuam dependentes da cadeia PayPal e de validação de produção controlada. Não executar Sandbox sem autorização; não há pagamentos reais.
- Nenhuma PR integrada. Sem deploy, migrações, produção, alteração de secrets ou operações financeiras.



### 8 dez 2026 — validação do byte-range e revisão da PR #105

- Studio PR #105 mantém Draft/open, head `c5303d2cf8e26d09ea59085258de5bead7bf5cdb`; compare/mergeability atual reporta `mergeable=true`, mas isso não substitui os gates de release.
- Studio CI run `47937078714`: `backend-validate`, `frontend-build` e `tauri-windows-check` concluídos `success`.
- Story Production Cloud Validation run `47937078751`: `success`.
- Distribution Hub V6 Smoke run `47937079019`: `success`.
- Total de cinco jobs/workflows verificados no head exato: 5/5 success. Não foi inferida validação de media serving Python no Windows a partir do Tauri job.
- Revisão do serviço confirmou que os testes dedicados verificam range normal (206), suffix range (206), range não satisfazível (416), streaming do descriptor já aberto após substituição por symlink, troca da pasta pai, rejeição de symlinks preexistentes, traversal e fail-closed no Windows.
- Revisão dos três endpoints confirmou encaminhamento de `Request.headers["range"]` em project media, private asset e public asset; os três usam o serviço comum de descriptor aberto. A validação Range apresentada nesta PR é unitária ao serviço; ainda falta teste HTTP end-to-end nas três rotas e reprodução real em clientes de áudio/vídeo.
- A implementação ignora multi-range e responde full 200; isto é comportamento deliberado documentado, mas deve ser coberto por teste e verificado com os clientes efetivamente suportados.
- Schema de project media agora inclui frames de ilustração, cover badge e guia Markdown; a descoberta continua limitada a campos explícitos. Falta fixture matrix de projetos legados e inventário completo de produtores/formatos.
- **Gates P0 para release Windows:** backend Python continua fail-closed; falta implementação nativa Windows com segurança contra reparse points, streaming do handle já aberto e testes de race num runner Windows real.
- **Gates de verificação ainda ativos:** testes HTTP de Range/headers/abort nas três rotas, playback real de media, multi-range documentado/testado, fixtures de projetos legados, revisão independente de segurança e confirmação de que o produtor de cada artefacto escreve no schema esperado.
- Website #56/#57 continuam fora do âmbito desta alteração e mantêm os gates Sandbox/reconciliação já documentados. Não houve Sandbox, pagamentos, deploy, migrações, secrets ou alterações de produção.
- Nenhuma PR integrada; #105 permanece Draft.



### 8 dez 2026 — testes HTTP de Range nos três endpoints

- Após a revisão identificar que os testes Range estavam apenas ao nível do serviço, foram acrescentados três testes de integração HTTP em `tests/test_private_media_serving.py`:
  - project media: `Range: bytes=2-5` → 206, body e Content-Range verificados;
  - private asset: `Range: bytes=3-6` → 206, body e Content-Range verificados;
  - public published asset: suffix range `bytes=-3` → 206, body e Content-Range verificados.
- Commit de testes: `8c45dc7ab4e0879516624a9c0909a45e8bd06460`.
- A descrição da PR #105 foi atualizada para distinguir os checks verdes do head anterior dos checks ainda pendentes no novo head.
- CI no head dos testes foi criada e está pendente; só marcar estes testes como validados após backend, frontend, Tauri e os smoke workflows aplicáveis terminarem.
- Continuam ativos os gates Windows fail-closed, abort/playback real, multi-range, fixtures legadas e revisão independente.



### 9 dez 2026 — CI completa da PR #105 e auditoria de schema

- Head validado: `a9550d61aa46391c384ac007e1c722cb00310e81`.
- Studio CI run `48180251175`: concluída `success`; os quatro jobs `backend-validate`, `frontend-build`, `tauri-windows-check` e `backend-media-windows-validate` terminaram `success`.
- Story Production Cloud Validation run `48180251176`: `success`.
- Distribution Hub V6 Smoke run `48180251256`: `success`.
- Total: 6/6 validações (quatro jobs Studio + dois workflows de smoke) confirmadas no head exato.
- O job Python Windows executou os testes focados do serviço: 8 testes reportados, 2 executados com sucesso e 6 ignorados por dependerem de primitivas POSIX. O teste Windows específico confirmou fail-closed. Isto não implementa nem valida serving nativo Windows.
- PR #105 permanece Draft/open, mergeable, sem merge.
- A revisão do schema confirma os principais produtores conhecidos: `cover_image`, `illustration_path`, páginas da história/layout, frames de ilustração, outputs de capas/badges, EPUB, audiobook, vídeo, guia Markdown, final video e storyboard slides. A pesquisa por código ainda não constitui uma fixture matrix completa; manter pendente a validação de projetos legados e formatos reais.
- Próximos gates: implementação nativa Windows com abertura relativa a handle e proteção contra reparse points; race tests Windows; cancelamento de streaming e playback real; fixtures legadas; revisão independente de segurança.
- Não houve merge, deploy, migração, Sandbox, pagamento, alteração de secrets ou operação de produção.
