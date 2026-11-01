# Publicar a RideMatch num servidor

## 0. Desenvolvimento local
Ver `DATABASE.md` (Postgres via `docker compose`, `.env.example` → `.env`, `RIDEMATCH_ENV=development`). **Nunca** use `RIDEMATCH_ENV=development` num servidor público: ligaria contas de demonstração.

## 1. Sobre o MySQL Workbench

O MySQL Workbench **só liga a MySQL/MariaDB**. A RideMatch usa PostgreSQL em produção (já testado a sério). Para gerir as tabelas com uma interface equivalente ao Workbench, use uma destas (todas gratuitas):

| Ferramenta | Notas |
|---|---|
| **DBeaver** (recomendado) | Programa de secretária, muito parecido com o Workbench; liga a Postgres, MySQL e SQLite |
| **pgAdmin** | A ferramenta oficial do PostgreSQL |
| **Painel do fornecedor** | O Supabase/Neon têm um editor de tabelas no browser (ver, editar, filtrar linhas) |

Passar a app para MySQL é possível, mas obriga a reescrever o SQL de todas as 20 tabelas e a repetir todos os testes. Não compensa — o Postgres dá-lhe exactamente o mesmo (ver/editar tabelas, consultas, exportar).

## 2. Escolher onde publicar

| Opção | Base de dados | Ficheiros (fotos/documentos) | Custo aprox. |
|---|---|---|---|
| **Render** (web service + Postgres) | Postgres do Render | Disco persistente do Render (plano pago) | pago para ter disco |
| **VPS** (Hetzner, DigitalOcean, Contabo) | Postgres no próprio servidor | Disco do servidor (persistente) | ~4–6 €/mês, mais trabalho de configuração |
| **Railway** | Postgres do Railway | Volume persistente | pago por uso |

Importante: sem disco persistente, **as fotos e os documentos desaparecem a cada novo deploy** (a base de dados em Postgres continua a existir, mas deixa de ter os ficheiros a que se refere).

## 3. Variáveis de ambiente (obrigatórias em produção)

A app **recusa arrancar** em produção sem as duas primeiras — é de propósito, para nunca ficar online com segredos de demonstração.

| Variável | O que é |
|---|---|
| `DATABASE_URL` | Endereço do Postgres (o fornecedor dá-lhe este valor). Activa o modo produção. |
| `SECRET_KEY` | Chave secreta dos logins, 32+ caracteres. Gerar: `python3 -c "import secrets; print(secrets.token_urlsafe(48))"` |
| `ADMIN_INVITE_CODE` | Código secreto (12+ caracteres) para criar a **primeira conta de Admin**. |
| `ADMIN_PATH` | **Endereço secreto do painel de Admin**, ex: `gestao-q7x2m9k4` → `https://o-seu-site/gestao-q7x2m9k4`. 10+ letras/números/`-`/`_`, aleatório. A app recusa arrancar com valores previsíveis (`admin`, `painel`…). |
| `PUBLIC_BASE_URL` | Endereço público do site, ex: `https://ridematch.co.mz` |
| `DATA_DIR` | Pasta do disco persistente onde ficam fotos e documentos, ex: `/var/data` |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM` | Para enviar emails de verdade (código de recuperação de senha). Sem isto o email fica só registado. |
| `MANUAL_PAYMENT_INSTRUCTIONS` | Texto que o cliente vê ao pagar em modo manual: número M-Pesa/e-Mola e nome do titular. |
| `PAYSUITE_TOKEN`, `PAYSUITE_WEBHOOK_SECRET` | Pagamentos automáticos (os dois juntos). Sem eles, em produção, os pagamentos ficam em **modo manual**: o cliente indica o código da transação M-Pesa/e-Mola e o Admin confirma em Pagamentos. Nunca há pagamentos simulados em produção. |

Em produção **não há contas de demonstração** (`SEED_DEMO_DATA` fica desligado).

## 4. Publicar no Render — passo a passo (com `render.yaml`)

O projecto já traz o `render.yaml`, que cria sozinho: a app web, a base PostgreSQL e o disco persistente para fotos/documentos. Só tem de fazer isto:

**Antes (uma vez):**
1. Criar conta no **GitHub** (github.com) e no **Render** (render.com — pode entrar com o GitHub).
2. Criar um repositório **privado** no GitHub e enviar nele a pasta do projecto. O `.gitignore` já impede que o `.env` e os dados sigam junto. No terminal, dentro da pasta `ridematch`:
   ```
   git init
   git add .
   git commit -m "RideMatch"
   git branch -M main
   git remote add origin https://github.com/O-SEU-UTILIZADOR/ridematch.git
   git push -u origin main
   ```
   (Confirme no GitHub que **não** aparece nenhum ficheiro `.env`.)

**No Render:**
3. **New → Blueprint** → escolher o repositório `ridematch`. O Render lê o `render.yaml` e mostra o que vai criar (web + base de dados + disco).
4. Ele pede alguns valores:
   - `ADMIN_INVITE_CODE` → invente um código secreto (12+ caracteres) e **guarde-o**; é o que cria a conta de Admin.
   - `ADMIN_PATH` → invente um endereço secreto e aleatório para o painel de Admin (ex: `gestao-q7x2m9k4`) e **guarde-o**. Não use `admin`.
   - `PUBLIC_BASE_URL` → ponha `https://ridematch.onrender.com` por agora (corrija depois com o endereço real que o Render lhe der).
   - `MANUAL_PAYMENT_INSTRUCTIONS` → ex: `Envie o valor por M-Pesa para 84 000 0000 (RideMatch Lda) e escreva o código da SMS.`
   - `SMTP_*` → dados do serviço de email (pode deixar vazio e preencher depois em Environment).
5. Carregar em **Apply**. Demora uns minutos a construir. A `SECRET_KEY` é gerada automaticamente e a `DATABASE_URL` liga-se sozinha.
6. Quando ficar "Live", abrir **`https://o-seu-site/<ADMIN_PATH>`** (o endereço secreto, não a página normal) → **Criar conta** → usar o `ADMIN_INVITE_CODE` → fica criado o primeiro Admin. A página pública normal **não mostra** o Admin e o servidor recusa entradas e registos de Admin que não venham desse endereço.
7. Se o endereço real for diferente do que pôs no passo 4, vá a **Environment** e corrija `PUBLIC_BASE_URL`.

**Custos (confirmar em render.com/pricing, mudam com frequência):** a app tem de ser um plano **pago** (o gratuito "adormece" e não aceita disco persistente) e a base gratuita **expira ao fim de 30 dias**, por isso o `render.yaml` usa os planos pagos mais baixos: ~7 USD/mês (app) + ~6 USD/mês (base) + 0,25 USD/GB/mês (disco) — cerca de **13–14 USD/mês** no total.

**Emails reais:** sem SMTP o código de recuperação de senha **não chega** ao email do utilizador (fica só registado). Antes de abrir ao público, adicione `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD` em Environment (ex: conta Gmail com senha de aplicação, Brevo ou Mailgun).

## 5. Ligar o DBeaver/pgAdmin à base de dados

No painel do Postgres do fornecedor, usar o **External Database URL** (ou host, porta, base, utilizador, senha) e criar uma nova ligação PostgreSQL no DBeaver. Depois: Schemas → public → Tables. Pode ver e editar linhas, correr SQL e exportar.

Cuidados: edite dados à mão com cuidado (as tabelas estão ligadas entre si) e **nunca guarde a senha da base no código ou no GitHub**.

## 6. Depois de publicar — verificação rápida

- [ ] O site abre em `https://`
- [ ] `admin@ridematch.co.mz / admin123` **não** entra (confirma que não há contas demo)
- [ ] A página normal do site mostra só **Cliente** e **Dono** (sem separador Admin) e `https://o-seu-site/admin` dá 404
- [ ] Criou o Admin real com o código secreto
- [ ] Carregar uma foto de veículo, fazer novo deploy e confirmar que a foto continua lá (disco persistente a funcionar)
- [ ] Pedir recuperação de senha e confirmar que o email chega (SMTP)
- [ ] Fazer uma reserva de teste como cliente, pagar (manual: código fictício) e confirmar em Admin → Pagamentos; ver o saldo do Dono em "A minha carteira"
- [ ] Em Admin → Pagamentos **não** aparece o aviso "modo simulado"
- [ ] Ligar o DBeaver e ver a tabela `users`

## 7. Limites conhecidos

- O limite de pedidos (rate limit) é por processo; com 2 workers o limite efectivo é ligeiramente maior. Para escala maior, usar Redis.
- PaySuite: confirme no painel deles que o webhook aponta para `https://o-seu-site/api/webhooks/paysuite` e faça primeiro um pagamento real de valor baixo (não há ambiente de testes).
- Reembolsos (cancelamento de reserva paga, caução) são feitos pelo Admin fora da plataforma — a app avisa e regista no livro-razão.
- Faça cópias de segurança da base (`pg_dump`) e do `DATA_DIR`.

## 8. Segurança do painel de Admin

Camadas (nenhuma depende só de esconder o endereço):
1. **Endereço secreto** (`ADMIN_PATH`): a página pública não mostra o Admin; `/admin` dá 404 em produção; a página secreta não é indexada pelo Google.
2. **O servidor recusa** logins e registos de Admin que não venham da página secreta (mensagem genérica "Credenciais inválidas", sem revelar que a conta existe).
3. **Senha + bloqueio** após 5 tentativas falhadas, **limite de pedidos** por IP e **verificação de papel** em todas as rotas de Admin.
4. Cabeçalhos de segurança (anti-clickjacking, HSTS em https, etc.).

Boas práticas: senha de Admin longa e única; não partilhe o `ADMIN_PATH` nem o `ADMIN_INVITE_CODE`; se suspeitar que vazou, mude o valor em **Environment** e faça redeploy.
Limite honesto: o código da interface é um único ficheiro, por isso quem inspeccionar a página consegue *ler* os nomes das funções de Admin — mas sem login de Admin válido o servidor não devolve nenhum dado.

## 9. Entrar com Google (opcional)

1. Abrir **console.cloud.google.com** → criar um projeto "RideMatch".
2. **APIs e serviços → Ecrã de consentimento OAuth**: tipo *Externo*, nome "RideMatch", email de suporte, e publicar.
3. **APIs e serviços → Credenciais → Criar credenciais → ID do cliente OAuth** → tipo **Aplicação Web**.
4. Em **Origens JavaScript autorizadas** adicionar:
   - `http://localhost:5000` e `http://localhost` (para testar no computador)
   - `https://ridematch.onrender.com` (ou o seu domínio)
   (Não é preciso "URI de redirecionamento".)
5. Copiar o **ID do cliente** (termina em `.apps.googleusercontent.com`) e pôr em `GOOGLE_CLIENT_ID`
   — no `.env` em local, e em **Environment** no Render.
6. Recarregar a página: aparece o botão "Continuar com Google" no ecrã de entrar/criar conta.
