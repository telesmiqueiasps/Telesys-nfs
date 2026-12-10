# Site Validador de Licenças — Telesys (Netlify)

Esta pasta contém o site completo do validador assinado (**Ed25519 + Hardware ID**) já integrado ao [netlify.toml](file:///c:/Users/Windows/Documents/GitHub/Telesys-nfs/netlify.toml) da raiz do repositório.

## Estrutura

- `netlify.toml` (na raiz do repo): instrui o Netlify a publicar **apenas** `validador_netlify/public/` e a function `validador_netlify/netlify/functions/validar.js`. O código Python do Telesys e o `clientes.json` **não ficam públicos** na web!
- `public/index.html`: página institucional limpa de status do serviço.
- `clientes.json`: cadastro privado dos clientes (lido somente no servidor pela function `validar.js`, nunca exposto diretamente via HTTP).
- `netlify/functions/validar.js`: endpoint `/.netlify/functions/validar` que valida `id` + `machine_id` e devolve token assinado com Ed25519 (validade de 24h).
- `gerar_chaves_ed25519.py`: script local para gerar seu par de chaves (rodar 1 única vez).

## Como subir no Netlify (5 minutos)

1. **Gere seu par de chaves Ed25519** no seu PC (1 única vez):
   ```powershell
   .venv\Scripts\python.exe validador_netlify\gerar_chaves_ed25519.py
   ```
   Guarde a **Chave Privada** e a **Chave Pública** com segurança.

2. **Cadastre seus clientes** em `validador_netlify/clientes.json` e faça `git push`:
   ```json
   {
     "mensagem_update": "",
     "clientes": [
       {
         "id": "SEU_CLIENTE_ID",
         "nome": "Nome da Empresa",
         "status": "ok",
         "versao_atual": "1.0.0",
         "exe_url": "",
         "maquinas_autorizadas": [
           "TS-XXXX-XXXX-XXXX-XXXX"
         ]
       }
     ]
   }
   ```
   - Para bloquear um cliente: troque `"status"` para `"bloqueado"` e faça push.
   - Para liberar todas as máquinas de um cliente (sem trava de Hardware ID): use `"maquinas_autorizadas": ["*"]`.

3. **Crie o projeto no Netlify** apontando para este repositório GitHub:
   - O Netlify detectará automaticamente o `netlify.toml` da raiz (`base = "validador_netlify"`, `publish = "public"`, `functions = "netlify/functions"`).
   - Não precisa configurar comando de build (deixe vazio).

4. **Cadastre a Chave Privada no Netlify:**
   - Vá em **Site configuration → Environment variables → Add a variable**:
     - **Key:** `TELESYS_ED25519_PRIVATE_KEY`
     - **Value:** cole a **Chave Privada** gerada no passo 1.
   - Clique em **Deploys → Trigger deploy → Deploy site**.

5. **Teste no navegador:**
   - Acesse `https://<seu-site>.netlify.app/.netlify/functions/validar`
   - Deve retornar: `{"servico":"Telesys Validador Ed25519","status":"online","chave_configurada":true}`.

6. **Ative no Telesys (aba Admin):**
   - Informe o **ID validador** do cliente.
   - Marque **Exigir licença assinada Ed25519 + trava de Hardware ID**.
   - Preencha a **URL da Netlify Function**: `https://<seu-site>.netlify.app/.netlify/functions/validar`.
   - Cole a **Chave Pública Ed25519** e clique em **Salvar blindagem** → **Testar validação online**.
