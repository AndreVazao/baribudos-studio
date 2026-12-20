# Arquitetura de produção multimédia, localização e sincronização labial

**Data:** 2026-12-20  
**Estado:** especificação técnica e plano de implementação; não representa capacidade já operacional  
**Base:** `main` em `94caa005f041b870285d714dc0bd3498318ae36a`  
**Relacionada:** `docs/MULTILINGUAL_FIRST_GLOBAL_LAUNCH_REQUIREMENTS.md`

## 1. Objetivo

O Baribudos Studio deve evoluir para uma plataforma modular de produção multimédia capaz de criar, editar, localizar, validar e exportar:

- texto, guiões, diálogos, livros e documentação;
- imagem, ilustração, composição e assets gráficos;
- áudio, música, efeitos, narração e audiobooks;
- vídeo, animação, episódios e materiais promocionais;
- vozes sintéticas e clonagem vocal apenas com direitos e consentimento válidos;
- traduções e adaptações culturais por locale;
- versões dobradas de vídeo com sincronização temporal e labial.

A plataforma deve poder utilizar ferramentas locais gratuitas/open-source, ferramentas comerciais configuradas pelo operador e serviços externos opcionais. Nenhum provider é obrigatório por arquitetura. A troca de motor não pode alterar o modelo editorial nem quebrar a proveniência dos artefactos.

Esta especificação não autoriza ativar ComfyUI: mantém-se a decisão registada de o excluir dos motores suportados nesta versão.

## 2. Princípios de arquitetura

1. **Studio é a autoridade editorial.** Os motores processam; não aprovam histórias, traduções, vozes, direitos ou publicações.
2. **Contratos independentes de providers.** Os fluxos chamam capacidades tipadas, nunca executáveis ou APIs arbitrárias escolhidas pelo cliente.
3. **Local-first e substituível.** Um motor local pode ser substituído por outro local ou remoto sem mudar o formato dos projetos.
4. **Fail closed.** Ausência de modelo, consentimento, licença, validação ou capacidade compatível bloqueia o passo; não se inventam resultados nem se faz fallback silencioso.
5. **Artefactos imutáveis e rastreáveis.** Cada output aponta para inputs, versões, hashes, parâmetros, provider, modelo, locale e aprovações.
6. **Separação entre geração e aprovação.** Output gerado começa como draft/needs_review; nunca se torna aprovado apenas por ter sido gerado.
7. **Privacidade e direitos.** Voz, imagem, rosto e dados biométricos exigem autorização específica e controlos de acesso.
8. **Recursos partilhados.** GPU, VRAM, RAM, CPU e disco são arbitrados por um scheduler comum.

## 3. Camadas propostas

### 3.1 Interface e workflows editoriais

A UI deve expor tarefas orientadas a objetivos: escrever, ilustrar, narrar, editar áudio, montar vídeo, traduzir, dobrar e exportar. O operador escolhe o resultado e as restrições; o Studio seleciona apenas capacidades compatíveis e autorizadas.

### 3.2 Baribudos Engine Gateway

Camada interna entre os serviços editoriais e os motores. Responsabilidades:

- catálogo allowlisted de capacidades e providers;
- contratos versionados de request/result;
- validação de input, output, MIME, tamanho, duração e integridade;
- autenticação IPC, autorização por operação e isolamento;
- instalação, configuração, verificação, arranque, health, paragem e recuperação;
- gestão de versões, modelos, dependências e licenças;
- quotas, filas, locks e arbitragem de recursos;
- registo de proveniência e logs sem segredos.

O gateway não deve executar comandos arbitrários fornecidos pela UI, nem permitir que plugins/nodes de terceiros tenham acesso implícito à conta do utilizador ou ao storage do Studio.

### 3.3 Adaptadores de capacidade

Contratos iniciais, sem compromisso com um motor específico:

- `text.generate`, `text.rewrite`, `text.translate`, `text.localize`;
- `speech.transcribe`, `speech.diarize`, `speech.align`;
- `voice.synthesize`, `voice.convert`, `voice.clone`;
- `audio.separate`, `audio.denoise`, `audio.mix`, `audio.master`;
- `image.generate`, `image.edit`, `image.upscale`, `image.compose`;
- `video.edit`, `video.render`, `video.upscale`;
- `face.lipsync` para vídeo real autorizado;
- `animation.viseme` e `animation.face` para personagens 2D/3D.

Cada capacidade declara formatos aceites, idiomas, limites, hardware, modelos, licenças, latência estimada e estado de validação. Uma capacidade não validada não aparece como disponível para produção final.

## 4. Pipeline de localização audiovisual

O workflow de dobragem deve ser uma cadeia de artefactos versionados:

1. **Ingestão:** importar vídeo, áudio, legendas e guião; validar duração, codecs, streams, resolução, frame rate e hashes.
2. **Análise de fala:** transcrever o áudio, identificar segmentos e falantes, e guardar timestamps. A diarização é uma hipótese automática, sujeita a revisão.
3. **Alinhamento:** associar palavras/frases a intervalos temporais usando forced alignment quando disponível; preservar pausas, turnos e sobreposições.
4. **Tradução e adaptação:** produzir texto por locale, usando glossário da IP, canon, registo, idade, intenção emocional e restrições culturais. O texto traduzido exige aprovação editorial.
5. **Adaptação temporal:** ajustar a formulação ao intervalo disponível sem perder significado. Guardar o texto de origem, tradução, versão adaptada e justificações de alterações relevantes.
6. **Casting:** associar cada falante a um perfil vocal autorizado para aquele IP, personagem, locale, mercado, canal e finalidade.
7. **Síntese/dobragem:** gerar ou gravar cada segmento com metadados de voz, modelo, parâmetros, versão do guião e consentimento.
8. **Edição de áudio:** ajustar duração, pausas, respiração, loudness, ruído, transições e mistura com música/ambiente. Preservar stem original quando os direitos permitirem.
9. **Sincronização visual:** selecionar o método de lip-sync adequado ao tipo de imagem (ver secção 5).
10. **Composição:** recombinar vídeo, faixa dobrada, música/efeitos, legendas, closed captions e créditos.
11. **QA:** verificar sincronismo, cortes, clipping, inteligibilidade, idioma, continuidade, artefactos visuais e correspondência entre áudio e boca.
12. **Aprovação e exportação:** congelar a edição aprovada e exportar um pacote por locale, com manifesto e proveniência completos.

O pipeline deve poder retomar do último artefacto válido. Uma alteração ao texto, casting ou áudio invalida apenas os descendentes afetados, nunca apaga silenciosamente a versão anteriormente aprovada.

## 5. Sincronização labial: duas vias distintas

### 5.1 Pessoas reais em vídeo

Usar uma capacidade de face/lip-sync que altere apenas o segmento facial autorizado e mantenha identidade, iluminação, pose, enquadramento e movimento coerentes.

Requisitos:
- autorização explícita para alterar a imagem/rosto e gerar versões localizadas;
- identificar os planos em que a boca está visível e realmente precisa de sincronização;
- não processar planos sem rosto visível, de costas ou sem fala;
- preservar expressões, movimentos de cabeça e continuidade entre frames;
- detetar e sinalizar deformações, dentes/língua artificiais, flicker, warping e mudanças de identidade;
- comparar a faixa de áudio final com os movimentos labiais e rejeitar drift;
- guardar referência ao vídeo original, intervalo processado, ferramenta/modelo e hash do output.

A dobragem pode usar voice-over sem alteração facial quando o plano não exige lip-sync. A decisão deve ser explícita por plano, não uma transformação indiscriminada do vídeo inteiro.

### 5.2 Personagens animadas, 2D e 3D

Preferir uma via de animação facial baseada em fonemas/visemas:

- alinhar fonemas e timestamps do áudio;
- mapear fonemas do locale para visemas;
- gerar curvas/blendshapes/poses com interpolação e coarticulação;
- combinar boca com emoção, expressão, olhar e movimento corporal;
- permitir correção manual por keyframes;
- preservar rig, identidade visual e regras do canon da personagem.

O sistema deve permitir adaptar o mesmo rig a diferentes línguas sem reconstruir a personagem. Quando o motor de animação expõe controlos faciais, esta via é preferível a re-gerar frames inteiros.

### 5.3 Métricas e validação

Não declarar lip-sync aprovado apenas porque o motor devolveu um ficheiro. Guardar e validar:

- offset áudio/boca por segmento e drift ao longo do plano;
- cobertura de segmentos falados com boca visível;
- falhas de tracking e confiança do alinhamento;
- artefactos visuais e consistência temporal;
- revisão humana em amostras e em todos os outputs sinalizados.

Os limites numéricos de aceitação devem ser definidos por tipo de conteúdo, frame rate e método, e calibrados com um conjunto de referência. Não inventar um limiar universal antes de medir.

## 6. Modelo de dados e proveniência

Cada job deve guardar, no mínimo:

- `job_id`, `capability_id`, versão do contrato e estado;
- projeto, IP, saga, episódio, locale BCP 47 e versão editorial;
- IDs e SHA-256 de todos os inputs e outputs;
- provider, motor, versão, modelo/pesos e configuração efetiva;
- versão de código/configuração do adaptador;
- timestamps, duração, resolução, frame rate, sample rate e codecs relevantes;
- recursos usados e métricas de execução;
- licenças de código, pesos, datasets e assets aplicáveis;
- pessoa/voz/rosto envolvido, âmbito de consentimento, prova e validade;
- revisão humana, decisões editoriais e estado de aprovação;
- relação de derivação entre original, tradução, áudio, vídeo e edição localizada.

Os caminhos físicos não devem ser a identidade do artefacto. Usar IDs e storage gerido pelo Studio; caminhos e URLs não confiáveis não podem ser recebidos como destino de escrita pelos motores.

## 7. Consentimento, direitos e créditos

A autorização deve ser granular e verificável. Para clonagem vocal, voice conversion e lip-sync de pessoa real, registar titular, prova, finalidade, IP, personagens, idiomas/acentos, mercados, canais, duração, utilização comercial, derivados permitidos e revogação.

A permissão para uma voz em pt-PT não implica permissão para a sintetizar em inglês, nem para outra IP, personagem, campanha ou mercado. A permissão para usar uma gravação não implica permissão para clonar a voz. A permissão para usar vídeo não implica permissão para alterar o rosto.

A revogação bloqueia novas gerações e publicações e cria tarefas para identificar derivados afetados. Não se promete apagar cópias já legalmente distribuídas sem avaliar obrigações e capacidade de recolha.

Créditos devem distinguir voice donor, ator/intérprete, tradutor, adaptador, realizador de dobragem e operadores criativos. A atribuição segue a política aprovada e não é substituída pelo nome do provider.

## 8. Catálogo de ferramentas e modelos

Cada entrada deve conter:

- nome, fornecedor, homepage e repositório oficial;
- capacidade, versão fixada e compatibilidade de OS;
- método de instalação e dependências isoladas;
- requisitos CPU/GPU/VRAM/RAM/disco e drivers;
- origem de cada download, tamanho e SHA-256;
- licença do código, licença dos pesos/modelos e termos dos datasets separadamente;
- uso comercial permitido/restrito/desconhecido e atribuições exigidas;
- rede necessária, portas, permissões e diretórios acedidos;
- estado: discovered, compatible, install_pending, installed, verified, running, degraded, blocked ou removed;
- testes realizados, SHA do adaptador e data da última validação.

"Open source", "free download" e "modelo disponível" não significam automaticamente pesos livres para uso comercial. O Studio deve bloquear a utilização comercial quando a licença ou origem não estiver esclarecida.

## 9. Recursos, execução e segurança

- Uma fila central arbitra GPU e memória; jobs pesados não arrancam em paralelo sem orçamento de recursos.
- Detetar OS, CPU, GPU, VRAM, RAM, espaço livre e drivers antes de instalar ou descarregar modelos grandes.
- Definir limites por job, cancelamento cooperativo, timeout, limpeza e recuperação após crash.
- Isolar ambientes e diretórios; usar identidade de serviço/restrições OS para motores não confiáveis.
- Serviços locais escutam apenas em loopback e exigem autenticação em todas as operações.
- Não passar tokens em argumentos de linha de comandos nem registá-los em logs.
- Downloads são verificados antes de extração; arquivos comprimidos têm limites e proteção contra path traversal/zip bombs.
- Não instalar custom nodes, extensões ou scripts arbitrários automaticamente.
- Validar outputs antes de importar para storage editorial.
- Manter ComfyUI desativado enquanto vigorar a decisão de exclusão desta versão.

## 10. Estados de qualidade e gates editoriais

Separar os estados técnicos dos estados editoriais:

- técnico: queued, preparing, running, succeeded, failed, cancelled, degraded;
- artefacto: draft, needs_review, validated, frozen, superseded, revoked;
- editorial: pending, approved, rejected, blocked.

Uma geração bem-sucedida só significa que o motor terminou. Não significa que a tradução está correta, a voz tem consentimento, o vídeo está sincronizado ou o asset pode ser publicado.

## 11. Plano de implementação por fatias

### Fase A — segurança e base existente
1. Reconciliar a PR #119 com a main atual; corrigir sintaxe, confirmar autenticação real de todas as rotas TTS, output path server-owned e testes negativos/positivos.
2. Resolver isolamento de processos Windows: identidade separada/restricted token/AppContainer quando viável, ACLs e rede; não chamar sandbox ao que são apenas verificações Python.
3. Verificar lifecycle, crash recovery e instalação real dos motores existentes.

### Fase B — contratos e inventário
4. Inventariar serviços atuais de texto, tradução, imagem, voz, áudio, vídeo e render.
5. Definir schemas versionados de job, capability, model manifest e provenance.
6. Criar catálogo e deteção de hardware/licenças sem instalar novos motores.

### Fase C — localização de áudio
7. Implementar transcrição, diarização e alinhamento como capacidades independentes.
8. Ligar tradução real e aprovação por locale; remover/encapsular qualquer fake translation para que nunca seja anunciada como tradução concluída.
9. Integrar TTS/dobragem com casting, consentimento, créditos e áudio QA.

### Fase D — vídeo e lip-sync
10. Construir timeline de segmentos e tracks por locale.
11. Implementar primeiro sincronização viseme para personagens 2D/3D com um fixture controlado e rig de teste.
12. Avaliar um adaptador de lip-sync para vídeo real, com consentimento explícito e avaliação visual comparativa.
13. Integrar FFmpeg/render final, legendas, stems, loudness e export por locale.

### Fase E — imagem e produção integrada
14. Integrar motores de imagem suportados, com modelos/licenças/hardware validados.
15. Integrar edição de imagem e vídeo com proveniência, outputs privados e revisão.
16. Criar fluxos editoriais de ponta a ponta e testes em hardware real.

Cada fase é uma PR pequena, baseada na main atual, com CI no SHA final e revisão independente. Nenhuma fase implica merge automático.

## 12. Critérios de aceitação de lançamento

A capacidade só pode ser anunciada como operacional quando:
- instalação limpa e repetível foi executada no OS suportado;
- dependências e modelos estão fixados e verificados por hash;
- licença comercial de código, pesos e dados foi confirmada;
- hardware é compatível e recursos são limitados;
- todas as operações locais estão autenticadas e autorizadas;
- inputs/outputs são guardados por handles/IDs controlados pelo Studio;
- restart, stop, crash e cancelamento não deixam processos órfãos;
- texto/áudio/vídeo têm proveniência completa;
- consentimento e créditos foram verificados em todos os caminhos;
- tradução foi revista e aprovada por locale;
- áudio passa validação técnica e editorial;
- lip-sync passa testes automatizados e revisão visual humana;
- export final reproduz exatamente a edição congelada;
- E2E foi executado em hardware real e os resultados estão ligados ao SHA exato.

## 13. Estado conhecido e limites desta especificação

Na base auditada, existe um `video_service.py` que compõe slides/imagens com áudio através de FFmpeg. Isto não prova montagem não-linear completa, animação facial, dobragem ou lip-sync. Existem serviços de perfis vocais e requisitos multilingues, mas a presença desses componentes não prova geração multilingue de qualidade nem consentimento ponta a ponta.

A documentação de estado anterior identifica traduções simuladas; essa lacuna tem de ser reavaliada contra a main atual antes de qualquer declaração de capacidade. A PR #119 está Draft e não deve ser tratada como correção entregue. A PR #127 documenta a auditoria inicial dos motores locais.

Este documento define arquitetura e gates. Não implementa engines, não descarrega modelos, não altera produção e não autoriza ativar motores atualmente excluídos.
