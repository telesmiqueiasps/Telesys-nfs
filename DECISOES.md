# Registro de Decisões Técnicas — Telesys NFSe

Este documento registra as decisões de arquitetura e implementação tomadas ao longo das fases para transparência e manutenção futura.

## Fase 1 — Estrutura, Banco, Segurança e Configurações

1. **Versão do Python:** ambiente configurado com **Python 3.15.2** (instalado na máquina) em ambiente virtual `.venv` isolado.
2. **Proteção da API local (127.0.0.1):**
   - O servidor FastAPI sobe em `127.0.0.1` em uma porta efêmera livre escolhida a cada execução, com `/docs`, `/redoc` e `/openapi.json` desabilitados.
   - Um token aleatório de 32 bytes (`secrets.token_urlsafe(32)`) é gerado a cada inicialização e entregue **exclusivamente** à janela desktop via ponte `js_api` do `pywebview` (`PonteDesktop.obter_token()`). O HTML servido em `/` nunca contém o token.
   - Todas as rotas `/api/*` exigem o cabeçalho `X-Telesys-Token` validado com `secrets.compare_digest`.
3. **Armazenamento de dados padrão para `.exe`:**
   - Banco SQLite em `%APPDATA%\TelesysNFSe\telesys_nfse.db` (modo WAL e `PRAGMA foreign_keys = ON`).
   - Backups em `%APPDATA%\TelesysNFSe\backups\`, gerados pela API nativa `sqlite3.Connection.backup()` (segura mesmo com o banco em uso).
   - Certificado `.pfx` copiado para `%APPDATA%\TelesysNFSe\certificados\certificado_a1.pfx`.
   - Variável de ambiente `TELESYS_NFSE_DATA_DIR` suportada para sobrescrever o diretório em testes.
4. **Segurança da senha do certificado e mTLS:**
   - Senha armazenada exclusivamente no Cofre do Windows via `keyring` (DPAPI), sob o serviço `TelesysNFSe`.
   - O repositório `config_repo.py` bloqueia explicitamente chaves relacionadas a senha (`CHAVES_PROIBIDAS`).
   - Para conexões mTLS, o PEM temporário tem a chave privada criptografada com uma senha efêmera aleatória de 32 bytes, é carregado em memória pelo OpenSSL (`ssl.SSLContext.load_cert_chain`) e imediatamente sobrescrito com zeros e excluído do disco no bloco `finally`, antes mesmo de a requisição HTTP ser disparada.
5. **Extração de CNPJ e suporte a Matriz/Filiais:**
   - A leitura do CNPJ do certificado verifica primeiro o OID ICP-Brasil `2.16.76.1.3.3` no `SubjectAlternativeName` (`OtherName`) e usa o sufixo `:CNPJ` do `Common Name` como fallback.
   - Todos os CNPJs são armazenados como `TEXT` e validados para aceitar tanto o formato numérico quanto o **CNPJ alfanumérico** (`^[A-Z0-9]{12}[0-9]{2}$`).
   - Ao cadastrar filiais, o sistema valida se os 8 primeiros caracteres (raiz do CNPJ) coincidem com a raiz do certificado configurado.
6. **Ambiente padrão:** inicializa em `producao_restrita` para evitar consultas acidentais em produção antes da validação.
7. **Identidade visual e créditos:** paleta com base azul (`#1d4ed8` no tema claro / `#3b82f6` no tema escuro), com créditos de desenvolvimento *"Desenvolvido por Miquéias Teles"* no rodapé da barra lateral.

## Fase 2 — Sincronização por NSU (ADN)

1. **Conformidade com `Docs/adn-contribuinte.openapi.json`:**
   - Implementados `GET /contribuintes/DFe/{NSU}?cnpjConsulta=...&lote=true` e `GET /contribuintes/NFSe/{ChaveAcesso}/Eventos`.
   - Tratamento de respostas JSON para HTTP 200, 400 e 404 conforme `LoteDistribuicaoNSUResponse` (`StatusProcessamento`, `LoteDFe`, `Alertas`, `Erros`).
   - Descompactação de `ArquivoXml` via Base64 + GZip preservando o XML UTF-8 original sem modificações.
2. **Tratamento defensivo das pendências listadas em `Docs/ADN_fontes_e_pendencias.md`:**
   - **Tamanho do lote não fixo:** o motor não assume 50 itens como única condição de parada; encerra em `NENHUM_DOCUMENTO_LOCALIZADO`, lista vazia ou quando o maior NSU retornado não avança o cursor.
   - **NSU inclusivo vs. exclusivo:** deduplicação por `(ambiente, cnpj_consulta, nsu)` e proteção anti-loop infinito caso a API devolva o mesmo NSU consultado.
   - **HTTP 429 e `Retry-After`:** suporta `Retry-After` em segundos inteiros ou data HTTP (padrão 5s se ausente), com espera interrompível pelo usuário, limite de 3 retentativas por lote e pausa gentil de `0,5s` entre lotes.
3. **Atomicidade e reconciliação de eventos fora de ordem:**
   - Todos os XMLs do lote são descompactados antes de abrir a transação SQLite; se qualquer documento falhar, o lote inteiro é descartado e `controle_nsu.ultimo_nsu` não avança.
   - Documentos DF-e, registros mínimos de notas (`chave_acesso` única), eventos e atualização do cursor `controle_nsu` são gravados na mesma transação.
   - Eventos recebidos antes da respectiva NFS-e ficam marcados com `aplicado = 0` em `eventos_nota` e são aplicados automaticamente assim que a NFS-e correspondente chegar.
   - Mapeamento inicial de situação pelos valores oficiais de `TipoEvento`: `CANCELAMENTO`, `CANCELAMENTO_DEFERIDO_ANALISE_FISCAL` e `CANCELAMENTO_POR_OFICIO` → `CANCELADA`; `CANCELAMENTO_POR_SUBSTITUICAO` → `SUBSTITUIDA`; `BLOQUEIO_POR_OFICIO` → `BLOQUEADA`; `DESBLOQUEIO_POR_OFICIO` → `ATIVA`.

## Fase 3 — Parser do XML, Lista de Notas e Filtros

1. **Conformidade com XSD v1.00 e v1.01 (`Docs/xsd/1.01/`):**
   - Parser `lxml` configurado com `resolve_entities=False` e `no_network=True` (proteção XXE) e navegação tolerante a namespace `http://www.sped.fazenda.gov.br/nfse`.
   - Extração exata dos campos oficiais: `infNFSe/@Id` (chave sem prefixo `NFS`), `nNFSe`, `dCompet`, `dhEmi`, `emit`/`prest`/`toma`/`interm`, `valores/vServPrest/vServ`, `infNFSe/valores` (`vISSQN`, `vTotalRet`, `vLiq`), `tribMun/tpRetISSQN` (`2` e `3` = ISS retido), `tribFed`, `subst/chSubstda` e grupos `IBSCBS/totCIBS` (`gIBS/vIBSTot` e `gCBS/vCBS`).
   - Não rejeita notas com CNPJ alfanumérico na chave de acesso (seguindo o aviso de `Docs/LEIAME_esquemas_e_exemplos.md`).
2. **Identificação automática de Recebidas vs. Emitidas:**
   - Compara os CNPJs/CPFs de `toma`, `interm` e `prest`/`emit` contra as empresas cadastradas e a raiz de 8 caracteres do certificado (`TOMADORA` / `INTERMEDIARIA` → aba **Recebidas**, padrão; `EMITENTE` → aba **Emitidas**).
3. **Totalizadores e "Selecionar todas do filtro":**
   - Os totalizadores (`quantidade`, `valor_servicos`, `valor_iss`, `valor_retencoes`, `valor_liquido`) são calculados via SQL sobre todo o conjunto filtrado, independente da paginação.
   - O endpoint `/api/notas/ids` retorna todos os IDs do filtro ativo para permitir seleção em lote através de todas as páginas.
   - Adicionado botão **Reprocessar XMLs** para reindexar XMLs já salvos em `documentos_dfe` sem precisar baixar novamente do ADN (útil ao cadastrar novas filiais).

## Fase 4 — DANFSe Individual (Leiaute NT 008/2026 / DANFSe v2.0)

1. **Fidelidade ao modelo oficial (`Docs/exemplos/danfe modelo.pdf`):**
   - Página A4 retrato com borda externa contínua, cabeçalho com marca `NFSe`, título `DANFSe v2.0 — Documento Auxiliar da NFS-e`, município e ambiente.
   - Todos os 10 blocos oficiais reproduzidos exclusivamente a partir do XML (e eventos vinculados): Chave + QR Code de consulta pública, Prestador/Fornecedor, Tomador/Adquirente, Destinatário/Intermediário, Serviço Prestado (com NBS), Tributação Municipal (ISSQN), Tributação Federal (exceto CBS), Tributação IBS/CBS, Valor Total da NFS-e, Informações Complementares (incluindo Lei nº 12.741/2012) e canhoto inferior de cientificação.
2. **Marcação de notas canceladas/substituídas e créditos:**
   - Notas com situação `CANCELADA`, `SUBSTITUIDA` ou `BLOQUEADA` exibem marca d'água diagonal vermelha translúcida, situação destacada no cabeçalho e registro dos eventos em Informações Complementares.
   - Crédito discreto *"Telesys NFSe • Desenvolvido por Miquéias Teles"* posicionado fora da borda inferior do DANFSe em fonte 5,8 pt cinza suave, preservando integralmente o leiaute oficial.
3. **Download seguro na interface desktop:**
   - O frontend baixa o PDF via `fetch` autenticado com `X-Telesys-Token` e abre o diálogo nativo **"Salvar como..."** do Windows (`webview.FileDialog.SAVE`) via `PonteDesktop.salvar_arquivo_base64`, exibindo o caminho completo salvo.

## Fase 5 — PDF Único em Lote

1. **Arquitetura assíncrona sem travar a interface (`src/telesys_nfse/pdf/lote.py`):**
   - A geração em lote roda em thread separada (`GerenciadorPdfLote`), gravando o PDF em arquivo temporário e reportando progresso percentual (`0%` a `100%`) via `/api/pdf/lote/{job_id}/status`.
   - Ao concluir, o download abre automaticamente o diálogo nativo "Salvar como..." com nome sugerido `TelesysNFSe_<CNPJ>_<AAAA-MM>.pdf`.
2. **Regras de composição do lote:**
   - Notas com situação `CANCELADA` ou `SUBSTITUIDA` ficam de fora por padrão, com checkboxes separados no modal para incluí-las quando o usuário desejar.
   - Suporta ordenação por **Data (Competência)**, **Prestador (A–Z)** ou **Número da NFS-e**.
   - Cada nota inicia em página nova e recebe marcador (bookmark) individual no índice do PDF (`NFS-e <numero> — <prestador> (<valor líquido>)`).
   - Capa/resumo opcional paginada automaticamente (suporta centenas de notas sem estouro de página) com cartões de totais e tabela resumida.
   - Falhas individuais são capturadas sem interromper o restante do lote e exibidas em tabela dedicada no modal — nenhuma nota é omitida em silêncio.

## Fase 6 — Redesign Editorial, Painel, Exportações e Empacotamento `.exe`

1. **Redesign editorial (`Docs/telesys_redesign.html`):**
   - Fonte variável **Archivo** baixada localmente em `src/telesys_nfse/web/fonts/` para operação 100% offline.
   - Cabeçalho horizontal fixo (`#0a1a2f`), temas claro/escuro idênticos à referência, sem degradês, sem rótulos em maiúsculas e sem cartões repetitivos.
   - Régua anual (`.regua`) alimentada por totais reais via `GET /api/notas/resumo-anual` com troca de ano.
   - Seletor de ambiente e **Reprocessar XMLs** concentrados em **Configurações**; filtros avançados na gaveta **"Mais filtros"** em **Notas**.
2. **Ícones (`icons/logo.png` e `icons/logo.ico`):**
   - `icons/logo.png` exibido no cabeçalho; `icons/logo.ico` aplicado na janela e barra de tarefas do Windows mesmo sem empacotar (`AppUserModelID` + WinForms `Form.Icon` + `WM_SETICON`) e embutido no `.exe` via `build/telesys_nfse.spec`.
3. **Exportações Excel e ZIP de XMLs:**
   - Planilha `.xlsx` (`openpyxl`) com cabeçalho estilizado, formatação monetária e fórmulas `=SUM(...)` na linha de totais.
   - Pacote `.zip` contendo os XMLs originais íntegros sem alteração e os XMLs de eventos vinculados em `eventos/`.
4. **Empacotamento PyInstaller (`build/telesys_nfse.spec`):**
   - Modo `--onedir` (`dist/TelesysNFSe/TelesysNFSe.exe`) para inicialização rápida no Windows (evita extração lenta de ~40 MB no `%TEMP%` a cada abertura e reduz falsos positivos de antivírus), incluindo `icons/` e `web/` (com fontes offline).

## Autenticação Multiusuário, Permissões e ID Validador

1. **Usuário proprietário (`admin`) automático:**
   - Criado automaticamente na migração `002_usuarios_e_permissoes` com login `admin` e senha padrão armazenada exclusivamente como hash PBKDF2-HMAC-SHA256 (`260.000` iterações + salt aleatório de 16 bytes).
   - O `admin` nunca pode ser excluído nem desativado, e tem acesso exclusivo à aba **Admin** e às rotas `/api/admin/*`.
2. **Controle de permissões:**
   - Cada usuário comum possui permissões granulares (`painel`, `notas`, `pdf`, `exportacao`, `sincronizacao`, `configuracoes`), aplicadas tanto no ocultamento de abas/botões da interface quanto na validação de cada rota da API (`HTTP 403`).
3. **Validação online via ID validador:**
   - Configurada pelo `admin` na aba **Admin** e consultada em `https://mtsistemvalidador.netlify.app/clientes.json` a cada login de usuário não-admin.
   - `status == "ok"` libera o acesso; `"bloqueado"`, ID ausente ou não encontrado bloqueia o login (`HTTP 403`).
   - O login do `admin` não depende da validação online para que o proprietário possa configurar ou atualizar o ID validador na primeira abertura.

## NF-e (Modelo 55) — Fase 2: Banco Generalizado, SOAP mTLS e Trava de Consumo Indevido

1. **Migração `003_suporte_nfe_multidocumento` com backup preventivo automático:**
   - Antes de aplicar qualquer migração pendente em banco existente, `executar_migracoes()` gera backup consistente automático na pasta `backups/`.
   - `controle_nsu`, `documentos_dfe` e `log_sincronizacao` generalizados com coluna `tipo_servico` (`NFSE` / `NFE`), preservando 100% dos registros atuais da NFS-e.
   - Criadas tabelas `nfe_notas`, `nfe_eventos` e `nfe_manifestacoes_log`.
2. **Cliente SOAP `NFeDistribuicaoDFe` (`src/telesys_nfse/nfe/cliente_dist.py`):**
   - Implementado conforme NT 2014.002 v1.40 (`distDFeInt` v1.01 sem prefixo de namespace, suporte a CNPJ alfanumérico, `distNSU`, `consNSU`, `consChNFe` e descompactação `docZip` Base64+GZip).
   - Endereços oficiais do Ambiente Nacional (`www1.nfe.fazenda.gov.br` e `hom1.nfe.fazenda.gov.br`) com TLS 1.2 + mTLS reaproveitando `contexto_ssl_mtls`.
3. **Proteção conservadora contra Consumo Indevido (`cStat 656`) e convivência com outros ERPs:**
   - Sempre que `cStat=137`, `cStat=656` ou `ultNSU >= maxNSU`, o sistema persiste `proxima_consulta_em = agora + 65 min` em `controle_nsu` (sobrevive ao fechamento do app) e bloqueia novas chamadas antes do prazo.
   - Ao receber `cStat=656`, se o Ambiente Nacional retornar `ultNSU` mais recente (NT 2014.002 v1.14), o cursor local é automaticamente alinhado para esse NSU.
   - Adicionados campo de UF do autor (`cUFAutor`) e ambiente NF-e em Configurações, e permissão `nfe` (cobrindo aba NF-e e manifestação).

## NF-e (Modelo 55) — Fase 3: Parser XML, Importação de Pasta do ERP e Tela de Notas

1. **Parser NF-e 4.00 com suporte a IBS/CBS (`src/telesys_nfse/nfe/parser_nfe.py`):**
   - Suporta `resNFe` (resumo), `nfeProc` / `NFe` (XML completo, inclusive com IBS/CBS em `total/IBSCBSTot/gIBS/vIBS` e `gCBS/vCBS` conforme `DFeTiposBasicos_v1.00.xsd`), `resEvento` e `procEventoNFe`.
   - Reconciliação de eventos fora de ordem em `nfe_repo.py`: cancelamentos (`110111` / `110112`) atualizam a nota para `CANCELADA` e manifestações (`210200`, `210210`, `210220`, `210240`) atualizam o status de manifestação mesmo se chegarem antes da nota.
2. **Importação recursiva da pasta de XMLs do ERP principal (`src/telesys_nfse/nfe/importador_pasta.py`):**
   - Para evitar conflito de NSU (`cStat 656`) com o ERP principal (Tempus) que já consulta `distNSU` no mesmo CNPJ, foi adicionada a importação direta de pastas locais ou de rede UNC (ex.: `\\50.13.5.241\tempus\NFe\NFe-XML\<CNPJ>\<ANO>\<MM-Mes>\<DD>\*.xml`), com filtro opcional por ano/mês.
   - Deduplicação por SHA-256 em `documentos_dfe`, NSUs negativos sequenciais (nunca colidem com os NSUs positivos da SEFAZ) e descarte silencioso de arquivos que não são NF-e (como CT-e).
   - A sincronização direta `distNSU` com a SEFAZ continua disponível na sub-aba **Sincronização → NF-e** para CNPJs que não compartilham consulta com outro ERP, sempre respeitando a trava persistida de 65 minutos.
3. **Tela de Notas unificada (`NFS-e` / `NF-e`):**
   - Seletor `NFS-e` / `NF-e` no topo da aba **Notas** (exibido conforme permissões do usuário), preservando 100% da interface de NFS-e e adicionando colunas, régua anual, filtros de status (`Completa` / `Só resumo` / `Cancelada`), manifestação e modal detalhado com itens da NF-e.
   - Botão **Limpar NF-e deste ambiente** (`POST /api/nfe/limpar`) para limpar a base local de NF-e de um ambiente sem alterar NFS-e nem arquivos da pasta do ERP.

## NF-e (Modelo 55) — Fase 5: DANFE Individual (MOC + NT 2026.010 v1.10)

1. **Conformidade com MOC e NT 2026.010 v1.10 (`src/telesys_nfse/pdf/danfe.py`):**
   - Geração em A4 retrato com ReportLab estritamente a partir do XML completo (`nfeProc` / `NFe`), rejeitando notas somente com resumo (`resNFe`).
   - Inclui canhoto superior destacável, cabeçalho com código de barras Code128C da chave de 44 dígitos, `CRT` (NT 2026.010 item 4.2), Destinatário, Fatura/Duplicatas (condicional), Cálculo do Imposto (com `vNFTot` quando informado — NT 2026.010 item 4.11), bloco **Total do IBS / CBS / IS** (NT 2026.010 item 4.1), Transportador/Volumes, Dados dos Produtos/Serviços (com `pRedBC`, `cClassTrib` e detalhamento IBS/CBS/IS usando `pAliqEfet` quando `gRed` existir) e Dados Adicionais (com QR Code condicional se `infNFeSupl/qrCode` existir).
   - Paginação automática para notas com muitos itens, pré-calculando o total exato de páginas (`FOLHA X/Y`).
   - Marca d'água diagonal translúcida para notas `CANCELADA` e `tpAmb=2` (Homologação) e rodapé discreto *"Telesys Tecnologia"*.
   - Validado visualmente contra `Docs/nfe/danfe real.pdf` usando `Docs/nfe/xml nf real.xml` (arquivos reais mantidos fora do git).

## NF-e (Modelo 55) — Fase 6: Lote DANFE em PDF Único, Exportações, Painel e `.exe`

1. **PDF único em lote de DANFEs (`src/telesys_nfse/pdf/lote_nfe.py`):**
   - Geração assíncrona em thread (`GerenciadorPdfLoteNFe`) sem travar a tela, com progresso percentual, marcadores (bookmarks) por NF-e, capa/resumo opcional e nome sugerido `TelesysNFe_<CNPJ>_<AAAA-MM>.pdf`.
   - Notas canceladas excluídas por padrão (com checkbox para incluir); notas somente com resumo (`resNFe`) não são omitidas em silêncio — aparecem explicitamente na lista de pendências do modal e no aviso da capa.
2. **Exportações Excel (`.xlsx`) e ZIP de XMLs (`.zip`) para NF-e (`src/telesys_nfse/exportacao/nfe_export.py`):**
   - Planilha formatada com fórmulas `=SUM(...)` para Total, ICMS, IPI, IBS e CBS; pacote ZIP contendo os XMLs originais íntegros e eventos vinculados em `eventos/`.
3. **Painel separado por tipo:**
   - Exibe os totais de NFS-e e os totais/base de NF-e (completas vs. só resumo) separados via `GET /api/nfe/painel/resumo`.

## CT-e (Modelo 57) — Fase 2: Migração 004, SOAP mTLS CTeDistribuicaoDFe e Trava de Consumo Indevido

1. **Migração `004_suporte_cte` com backup preventivo automático:**
   - Amplia `tipo_servico` em `controle_nsu`, `documentos_dfe` e `log_sincronizacao` para aceitar `'CTE'` preservando 100% dos registros de `NFSE` e `NFE`.
   - Cria tabelas dedicadas `cte_notas` (incluindo `modelo`, `tp_cte`, `modal`, `papel_empresa`, UF/município início/fim, valores de prestação/receber/ICMS/IBS/CBS e `chaves_nfe_json`) e `cte_eventos`.
   - Adicionado `Docs/cte/*real*` ao `.gitignore` para nunca versionar XMLs/PDFs reais.
2. **Cliente SOAP 1.2 + mTLS (`src/telesys_nfse/cte/cliente_dist.py`):**
   - Implementado conforme NT 2015.002 v1.05 (`cteDistDFeInteresse`, `distDFeInt versao="1.00"` sem prefixo de namespace, `distNSU` e `consNSU`, descompactação `docZip` Base64+GZip).
   - Endereços oficiais do Ambiente Nacional (`www1.cte.fazenda.gov.br` e `hom1.cte.fazenda.gov.br`) com TLS 1.2 + mTLS.
3. **Consumo indevido e alerta de retenção de 60 dias (`cte_repo.py` / `sincronizador_cte.py`):**
   - Trava persistida de 65 minutos após `cStat 137`, `656` ou `ultNSU >= maxNSU`, e sinalização automática `alerta_retencao_60_dias` quando a última sincronização ultrapassa 60 dias (retenção oficial de 3 meses).
   - Compartilha a permissão `"nfe"` com o módulo NF-e; modelos `67` (CT-e OS) e `64` (GTV-e) são preservados no banco sem descarte com contador dedicado de alerta.

## CT-e (Modelo 57) — Fase 3: Parser XML, Importação de Pasta ERP e Tela de Notas

1. **Parser CT-e 4.00 com IBS/CBS, papel da empresa e sigilo fiscal (`src/telesys_nfse/cte/parser_cte.py`):**
   - Extrai `procCTe` (e preserva modelos 67/64 com alerta), IBS/CBS (`imp/IBSCBS`), papel automático da empresa (`TOMADOR`, `DESTINATARIO`, `REMETENTE`, `EXPEDIDOR`, `RECEBEDOR`, `TERCEIRO`, `EMITENTE`) e chaves de NF-e transportadas (`infDoc/infNFe/chave`), tratando a chave mascarada `999...999` como sigilo fiscal de terceiro autorizado (NT 2015.002).
   - Reconciliação de eventos fora de ordem (`110111` → `CANCELADA`) em `cte_repo.py`.
2. **Importação recursiva da pasta `CTe-XML` do ERP principal (`src/telesys_nfse/cte/importador_pasta.py`):**
   - Leitura somente-leitura de pastas locais ou rede UNC (`\\50.13.5.241\tempus\NFe\CTe-XML\...`) com filtro opcional por ano/mês, deduplicação por SHA-256 e botão **Limpar CT-e deste ambiente**.
3. **Interface unificada:**
   - Sub-aba **CT-e (Modelo 57)** em **Sincronização** (com banner de alerta > 60 dias sem sync), campos de ambiente e pasta CT-e em **Configurações**, e seletor **NFS-e / NF-e / CT-e** na tela **Notas** com filtros específicos (papel, tipo CT-e, modal, UF origem/destino) e modal de detalhes com NF-e transportadas.

## CT-e (Modelo 57) — Fase 4: DACTE Individual (MOC 4.00 + NT 2026.002)

1. **Gerador DACTE modelo 57 (`src/telesys_nfse/pdf/dacte.py`):**
   - A4 retrato em ReportLab estritamente a partir do XML do CT-e (recusa modelos 67/64 com aviso claro, preservando o XML original).
   - Inclui canhoto destacável, cabeçalho com código de barras Code128C e QR Code (`qrCodCTe`), atores (Remetente, Destinatário, Expedidor/Recebedor quando presentes, Tomador), carga e medidas, componentes do valor, ICMS + bloco **Tributação IBS / CBS (NT 2026.002)** quando presente, documentos originários (com paginação automática e aviso de sigilo fiscal para terceiros), observações, dados do modal (RNTRC), marca d'água para `CANCELADA` / `Homologação` e rodapé discreto *"Telesys Tecnologia"*.
   - Comparado visualmente com `Docs/cte/dacte real.pdf` a partir de `Docs/cte/xml real.xml`.

## CT-e (Modelo 57) — Fase 5: Lote DACTE PDF Único, Exportações, Painel e `.exe`

1. **PDF único em lote de DACTEs (`src/telesys_nfse/pdf/lote_cte.py`):**
   - Geração assíncrona (`GerenciadorPdfLoteCTe`), bookmarks por CT-e, capa/resumo opcional, cancelados fora por padrão, modelos 67/64 reportados explicitamente sem travar o lote e nome sugerido `TelesysCTe_<CNPJ>_<AAAA-MM>.pdf`.
2. **Exportações Excel (`.xlsx`) e ZIP de XMLs (`.zip`) para CT-e (`src/telesys_nfse/exportacao/cte_export.py`):**
   - Planilha com fórmulas `=SUM(...)` para Prestação, A Receber, ICMS, IBS e CBS; pacote ZIP com XMLs originais íntegros e eventos vinculados em `eventos/`.
3. **Painel completo separado por tipo:**
   - Exibe totais separados de **NFS-e**, **NF-e** e **CT-e**, incluindo alerta automático de retenção > 60 dias para CT-e.

## Blindagem de Segurança (Anti-Cópia, Anti-Adulteração SQLite e Ed25519)

1. **Migração `005_seguranca_integridade` e Selo HMAC-SHA256 (`src/telesys_nfse/seguranca/cofre_local.py`):**
   - Chave mestra de 256 bits gerada aleatoriamente e armazenada exclusivamente no Cofre do Windows (DPAPI / `keyring`).
   - Selo HMAC-SHA256 aplicado a todas as linhas de `usuarios` e configurações críticas (`id_validador`, `exigir_assinatura_ed25519`, `ed25519_chave_publica`, `licenca_token_assinado`), detectando e bloqueando qualquer edição externa no SQLite.
2. **Criptografia AES-256-GCM dos XMLs em repouso:**
   - Novos XMLs de NFS-e, NF-e e CT-e gravados em `documentos_dfe` são cifrados com AES-256-GCM (`ENC1:...`), com leitura retrocompatível e migração em 1 clique na aba Admin (`POST /api/admin/seguranca/criptografar-xmls`).
3. **Hardware ID e Licença Assinada Ed25519 (`hardware.py`, `licenca_ed25519.py`, `validador_netlify/`):**
   - Identificador único da máquina Windows (`TS-XXXX-XXXX-XXXX-XXXX`) + Netlify Function `validador_netlify/netlify/functions/validar.js` pronta para deploy, assinando tokens com validade de 24h via Ed25519. Documentação operacional completa em `GUIA_SEGURANCA.md`.

## Atualização Automática de Pastas ERP (NF-e e CT-e) para Usuários Comuns

1. **Sincronização única ao abrir o sistema (`src/telesys_nfse/nfe/atualizador_erp.py` e `POST /api/nfe/atualizar-inicio-erp`):**
   - Ao abrir o sistema após login, verifica silenciosamente em segundo plano as pastas raiz configuradas pelo administrador (`pasta_xml_nfe` e `pasta_xml_cte`, ex.: `\\50.13.5.241\tempus\NFe\NFe-XML\<CNPJ>`), filtrando automaticamente o **mês atual** (e o **mês anterior** nos primeiros 7 dias do mês para cobrir virada de mês/ano).
   - Sem polling periódico: roda uma única vez na abertura e tolera silenciosamente pasta de rede offline/inacessível.
2. **Botão seguro "Atualizar NF-e / Atualizar CT-e" na tela de Notas (`POST /api/nfe/atualizar-pasta-usuario` e `POST /api/cte/atualizar-pasta-usuario`):**
   - Visível na tela de Notas quando NF-e ou CT-e está selecionado, acessível para usuários comuns com permissão `notas` ou `nfe` (sem precisar de acesso às abas `Sincronização` ou `Configurações`).
   - Lê exclusivamente o caminho e o ambiente salvos pelo administrador no banco, filtrando o mês/ano exibido na tela e sem permitir alterar pastas, certificados ou disparar `distNSU` na SEFAZ.
3. **Poda otimizada de anos/meses em `nfe/importador_pasta.py`:**
   - Evita varrer outros anos ou meses quando a árvore já é organizada por ano/mês mas a pasta do mês/ano consultado ainda não foi criada pelo ERP.








