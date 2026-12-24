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
| **Análise** | Metadados do arquivo, transcrição, detecções, cenas, movimento, áudio, amostras e embeddings versionados. | Não. Snapshot concluído é imutável; backfill publica um novo snapshot derivado. |
| **Classificação** | Categorias previstas, pontuações, evidências temporais e proveniência de modelo/regra. | Não; cada execução é um registo derivado e preservado no histórico. |
| **Curadoria** | Limites editados, categorias atribuídas manualmente, favorito, descarte e comentários. | Sim; são registos e eventos próprios, sem alterar análise ou previsões automáticas. |
| **Edição** | Seleção e ordem editorial, in/out usados, transições, enquadramento, texto, música e perfil de saída. | Sim; cada montagem é salva como projeto/versão independente. |

Assim, uma pontuação de seleção não é uma categoria nem uma característica
imutável do momento. Pesos pertencem a um perfil ou execução de classificação;
o dado bruto e a curadoria permanecem independentes.

## Modelo conceitual e relacionamentos

```text
Trip 1 ─── N VideoAsset 1 ─── N AnalysisSnapshot
                    │                    ├── N ArtifactRef ─── N AnalysisArtifact
                    │                    ├── N MomentEvidence
                    │                    └── N ClassificationRun
                    │                              └── N ClassificationResult
                    │                                        └── N ClassificationMatchReview
                    │                                                  └── 0..1 Moment
                    └── N Moment 1 ─── N MomentEvidence
                           ├── N ManualCategoryAssignment
                           ├── N CurationEvent
                           ├── N Comment
                           └── N EditItem ─── N EditProject

Category 1 ─── N ClassificationResult
Category 1 ─── N ManualCategoryAssignment
CategorySetRevision 1 ─── N ClassificationRun
```

Uma viagem contém zero ou mais vídeos originais. Cada vídeo pode ter vários
snapshots imutáveis; um snapshot derivado pode apontar para o snapshot anterior
e reutilizar referências a artefatos ainda compatíveis. Uma execução de
classificação consome um snapshot e produz resultados imutáveis, que podem ser
associados a momentos já existentes, sem criar um momento por rótulo. Evidências
de análise e limites curados são entidades distintas. Categorias têm
vocabulário extensível; associações automáticas e manuais são separadas. Um
mesmo momento pode ser reutilizado por vários projetos de edição, e um projeto
pode selecionar vários momentos.

### Entidades sugeridas

| Entidade | Campos principais | Regras |
|---|---|---|
| **Trip** | `id`, `name`, `date_start`, `date_end`, `notes`, `created_at`, `updated_at` | Agrupa gravações; datas e nome são metadados editáveis, não identificadores. Datas aceitam `YYYY-MM-DD` (data ISO válida) ou `null`. |
| **VideoAsset** | `id`, `trip_id`, `original_path`, `display_name`, `duration`, `fps`, `width`, `height`, `file_size`, `mtime`, `content_fingerprint`, `active_snapshot_id` | Representa o original sem copiá-lo ou modificá-lo. Caminho é localizável e pode mudar; o fingerprint deteta substituição/movimentação. `active_snapshot_id` aponta para a versão validada em uso e pode ser trocado atomicamente. |
| **AnalysisSnapshot** | `id`, `video_id`, `parent_snapshot_id`, `schema_version`, `pipeline_version`, `created_at`, `source_fingerprint`, `analysis_key`, `parameters`, `model_versions`, `device`, `coverage`, `artifact_refs`, `payload_ref`, `content_checksum`, `validation_state` | Assim que `completed`, inclusive com cobertura parcial, é imutável. Apenas `validated` pode ser ativado; isso ocorre pelo ponteiro em `VideoAsset`, nunca por editar o snapshot. |
| **AnalysisArtifact** | `id`, `video_id`, `kind`, `artifact_key`, `source_fingerprint`, `model_id`, `preprocessing_version`, `sampling`, `format_version`, `timestamps_ref`, `data_ref`, `dimension`, `dtype`, `checksum`, `created_at` | Artefato imutável e reutilizável, independente de snapshots; key inclui fonte e parâmetros necessários para determinar compatibilidade. |
| **ArtifactRef** | `snapshot_id`, `artifact_id`, `role`, `coverage` | Liga o snapshot aos artefatos usados para compô-lo; referências compartilhadas não transferem propriedade nem permitem mutação. |
| **Category** | `id`, `name`, `description`, `created_at`, `archived_at` | Categoria criada pelo utilizador, sem taxonomia fixa embutida. Nome não é chave e a categoria arquivada continua válida em projetos anteriores. |
| **CategorySetRevision** | `id`, `created_at`, `content_checksum`, `category_prototypes_ref` | Snapshot imutável dos IDs, nomes e protótipos usados numa classificação. Renomear/editar categorias cria revisão nova e não muda execuções anteriores. |
| **Moment** | `id`, `video_id`, `created_at`, `updated_at`, `review_state` | Identidade permanente, independente de snapshot, categoria, score ou classificador. Limites atuais são estado de curadoria separado; um momento manual também não depende de previsão. |
| **MomentEvidence** | `id`, `moment_id`, `snapshot_id` (opcional), `source_type`, `source_ref`, `detected_start_sec`, `detected_end_sec`, `provenance`, `created_at` | Evidência automática ou humana imutável com intervalo observado e proveniência. Novas deteções acrescentam evidências e não sobrescrevem limites curados. |
| **MomentCuration** | `moment_id`, `start_sec`, `end_sec`, `is_favorite`, `is_discarded`, `updated_at`, `revision` | Estado curado atual e reversível, sempre temporalmente validado contra o vídeo original. Cada alteração também gera evento de auditoria. |
| **ClassificationRun** | `id`, `video_id`, `input_snapshot_id`, `classifier_family`, `classifier_version`, `category_set_revision`, `parameters`, `thresholds`, `input_artifact_refs`, `device`, `status`, `started_at`, `completed_at`, `error_ref`, `results_checksum` | Uma execução consome um snapshot imutável. Estado: `running`, `completed`, `failed` ou `cancelled`; só `completed` produz resultados consultáveis. Registos concluídos não são alterados; nova tentativa cria novo ID. |
| **ClassificationResult** | `id`, `run_id`, `category_id`, `detected_start_sec`, `detected_end_sec`, `confidence`, `evidence_ref`, `proposed_moment_id`, `match_status`, `created_at` | Resultado automático imutável ligado à execução e categoria. `match_status`: `proposed`, `ambiguous` ou `unmatched`; proposta pode ser nula e não é confirmação de identidade. |
| **ClassificationMatchReview** | `id`, `result_id`, `moment_id`, `decision`, `actor`, `created_at`, `supersedes_id`, `reason` | Associação/revisão independente com decisão `accept`, `reject` ou `unresolved`. Confirmação humana não altera o resultado automático; correções posteriores acrescentam outra revisão. |
| **ManualCategoryAssignment** | `id`, `moment_id`, `category_id`, `action`, `created_at`, `updated_at`, `supersedes_id` | Atribuição curada (`add`/`remove`) distinta de previsões; alterações preservam a versão anterior em auditoria. Não requer confiança automática. |
| **CurationEvent** | `id`, `moment_id`, `actor`, `field`, `old_value`, `new_value`, `created_at`, `reason` | Log append-only de alterações de limites, favoritos, descarte, estado de revisão e categorias manuais. |
| **Comment** | `id`, `moment_id`, `text`, `created_at`, `updated_at` | Comentário independente; pode haver mais de um por momento. |
| **EditProject** | `id`, `trip_id`, `format`, `title`, `profile`, `created_at`, `updated_at` | `format` discrimina documentário, cinematográfico ou short-form; regras do perfil não mudam o snapshot. |
| **EditItem** | `id`, `project_id`, `moment_id`, `position`, `source_start_sec`, `source_end_sec`, `transition`, `text`, `overrides` | Mantém a referência ao momento, mas pode usar subintervalo e ordem próprios para aquela edição. `overrides` contém apenas opções editoriais serializáveis. |

IDs opacos estáveis (UUID ou equivalente) evitam depender de nomes, caminhos,
classificações e posição na lista. `Moment.id` é criado uma vez e nunca deriva
de intervalo/categoria; limites detectados pertencem a `MomentEvidence`, e os
limites escolhidos para assistir/editar pertencem à revisão atual de
`MomentCuration`. Assim, uma nova classificação não substitui nem renomeia o
momento.

Para ligar resultados novos a momentos existentes, primeiro exigir o mesmo
`video_id` e identidade compatível da fonte; depois comparar interseção temporal
sobre união (IoU) dos intervalos detectados e compatibilidade da proveniência
temporal (cena/shot/evento ou âncora de frames, quando existente). A política
versionada de matching define limiar de IoU, tolerância temporal e margem de
desempate; classificação/categoria não participa da identidade. Uma proposta
automática só pode apontar para um único melhor candidato acima do limiar e com
margem suficiente em relação ao segundo. Nenhuma correspondência ou múltiplos
candidatos próximos resulta em `unmatched`/`ambiguous` e requer revisão humana.
A proposta não altera o momento nem sua identidade. Revisão, rejeição, fusão ou
divisão manual cria registo/evento auditável; não fundir, dividir nem criar
substituto silenciosamente. Se uma decisão editorial criar identidade nova,
preservar os IDs anteriores e registar explicitamente a relação entre eles.

Momentos podem sobrepor-se: a biblioteca não os força a particionar o vídeo.
A validação exige `0 <= start_sec < end_sec <= duration`, com tolerância
explícita de arredondamento. Segundos fracionários são a referência temporal
canónica; índices de frame são metadados derivados, porque FPS variável e
cortes reencodados tornam um índice de frame insuficiente como identidade.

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
    "parent_snapshot_id": null,
    "validation_state": "validated",
    "parameters": {},
    "models": {},
    "device": "CPU",
    "completed_at": "timestamp ISO-8601",
    "content_checksum": "sha256:...",
    "coverage": {
      "transcript": "complete",
      "objects": "complete",
      "actions": "complete",
      "visual_embeddings": "not_available"
    },
    "artifact_refs": []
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
versões do pipeline e versões/identidades de modelos. Snapshot em construção
pode ter estado operacional fora do catálogo publicado; somente depois de
serialização, validação de schema/cobertura, verificação de checksums e
compatibilidade de fonte/artefatos torna-se `completed`. Só é elegível para
ativação se a validação confirmar a cobertura exigida pelo consumidor. Uma vez
concluído, payload, metadados de proveniência e referências são imutáveis;
`validation_state` e o checksum fazem parte desse registo final.
O banco reforça os invariantes do snapshot e da correspondência do fingerprint
por triggers; a aplicação também calcula e revalida os checksums do payload.
Como o payload é um arquivo externo ao SQLite, ele deve ser tratado como
imutável pela aplicação: pode ser alterado externamente entre operações, e o
banco não pode calcular SHA-256 desse arquivo nem impedir alterações externas.

Backfill nunca edita um snapshot concluído. Produz um novo snapshot derivado
com novo `id`, `parent_snapshot_id` apontando para a base, nova cobertura e
novo checksum. O novo snapshot pode reutilizar `AnalysisArtifact` compatíveis
por referência, e só recalcula sinais ausentes ou incompatíveis. A ativação é
um ponteiro mutável no nível de `VideoAsset`, atualizado explicitamente após
validar que o novo snapshot cobre os requisitos do consumidor, referencia a
mesma fonte e tem payload legível/checksums íntegros. Em falha, o snapshot
anterior continua ativo; a tentativa não concluída é preservada como falha
diagnosticável ou descartada pela política de retenção, nunca apresentada como
sucesso. Uma análise de outro conteúdo não é backfill: inicia uma nova cadeia.

`analysis_key` representa somente os artefatos pedidos, parâmetros de detector
e identidade de modelo/ferramenta que os produzem. Configurações de corte,
pontuação editorial, categoria manual, comentários e renderização não pertencem
à chave. Estados `complete`, `partial` ou `not_available` pertencem à cobertura
de cada snapshot concluído; `partial` não autoriza mutação posterior.

O payload deve conservar campos e semânticas atuais para consumo por código
compatível. A normalização para tipos comuns JSON ocorre na fronteira de
serialização. Sinais com resoluções diferentes devem declarar explicitamente
unidade/índice temporal: deteções de objetos em segundo inteiro, curva de
movimento em meio segundo, eventos em timestamp fracionário, transcrição em
intervalos. Valores não devem ser arredondados ao converter o cache para o
snapshot.

### Artefatos de embeddings

`llm/clip_index.py` já implementa `ClipFrameIndex`: timestamps ligados a
embeddings CLIP de frames, extensão incremental (`extend`) e consultas sem
repassar os frames pelo modelo. `save` grava um `.npz` comprimido com
`timestamps`, `embeddings` em `float16` e `meta`; `load` converte a matriz para
`float32` em memória. O formato atual tem `INDEX_FORMAT_VERSION`, metadados de
vídeo/modelo e, opcionalmente, intervalo; `cache_path_for` usa caminho absoluto,
tamanho e mtime, com sufixo por modelo. É cache reutilizável existente, mas o
identificador de fonte atual não é fingerprint de conteúdo e não registra todos
os detalhes de pré-processamento/checksum exigidos pelo catálogo proposto.

Na arquitetura alvo, persistir cada representação como `AnalysisArtifact`
imutável ou índice equivalente, acompanhado por manifest versionado com:
identidade/fingerprint da fonte, modelo e revisão, formato do índice,
pré-processamento (resize/crop/normalização), grade/amostragem e versão da
política temporal, timestamps de cada vetor, dimensão, dtype em disco e em
memória, checksum do arquivo e referência relativa ao diretório da biblioteca.
Chave de compatibilidade inclui fonte, modelo, pré-processamento e cobertura
temporal/amostragem. Se o índice é incremental, extensão gera nova revisão do
artefato, nunca altera arquivo já referenciado por snapshot concluído; o
manifest registra timestamps cobertos e checksum. Arquivos podem ser
deduplicados/reutilizados por snapshots compatíveis.

Embeddings globais por frame (o `ClipFrameIndex` atual) permitem busca e
classificação global sobre frames amostrados e podem atender `chapterize`.
Classificadores espaciais como `llm/category_scoring.py` recebem embeddings de
regiões/tiles; esses vetores não são equivalentes ao embedding global. Para
evitar decodificar novamente nessa modalidade é necessário persistir também
features por frame/região, com geometria dos tiles, alinhamento temporal,
encoder e preprocessamento compatíveis, ou persistir crops de suporte sob
política explícita. Não inferir que o índice global satisfaz essa necessidade.
Se não existir artefato compatível (incluindo timestamps/regiões requeridos), a
reclassificação pode exigir decodificar frames e calcular embeddings; informar
isso ao utilizador e registrar a nova execução, sem prometer reuso inexistente.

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

Na implementação SQLite, a inicialização configura `foreign_keys` e
`recursive_triggers` em cada conexão da biblioteca. As triggers protegem
snapshots concluídos contra `UPDATE`/`DELETE` e impedem a ativação de snapshots
inválidos ou de outro vídeo. Como `recursive_triggers` é uma configuração por
conexão, conexões externas que não a habilitem podem contornar a trigger de
proteção contra `INSERT OR REPLACE` (a remoção implícita da linha não dispara
triggers de exclusão nesse caso). Portanto, a garantia de imutabilidade contra
esse padrão vale para conexões configuradas pela biblioteca; consumidores
externos devem habilitar `PRAGMA recursive_triggers = ON` e não devem tratar o
arquivo SQLite como protegido contra escritores que ignorem essa configuração.

### Estratégia de transição

1. Ler caches legados pelo `VideoAnalysisCache` sem mudar o formato exigido por
   `run_highlighter`.
2. Criar/atualizar entidades de viagem e vídeo de forma idempotente e registar
   a análise importada como snapshot de origem legada. Como o cache atual pode
   ser atualizado por histórico de highlights, não tratar diretamente esse
   arquivo mutável como payload imutável: capturar uma cópia versionada ou
   materializar payload imutável com checksum, sem alterar a API/arquivo legado.
3. Escrever snapshots no schema novo apenas por uma camada adaptadora, mantendo
   os campos antigos no payload e permitindo leitores atuais e novos. Cache
   legado é tratado como snapshot de origem legado, sem reescrita; backfill
   produz uma nova revisão referenciada, não altera sua cópia.
4. Preservar dados desconhecidos durante leitura/escrita, para não descartar
   campos introduzidos por versões anteriores ou pela edição Pro.
5. Migrar metadados e curadoria com migrações SQLite transacionais e numeradas;
   nunca alterar o payload original. Oferecer rollback lógico mantendo a cópia
   anterior até verificar a migração.
6. Fazer limpeza de artefatos órfãos separadamente, com referências verificadas
   e política explícita; não excluir automaticamente caches antigos, originais
   ou snapshots ainda referenciados.

### Integração com o pipeline de análise

A integração com `run_highlighter()` utiliza o argumento opcional
`analysis_callback`. Esse mecanismo permite entregar os dados da análise à
biblioteca de mototurismo sem acoplar o pipeline de processamento à persistência
SQLite ou ao formato dos snapshots.

O contrato de entrega é:

- O callback é executado depois da análise e dos backfills disponíveis, antes
  da seleção editorial de segmentos e da montagem do vídeo.
- Recebe os argumentos nomeados `video_path`, `analysis_data`,
  `analysis_parameters` e `from_cache`.
- `analysis_data` é uma cópia profunda dos dados coletados ou recuperados do
  cache. A entrega acrescenta `cache_complete = true` e os parâmetros de
  análise utilizados. Alterações feitas pelo consumidor não modificam os dados
  internos do pipeline.
- `from_cache` indica se os dados foram recuperados do cache de análise
  existente (`true`) ou coletados durante a execução atual (`false`).
- Com o callback habilitado, a coleta dos dados ocorre mesmo quando
  `use_cache=False`. Nesse caso, o pipeline não grava uma nova entrada no cache
  legado apenas para atender ao callback.
- A gravação no cache legado permanece independente da entrega externa. Uma
  falha nessa gravação é registrada, mas não impede a entrega dos dados ao
  callback.
- Se a coleta necessária à entrega falhar, ou não houver dados disponíveis,
  a execução sinaliza `AnalysisCallbackError`. Exceções do consumidor também
  são encapsuladas nessa exceção, preservando a causa original.
- O erro do callback é propagado inclusive no processamento em lote, em vez
  de ser tratado como uma falha comum de processamento de um vídeo.
- Se o processamento for cancelado antes da entrega, o callback não é chamado.

O callback é uma fronteira de integração, não uma etapa editorial. Ele não
seleciona segmentos, não altera classificações e não define formatos de
montagem. A camada consumidora é responsável por validar a origem e a cobertura
da análise e por persistir snapshots segundo as regras de versionamento,
integridade e imutabilidade desta arquitetura.

A implementação do contrato está em
`modules/mototurismo/analysis/callback.py`; sua integração com o processamento
está em `pipeline.py`. Os testes específicos estão em
`tests/test_pipeline_analysis_callback.py`. A validação estrutural desses
testes não substitui um teste de integração com o pipeline completo e suas
dependências de processamento de vídeo.

### Versionamento e invalidação

Versionar separadamente o schema do catálogo, schema do snapshot, pipeline,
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

A biblioteca atual compara o fingerprint gravado no catálogo com o declarado
no snapshot, quando disponível, mas não recalcula a identidade do vídeo físico
nem assume que caminho/tamanho/`mtime` provam identidade. Essa verificação deve
ser uma operação explícita do futuro adaptador de ingestão; não calcular hash
completo ao ativar ou consultar snapshots.

### Requisitos futuros para armazenamento de payload

O adaptador de armazenamento ainda não está implementado. Para publicar um
payload, deverá escrever primeiro num arquivo temporário no mesmo sistema de
arquivos do destino, concluir e validar a escrita, e então publicar com rename
atômico antes de registar a referência no catálogo. Como o rename e a transação
SQLite não são uma única transação, o adaptador deverá tratar interrupções entre
essas etapas. Deve ainda:

- identificar snapshots `building` abandonados e permitir recuperação ou
  marcação explícita de falha, sem apresentá-los como concluídos;
- localizar payloads órfãos não referenciados e referências de catálogo
  quebradas, expondo os resultados para auditoria;
- definir retenção e backups que mantenham payloads referenciados e coordenem
  o backup do SQLite com os arquivos correspondentes;
- nunca apagar payloads automaticamente durante a recuperação ou auditoria;
  qualquer limpeza requer uma política explícita e confirmação separada.

## Categorias, pontuação, capítulos e EDL

### Categorias, `ClassificationRun` e resultados

`CustomCategory` já guarda nome, vetor de protótipo, exemplos, modelo e dados de
calibração; `CategoryStore` persiste categorias em JSON, e
`llm/category_scoring.py` retorna pontuações/regiões. Reutilizar esses
mecanismos como fonte de classificação visual, sem tornar a categoria parte da
análise bruta. Ligar nomes a IDs persistentes no catálogo e preservar os
metadados de modelo/exemplos necessários à compatibilidade do protótipo.

Categorias são criadas pelo utilizador e podem ser renomeadas ou arquivadas;
exemplos iniciais incluem estradas e curvas, paisagens, localidades, pontos de
interesse, encontros, paradas, situações inesperadas, pilotagem, amanhecer e
pôr do sol, mas a lista não é um enum fechado.

`ClassificationRun` é um registo de execução ligado a exatamente um
`VideoAsset` e a um `input_snapshot_id` concluído. Regista o classificador e
versão, revisão imutável do conjunto de categorias e respetivos protótipos,
parâmetros/thresholds, IDs/checksums dos artefatos de entrada, backend/dispositivo
efetivo, tempos de início/fim, estado e referência de erro. Estados terminais
são `completed`, `failed` e `cancelled`; falha/reexecução nunca reaproveita o
mesmo ID nem substitui resultados de outra execução. Uma execução concluída
mantém lista imutável de `ClassificationResult`.

Cada `ClassificationResult` liga uma execução a uma categoria e guarda
intervalo detetado, confiança/score, unidade ou evidência referenciada e
eventual proposta de ligação a `Moment.id`. Seu `match_status` descreve
exclusivamente a correspondência automática: `proposed`, `ambiguous` ou
`unmatched`. O resultado é imutável e representa apenas a previsão do modelo;
nunca registra uma decisão humana. A revisão humana é persistida
exclusivamente em `ClassificationMatchReview`, cujo `decision` é `accept`,
`reject` ou `unresolved`. A revisão confirma ou rejeita a associação e gera
evento auditável, sem alterar `ClassificationResult`. Uma execução posterior
cria novos resultados com novas IDs; previsões antigas e revisões continuam
consultáveis.

`ManualCategoryAssignment` é separado: utilizador acrescenta ou remove
categorias no estado curado do momento, com origem/ator e cadeia de revisões.
Essas correções não alteram `ClassificationResult`, confiança, snapshot nem
protótipo do modelo. Ao exibir o momento, a interface deve distinguir as
categorias manuais selecionadas das previsões de cada execução, inclusive
quando divergem.

Reclassificar sem decodificar é possível apenas quando há artefato compatível
com o classificador, pré-processamento, fonte e timestamps/regiões necessários.
O `ClipFrameIndex` global não substitui embeddings por tile. Se compatibilidade
ou cobertura faltar, a execução informa que precisará decodificar/recalcular e
não afirma que a biblioteca evitou nova análise visual.

### Interface de curadoria

A biblioteca requer uma vista pesquisável da viagem/vídeos com paginação ou
carregamento incremental e filtros combináveis: viagem, nome do vídeo, texto de
transcrição/comentário, categoria manual, categorias previstas,
intervalo/duração, favoritos, descartados, estado de revisão e origem do
momento. Deve suportar
ordenar por tempo-fonte, confiança, data de criação/curadoria e relevância,
preservando filtros ao abrir um resultado e voltar à lista.

Cada item oferece prévia no player a partir do vídeo original, exibindo
intervalo-fonte e estado de disponibilidade. A reprodução pode repetir o
intervalo em loop; controlos de início/fim ajustam limites com precisão
fracionária, visualização do frame atual e validação contra a duração original.
Salvar novos limites atualiza apenas `MomentCuration` e gera `CurationEvent`;
evidências e limites de classificação não são alterados. Disponibilizar
atalhos de teclado acessíveis, confirmação visual do salvamento e opção de
cancelar alterações não salvas.

Favoritar e descartar são ações explícitas, reversíveis e distintas: descarte
remove o item dos resultados padrão, mas pode ser exibido por filtro e
restaurado. Não apagar fisicamente o momento. Edição de categorias permite
adicionar/remover várias categorias manuais, criar ou selecionar categorias do
utilizador e rever previsões por execução. Exibir previsões, confiança,
classificador/execução e categorias manuais em áreas/estilos distintos; ações
“aceitar”, “rejeitar” ou “corrigir” não reescrevem o resultado automático.

Alterações de curadoria e correspondências manuais são auditáveis, mantendo
autor, campo, valor anterior/novo, instante e, opcionalmente, razão. Em conflito
de gravação, informar que houve edição concorrente e permitir recarregar ou
resolver sem sobrescrever silenciosamente. Se o original estiver offline, a
biblioteca ainda mostra metadados, classificações, comentários e curadoria;
desabilita reprodução e ajuste temporal, sinaliza o vídeo indisponível e
oferece relocalização/revinculação com validação de fingerprint. Falha de
salvamento deve preservar o estado visível como não salvo, manter a edição
pendente e oferecer tentar novamente; nunca apresentar confirmação de sucesso
sem persistência.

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
| Cache existente pode conter só transcrição filtrada ou cobertura parcial. | Persistir a cobertura no snapshot importado; backfill cria snapshot derivado e reutiliza artefatos, sem mudar a versão anterior. |
| `collect_analysis_data` não inclui atualmente todos os arrays de score nem garante embeddings. | Declarar campos como ausentes até armazenamento e indexação serem implementados; não reconstruir score histórico com parâmetros desconhecidos. |
| Uma nova classificação muda a categoria ou o intervalo associado a um resultado. | Manter `Moment.id` estável; guardar novos resultados e evidências por execução, sugerir ligação por IoU temporal/proveniência e exigir revisão quando ambígua. |
| Resultado automático e correção humana entram em conflito ou perdem histórico. | Persistir `ClassificationResult` imutável separado de `ManualCategoryAssignment` e `CurationEvent` append-only. |
| Índice global de frames é usado indevidamente por classificador espacial. | Declarar tipo/cobertura do artefato; embeddings globais e embeddings por tile têm chaves e validade distintas. Recalcular quando não houver artefato compatível. |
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
- Snapshot parcial declara cobertura correta; backfill cria snapshot derivado,
  mantém o anterior byte-a-byte e reutiliza referências a artefatos compatíveis.
- Ativação de snapshot novo exige validação de origem, cobertura, schema,
  referências e checksums; falha mantém ativo o snapshot anterior.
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
  modifica payload do snapshot nem previsões anteriores; eventos de curadoria
  preservam autor e valores anterior/novo.
- Resultados de duas execuções de classificação coexistem; matching temporal
  único pode ser sugerido, mas ausência ou ambiguidade não altera identidade
  nem cria duplicatas automaticamente.
- Remover/arquivar categoria não elimina histórico de edição ou associação
  manual sem uma decisão explícita.
- Abrir um vídeo movido permite relocalização e detecta substituição do arquivo.
- Player em vídeo offline desabilita reprodução/ajuste sem descartar curadoria;
  falha de salvamento permanece explícita e mantém alterações pendentes.
- Filtros combinados preservam estado ao abrir/fechar um momento; favoritos e
  descartes podem ser restaurados e previsões automáticas distinguem-se das
  categorias manuais.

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
- Validar que reclassificar a partir de embeddings compatíveis não decodifica
  novamente o original; snapshots sem cobertura compatível reportam e executam
  a extração necessária, sem declarar reuso inexistente.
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
