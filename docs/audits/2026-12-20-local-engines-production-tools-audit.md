# Auditoria técnica — motores locais e ferramentas de produção

**Data:** 2026-12-20  
**Base auditada:** `main` em `94caa005f041b870285d714dc0bd3498318ae36a`  
**Tipo:** revisão estática do código e documentação versionados, mais leitura de resultados GitHub Actions da PR #119.  
**Não é:** teste local, teste em hardware do André, revisão de segurança independente, nem certificação operacional.

## 1. Decisão executiva

A plataforma já tem componentes reais para gerir alguns motores locais, mas ainda não existe uma plataforma genérica de engines pronta para instalar e operar qualquer ferramenta gratuita. O estado atual é **parcial e não certificado**.

**Não iniciar a implementação do gateway genérico nem ativar ComfyUI nesta fatia.** A documentação de segurança regista uma decisão expressa de 2026-12-16: ComfyUI está fora dos motores suportados nesta versão. O contrato futuro `comfyui_gateway_contract.py` é apenas uma fronteira tipada, não uma implementação executável.

Há um bloqueador de segurança concreto no código de áudio da base auditada: os endpoints `/synthesize` gerados para Coqui/XTTS não chamam a verificação Bearer, apesar de a função de autenticação existir e de o health endpoint a aplicar. No XTTS, o `output_path` enviado no payload é resolvido e usado para escrever sem passar pelo validador de storage autorizado. Isto deve ser corrigido e testado antes de ligar estes serviços a fluxos de produção.

A PR #119 contém alterações dirigidas a vários destes problemas, mas está Draft, não integrada na main e com CI falhada no SHA observado. Não pode ser tratada como correção já entregue.

## 2. Inventário e estado observado

| Área | Estado | Evidência na base auditada | Conclusão |
|---|---|---|---|
| Local AI / Automatic1111 | Parcial | Instalador cria diretórios e scripts; gestor inicia Python da venv com entrypoint/argv fixos, ledger PID/create-time/entrypoint e health check autenticado | Existe gestão específica, mas não instalação reproduzível completa nem validação em hardware |
| ComfyUI | Desativado por decisão | Instalador grava `supported=false`, `enabled=false`; gestor e provider recusam `stable_diffusion`; documentação de 16/12 exclui instalação, arranque, workflows e outputs | Não implementar nem anunciar como suportado nesta versão |
| Local Audio / Coqui | Parcial, bloqueado | Instalador gera servidor e scripts; gestor usa loopback, token em memória, processo gerido e ledger | Segurança do endpoint de síntese precisa de correção na base auditada; instalação efetiva e qualidade não provadas |
| Local Audio / XTTS | Parcial, bloqueado | Igual ao Coqui; suporta referência vocal e síntese multilingue no código | Além da autenticação ausente no endpoint de síntese, `output_path` não passa pelo validador de storage autorizado na base auditada |
| System TTS / eSpeak | Fallback de desenvolvimento | Marcado `development_fallback_only` e `final_voice_eligible=false` | Não deve ser confundido com voz final aprovada |
| Perfis vocais | Parcial | Tipos `recorded_human`, `cloned_voice`, `synthetic_hybrid`; estados de consentimento; helper valida consentimento aprovado, ativo, IP, saga e role | O helper existe; ainda é necessário provar que cada caminho de produção, preview, audiobook e publicação o invoca e que a evidência de consentimento é auditável |
| Gestão de modelos | Não localizada como capacidade transversal | Instaladores definem pastas `models`; não foi identificado catálogo central com versões, hash, origem, licença e ciclo de vida | Falta gestor de modelos verificável |
| Hardware / GPU | Não localizado | Instaladores detetam OS e existência de comandos Python/Git/eSpeak; não foi localizada deteção consistente de GPU, VRAM, RAM, espaço e compatibilidade por modelo | Não há seleção segura de modelos por hardware |
| Concorrência / recursos | Não localizada como camada comum | Gestores iniciam processos individuais; não foi localizada fila transversal, lock de GPU ou política de memória/concorrência entre motores | Risco de competição por GPU/RAM e falhas sob carga |
| Licenças / proveniência | Não localizada como registo transversal | Não foi localizado inventário executável de licença de código, pesos, datasets e assets | Não declarar uso comercial autorizado só porque o motor é open-source |
| Instalação / atualização / remoção | Parcial | Scripts de setup e gestores start/stop existem; não foi localizado ciclo completo e transacional de upgrade, rollback, uninstall e recuperação | Precisa de um gestor de ciclo de vida com estados e integridade |
| Isolamento de processos | Parcial | Paths contidos, loopback, argv fixo, `shell=False`, tokens e ACLs; motores continuam a correr sob a identidade OS do Studio | Não é sandbox de código de terceiros/custom nodes |

## 3. Achados prioritários

### P0 — corrigir antes de ativar síntese de áudio local

1. **Coqui/XTTS synthesis sem autenticação efetiva na base auditada.** Os servidores gerados definem `_require_engine_auth` e aplicam-na em `/health/auth`, mas os handlers `POST /synthesize` não recebem nem validam o cabeçalho Authorization. A presença de token no health check não protege a operação de síntese.
2. **XTTS aceita caminho de output controlado pelo payload.** O handler resolve `payload.output_path` diretamente e cria o diretório pai, em vez de exigir um destino gerado pelo Studio ou validado sob a raiz autorizada. A escrita deve ser feita por nome/handle criado no lado confiável, não por caminho arbitrário do cliente.
3. **A PR #119 não está pronta para integrar.** No SHA `599ffb5a3980ddd45fe30800da38643ef12dc6c3`, os workflows consultados falharam. O log do Studio CI mostra `SyntaxError` em `studio_core/services/auth_principal.py:185`: `async async def require_api_auth(`. O smoke e a validação de produção também falharam ao importar o módulo. Os jobs Windows media e Tauri/frontend passaram, mas isso não torna a PR globalmente verde.
4. **Risco de isolamento de OS reconhecido pela própria PR #119.** A descrição admite que tokens e motores pertencem à mesma conta Windows e que processos terceiros herdam o acesso dessa identidade. ACLs por diretório não equivalem a sandbox/AppContainer ou identidade de serviço separada. A validação Windows real continua necessária.

### P1 — integridade operacional e editorial

5. **Estados de instalação podem sobrestimar a realidade.** O setup Local Audio escreve `installed=true` depois de criar diretórios e ficheiros de servidor; os ambientes virtuais e dependências só são instalados quando os scripts externos são executados. O estado deve distinguir `configured`, `install_pending`, `installed`, `verified` e `running`.
6. **Automatic1111 também não é instalação completa automatizada.** O script cria clone e venv, mas não demonstra download/validação de modelos nem instalação integral de dependências. A execução real e a primeira geração não estão provadas.
7. **Fallback de voz precisa de semântica explícita.** O preview pode recorrer a System TTS quando um provider falha. O resultado tem de preservar claramente provider pedido, provider efetivo, motivo e elegibilidade; um fallback de desenvolvimento nunca pode aparecer como voz final aprovada.
8. **Consentimento não pode ser apenas um campo de estado.** A validação de utilização considera `approved`, `active`, IP, saga e role. Falta comprovar enforcement em todos os consumidores e uma trilha de evidência com titular, âmbito, finalidade, data, versão do texto de consentimento, prova e revogação efetiva.
9. **Sem inventário de licenças e proveniência não há aprovação comercial.** Cada motor, pacote, modelo, peso, dataset e custom node deve ter origem, versão, licença, restrições comerciais, atribuição e hash registados separadamente.

## 4. Segurança que já existe e deve ser preservada

A base auditada contém controlos úteis:
- allowlist de providers e recusa explícita do alias legado `stable_diffusion`;
- arranque de processos com executável/argv fixos, `shell=False`, working directory definido;
- validação de raízes privadas, traversal, symlinks/reparse points;
- serviços de motores ligados a loopback;
- ledger de PID, instante de criação e entrypoint para terminar apenas processos cuja identidade coincide;
- tokens efémeros em memória e health checks autenticados;
- rotas de gestão com dependência owner/admin.

Estes controlos reduzem riscos, mas não provam isolamento forte de processos, instalação completa, compatibilidade de hardware nem operação real.

## 5. Sequência de trabalho recomendada

1. **Fechar primeiro a PR #119 como uma fatia de segurança independente:** corrigir o erro de sintaxe, reexecutar todos os workflows no head final, rever handlers de síntese, provar autenticação negativa/positiva, output path controlado pelo servidor, lifecycle e ACLs Windows. Não integrar enquanto os checks não estiverem verdes e a revisão independente não estiver concluída.
2. **Corrigir e testar Coqui/XTTS na main** apenas depois de reconciliar a PR #119 com a main atual; incluir testes HTTP que provem que requests anónimos e tokens inválidos não sintetizam nem escrevem ficheiros.
3. **Formalizar contratos de engine** para install/configure/verify/start/health/stop/update/rollback/uninstall, sem ainda criar um marketplace genérico.
4. **Criar inventário de hardware e compatibilidade** (OS, CPU, GPU, VRAM, RAM, espaço, drivers e requisitos do modelo), com resultado explícito de compatível/incompatível/desconhecido.
5. **Criar catálogo de modelos e licenças** com origem, versão imutável, SHA-256, licença de código e pesos, atribuição, restrições comerciais e aprovação.
6. **Implementar fila e arbitragem de recursos** antes de permitir vários motores concorrentes.
7. **Reforçar isolamento OS** para motores e extensões não confiáveis; validar em Windows real. Não classificar validação de paths como sandbox.
8. **Auditar enforcement de consentimento vocal ponta a ponta** e criar evidência auditável/revogação que bloqueie novos usos e reprocessamentos.
9. **Só depois** considerar uma ferramenta de cada vez, com PR pequena e teste E2E no hardware de destino. ComfyUI permanece excluído nesta versão por decisão do André.

## 6. Critérios de aceitação para declarar um motor operacional

Um motor só pode ser marcado como operacional quando:
- instalação limpa e repetível foi executada, com versões fixas;
- downloads têm origem autenticada/permitida, tamanho e SHA-256 verificados;
- licenças de código, pesos e datasets estão registadas e aprovadas para o uso pretendido;
- compatibilidade do hardware foi verificada antes do download/arranque;
- serviço só escuta em loopback e exige autenticação em todas as operações, não apenas no health check;
- arranque/paragem/restart/crash recovery provam identidade do processo e não deixam órfãos;
- paths de input/output são validados e não podem ser controlados para escapar da storage autorizada;
- fila e limites de recursos impedem concorrência insegura;
- outputs são validados quanto a tipo, integridade e formato antes de entrar no pipeline;
- proveniência técnica é guardada em cada artefacto;
- consentimento, direitos, créditos e âmbito de uso são verificados quando aplicável;
- testes automatizados e ensaio E2E em hardware real passam no SHA exato.

## 7. Limitações desta auditoria

A análise foi feita sobre ficheiros versionados e resultados de GitHub Actions. Não foram instalados motores, descarregados modelos, executadas gerações, testados dispositivos do André, inspecionadas ACLs Windows numa máquina real nem avaliadas juridicamente licenças específicas. Ausência de resultado numa pesquisa estática não prova inexistência absoluta; as capacidades marcadas como “não localizada” devem ser confirmadas numa auditoria de árvore/código mais abrangente antes de desenhar a arquitetura final.
