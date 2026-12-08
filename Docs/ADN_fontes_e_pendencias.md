# ADN Contribuintes: fontes e pendências

## Fonte do arquivo adn-contribuinte.openapi.json
Cópia do Swagger publicada por terceiros (licença MIT, Mergen Soluções Tecnológicas):
https://github.com/Fm-s/open-nfse/blob/main/specs/adn-contribuinte.openapi.json
Estado do repositório: commit 18d70dd, de 31/10/2026.
NÃO foi baixada diretamente do gov.br. Conferir com o Swagger oficial:
https://adn.nfse.gov.br/contribuintes/docs/index.html

## O que o arquivo define
- GET /DFe/{NSU} (sob /contribuintes); NSU inteiro de 64 bits
- Query: cnpjConsulta (texto) e lote (booleano, padrão true)
- GET /NFSe/{ChaveAcesso}/Eventos
- Respostas de /DFe: 200, 400 e 404, com o mesmo corpo (LoteDistribuicaoNSUResponse)
- StatusProcessamento: REJEICAO, NENHUM_DOCUMENTO_LOCALIZADO, DOCUMENTOS_LOCALIZADOS
- Item de LoteDFe: NSU, ChaveAcesso, TipoDocumento, TipoEvento, ArquivoXml, DataHoraGeracao
- Erros e Alertas: Codigo, Descricao, Complemento, Parametros, Mensagem
- Documentos compactados em GZip, em base64

## O que o arquivo NÃO define (não tratar como regra oficial)
- Quantidade máxima por lote (relatos de desenvolvedores: 50)
- Se o NSU informado é inclusivo ou exclusivo (relatos: retorna NSUs maiores)
- Limite de requisições, HTTP 429 e Retry-After
- Lista de códigos de erro
Tratar de forma defensiva e confirmar em produção restrita.

## Manual dos Contribuintes
Baixar em gov.br/nfse > Biblioteca > Documentação técnica > Documentação atual:
https://www.gov.br/nfse/pt-br/biblioteca/documentacao-tecnica/documentacao-atual/manual-contribuintes-apis-adn-sistema-nacional-nfse.pdf
A cópia consultada era a versão 1.0 (12/02/2026). Há relato de uma versão 1.1 (03/11/2026):
conferir a versão ao baixar.
