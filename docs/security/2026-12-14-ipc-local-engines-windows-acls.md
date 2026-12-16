# Issue #26 — IPC, local engines and Windows ACL boundary

## Scope of this slice

This draft closes the remaining local-engine boundary work only where the implementation can enforce it safely. It does not authorize real family data, external publication, cloud providers or live production.

## Authentication and process creation

- Tauri exposes only the three native session-keyring commands (`get`, `set`, `clear`); it does not expose arbitrary filesystem or process execution commands. The desktop WebView CSP now restricts script sources and permits only the local Studio API and Tauri IPC as connection targets.

- Local engine start/stop routes remain owner/admin-only and are subject to the application-wide bearer-session gate and operation authorization matrix.
- FastAPI lifespan does not call `start_all()` or any engine launcher. The legacy `ai_runtime_bootstrap.start_all()` name is retained only for compatibility and is observation-only; it never creates directories or processes. The bootstrap only reports runtime directory/process presence.
- Internal illustration, audiobook and voice-preview services may inspect an engine, but their `ensure` calls no longer start processes. Process creation is reserved for the authenticated, operation-authorized engine-manager API.
- Process creation uses a fixed executable and argument vector, `shell=False`, a fixed working directory and no command string interpolation.
- Engine providers are selected from a closed allowlist. Parameters supplied by clients are never appended to process arguments.
- Automatic1111 starts with a fresh per-process Basic-auth credential. The credential remains in the Studio process memory and is used by the Studio client for API requests.
- Coqui and XTTS synthesis endpoints require an ephemeral bearer token. A server script without the new authentication gate is rejected at startup; rerun the authenticated local-audio setup to refresh an old generated server. Tokens remain in Studio process memory: after a Studio restart, stop any previous managed engine through its authenticated manager endpoint, then start it again to issue a fresh token.
- ComfyUI is deliberately fail-closed and cannot be started or used through the Studio until an authenticated IPC gateway exists. Its upstream local HTTP API does not provide the authentication boundary required by this project.

## Paths

- Engine installation roots must be absolute and inside the configured private Studio storage root.
- Executable, entrypoint, model, voice, output and server paths are resolved beneath the approved root.
- Parent traversal, symlink components and Windows reparse points are rejected.
- Coqui/XTTS output and speaker paths are restricted to existing paths inside the configured Studio storage root. The API does not accept a path that escapes that root.
- Engine API URLs are restricted to HTTP loopback addresses; remote hosts, credentials, query strings and arbitrary URL paths are rejected.

## Windows ACLs and platform verification

- On POSIX, the installer restricts the engine directory tree to owner-only directory permissions (`0700`).
- On Windows, the installer uses the operating system's `whoami.exe` to obtain the current user SID and `icacls.exe` with a fixed argument vector to remove inherited ACLs and grant full control only to that SID and SYSTEM across the engine directory tree.
- The ACL implementation is present, but a real Windows runtime ACL inspection has not been performed in this execution environment. Windows behavior is therefore **implemented but not independently verified on a real Windows host**. A Windows CI build is not equivalent to inspecting the resulting NTFS ACLs on the user's machine.
- Existing directories are secured and old unauthenticated start scripts are removed when the local engine installer is run again. No action is taken on André's computer by this change.

## Required negative tests

- Real FastAPI lifespan with a fake `ai_runtime/stable_diffusion/launch.py` present does not execute it and does not spawn any process.
- Authenticated owner request to the engine start API still dispatches to the manager service.
- Anonymous request to the engine start API is rejected.
- Provider strings containing shell metacharacters are rejected before process creation.
- Process creation is fixed-argv and shell-free.
- Traversal and paths outside the authorized storage root are rejected.
- Symlink/reparse components are rejected.
- Local audio server rejects missing/invalid bearer authentication and rejects output traversal.
- ComfyUI cannot start until its authenticated gateway exists.

## Explicit residuals

1. ComfyUI remains disabled until a separately reviewed authenticated gateway can protect its command and read/write APIs.
2. NTFS ACL behavior requires a real Windows host verification; code and CI alone do not prove the effective ACL on André's machine.
3. No real data, real voice credentials, live provider, publication, cloud generation or user-PC operation is authorized by this draft.
4. Managed engine token recovery across a Studio process restart is not implemented; use authenticated stop then start to rotate the process token. This lifecycle needs an end-to-end restart test.
5. Issue #26 must remain open until the independent Muse review, all exact-SHA checks, Windows ACL runtime inspection, the engine restart lifecycle test, and the ComfyUI gateway decision are complete.


## Decisão formal — 2026-12-16 (André)

ComfyUI fica **fora dos motores suportados nesta fase**, por decisão expressa de André. Esta decisão não fecha a possibilidade de integração futura, mas nenhum componente do Studio pode instalar, iniciar, parar, consultar, enviar workflows ou descarregar resultados do ComfyUI nesta versão.

### Estado implementado nesta fatia

- O gestor de motores expõe ComfyUI como `supported=false`, `enabled=false`, `running=false`, com motivo explícito; não o inclui nos ciclos de arranque, reconciliação, shutdown ou health-check.
- A API de gestão recusa arranque/paragem do identificador legado `stable_diffusion` com erro claro. O gerador de ilustrações recusa igualmente esse provider, antes de qualquer pedido HTTP ou criação de processo.
- O instalador deixa de clonar, instalar ou configurar ComfyUI e grava o provider como desativado/não suportado. A interface deixa de o oferecer como opção e explica o estado.
- O nome legado `stable_diffusion` é apenas reconhecido para devolver uma recusa explícita; não é uma rota para ComfyUI.

### Costura de integração futura — não ativada

O contrato previsto está isolado em `studio_core/services/comfyui_gateway_contract.py`. Uma implementação futura terá de cumprir o mesmo perímetro dos restantes motores geridos:

1. Arranque/paragem exclusivamente através das rotas do gestor, após sessão bearer válida e autorização de operação owner/admin; nunca em startup, `ensure`, pipeline ou serviço interno.
2. Ledger persistente com PID, instante de criação do processo e entrypoint absoluto validado. Paragem/reconciliação só depois de provar os três elementos; divergência implica recusa fail-closed.
3. Raiz, executável, entrypoint, modelos e outputs resolvidos sob a raiz privada com os validadores de caminho existentes; URLs limitadas a loopback.
4. Token aleatório efémero por processo, guardado apenas em memória do Studio e exigido pelo gateway em cada operação. O gateway autenticado não pode ser substituído pela API upstream sem autenticação do ComfyUI.
5. Submissão de workflow, leitura de estado e transferência de output só depois do gateway validar token, projeto e caminhos. Os outputs são gravados apenas dentro da storage privada validada.

O contrato define a fronteira tipada, não contém implementação executável, não cria rotas, não abre sockets e não ativa o motor. A integração requer uma fatia futura própria, testes negativos, revisão independente e aprovação pelos mesmos critérios de segurança.

### Critérios negativos obrigatórios nesta fatia

- Nenhum caminho de setup clona ou instala ComfyUI.
- Nenhuma rota de gestor consegue arrancar/parar/consultar ComfyUI.
- Nenhum gerador ou pipeline envia HTTP para ComfyUI ou lança processos; a tentativa devolve erro explícito.
- A interface e a documentação não o anunciam como disponível.
- A verificação de ACL NTFS em Windows real permanece pendente e reservada ao André.
