# Esquemas, anexos e exemplos

Origem: https://github.com/Fm-s/open-nfse (commit 18d70dd, 31/10/2026), licença em LICENCA_open-nfse.txt.
É uma cópia de terceiros, não um download direto do gov.br.

- xsd/1.01: segundo o autor do repositório, pacote oficial 20260727 (inclui CNPJ alfanumérico).
- xsd/1.00: versão anterior, para notas antigas.
- anexos_json: planilhas oficiais dos Anexos I, II e C convertidas para JSON pelo autor
  (o campo "source", quando presente, indica a planilha de origem). A versão do Anexo I é 20260209.
- exemplos/nfse_ficticia.xml: derivado de um exemplo do repositório, com dados de identificação trocados.
- exemplos/evento_cancelamento_ficticio.xml: montado a partir do XSD (cancelamento, e101101).

Os dois exemplos passam na validação do XSD 1.01, mas são FICTÍCIOS: assinaturas falsas e
chave de acesso sem dígito verificador calculado. Servem para testar o parser, não para validar
assinatura, chave ou regras de negócio. O exemplo não tem grupos IBS/CBS.

Atenção (apontado pelo autor do repositório): o padrão TSChaveNFSe do XSD não é consistente com a
posição do CNPJ na chave quando o CNPJ é alfanumérico. Não rejeitar nota recebida só por isso.
