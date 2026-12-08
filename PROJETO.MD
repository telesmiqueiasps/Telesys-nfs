# Projeto: Telesys NFSe

Você vai desenvolver comigo o **Telesys NFSe**, um sistema desktop para Windows que baixa do Ambiente de Dados Nacional (ADN) da NFS-e as notas de serviço destinadas à nossa empresa, guarda os XMLs localmente e gera os PDFs (DANFSe), inclusive todas as notas de um mês em um único arquivo.

## Como quero que você trabalhe
- Antes de codar, apresente o plano, a estrutura de pastas e as dúvidas. Espere minha aprovação.
- Desenvolva em fases (ver o final). Ao fim de cada uma, mostre como testar e espere meu OK.
- Não invente endpoints, campos de XML ou regras de leiaute. Se faltar documentação, peça o arquivo.
- Código, comentários e interface em português do Brasil. Assinatura do sistema: Miquéias Teles.

## Stack
- Python, com backend FastAPI rodando só em 127.0.0.1
- Frontend em HTML, CSS e JavaScript, aberto em janela desktop com pywebview
- SQLite
- `cryptography` (PFX), `httpx` ou `requests` (mTLS), `lxml` (XML), ReportLab + `qrcode` (PDF)
- Empacotamento em .exe com PyInstaller
- Proteja a API local com um token de sessão

## Documentação oficial (fonte da verdade)
Vou colocar os PDFs na pasta `/docs`, junto com um DANFSe real baixado do portal e o XML correspondente.
- Manual dos Contribuintes, APIs do ADN (versão mais recente), em gov.br/nfse > Documentação Atual
- Nota Técnica 008/2026 (versão mais recente): leiaute do DANFSe
- Esquemas XSD e anexos de leiaute da NFS-e
- Swagger produção: https://adn.nfse.gov.br/contribuintes/docs/index.html
- Swagger testes: https://adn.producaorestrita.nfse.gov.br/contribuintes/docs/index.html

## Certificado digital
- Na tela de Configurações, carrego o certificado A1 (.pfx) e a senha.
- Validar: senha correta, validade, titular e CNPJ do certificado, e fazer um teste de conexão com o ADN.
- Mostrar a data de vencimento e alertar 30 dias antes.
- A senha nunca fica em texto puro (nem no banco, nem em log). Usar o cofre do Windows (`keyring`/DPAPI).
- Se precisar gerar PEM temporário para o mTLS, manter a chave criptografada e apagar o arquivo logo após o uso.
- O certificado pode consultar CNPJs com a mesma raiz (matriz e filiais).

## Sincronização
- Autenticação por mTLS com o certificado.
- Consulta: `GET /contribuintes/DFe/{ultimoNSU}?cnpjConsulta={cnpj}&lote=true`
- Pontos a confirmar no Swagger antes de implementar (vêm de relatos de outros desenvolvedores):
  - retorno em `LoteDFe`, com até 50 documentos por chamada
  - XML em `ArquivoXml`, compactado em GZip e codificado em Base64
  - `StatusProcessamento` indica documentos localizados, nenhum documento ou rejeição
  - fim da fila pode vir como HTTP 404 com corpo; rejeição como HTTP 400 com corpo
- Começar no NSU 0 e continuar do último NSU salvo.
- Gravar documentos e último NSU na **mesma transação**, para nunca pular nota.
- Respeitar HTTP 429 (usar `Retry-After`), com pausa entre chamadas e sem repetição agressiva.
- Processar eventos (cancelamento, substituição etc.) e atualizar a situação da nota. Um evento pode chegar antes da nota.
- Não duplicar registros: chave de acesso única para notas.
- Mostrar progresso, permitir interromper e retomar, e manter um histórico das sincronizações.
- Permitir escolher o ambiente (produção ou produção restrita), com cursor de NSU separado por ambiente e CNPJ.

## Banco SQLite
Tabelas para: empresas/configurações, documentos (NSU, chave de acesso, tipo, XML original), notas (campos extraídos para filtro), eventos, controle de NSU e log de sincronização.
- Guardar o XML original sem alterações.
- CNPJ sempre como TEXTO (já existe CNPJ alfanumérico).
- Prever migrações de esquema e botão de backup do banco.

## Notas e filtros
A API traz notas em que a empresa é emitente, tomadora ou intermediária. A tela principal mostra por padrão as **recebidas** (tomadora ou intermediária), identificadas pelo CNPJ dentro do XML, com opção de ver as emitidas.
- Filtros: mês/ano (por **competência**, com opção de data de emissão), período livre, prestador (nome/CNPJ), número, chave, município, faixa de valor, situação e retenção de ISS.
- Tabela com ordenação, paginação, seleção múltipla e "selecionar todas do filtro" (todas as páginas).
- Totalizadores: quantidade, valor dos serviços, ISS, retenções e valor líquido.
- Exportar a lista para Excel e os XMLs em ZIP.

## PDF (DANFSe), funcionalidade principal
- O portal desativou a API que gerava o DANFSe em 03/08/2026, então o PDF é **gerado pelo nosso sistema**, a partir do XML.
- Seguir fielmente o leiaute da NT 008: A4, margens, fontes, blocos, campos (inclusive IBS/CBS), QR Code de consulta e marcação de nota cancelada ou substituída.
- Usar o DANFSe de exemplo em `/docs` para comparar visualmente.
- Só imprimir dados que estão no XML (ou nos eventos da nota).
- **Baixar em lote:** selecionar todas as notas do mês e gerar **um único PDF**, uma nota após a outra, cada uma começando em página nova, com marcadores (bookmarks) por nota.
  - Ordenação por data, prestador ou número
  - Canceladas ficam de fora por padrão, com opção de incluir
  - Capa/resumo opcional com lista e totais
  - Barra de progresso, sem travar a tela, funcionando com centenas de notas
  - Se alguma nota falhar, avisar quais; nunca omitir em silêncio
  - Nome sugerido: `TelesysNFSe_<CNPJ>_<AAAA-MM>.pdf`

## Interface
Moderna, limpa e profissional, com tema claro e escuro.
- Menu lateral: Painel, Notas, Sincronização, Configurações
- Painel: totais do mês, gráfico mensal, maiores prestadores, última sincronização, validade do certificado
- Visualização da nota na própria tela
- Mensagens de erro claras, em linguagem de usuário

## Fases
1. Estrutura do projeto, banco e tela de Configurações com validação do certificado
2. Sincronização por NSU, testada primeiro em produção restrita
3. Parser do XML, lista de notas e filtros
4. DANFSe individual no leiaute da NT 008
5. PDF único em lote
6. Painel, exportações, acabamento e .exe

Inclua testes automatizados para o parser, o controle de NSU e a geração em lote, usando XMLs de exemplo. Nunca versionar certificado, senha, banco ou XMLs reais (`.gitignore`).