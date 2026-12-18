# Arquitetura de dados do VideoHighlighter-Mototurismo

## Objetivo e princípios

Este documento especifica uma biblioteca persistente de momentos para
organizar, pesquisar, assistir, classificar e selecionar trechos dos vídeos
originais. A biblioteca é a fonte comum dos três formatos — documentário
cronológico, montagem cinematográfica e vídeos curtos — sem executar novamente
a extração de sinais a cada montagem.

Princípios da proposta:

1. **Uma análise compartilhada:** inferências e medições ligadas ao vídeo e aos
   modelos são reutilizadas. Alterar pesos, categorias, curadoria ou formato de
   saída não invalida a análise bruta.
2. **Dados brutos imutáveis:** resultados produzidos pelos detectores não são
   sobrescritos por ações editoriais ou correções humanas.
3. **Referência ao original:** momentos guardam intervalos no tempo-fonte do
   vídeo; não dependem de arquivos temporários de corte.
4. **Curadoria explícita:** favoritas, descartes, comentários e categorias
   manuais são dados da biblioteca, separados das evidências automáticas.
5. **Compatibilidade progressiva:** o cache JSON e a API atuais permanecem
   legíveis; uma adoção futura pode introduzir novos formatos sem exigir
   reanálise nem migrar os vídeos originais.
6. **CPU como contrato:** extração, classificação e renderização do fluxo
   Mototurismo devem selecionar CPU explicitamente, sem fallback silencioso para
   GPU.

Esta é uma especificação, não uma mudança de comportamento ou implementação.
Não altera `config.yaml`, dependências nem arquivos de vídeo.

## O que existe hoje

`collect_analysis_data` em `pipeline.py` monta um dicionário JSON com:

| Dado atual | Forma/limite relevante |
|---|---|
| `video_metadata` | `duration`, `fps`, `resolution`, `total_frames`, `file_size`; a resolução pode ser `"unknown"`. |
| `transcript` | `segments`, `language`, `cached_full_transcript`, `keyword_filtered`; segmentos podem estar filtrados por palavras-chave. |
| `keyword_matches` | Lista de correspondências calculadas pelo pipeline. |
| `objects` | Lista de `{timestamp, objects, count}`; `timestamp` é segundo inteiro. Eventos compostos são incorporados a esta lista. |
| `actions`, `actions_all` | Lista de `{timestamp, frame_id, action_id, confidence, action_name}`; seleção e stream completo têm semânticas distintas. |
| `scenes` | Intervalos `{start, end}` em segundos fracionários. |
| Movimento | `motion_events`, `motion_peaks`, `motion_stops` em segundos; `motion_curve` amostrada a cada meio segundo. |
| Áudio | `audio.peaks`, `audio.waveform`, `audio.loudness_bursts` e `audio.loudness_levels`; `audio_peaks` continua como alias legado. |
| Caixas e proveniência | `action_bboxes`, `object_bboxes` e `composed_event_names` são opcionais. |
| Envelope legado | `pipeline_version` e `cache_flags`; o cache externo ainda acrescenta caminho, hash, instante de gravação, `cache_version`, assinatura e parâmetros. |

O cache atual em `modules/media/video_cache.py` usa o schema de parâmetros
`analysis_v2`, o campo `pipeline_version` e `cache_version` `"1.1"`. O nome do
arquivo usa hash de caminho absoluto, tamanho e `mtime`, além de uma assinatura
dos parâmetros; não é um hash do conteúdo integral do vídeo. `save` grava JSON
atomicamente. `load` aceita entradas antigas e chama a migração de dados de
movimento existente.

O cache atual não é, por si só, a biblioteca de momentos:

- não define relações entre viagem, vídeo, snapshot e momento;
- não contém o estado de favoritos, descartes, comentários ou edições manuais;
- não grava a pontuação composta por segundo como artefato primário;
- pode conter transcrição filtrada, então não se deve tratá-la como transcrição
  integral;
- parâmetros de análise atuais incluem algumas opções que podem provocar
  assinaturas diferentes, mesmo que a nova arquitetura queira separar melhor
  análise e edição.

Também existem mecanismos reutilizáveis: `CategoryStore` e `CustomCategory`
em `llm/clip_categories.py`, pontuação de categorias em
`llm/category_scoring.py`, `chapterize` em `modules/segments/chapters.py`,
planejamento de reels em `modules/segments/reel_plan.py` e `Edl`/`Cut` em
`modules/media/edl.py`. O índice visual/embeddings não é atualmente parte do
objeto criado por `collect_analysis_data`; a biblioteca deve referenciar ou
persistir esse artefato separadamente, se for necessário reclassificar sem
recalcular embeddings.

## Separação conceitual

O fluxo de dados proposto contém quatro camadas independentes:

| Camada | Conteúdo | Alterável por curadoria? |
|---|---|---|
| **Análise** | Metadados do arquivo, transcrição, detecções, cenas, movimento, áudio, amostras e embeddings versionados. | Não. Uma nova execução compatível gera outro snapshot ou preenche dados ausentes de forma controlada. |
| **Classificação** | Categorias previstas, pontuações, evidências temporais e respetiva proveniência de modelo/regra. | Não manualmente; uma classificação nova é uma nova versão derivada. |
| **Curadoria** | Limites editados, categorias atribuídas manualmente, favorito, descarte e comentários. | Sim; são registos próprios, sem alterar a análise. |
| **Edição** | Seleção e ordem editorial, in/out usados, transições, enquadramento, texto, música e perfil de saída. | Sim; cada montagem é salva como projeto/versão independente. |

Assim, uma pontuação de seleção não é uma categoria nem uma característica
imutável do momento. Pesos pertencem a um perfil ou execução de classificação;
o dado bruto e a curadoria permanecem independentes.

## Modelo conceitual e relacionamentos

```text
Trip 1 ─── N VideoAsset 1 ─── N AnalysisSnapshot
                    │                    │
                    │                    ├── N ClassificationRun
                    │                    │       └── N CategoryAssignment automática
                    │                    │
                    └── N Moment ────────┘
                           ├── N CategoryAssignment manual
                           ├── N Comment
                           └── N EditItem ─── N EditProject

Category 1 ─── N CategoryAssignment
```

Uma viagem contém zero ou mais vídeos originais. Cada vídeo pode ter vários
snapshots quando muda a versão de schema, o modelo ou a cobertura de análise;
um snapshot concluído pode originar muitos momentos. Um momento referencia um
vídeo e, quando conhecido, o snapshot que forneceu a evidência que o originou.
Categorias têm vocabulário extensível e uma relação muitos-para-muitos com
momentos. Um mesmo momento pode ser reutilizado por vários projetos de edição,
e um projeto pode selecionar vários momentos.

### Entidades sugeridas

| Entidade | Campos principais | Regras |
|---|---|---|
| **Trip** | `id`, `name`, `date_start`, `date_end`, `notes`, `created_at`, `updated_at` | Agrupa gravações; datas e nome são metadados editáveis, não identificadores. |
| **VideoAsset** | `id`, `trip_id`, `original_path`, `display_name`, `duration`, `fps`, `width`, `height`, `file_size`, `mtime`, `content_fingerprint` | Representa o original sem copiá-lo ou modificá-lo. Caminho é localizável e pode mudar; o fingerprint, quando calculado, deteta substituição/movimentação com mais robustez que o cache atual. |
| **AnalysisSnapshot** | `id`, `video_id`, `schema_version`, `pipeline_version`, `created_at`, `source_fingerprint`, `analysis_key`, `parameters`, `model_versions`, `device`, `coverage`, `payload_ref` | Snapshot imutável e concluído; `payload_ref` aponta para o JSON/artefatos de análise. `coverage` indica sinais completos, parciais ou ausentes. |
| **Category** | `id`, `name`, `description`, `created_at`, `archived_at` | Categoria criada pelo utilizador, sem taxonomia fixa embutida. Nome não é chave e a categoria arquivada continua válida em projetos anteriores. |
| **Moment** | `id`, `video_id`, `snapshot_id`, `start_sec`, `end_sec`, `origin`, `review_state`, `is_favorite`, `is_discarded`, `created_at`, `updated_at` | `start_sec`/`end_sec` são limites curados no tempo-fonte; `origin` distingue deteção, seleção derivada e criação manual. Descarte é estado reversível, não exclusão física. |
| **CategoryAssignment** | `moment_id`, `category_id`, `source`, `confidence`, `evidence_ref`, `created_at`, `updated_at` | `source` identifica atribuição manual ou classificação automatizada; uma categoria pode ter ambas, sem apagar uma pela outra. `confidence` é opcional para marcação manual. |
| **Comment** | `id`, `moment_id`, `text`, `created_at`, `updated_at` | Comentário independente; pode haver mais de um por momento. |
| **EditProject** | `id`, `trip_id`, `format`, `title`, `profile`, `created_at`, `updated_at` | `format` discrimina documentário, cinematográfico ou short-form; regras do perfil não mudam o snapshot. |
| **EditItem** | `id`, `project_id`, `moment_id`, `position`, `source_start_sec`, `source_end_sec`, `transition`, `text`, `overrides` | Mantém a referência ao momento, mas pode usar subintervalo e ordem próprios para aquela edição. `overrides` contém apenas opções editoriais serializáveis. |

IDs opacos estáveis (UUID ou equivalente) evitam depender de nomes, caminhos e
posição na lista. Momentos podem sobrepor-se: a biblioteca não os força a
particionar o vídeo, pois uma mesma passagem pode representar acontecimentos
distintos ou admitir limites editoriais diferentes. A validação exige
`0 <= start_sec < end_sec <= duration`, com tolerância explícita de arredondamento.
Segundos fracionários são a referência temporal canónica; índices de frame são
metadados derivados, porque FPS variável e cortes reencodados tornam um índice
de frame insuficiente como identidade temporal.

## Proposta de `AnalysisSnapshot`

O snapshot deve ser um envelope versionado que mantém o payload de
`collect_analysis_data` e identifica inequivocamente a fonte, os produtores e
a cobertura. Exemplo conceitual (não é um formato obrigatório de serialização):

```json
{
  "snapshot_schema": "mototurismo-analysis/1",
  "snapshot_id": "id-estavel",
  "video_id": "id-do-original",
  "source": {
    "path_at_analysis": "/caminho/video.mp4",
    "size_bytes": 123,
    "mtime_ns": 123,
    "content_fingerprint": null
  },
  "analysis": {
    "pipeline_version": "1.0",
    "analysis_key": "chave-de-cache",
    "parameters": {},
    "models": {},
    "device": "CPU",
    "completed_at": "timestamp ISO-8601",
    "coverage": {
      "transcript": "complete",
      "objects": "complete",
      "actions": "complete",
      "visual_embeddings": "not_available"
    }
  },
  "payload": {
    "video_metadata": {},
    "transcript": {},
    "keyword_matches": [],
    "objects": [],
    "actions": [],
    "actions_all": [],
    "scenes": [],
    "motion_events": [],
    "motion_peaks": [],
    "motion_stops": [],
    "motion_curve": [],
    "audio": {},
    "action_bboxes": [],
    "object_bboxes": []
  }
}
```

O envelope distingue versões do schema de snapshots (`snapshot_schema`),
versões do pipeline e versões/identidades de modelos. `analysis_key` deve
representar somente os artefatos solicitados, parâmetros do detector e
identidade de modelo/ferramenta que os produzem. Configurações de corte,
pontuação editorial, categoria manual, comentários e renderização não pertencem
à chave. Quando há apenas cobertura parcial, a análise planeia apenas o
backfill dos sinais ausentes; não declara o snapshot completo por simples
presença de um campo.

O payload deve conservar campos e semânticas atuais para consumo por código
compatível. A normalização para tipos comuns JSON ocorre na fronteira de
serialização. Sinais com resoluções diferentes devem declarar explicitamente
unidade/índice temporal: deteções de objetos em segundo inteiro, curva de
movimento em meio segundo, eventos em timestamp fracionário, transcrição em
intervalos. Valores não devem ser arredondados ao converter o cache para o
snapshot.

O campo `visual_embeddings` acima é uma extensão planejada, não algo que
`collect_analysis_data` atualmente garante. Se os embeddings forem incluídos,
devem viver em artefato separado referenciado pelo snapshot, com modelo,
dimensão, timestamps e chave de cache próprios. Isto permite usar
`ClipFrameIndex` tanto para classificação de categorias como para estrutura
visual de capítulos sem recalcular a representação por perfil.

## Persistência e compatibilidade

### Recomendação

- Manter os vídeos originais no local definido pelo utilizador; a biblioteca
  guarda referência e metadados, nunca importa ou reescreve o material.
- Continuar a usar o cache de análise JSON como formato compatível de payload
  durante a transição. Cada snapshot pode apontar para o cache existente ou
  para um envelope JSON versionado; dados volumosos como embeddings podem usar
  arquivos próprios referenciados pelo snapshot.
- Introduzir um catálogo SQLite local para viagens, vídeos, snapshots,
  categorias, momentos, comentários e projetos/itens de edição. SQLite permite
  transações e chaves estrangeiras para os registos relacionados; o payload
  volumoso não precisa ser duplicado em linhas de banco.
- Guardar a base de dados e artefatos em diretório de biblioteca/cache
  configurável, separado dos originais e sem exigir uma localização fixa
  compartilhada entre sistemas operacionais. Backups da biblioteca devem
  incluir o SQLite e os artefatos referenciados, mas não precisam copiar os
  vídeos originais.

Não é necessário que o SQLite seja a única fonte de verdade de tudo: catálogo e
curadoria residem nele; snapshot/payload permanecem imutáveis e em arquivos
versionados. Uma referência quebrada ao payload deve ser um erro visível, não
um snapshot vazio interpretado como válido.

### Estratégia de transição

1. Ler caches legados pelo `VideoAnalysisCache` sem mudar o formato exigido por
   `run_highlighter`.
2. Criar/atualizar entidades de viagem e vídeo de forma idempotente e registar
   a referência ao cache e à assinatura atual como snapshot legado. Não copiar
   nem reescrever a análise no primeiro passo.
3. Escrever snapshots no schema novo apenas por uma camada adaptadora, mantendo
   os campos antigos no payload e permitindo leitores atuais e novos.
4. Preservar dados desconhecidos durante leitura/escrita, para não descartar
   campos introduzidos por versões anteriores ou pela edição Pro.
5. Migrar metadados e curadoria com migrações SQLite transacionais e numeradas;
   nunca alterar o payload original. Oferecer rollback lógico mantendo a cópia
   anterior até verificar a migração.
6. Fazer limpeza de artefatos órfãos separadamente, com referências verificadas
   e política explícita; não excluir automaticamente caches antigos, originais
   ou snapshots ainda referenciados.

### Versionamento e invalidação

Versionar separadamente: schema do catálogo, schema do snapshot, pipeline,
detectores/modelos e artefatos derivados. Uma alteração editorial não muda
nenhuma dessas versões. Uma atualização de modelo invalida apenas o artefato
produzido por esse modelo, deixando os outros sinais reutilizáveis.

A chave de análise futura deve combinar identidade do conteúdo (idealmente
fingerprint do arquivo completo, calculado uma vez e com custo de I/O explícito)
com detector/modelo/parâmetros requeridos. Como o hash atual é derivado de
caminho, tamanho e `mtime`, a camada nova deve revalidar a fonte e não assumir
que esse identificador equivale a conteúdo. Para evitar leitura integral a cada
abertura, armazenar metadados da última verificação e calcular fingerprint
quando criar o ativo ou quando tamanho/mtime mudarem; documentar o limite dessa
otimização.

## Categorias, pontuação, capítulos e EDL

### Categorias e classificações

`CustomCategory` já guarda nome, vetor de protótipo, exemplos, modelo e dados de
calibração; `CategoryStore` persiste categorias em JSON, e
`llm/category_scoring.py` retorna pontuações/regiões. Reutilizar esses
mecanismos como fonte de classificação visual, sem tornar a categoria parte da
análise bruta. Ligar nomes a IDs persistentes no catálogo e preservar os
metadados de modelo/exemplos necessários à compatibilidade do protótipo.

As categorias iniciais podem ser criadas pelo utilizador e modificadas ou
arquivadas. Exemplos de rótulos úteis no domínio incluem estradas e curvas,
paisagens, localidades, pontos de interesse, encontros, paradas, situações
inesperadas, pilotagem, amanhecer e pôr do sol. Não codificar essa lista como
enum fechado. Um momento aceita várias categorias; associações automáticas e
manuais coexistem e cada previsão guarda confiança, versão de classificador e
referência à evidência. Corrigir manualmente uma associação cria/atualiza a
associação curada, não falsifica a previsão original.

Reclassificar um snapshot já indexado pode ser apenas CPU e operações sobre
embeddings. O cache atual, entretanto, não garante que as representações visuais
estejam dentro de `collect_analysis_data`; a implementação precisa decidir e
testar o artefato indexado antes de prometer que mudar categoria nunca
redescodifica o vídeo.

### Pontuação e capítulos

Os arrays de pontuação por segundo são atualmente compostos em
`run_highlighter` e não são guardados por `collect_analysis_data`. A pontuação
deve passar a ser resultado derivado versionado, identificando pesos e sinais
usados, em vez de campo editável de `Moment`. Armazenar essa pontuação só é
necessário se o custo de recomputá-la justificar; nunca reutilizar score com
pesos/perfil incompatíveis.

`chapterize` consome duração, cenas e opcionalmente timestamps/embeddings, e
produz capítulos com limites e metadados. Tratar capítulos como agrupamentos
derivados de cenas ou candidatos a momentos, identificados pela versão do
algoritmo; título e texto editados pelo utilizador pertencem à camada curada.
O uso do índice visual em cache precisa ser explícito para que o fallback por
duração de shot não seja confundido com resultado visual.

### EDL e três saídas

`Edl` e `Cut` já modelam fontes, intervalos, transições, rótulos, texto, música,
dimensões, FPS e preenchimento. Cada projeto deve poder guardar um EDL
serializável associado às referências de momento, sem fazer do EDL uma cópia
dos dados de análise. O `EditItem` liga a seleção ao `Moment`, mantém
`position` para ordem da montagem e permite subintervalo próprio no tempo-fonte.
Isso distingue a ordem do documentário de uma ordem editorial como a abertura de
um short, mantendo sempre a referência temporal original.

| Formato | Dados reutilizados | Papel do perfil/EDL |
|---|---|---|
| Documentário cronológico | Momentos, cenas, capítulos e classificações do acervo. | Preservar ordem de captura, organizar capítulos e construir EDL cronológico. |
| Cinematográfico | Mesmos momentos, categorias e sinais visuais/qualidade. | Selecionar variedade visual, contexto e duração; criar sequência e parâmetros próprios. |
| Shorts / Reels | Mesmo acervo e intervalos-fonte. | Escolher hook/contexto/desenvolvimento/fecho, definir ritmo e proporção vertical; reordenar só conforme o perfil. |

Os três formatos consultam o mesmo snapshot e a mesma biblioteca, mas podem
ter diferentes seleções, limites, ordem, proporção e render. Gerar um formato
não altera favoritos, classificação ou outros projetos. O rendering EDL atual
tem interfaces que não devem ser presumidas CPU por default; um requisito
estrito de CPU exige passar e validar modo CPU em cada backend, incluindo
codificação.

## Implementação incremental proposta

1. **Formalizar contratos sem alterar o pipeline:** documentar os campos reais
   de `collect_analysis_data`, unidades e cobertura; definir identificadores,
   snapshot schema e adaptador legado.
2. **Criar catálogo e referências:** adicionar, em etapa futura, schema SQLite
   para viagem/vídeo/snapshot e associar o cache existente sem mover originais.
   Verificar idempotência e caminhos que mudam.
3. **Adicionar biblioteca de momentos:** persistir intervalos, estado de
   revisão/favorito/descarte, comentários e associações de categoria em tabelas
   separadas, com restrições temporais e chaves estrangeiras.
4. **Ligar análise e classificações:** criar momentos candidatos com proveniência
   e manter resultados do classificador separados de correções humanas. Garantir
   cache e reuso de embeddings/índices em CPU, ou declarar explicitamente quando
   não estão disponíveis.
5. **Salvar projetos de edição:** adaptar seleção/planeamento para referenciar
   momentos e serializar EDL por perfil, sem mudar os consumidores legados.
6. **Entregar formatos gradualmente:** validar primeiro montagem cronológica,
   depois seleção cinematográfica e, por fim, short-form; cada formato deve ser
   reexecutável a partir dos mesmos snapshots sem novas inferências.
7. **Consolidar compatibilidade e CPU:** só considerar a nova fronteira estável
   após leitura de caches legados, regressão do fluxo original e validação de
   inferência/render estritamente CPU.

## Riscos e decisões em aberto

| Risco | Tratamento recomendado |
|---|---|
| Cache atual varia com caminho/mtime e parâmetros que podem misturar análise e pontuação. | Separar chaves por artefato e verificar identidade do original; não alegar cache hit apenas por assinatura nominal. |
| Cache existente pode conter só transcrição filtrada ou cobertura parcial. | Persistir `coverage`; oferecer backfill do que falta e não rotular parcial como completo. |
| `collect_analysis_data` não inclui atualmente todos os arrays de score nem garante embeddings. | Declarar campos como ausentes até armazenamento e indexação serem implementados; não reconstruir score histórico com parâmetros desconhecidos. |
| Unidades e resoluções temporais diferentes. | Segundos fracionários como referência comum, unidade/resolução explícita no snapshot e tolerância documentada. |
| Arquivo original movido, removido ou substituído. | Separar ID estável do caminho, procurar/revincular original e mostrar snapshot como offline ou desatualizado. |
| SQLite e arquivos de análise divergem após falha. | Escritas atômicas para payload, transação de catálogo e recuperação/auditoria de referências órfãs. |
| Categorias ou modelos tornam-se obsoletos. | Arquivar categorias sem apagar histórico; classificar com versão de modelo e manter atribuições manuais. |
| EDL permite ordem diferente do tempo-fonte e subintervalos diferentes. | Guardar ambos: posição editorial no projeto e intervalo fonte no item. |
| CPU pode degradar tempo de inferência/renderização. | Reutilizar representações derivadas, reportar tempo e memória, limitar paralelismo de forma explícita e testar backend efetivo. |
| Snapshot cresce com waveform, caixas ou embeddings. | Payload externo referenciado, carregamento sob demanda e política de retenção sem apagar ativos referenciados. |

## Testes recomendados

### Contratos e migração

- Round-trip JSON do snapshot preserva tipos, precisão fracionária, campos
  opcionais e extensões desconhecidas.
- Adaptador lê caches `analysis_v2` e versões antigas de áudio/movimento sem
  apagar dados nem exigir nova inferência.
- Cache parcial declara cobertura correta; backfill adiciona apenas sinais
  ausentes e mantém os sinais já válidos.
- Mudança de nome de categoria, favorito, comentário ou perfil de edição não
  altera a chave nem o payload de análise.
- Mudança de arquivo/modelo/parâmetro de detector invalida o artefato
  correspondente; alteração apenas de configuração editorial não o invalida.
- Migrações SQLite são idempotentes, transacionais, preservam IDs e relatam
  referências a snapshots ausentes.

### Integridade da biblioteca

- IDs e chaves estrangeiras preservam ligações viagem-vídeo-snapshot-momento.
- Momentos aceitam múltiplas categorias e intervalos sobrepostos; impedem
  valores negativos, duração zero e fim além do vídeo.
- Ajustar in/out, marcar favorito/descarte, comentar ou corrigir categoria não
  modifica payload do snapshot nem previsões anteriores.
- Remover/arquivar categoria não elimina histórico de edição ou associação
  manual sem uma decisão explícita.
- Abrir um vídeo movido permite relocalização e detecta substituição do arquivo.

### Reuso de análise e edição

- Instrumentar detectores para provar uma análise e várias classificações/
  seleções sem inferência duplicada.
- Construir os três formatos a partir dos mesmos snapshots e confirmar que os
  projetos e EDLs não alteram a ordem/intervalos dos outros projetos.
- Testar EDL round-trip, ordem editorial, precisão dos limites e referência de
  cada corte ao vídeo/momento original.
- Reabrir biblioteca sem original disponível mantém metadados e curadoria e
  indica claramente que reprodução/render está indisponível.

### CPU e testes já existentes

- Forçar dispositivo CPU e verificar o dispositivo efetivo de inferência,
  indexação/classificação e encoder; erro de backend CPU não deve selecionar
  GPU silenciosamente.
- Validar que reclassificar a partir de embeddings não decodifica novamente o
  original e que snapshots sem embeddings reportam a necessidade de extração.
- Cobrir snapshots e relações com testes unitários de dados, mais integração
  pequena com um vídeo fixture para testar reprodução/EDL e custo CPU.

Os testes existentes em `tests/test_cache_survival.py`,
`tests/test_analysis_plan.py`, `tests/test_clip_categories.py`,
`tests/test_category_scoring.py`, `tests/test_chapters.py`,
`tests/test_reel_plan.py` e `tests/test_edl.py` cobrem partes reutilizáveis. A
implementação deve acrescentar testes para catálogo, curadoria, migração e
integração “uma análise, três formatos”; os testes atuais não demonstram por si
só esse contrato completo.

## Referências no código

- `pipeline.py`: `collect_analysis_data` e `run_highlighter`.
- `modules/media/video_cache.py`: `build_analysis_cache_params`,
  `VideoAnalysisCache`, gravação/leitura compatível e histórico de segmentos.
- `modules/report/analysis_plan.py`: planeamento de backfill de sinais.
- `llm/clip_categories.py` e `llm/category_scoring.py`: categorias ensinadas e
  classificação visual.
- `llm/clip_index.py`: índice visual e embeddings.
- `modules/segments/chapters.py`: capítulos a partir de cenas e assinaturas.
- `modules/segments/reel_plan.py`: planeamento de vídeo curto como EDL.
- `modules/media/edl.py`: `Cut`, `Edl`, parse/serialização/validação e render.
- `modules/system/device_utils.py`: seleção atual de dispositivo, que deverá
  ser tornada explicitamente CPU no fluxo Mototurismo.
