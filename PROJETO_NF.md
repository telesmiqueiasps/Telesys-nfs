# Nova fase: NF-e (modelo 55) no Telesys

O Telesys já busca NFS-e no ADN, guarda os XMLs em SQLite e gera PDFs em lote. Agora vamos acrescentar a **NF-e de produto (modelo 55) recebida pela empresa**, buscada no Ambiente Nacional da NF-e, com a mesma lógica: sincronizar por NSU, guardar o XML, filtrar, ver e baixar o DANFE, inclusive todas as notas do mês em um único PDF.

## Como quero que você trabalhe
- **Leia primeiro o código atual** (estrutura, banco, tela de Sincronização, certificado, geração de PDF em lote, estilos). Siga os padrões que já existem e reaproveite o que servir. Não refatore o que funciona.
- Antes de codar, apresente o plano, as mudanças no banco (com migração) e as dúvidas, e espere meu OK.
- Trabalhe por fases (ver o final) e, ao fim de cada uma, mostre como testar e espere meu OK.
- **Não invente** códigos de retorno, campos, endereços nem regras de leiaute. Tudo vem dos documentos em `Docs/nfe/`. Se faltar algo, peça o arquivo.
- Código, comentários e interface em português do Brasil.

## Documentação (fonte da verdade)
Em `Docs/nfe/schemas/` e `Docs/nfe/notas_tecnicas/`. Leia nesta ordem:
1. NT 2014.002 v.1.40: web service de distribuição de DF-e (endereços, parâmetros, códigos de retorno, regras de uso)
2. NT 2018.002: consumo indevido (bloqueio por consultas repetidas)
3. NT 2020.001 v.1.60: manifestação do destinatário
4. NT 2025.002 v.1.60 e NT 2026.011: leiaute com IBS/CBS e eventos da Reforma Tributária
5. NT 2026.010 v.1.10 e o anexo do DANFE do Manual de Orientação do Contribuinte (MOC): leiaute do PDF
6. Schemas XSD: distribuição de DF-e, pacote de liberação 010i e eventos

Também há XMLs reais da empresa (resumo, nota completa e evento) e um DANFE de referência. **Nunca versionar** esses arquivos, nem certificado, senha ou banco (`.gitignore`).

## Como a NF-e funciona (confirme tudo nas NTs acima)
- O serviço **NFeDistribuicaoDFe** é **SOAP/XML** com mTLS usando o mesmo certificado A1 já configurado. Não é a API REST do ADN.
- A consulta por NSU (`distNSU` com `ultNSU`) devolve um lote de documentos em `docZip` (GZip em base64), com `ultNSU` e `maxNSU` para controlar a paginação.
- O que chega **primeiro é só o resumo** (`resNFe`). O **XML completo** (`procNFe`) só vem depois que o destinatário registra um evento de manifestação, como a **Ciência da Operação**. Também chegam eventos (`procEventoNFe`, `resEvento`), como cancelamento e carta de correção.
- **Consumo indevido:** repetir consulta sem novidade bloqueia o CNPJ por um período (erro 656). A regra exata de quando parar e quando voltar está na NT. Implemente de forma conservadora: quando `ultNSU` for igual a `maxNSU`, ou quando nenhum documento for localizado, não consulte de novo antes do prazo da NT. Mostre o "próxima consulta liberada às..." na tela e persista esse horário, para o bloqueio sobreviver ao fechamento do programa. O limite vale por CNPJ e pode afetar outros sistemas que usem o mesmo certificado.
- O NSU da NF-e é independente do NSU do ADN.

## Banco de dados
- Generalizar as tabelas para suportar vários tipos de documento (`NFSE`, `NFE`), sem quebrar os dados atuais, com **migração segura e backup automático antes de migrar**.
- Cursor de NSU separado por **tipo, CNPJ e ambiente**, mais o horário da próxima consulta liberada.
- Guardar o XML original sem alterações, e o tipo do conteúdo: resumo, nota completa ou evento.
- Notas: chave de acesso única (44 caracteres, tratar como texto), número, série, emitente (nome e CNPJ), data de emissão, valor total, situação (autorizada, cancelada etc.), se o XML completo já foi baixado e o estado da manifestação.
- Eventos ligados à nota pela chave. Um evento pode chegar antes da nota: guardar e vincular depois.
- CNPJ sempre como texto (já existe CNPJ alfanumérico).

## Sincronização
- Nova aba "NF-e" na tela de Sincronização, com o mesmo estilo da NFS-e: progresso, interromper e retomar, histórico, escolha de ambiente (produção ou homologação).
- Gravar documentos e NSU **na mesma transação**.
- Tratar de forma explícita cada código de retorno que a NT documenta (nenhum documento, consumo indevido, rejeições), com mensagens claras em linguagem de usuário.
- A UF do autor da consulta e os demais campos de parâmetro vêm das Configurações (validar na NT).

## Manifestação do destinatário
- Na lista, nota que só tem resumo aparece como "só resumo", com botão **Registrar ciência e baixar XML**.
- Permitir ação em massa para as notas selecionadas.
- Depois de registrar a ciência, a nota fica "aguardando XML" e o próximo ciclo de sincronização busca o completo.
- **A ciência automática é opcional e fica desligada por padrão**, com um aviso claro nas Configurações de que manifestar tem efeito fiscal. Registrar o resultado de cada envio.
- Os demais tipos de manifestação (confirmação, desconhecimento, operação não realizada) ficam como botões na nota, com confirmação antes de enviar e campo de justificativa quando a NT exigir. Implementar só depois das fases principais.

## Notas e filtros
- Mesma tela de Notas, com seletor **NFS-e / NF-e**, mesmos filtros (mês e ano, período, emitente por nome ou CNPJ, número, chave, faixa de valor, situação) e totalizadores.
- Para NF-e: o mês padrão é a data de emissão, e há filtro por "XML completo / só resumo / cancelada".
- Seleção múltipla e "selecionar todas do filtro", em todas as páginas.
- Exportar lista para Excel e os XMLs em ZIP.

## PDF (DANFE), função principal
- Gerar o DANFE modelo 55 **a partir do XML completo**, seguindo o leiaute da NT 2026.010 v.1.10 e o anexo do DANFE do MOC: blocos, fontes, margens, código de barras da chave de acesso, campos de IBS/CBS, e marcação de nota cancelada.
- Comparar visualmente com o DANFE de exemplo em `Docs/nfe/`. **Só imprimir dados que estão no XML.**
- Notas **só com resumo não geram DANFE**. No lote, listar essas notas ao final ("sem XML completo: N notas") e oferecer registrar a ciência.
- **Lote do mês em um único PDF:** mesma ideia da NFS-e (uma nota por página de início, marcadores por nota, ordenação, canceladas fora por padrão, capa opcional com totais, barra de progresso sem travar a tela, aviso de falhas e nome `TelesysNFe_<CNPJ>_<AAAA-MM>.pdf`). Reaproveitar o código do lote atual.
- Notas com muitos itens passam de uma página: o DANFE deve paginar conforme a especificação.

## Interface
Seguir o redesign atual (azul da logo, régua de meses, botão principal "Baixar as N notas em um PDF"). NF-e e NFS-e compartilham a tela, com o seletor de tipo. Painel com totais separados por tipo.

## Fases
1. Ler o código, ler as NTs e apresentar o plano, a migração do banco e as dúvidas
2. Banco generalizado + cliente do serviço de distribuição (SOAP, mTLS, descompactação) testado em **homologação**, com o controle de consumo indevido
3. Sincronização na interface + parser de resumo, nota completa e evento + lista de notas e filtros
4. Manifestação (ciência) e busca do XML completo
5. DANFE individual
6. DANFE em lote (PDF único), exportações e acabamento

Inclua testes automatizados para o parser (resumo, nota completa, evento), o controle de NSU, o bloqueio por consumo indevido e a geração em lote, usando XMLs de exemplo (de preferência fictícios; os reais ficam fora do git).