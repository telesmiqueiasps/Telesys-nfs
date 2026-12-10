# Guia de Segurança e Blindagem — Telesys (NFS-e / NF-e / CT-e)

Este guia explica **tudo o que foi implementado para proteger o Telesys** contra cópias não autorizadas, acesso externo ao banco SQLite (inclusive por agentes de IA rodando no PC do cliente) e falsificação do validador online — e **o passo a passo exato** do que você precisa configurar.

---

## 1. O que já está ativo automaticamente (sem precisar configurar nada)

Assim que você abrir o novo executável, a **Migração 005** roda automaticamente (fazendo backup preventivo do banco antes) e ativa imediatamente:

1. **Chave Mestra no Cofre do Windows (DPAPI):**
   - Na primeira abertura, o Telesys gera uma chave criptográfica aleatória de **256 bits** e salva **exclusivamente no Cofre de Credenciais do Windows** (nunca dentro do `.db`, nem no código, nem em arquivos `.env`).
2. **Selo de Integridade HMAC-SHA256 em Usuários e Configurações Críticas:**
   - Todos os usuários (`usuario`, `nome`, `senha_hash`, `is_admin`, `ativo`, `permissoes`) e configurações críticas (`id_validador`, `exigir_assinatura_ed25519`, `ed25519_chave_publica`, `licenca_token_assinado`) recebem um selo criptográfico **HMAC-SHA256**.
   - **O que acontece se alguém (ou uma IA) abrir `telesys_nfse.db` por fora** e tentar criar um usuário, mudar `is_admin = 1`, alterar permissões ou trocar o `id_validador`?
     → No próximo login, o Telesys detecta a violação de integridade na hora e bloqueia com erro:
     *"Violação de integridade detectada no banco local: o registro foi alterado fora do sistema."*
3. **Criptografia AES-256-GCM automática para todos os novos XMLs:**
   - Todo novo XML de NFS-e, NF-e ou CT-e salvo em `documentos_dfe` passa a ser gravado cifrado com **AES-256-GCM** (`ENC1:...`), usando nonce aleatório único por registro.
   - Quem abrir o `.db` em um leitor SQLite (ou pedir para uma IA ler o banco) verá apenas texto cifrado ilegível.
4. **Hardware ID único da máquina (`TS-XXXX-XXXX-XXXX-XXXX`):**
   - Calculado a partir do `MachineGuid` do Registro do Windows + identificadores do hardware. Visível na aba **Admin** com botão **Copiar**.

---

## 2. O que você deve fazer agora em cada instalação (Passo a Passo)

### Passo 1 — Criptografar os XMLs antigos que já estavam no banco
Os XMLs que você importou **antes** desta atualização continuam funcionando normalmente (leitura retrocompatível). Para criptografá-los também:
1. Entre no Telesys como **admin**.
2. Vá na aba **Admin**.
3. No bloco **Blindagem anti-cópia e banco criptografado**, confira o contador **XMLs criptografados (AES-256)**.
4. Clique em **Criptografar XMLs pendentes agora**.
   - Em poucos segundos todos os XMLs antigos ficam 100% cifrados em AES-256-GCM.

---

### Passo 2 — Ativar a Licença Assinada Ed25519 + Trava de Máquina no Netlify (Anti-Cópia / Anti-IA)

Hoje o `clientes.json` estático continua funcionando normalmente para não quebrar seus clientes atuais. Quando quiser ativar a **proteção máxima** (impedindo cópia do `.exe` para outros PCs e impedindo qualquer IA de falsificar o validador via arquivo `hosts`/proxy):

#### 2.1. Gerar o seu par de chaves Ed25519 (fazer 1 única vez)
No seu PC de desenvolvimento, rode:
```powershell
.venv\Scripts\python.exe validador_netlify\gerar_chaves_ed25519.py
```
O script vai imprimir duas chaves:
- **Chave Privada** → vai **SOMENTE** no painel do Netlify (nunca passe para clientes nem suba no GitHub!).
- **Chave Pública** → vai na aba **Admin** do Telesys em cada cliente.

#### 2.2. Subir a Netlify Function no seu site `mtsistemvalidador.netlify.app`
1. Copie a pasta `validador_netlify/netlify/` (que contém `netlify/functions/validar.js`) para a raiz do repositório do seu site `mtsistemvalidador.netlify.app`.
2. Faça deploy/push no Netlify.
3. No painel do Netlify, acesse **Site configuration → Environment variables → Add a variable**:
   - **Key:** `TELESYS_ED25519_PRIVATE_KEY`
   - **Value:** cole a **Chave Privada** gerada no passo 2.1.
4. Faça um **redeploy** do site para a variável entrar em vigor.

#### 2.3. Autorizar máquinas no seu `clientes.json`
No seu `clientes.json` no Netlify, adicione o campo opcional `maquinas_autorizadas` com os **Hardware IDs** copiados da aba Admin de cada cliente:

```json
{
  "mensagem_update": "",
  "clientes": [
    {
      "id": "CLIENTEXYZTELESYS",
      "status": "ok",
      "maquinas_autorizadas": [
        "TS-A1B2-C3D4-E5F6-7890",
        "TS-9988-7766-5544-3322"
      ]
    }
  ]
}
```
- Se alguém copiar o `.exe` para um PC cujo `machine_id` **não esteja nessa lista**, o servidor bloqueia imediatamente (`HTTP 403`).
- Se você omitir `maquinas_autorizadas` (ou usar `["*"]`), aquele cliente pode rodar em qualquer PC, mas ainda protegido por assinatura Ed25519.
- Se mudar `"status"` para `"bloqueado"`, o acesso trava imediatamente.

#### 2.4. Ligar o modo Ed25519 na aba Admin do Telesys
1. Entre como **admin** no Telesys do cliente.
2. Copie o **Hardware ID desta máquina** (botão **Copiar**) e coloque no `maquinas_autorizadas` do `clientes.json`.
3. No bloco **Blindagem anti-cópia e banco criptografado**:
   - Marque **Exigir licença assinada Ed25519 + trava de Hardware ID (anti-fraude)**.
   - Confirme a URL: `https://telesysnfsvalidador.netlify.app/.netlify/functions/validar`.
   - Cole a sua **Chave Pública Ed25519**.
   - Clique em **Salvar blindagem**.
4. Clique em **Testar validação online** no topo da aba Admin para confirmar `Status: ok`.

---

## 3. Pontos importantes que você precisa saber (Operação e Backup)

1. **Os backups `.db` são vinculados ao Cofre do Windows daquela máquina:**
   - Como a chave AES-256-GCM e a chave HMAC ficam no Cofre do Windows (DPAPI) daquele computador, **copiar o arquivo `telesys_nfse.db` para outro PC não abre os XMLs cifrados nem valida os selos HMAC** — isso é justamente o que impede roubo/cópia do banco!
   - **Como migrar de computador com segurança?**
     Use a própria exportação **ZIP de XMLs** (em Notas → NFS-e / NF-e / CT-e) ou reimporte da pasta do ERP / sincronize no computador novo.
2. **Acesso offline com licença Ed25519:**
   - Quando a licença Ed25519 é validada online, o token assinado fica salvo em cache (válido por **24 horas**). Se a internet do cliente cair temporariamente durante o dia, ele continua entrando normalmente dentro dessas 24h; depois disso, precisa validar online novamente.
3. **Como testar se a proteção anti-adulteração está funcionando:**
   - Se alguém abrir o `telesys_nfse.db` no DB Browser for SQLite e alterar a coluna `permissoes` ou `is_admin` de um usuário comum, ao tentar fazer login com esse usuário o Telesys bloqueará na hora com alerta de violação de integridade.
4. **Próxima camada opcional (Etapa 3 futura — compilação nativa):**
   - Caso queira dificultar ainda mais engenharia reversa do `.exe` (impedir descompilação do Python do PyInstaller), podemos compilar os módulos `src/telesys_nfse/seguranca/` e `src/telesys_nfse/auth/` com **Cython/Nuitka** para binário nativo C (`.pyd`) quando você instalar o Microsoft C++ Build Tools na máquina de build.
