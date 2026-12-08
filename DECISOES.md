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





