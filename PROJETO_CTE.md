# Nova fase: CT-e (Conhecimento de Transporte Eletrônico) no Telesys

O Telesys já busca NFS-e (ADN) e NF-e (Ambiente Nacional), guarda os XMLs em SQLite, filtra, gera PDFs e baixa todas as notas do mês em um PDF único. Agora vamos acrescentar o **CT-e recebido pela empresa**, buscado pelo serviço de distribuição de DF-e do CT-e, com a mesma lógica.

## Como quero que você trabalhe
- **Leia primeiro o código atual**, principalmente a implementação da NF-e que acabamos de fazer (cliente do serviço, controle de NSU, bloqueio por consumo indevido, parser, DANFE, lote em PDF, tela de Sincronização e de Notas). Reaproveite e generalize o que servir. Não refatore o que funciona e não quebre NFS-e nem NF-e.
- Antes de codar, apresente o plano, as mudanças no banco (com migração) e as dúvidas, e espere meu OK.
- Trabalhe por fases (ver o final) e, ao fim de cada uma, mostre como testar e espere meu OK.
- **Não invente** códigos de retorno, campos, endereços nem regras de leiaute. Tudo vem dos documentos em `Docs/cte/`. Se faltar algo, peça o arquivo.
- Código, comentários e interface em português do Brasil.

## Documentação (fonte da verdade)
Em `Docs/cte/schemas/`, `Docs/cte/notas_tecnicas/` e `Docs/cte/manual/`. Leia nesta ordem:
1. NT 2015.002 (versão mais recente): web service de distribuição de DF-e do CT-e (endereços, parâmetros, códigos de retorno, atores, regras de consumo)
2. Manual de Orientação do Contribuinte (MOC) do CT-e: visão geral, anexo de leiaute e regras, e anexo do DACTE
3. NT 2026.002 e NT 2026.004: IBS/CBS no CT-e
4. Schemas XSD: distribuição de DF-e, pacote de liberação atual do CT-e e eventos

Também há XMLs reais da empresa (CT-e e evento) e um DACTE de referência. **Nunca versionar** esses arquivos, nem certificado, senha ou banco (`.gitignore`).

## O que vale para o CT-e (confirme tudo nos documentos acima)
- Serviço **CTeDistribuicaoDFe**, síncrono, método `cteDistDFeInteresse`, com o mesmo certificado A1 e mTLS. A versão do SOAP e os endereços vêm da NT e do MOC.
- Consulta por NSU (`distNSU` com `ultNSU`) e consulta pontual por NSU (`consNSU`). Lote de até 50 documentos, com `ultNSU` e `maxNSU`.
- **Diferença para a NF-e:** pelo que a NT descreve, o CT-e vem **completo** (`procCTe`), sem resumo e sem manifestação do destinatário. Se a versão vigente da NT disser outra coisa, siga a NT e me avise.
- Também chegam eventos (`procEventoCTe`, como cancelamento e carta de correção) e podem chegar EPEC e eventos de MDF-e relacionados. Documentos ou eventos que o sistema não interpreta devem ser guardados com o XML original, sem descartar.
- **Quem recebe o quê depende do papel da empresa na nota** (remetente, destinatário, expedidor, recebedor, tomador, terceiro autorizado). O **emitente** não recebe os próprios CT-e por este serviço. Na tela, mostrar o papel da empresa em cada nota (identificado pelo CNPJ dentro do XML) e permitir filtrar por papel.
- **Consumo indevido (erro 656):** quando `ultNSU` for igual a `maxNSU` (ou nenhum documento for localizado), esperar **pelo menos 1 hora** antes de consultar de novo, ou o que a NT vigente determinar. Reutilizar o mecanismo que já fizemos na NF-e, com o horário de liberação salvo no banco, e cursor separado do da NF-e.
- **Retenção:** os documentos ficam disponíveis no Ambiente Nacional por um tempo limitado (a NT que li fala em 3 meses). Mostrar na tela de Sincronização a data da última sincronização e **alertar quando passar de 60 dias**, para nunca perder nota. Confirmar o prazo na NT vigente.
- O NSU do CT-e é independente do da NF-e e do ADN.
- Escopo inicial: **modelo 57**. CT-e OS (modelo 67) e GTV-e (modelo 64): só implementar se a NT mostrar que o serviço distribui esses documentos. Se não souber, pergunte antes.

## Banco de dados
- Acrescentar o tipo `CTE` às tabelas generalizadas, com **migração segura e backup automático antes de migrar**.
- Cursor de NSU por tipo, CNPJ e ambiente, mais o horário da próxima consulta liberada.
- Guardar o XML original sem alterações.
- Campos para filtro: chave (44 caracteres, texto), número, série, tipo do CT-e (normal, complemento, anulação, substituição), modal, emitente (transportadora), remetente, destinatário, tomador, UF e município de origem e destino, data de emissão, valor da prestação, valor a receber, ICMS, situação (autorizado, cancelado) e papel da empresa.
- Eventos ligados à nota pela chave, aceitando o evento que chega antes da nota.
- CNPJ sempre como texto (já existe CNPJ alfanumérico).

## Sincronização
- Nova aba "CT-e" na tela de Sincronização, no mesmo padrão da NF-e: progresso, interromper e retomar, histórico, ambiente (produção ou homologação).
- Gravar documentos e NSU **na mesma transação**.
- Tratar de forma explícita cada código de retorno que a NT documenta, com mensagem clara ao usuário.

## Notas e filtros
- Mesma tela de Notas, agora com o seletor **NFS-e / NF-e / CT-e**, mesmos filtros e totalizadores, mais: transportadora, papel da empresa, tipo do CT-e, modal e UF de origem e destino.
- Totalizadores: quantidade, valor das prestações, ICMS e valor a receber.
- Seleção múltipla e "selecionar todas do filtro", em todas as páginas. Exportar lista para Excel e XMLs em ZIP.
- Vincular o CT-e às NF-e que ele transporta, quando as chaves estiverem no XML e a NF-e existir no sistema (mostrar nos detalhes da nota). Se a NT disser que a chave vem omitida para terceiros, mostrar como indisponível e não tentar adivinhar.

## PDF (DACTE), função principal
- Gerar o DACTE a partir do XML, seguindo o anexo do DACTE do MOC e as NTs vigentes: blocos, fontes, margens, código de barras da chave de acesso, campos de IBS/CBS e marcação de CT-e cancelado.
- Comparar visualmente com o DACTE de exemplo em `Docs/cte/`. **Só imprimir dados que estão no XML.**
- Tratar os tipos de CT-e (normal, complemento, anulação, substituição) e os modais conforme o leiaute. Se algum modal ou tipo não tiver exemplo, avisar em vez de supor.
- **Lote do mês em um único PDF**, reaproveitando o lote da NF-e: uma nota por início de página, marcadores por nota, ordenação, canceladas fora por padrão, capa opcional com totais, barra de progresso, aviso de falhas e nome `TelesysCTe_<CNPJ>_<AAAA-MM>.pdf`.

## Interface
Seguir o redesign atual. Seletor de tipo na tela de Notas e abas na Sincronização. No Painel, totais separados por tipo, e o alerta de "última sincronização há mais de 60 dias" para cada tipo.

## Fases
1. Ler o código, ler as NTs e apresentar o plano, a migração e as dúvidas
2. Banco generalizado para CT-e + cliente do serviço (SOAP, mTLS, descompactação), testado em **homologação**, reaproveitando o controle de consumo indevido
3. Sincronização na interface + parser de CT-e e eventos + lista de notas e filtros
4. DACTE individual
5. DACTE em lote (PDF único), vínculo com NF-e, exportações e acabamento

Inclua testes automatizados para o parser (CT-e e evento), o controle de NSU, o bloqueio por consumo indevido e a geração em lote, usando XMLs de exemplo (de preferência fictícios; os reais ficam fora do git).