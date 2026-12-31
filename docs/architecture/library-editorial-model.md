# Modelo editorial da Biblioteca de Mototurismo

**Status:** proposta arquitetural para orientar a próxima implementação  
**Escopo:** momentos editoriais, curadoria e mídias complementares  
**Branch de referência:** feature/library-home-ui

## Contexto atual

A Biblioteca já possui viagens (trips), referências a vídeos originais (video_assets) e snapshots imutáveis de análise (analysis_snapshots). A análise também possui infraestrutura própria para escopo temporal e evidências de cobertura.

Esses registros não representam, por si só, os momentos que o usuário deseja guardar ou usar numa montagem. Em particular:

- evidência de cobertura informa o que foi ou não examinado pelo pipeline;
- observações/eventos temporais descrevem sinais técnicos e seus limites;
- um momento editorial é uma seleção significativa para a narrativa da viagem;
- uma correção do usuário é uma decisão editorial, não uma alteração retroativa da análise.

A API atual da Biblioteca é somente leitura. A evolução deve introduzir operações de escrita explícitas e testadas, sem transformar os endpoints GET existentes em caminhos de mutação.

## Decisões e invariantes

1. **Snapshots técnicos permanecem imutáveis.** Curadoria nunca atualiza payload, cobertura, validação ou evidências de um snapshot.
2. **Momento editorial é uma entidade própria.** Não se deve inferir que todo evento técnico é um momento interessante, nem que todo momento precisa ter sido detectado automaticamente.
3. **Tempo sempre pertence ao vídeo de origem.** Intervalos usam segundos relativos ao início do vídeo e devem satisfazer 0 <= start_seconds <= end_seconds <= duration, quando a duração for conhecida.
4. **Incerteza temporal é preservada.** Oclusão, ausência de evidência e evidência fraca não devem ser convertidas automaticamente em ausência confirmada do evento.
5. **Correções são editoriais.** Categoria/título/descrição corrigidos pelo usuário não apagam nem reescrevem a classificação original da análise.
6. **Favoritos são independentes da classificação.** Marcar/desmarcar favorito não altera categoria, título, evidências ou timestamps.
7. **Excluir um momento não exclui o vídeo original.** Nenhuma operação editorial deve apagar, mover ou sobrescrever originais.
8. **Mídia externa é referenciada, não apropriada.** Importar uma foto/vídeo complementar não deve mover nem alterar o arquivo de origem.
9. **Proveniência visual é explícita.** Mídia real capturada/importada e mídia gerada por IA devem ser distinguíveis na persistência e na interface.
10. **Viagens não são agrupadas automaticamente por proximidade de datas.** Associação de mídia/vídeo a uma viagem é explícita; conteúdo sem associação permanece em “Não organizados”.

## Entidades propostas

### Momento editorial

Uma entidade LibraryMoment, vinculada obrigatoriamente a um video_asset, com:

- identificador estável;
- video_id;
- tipo/categoria editorial;
- título e descrição opcionais;
- start_seconds e end_seconds;
- origem: manual, análise ou importação;
- estado editorial (ativo/arquivado, ou mecanismo equivalente);
- referência opcional à versão/snapshot e à evidência técnica que sugeriu o momento;
- timestamps de criação e atualização.

A referência à análise é rastreabilidade, não propriedade: remover/arquivar o momento não remove a evidência. Um momento manual pode existir sem snapshot associado.

### Evidências do momento

Para momentos sugeridos por análise, preservar evidências individuais e intervalos consolidados separadamente. Uma evidência deve poder registrar:

- instante ou intervalo observado;
- classificação da observação (positiva, encoberta/ocluída, ausência explícita ou incerta, conforme o contrato de detecção);
- referência à origem técnica;
- confiança/observação, quando fornecidas pela fonte.

O intervalo consolidado é uma conveniência de consulta e edição; não substitui o histórico individual. Não usar CoverageEvidence como substituto de evidência semântica de um evento: cobertura e detecção respondem a perguntas diferentes.

### Correção editorial

A classificação original sugerida e a correção humana devem ser campos/conceitos distintos. A interface deve deixar claro o valor original e o valor escolhido pelo usuário. A implementação deve preservar histórico suficiente para auditoria, sem atualizar o snapshot técnico.

A decisão entre armazenar override na própria linha do momento ou em tabela append-only de revisões deve ser tomada junto com os casos de uso de desfazer/histórico. Não introduzir histórico parcial que pareça auditável, mas não consiga reconstruir as alterações.

### Favoritos

Favoritos não devem ser codificados como uma categoria especial. A modelagem deve permitir favoritar momentos sem acoplar a operação à análise. Se a Biblioteca também vier a favoritar viagens ou mídias, definir alvos e integridade referencial explicitamente; evitar uma tabela polimórfica sem foreign keys verificáveis.

### Mídias complementares

Uma entidade de mídia complementar deve representar fotos e vídeos que não são necessariamente arquivos da dashcam. Campos conceituais:

- identificador e tipo de mídia (imagem/vídeo);
- caminho/URI local e nome de exibição;
- metadados técnicos disponíveis (dimensões, duração, tamanho, datas);
- origem/proveniência: captura real, importada ou gerada por IA;
- fingerprint/identidade do arquivo, quando disponível;
- associação opcional a viagem e, quando fizer sentido, a etapa/vídeo;
- timestamps de registro.

A associação deve ser independente da cópia física do arquivo. Não presumir que uma foto tem timestamp confiável ou que sua data determina a viagem. Não representar mídia gerada como registro documental real.

## Fluxo editorial esperado

1. O usuário abre um vídeo ou uma viagem.
2. A Biblioteca apresenta momentos sugeridos quando houver dados compatíveis, sem confundir sinais técnicos com eventos semânticos.
3. O usuário pode criar/editar/arquivar um momento, ajustar intervalo, corrigir categoria e favoritar.
4. A operação grava somente dados editoriais; snapshots e evidências técnicas permanecem intactos.
5. Fotos e vídeos externos podem ser importados para a Biblioteca e associados explicitamente a uma viagem/etapa.
6. A futura montagem consulta momentos e mídias selecionados, mantendo referência ao arquivo original.

## Estratégia de implementação

Implementar em incrementos pequenos:

1. Fechar contratos de domínio e validação de tempo/proveniência.
2. Adicionar migração versionada e testes de upgrade a partir de bancos em versões anteriores, rollback transacional e integridade referencial.
3. Implementar repositórios e testes unitários para momentos, revisões/favoritos e mídias.
4. Expor endpoints de escrita separados, com validação e respostas consistentes; preservar os GET existentes.
5. Adicionar consultas de leitura para momentos/favoritos e integrar a interface somente quando os dados estiverem suportados.
6. Implementar importação de mídia com pré-visualização e associação explícita, sem mover/apagar originais.
7. Somente depois integrar seleção editorial ao fluxo de montagem.

## Fora do escopo desta etapa

- Persistir manualmente o caso específico do vídeo de incêndio usado durante a validação.
- Executar análise ou reprocessar qualquer vídeo.
- Alterar banco de dados do usuário ou arquivos de mídia.
- Gerar imagens por IA ou importá-las automaticamente.
- Criar a montagem final de YouTube/Reels.
- Apresentar seções “Momentos” ou “Favoritos” como funcionais antes de existirem consultas e operações reais.

## Critérios de aceite para a primeira implementação editorial

- Criar um momento manual sem snapshot técnico.
- Rejeitar tempos negativos, invertidos e além da duração conhecida.
- Associar momento ao vídeo correto e impedir referência cruzada inválida.
- Editar classificação sem alterar checksum/payload do snapshot.
- Favoritar/desfavoritar sem alterar a classificação.
- Arquivar/excluir momento sem excluir o vídeo.
- Confirmar que bancos existentes migram sem perda de viagens, vídeos, snapshots ou evidências.
- Confirmar que a conexão read-only continua incapaz de escrever ou migrar.
- Testar a API e a interface com dados vazios e dados reais de fixture, sem processar vídeos do usuário.
