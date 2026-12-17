# Arquitetura do VideoHighlighter para Mototurismo

## Objetivo e conclusão

O `pipeline.py` já separa parcialmente análise e edição: detectores produzem
artefatos que são gravados no cache; em execuções posteriores, pesos e regras de
pontuação podem mudar sem repetir todos os detectores. A pontuação consolidada,
porém, é calculada dentro de `run_highlighter` e não é salva como artefato
primário. A seleção e o corte também estão acoplados à mesma execução.

Para gerar documentário cronológico, montagem cinematográfica e vídeos curtos a
partir de uma única análise, a direção recomendada é tornar explícita uma
fronteira entre **análise reutilizável**, **classificação/perfis** e
**montagem/renderização**. O cache existente é uma base, mas os critérios de
compatibilidade, os dados condicionais aos pesos e a identidade do vídeo
precisam ser tratados para garantir essa reutilização.

Esta análise não altera o comportamento atual. O processamento futuro descrito
aqui deve permanecer exclusivamente em CPU, inclusive inferência de modelos e
codificação.

## Arquitetura atual

### Fluxo de `pipeline.py`

O ponto de entrada principal é `run_highlighter` em `pipeline.py`. Recebe um
vídeo ou uma lista de vídeos, configurações de GUI/CLI, callbacks de progresso,
cancelamento e preview. Para uma lista, chama a si mesmo para cada vídeo.

1. **Preparação:** garante FFmpeg no `PATH`, carrega `config.yaml`, combina
   defaults com `gui_config`, valida entrada e opções e consulta duração/FPS.
   Um intervalo de tempo opcional é extraído para um arquivo temporário.
2. **Cache de análise:** monta a assinatura com
   `build_analysis_cache_params` e tenta carregar a análise compatível de
   `VideoAnalysisCache`. Verifica hash do arquivo, assinatura, duração,
   idioma/transcrição e cobertura das palavras-chave; aceita layouts antigos
   de áudio. Quando necessário, detectores ausentes podem ser recalculados
   ("backfill") e gravados sem substituir os demais dados válidos.
3. **Transcrição:** em cache miss, transcreve opcionalmente e procura palavras
   ou frases configuradas. Em cache hit, reutiliza o texto e pode repetir a
   busca de palavras-chave.
4. **Cenas e movimento:** se os pesos relacionados pedem esses sinais, executa
   `detect_scenes_motion_optimized`; extrai cenas, eventos, picos, curva de
   movimento e paradas repentinas. `analysis_plan` decide se um cache antigo
   precisa de backfill.
5. **Áudio:** reutiliza ou calcula picos e waveform. Quando configurado,
   detecta eventos de loudness e níveis por segundo. O waveform também pode ser
   calculado para a timeline mesmo sem pontuação de áudio.
6. **Objetos e eventos compostos:** detecta objetos configurados com o backend
   da visão; regras de `modules/rules/compose_events.py` derivam eventos de
   relações espaciais a partir das detecções e caixas disponíveis.
7. **Ações:** executa reconhecimento via `modules/vision/action_siglip.py`,
   normaliza resultados, agrupa detecções em sequências e seleciona sequências
   por tipo. A lista selecionada e o stream completo são diferenciados no
   cache.
8. **Persistência da análise:** em uma análise nova, `collect_analysis_data`
   normaliza e agrega transcrição, objetos, ações, cenas, movimento, áudio,
   waveform, caixas e metadados; `VideoAnalysisCache.save` grava JSON.
9. **Sinais auxiliares e pontuação:** resolve intervalos a evitar, carrega ou
   mede expressões faciais quando aplicável e constrói arrays de pontuação
   por segundo. Soma os sinais, aplica boost de múltiplos sinais e zera
   segundos proibidos.
10. **Seleção:** com `CLIP_TIME > 0`, chama
    `select_fixed_window_segments`; com `CLIP_TIME == 0`, chama
    `build_auto_segments`. Ordena cronologicamente, aplica opcionalmente
    penalidade de qualidade e remove intervalos proibidos.
11. **Relatório e cache da montagem:** pode gravar relatório HTML/JSON
    (`modules/report/highlight_report.py`) e registra segmentos, metadados e
    estatísticas via `save_highlight_segments`. `report_only` retorna os
    segmentos sem renderizar.
12. **Renderização e pós-processamento:** corta/concatena com FFmpeg e
    `modules/media/video_cutter.py`, opcionalmente aplica música e legendas e
    abre a timeline. Ao final atualiza progresso, limpa temporários e retorna
    o caminho de saída.

O caminho de erros/cancelamento é tratado em `run_highlighter`; por isso,
introduzir novos perfis diretamente nessa função ampliaria o acoplamento entre
inferência, seleção e escrita de arquivos.

### Módulos e responsabilidades principais

| Módulo | Responsabilidade atual |
|---|---|
| `pipeline.py` | Orquestra análise, cache, pontuação, seleção, relatório e corte de um vídeo. |
| `modules/media/video_cache.py` | Assinaturas, leitura/gravação JSON atômica, análise em cache e histórico de highlights. |
| `modules/report/analysis_plan.py` | Identifica detectores condicionados por pesos e planeja backfill em cache. |
| `modules/segments/highlight_select.py` | Ranqueia segundos e escolhe janelas fixas; também permite excluir/substituir segmentos. |
| `modules/segments/auto_segments.py` | Converte sinais em regiões de duração variável, mescla e seleciona por orçamento. |
| `modules/report/highlight_report.py` | Cria o relatório explicativo, curvas, sinais, segmentos e dados para inspeção. |
| `modules/segments/chapters.py` | Particiona cenas em capítulos; usa assinaturas CLIP somente se já houver índice em cache. |
| `modules/segments/reel_plan.py` | Organiza clips em reel curto com hook, contexto, escalada e payoff; retorna um EDL. |
| `modules/media/edl.py` | Modelo serializável de cortes e interface de validação/renderização para edições compostas. |
| `modules/segments/auto_pipeline.py` | Orquestra job de ingestão, música, highlights, combinação e mixagem com retomada. |
| `modules/media/transitions.py` | Transições, enquadramento/tamanho de saída e renderização associada ao EDL. |
| `modules/vision/*`, `modules/audio/*` | Detectores e extração de sinais visuais/sonoros consumidos pelo pipeline. |

## Fluxo e formatos dos dados

### Dados de análise

`collect_analysis_data` em `pipeline.py` produz um `dict` serializável em JSON.
Os dados são **resultados dos detectores**, não uma edição pronta:

| Campo | Forma armazenada | Observação |
|---|---|---|
| `video_metadata` | duração, FPS, resolução, total de frames e tamanho | Resolução pode estar como `"unknown"` nesta coleta. |
| `transcript.segments` | lista de dicionários com início/fim/texto e metadados | Pode ser completa ou filtrada por palavras-chave. |
| `objects` | lista de `{timestamp: segundo inteiro, objects: [nome], count}` | Uma entrada por segundo com detecções. |
| `actions`, `actions_all` | lista de `{timestamp, frame_id, action_id, confidence, action_name}` | `actions_all` guarda o stream completo quando fornecido. |
| `scenes` | lista de `{start, end}` em segundos (float) | Também funciona como base para cenas/planos. |
| `motion_events`, `motion_peaks`, `motion_stops` | listas de timestamps em segundos | `motion_curve` é uma série amostrada a cada meio segundo. |
| `audio.peaks` | timestamps em segundos | Mantém também o alias legado `audio_peaks`. |
| `audio.waveform` | amostras usadas na timeline | Waveform de exibição, não é a pontuação por segundo. |
| `audio.loudness_bursts` | eventos com intervalo temporal | Eventos, em vez de curvas longas. |
| `audio.loudness_levels` | lista de floats, um nível por segundo | Cacheada para evitar nova leitura do áudio. |
| `object_bboxes`, `action_bboxes` | listas de caixas/dados por frame | Incluídas quando disponíveis; usadas em visualização/relatório. |
| `keyword_matches`, `composed_event_names` | resultados de busca e nomes de eventos derivados | Eventos compostos são incorporados a `objects`. |

### Pontuação por segundo

Durante a execução, `run_highlighter` cria arrays NumPy de float com
`int(video_duration) + 1` posições. São produzidos arrays por sinal:
`scene_score`, `motion_event_score`, `motion_peak_score`, `motion_stop_score`,
`audio_score`, `loudness_burst_score`, `keyword_score`, `beginning_score`,
`ending_score`, `object_score`, `action_score` e `face_score`.

O array `score` é a soma desses componentes. Sobre ele é aplicado o boost de
múltiplos sinais e, se necessário, o zeramento de segundos proibidos. É o score
final consumido pelos seletores. Pontuações podem ser valores fracionários
(por exemplo, ações com multiplicador de confiança); portanto, a interface de
futuro cache deve manter float e associar índice ao segundo, sem truncar.

**O array composto não é incluído em `collect_analysis_data`.** O relatório
serializa uma curva como `curves.score_per_second`, arredondada a três casas.
O cache da montagem salva segmentos e estatísticas agregadas, mas não a série
completa nem todos os arrays por sinal. Assim, ao reabrir o cache, o pipeline
recalcula a pontuação com os dados brutos armazenados e os pesos correntes.

## Cache existente

- `build_analysis_cache_params` cria os parâmetros que identificam a análise.
  Inclui schema (`analysis_v2`), modelo/idioma de transcrição, palavras-chave,
  objetos, ações, amostragem, configuração de detectores e intervalo de tempo.
  Os pesos de pontuação são, em geral, separados da assinatura para permitir
  reclassificar ou pontuar de novo sem refazer a análise.
- A chave do vídeo é SHA-256 de caminho absoluto, tamanho e `mtime`, não do
  conteúdo integral. O arquivo fica em
  `<cache>/<video_hash>.<signature>.cache.json`; há também caminho legado sem
  assinatura.
- `save` grava JSON por arquivo temporário e `os.replace`. `load` confere hash,
  conclusão, presença de uma estrutura de análise, assinatura e atualiza dados
  antigos de movimento quando possível.
- `analysis_plan` trata o caso em que um detector foi desativado quando o cache
  foi criado e seus dados faltam. Ele pode ser executado novamente se os novos
  pesos passarem a depender desses dados.
- A coleção de segmentos do pipeline chama `save_highlight_segments`, que
  agrega `highlight_history`, `highlight_segments` e `highlight_metadata` à
  entrada de análise. Para cada execução conserva até dez versões. A classe
  também define `load_highlight_segments` usando o diretório `highlights/`;
  essa API é distinta do caminho de gravação acima.
- O cache de análise não é uma promessa automática de análise única: uma
  assinatura diferente cria outra entrada; alterações de identidade/mtime,
  intervalos temporários ou campos da assinatura podem provocar uma nova
  análise. Além disso, pontos zerados podem impedir certos dados de serem
  gerados, apesar dos mecanismos de backfill existentes.

## Pontos de extensão recomendados

### 1. Separar resultado de análise dos formatos editoriais

Definir uma fronteira interna explícita e serializável entre:

1. `AnalysisSnapshot`: metadados, deteções, curvas e fronteiras temporais;
2. classificação especializada derivada, em nível de segundo ou cena;
3. seletores de formato que recebem o snapshot e um perfil editorial;
4. um plano de edição/EDL e um renderer independentes.

O objetivo não é executar `run_highlighter` três vezes com configurações
diferentes. Executa-se a análise uma vez; cada perfil consome o mesmo snapshot e
gera uma seleção/EDL distinta. Na implementação, manter inicialmente
compatibilidade com `run_highlighter` e o cache atual, extraindo módulos puros
que recebam dados e devolvam resultados.

### 2. Classificação especializada

O ponto de junção mais simples é após a geração/reutilização das deteções, mas
antes da pontuação final. Pode-se derivar classes e evidências por segundo ou
por cena, sem alterar os detectores gerais. Separar:

- **extração compartilhada:** frames/embeddings ou sinais usados por todos os
  perfis, calculados uma só vez e reutilizados;
- **classificação de momentos:** categorias definidas pelo usuário, confiança,
  intervalo temporal e proveniência;
- **pesos por perfil:** regras de seleção aplicadas à classificação, sem
  confundir rótulo/classificador com intenção editorial.

`modules/vision/action_siglip.py`, `llm/clip_index.py`,
`llm/clip_categories.py` e `modules/segments/shot_type.py` são pontos de
partida existentes para investigar/reutilizar. A escolha de modelo ou nova
inferência precisa oferecer execução CPU, e os artefatos derivados precisam de
versão de modelo e chave de cache próprias.

### 3. Seleção e edição dos formatos

| Formato | Base existente | Extensão sugerida |
|---|---|---|
| Documentário cronológico | `modules/segments/chapters.py`, `script_plan.py`, `edl.py` | Particionar a viagem em capítulos/cenas na ordem capturada; selecionar por beat, duração e sinal sem reordenar o tempo. Gerar EDL editável antes de renderizar. |
| Cinematográfico | `highlight_select.py`, `auto_segments.py`, `clip_quality.py`, sinais do relatório | Um perfil de seleção que favorece momentos visuais/estáveis e contexto de cena; combina pontuação especializada, qualidade e variedade, mantendo in/out em cortes válidos. |
| Shorts / Reels | `modules/segments/reel_plan.py`, `edl.py`, `transitions.py` | Reaproveitar cenas/segmentos classificados como fontes, mas parametrizar estrutura, ritmo, duração e saída vertical; renderizar um EDL com tamanho/enquadramento apropriado. `plan_reel` já recebe clips, scores, opções de forma/ritmo e devolve EDL. |

Os três formatos devem receber exatamente o mesmo objeto de análise; a
configuração específica de seleção/renderização não deve invalidar os dados de
inferência. Um renderer comum (`render_edl`) pode fazer a edição final, deixando
o EDL representar diferenças de ordem, intervalos, transições, texto, música e
tamanho de saída.

### 4. CPU como contrato de execução

O pipeline atual chama `check_gpu_availability` e
`modules.system.device_utils.detect_best_device`; detectores escolhem entre
backends e dispositivos, incluindo `AUTO` do OpenVINO. Portanto, “suportar CPU”
não equivale a garantir CPU. Para a versão Mototurismo:

- centralizar uma opção/decisão explícita `CPU` antes de construir qualquer
  detector ou encoder;
- propagar essa escolha para visão, áudio/transcrição, embeddings e render;
- não permitir fallback silencioso para GPU quando o backend CPU falhar;
- registrar dispositivo efetivo e versão de modelo no snapshot/cache;
- manter limites de memória/threads configuráveis apenas se necessários e
  testar que a saída continua reproduzível no backend CPU.

Esta tarefa não altera `config.yaml`, dependências nem implementação.

## Riscos de integração

1. **Análise condicionada à seleção atual:** pontos e filtros influenciam quais
   detectores são executados. Um perfil novo pode solicitar dados ausentes do
   cache; usar `analysis_plan` ou ampliar a análise compartilhada com cuidado.
2. **Assinaturas não equivalentes a conteúdo:** caminhos diferentes do mesmo
   vídeo e arquivos temporários por intervalo podem gerar caches separados; a
   identidade atual também depende de tamanho e `mtime`.
3. **Configurações na assinatura:** transcrição, palavras-chave, objetos,
   ações e amostragem alteradas podem provocar nova análise. Rever quais
   dependem realmente do perfil editorial, sem reduzir invalidação necessária.
4. **Schema e compatibilidade:** cache usa `analysis_v2`/`pipeline_version`
   e aceita layouts antigos. Novos campos/curvas devem ter versão, defaults e
   migração/testes; não se deve gravar score composto sem registrar todos os
   pesos e parâmetros que o produziram.
5. **Resolução temporal:** parte dos sinais é por segundo, movimento tem
   resolução de meio segundo, eventos têm timestamps contínuos e cortes podem
   ser fracionários. Normalizar sem perder precisão e respeitar duração/FPS.
6. **Ordenação e sincronização:** o documentário exige cronologia; reel pode
   realocar o hook. Distinguir ordem editorial de timestamps-fonte no EDL.
7. **Aspect ratio e saída:** footage de moto pode ser horizontal/vertical; o
   `Edl` admite `width`, `height` e `fill`, mas o novo fluxo deve testar crop,
   rotação, FPS, áudio e transições em vídeos reais.
8. **Custos de classificação:** classificação por frame pode tornar o fluxo
   lento em CPU. Reutilizar amostras/embeddings entre formatos e nunca inferir
   de novo para cada exportação.
9. **Ação e objetos no cache:** listas selecionadas e brutas têm semânticas
   distintas; alterar filtros sem distinguir as duas pode fazer detecções
   desaparecer ou pontuar de forma inconsistente.
10. **Integração/edição compartilhada:** `pipeline.py` tem compatibilidade
    histórica e é parte do projeto-base. Preferir novos módulos e manter
    alterações na orquestração pequenas, verificando também superfícies que
    consumam EDL, cache ou timeline.

## Testes existentes relacionados

| Arquivo | Cobertura útil |
|---|---|
| `tests/test_analysis_plan.py` | Gates por peso, dados vazios, backfill de movimento/áudio/ações e invariantes das assinaturas. |
| `tests/test_cache_survival.py` | Proteção contra cache stub, preservação da análise, gravação atômica e entradas de vídeo alterado. |
| `tests/test_highlight_select.py` | Ranking por score/confiança, duração, cobertura, não sobreposição, exclusão e troca de segmentos. |
| `tests/test_auto_pipeline.py` | Retomada de etapas, persistência de job, cancelamento e integração de ingestão/edição com runner substituível. |
| `tests/test_reel_plan.py` | Estrutura, duração, ordem, ritmo, score de hook, música, variedade e planejamento de reel. |
| `tests/test_chapters.py` | Capítulos cronológicos, fronteiras em cenas, fallback e serialização. |
| `tests/test_shot_boundaries.py`, `tests/test_scene_cuts.py` | Limites de cenas e cortes. |
| `tests/test_edl.py`, `tests/test_timeline_export.py`, `tests/test_capcut_draft.py` | Modelo/render/exportação de edições para formatos externos. |
| `tests/test_clip_categories.py`, `tests/test_category_scoring.py` | Protótipos/categorias e pontuação visual reutilizável. |
| `tests/test_clip_quality.py`, `tests/test_motion_curve.py`, `tests/test_vocal_signals.py` | Sinais auxiliares de qualidade, movimento e áudio. |
| `tests/test_pipeline_legacy_imports.py`, `tests/test_pipeline_timer_scope.py` | Compatibilidade de imports e escopo do timer do pipeline; não exercitam a análise completa. |

Os testes existentes cobrem várias peças isoladas, mas não foi identificado um
teste integrado que demonstre: **uma análise em cache, três perfis de edição,
nenhuma inferência duplicada e execução estritamente CPU**. Esse deve ser um
critério de aceitação da implementação.

## Proposta incremental

1. **Formalizar os dados atuais:** documentar/especificar schema JSON e índices
   temporais de `AnalysisSnapshot`; adicionar testes de round-trip e de
   compatibilidade sem mudar a saída atual.
2. **Estabilizar identidade e cache:** definir identidade para original e
   intervalos, separar parâmetros de análise dos de edição e introduzir versão
   de snapshot/classificador. Cobrir cache hit/miss, invalidação e backfill.
3. **Extrair pontuação:** mover a soma dos arrays para função/módulo puro que
   receba snapshot e configuração de classificação/pesos e devolva score e
   sinais por segundo. Validar igualdade exata ou tolerância explícita com o
   comportamento atual.
4. **Adicionar classificação especializada:** produzir evidência temporal
   reutilizável, usando categorias fornecidas pelo usuário; cachear uma única
   vez os embeddings/sinais intermediários em CPU e testar falsos positivos,
   confiança e fronteiras de cena.
5. **Implementar perfis separáveis:** criar seletores puros para documentário,
   cinematográfico e short-form que recebam o mesmo snapshot, com testes de
   cronologia, variedade, duração, limites de plataforma e deterministicidade.
6. **Compor EDL e renderizar:** converter cada plano em EDL, testar render,
   áudio, transitions, crop vertical e exportações; preservar o fluxo atual de
   `run_highlighter` como consumidor/compatibilidade enquanto os novos caminhos
   são validados.
7. **Validar execução CPU e integração:** forçar CPU centralmente, instrumentar
   contagem de inferências e executar um teste end-to-end que analise uma vez,
   gere três saídas e confirme que as execuções seguintes reutilizam os mesmos
   artefatos.

## Referências principais

- `pipeline.py`
- `modules/media/video_cache.py`
- `modules/report/analysis_plan.py`
- `modules/report/highlight_report.py`
- `modules/segments/highlight_select.py`
- `modules/segments/auto_segments.py`
- `modules/segments/chapters.py`
- `modules/segments/reel_plan.py`
- `modules/segments/script_plan.py`
- `modules/media/edl.py`
- `modules/system/device_utils.py`
- `modules/media/transitions.py`
