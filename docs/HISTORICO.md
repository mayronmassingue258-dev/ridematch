# RideMatch — Histórico de desenvolvimento (até Outubro 2026)

> Documento antigo, mantido só como histórico. Partes dele (SQLite, códigos de convite, PythonAnywhere) já não se aplicam — ver o README.md atual.

Aplicação full-stack funcional: **Flask + SQLite** no backend, **HTML/CSS/JS puro** no frontend
(identidade azul/branco com modo escuro), autenticação em **3 níveis de acesso**
(Cliente, Operador, Admin), gestão de veículos, reservas, **multas** e **localização GPS**.

## Como correr

```bash
cd ridematch
pip install -r requirements.txt
python3 app.py
```

Depois abra **http://localhost:5000** no navegador. O servidor cria e semeia
automaticamente a base de dados `ridematch.db` (SQLite) na primeira execução.

## Contas de demonstração

| Papel     | Email                        | Senha         |
|-----------|------------------------------|---------------|
| Admin     | admin@ridematch.co.mz        | admin123      |
| Operador  | operador@ridematch.co.mz     | operador123   |
| Cliente   | cliente@ridematch.co.mz      | cliente123    |

## Registo de novas contas

O ecrã de login/signup mostra três separadores: **Cliente, Operador, Admin**.

- **Cliente**: registo livre, requer número da carta de condução.
- **Operador**: requer código de convite `RIDE-OP-2026`.
- **Admin**: requer código de convite `RIDE-ADMIN-2026`.

Isto evita que qualquer pessoa crie uma conta com privilégios elevados apenas
preenchendo um formulário — em produção, troque estes códigos e faça-os
rotativos/geridos pelo próprio painel Admin.

## Configurar pagamentos reais — M-Pesa, e-Mola, Visa/Mastercard (opcional)

Por defeito, os pagamentos ficam em **modo simulado** — confirmam-se instantaneamente,
sem mover dinheiro nenhum. Para aceitar pagamentos reais, integramos com a
**[PaySuite](https://paysuite.co.mz)**, uma fintech moçambicana aprovada pelo Sandbox
regulatório do Banco de Moçambique, que junta M-Pesa, e-Mola, Mkesh e cartões
Visa/Mastercard numa só API.

### ⚠️ Aviso importante antes de ativares isto

**A PaySuite não tem ambiente de testes.** Assim que a tua conta estiver ativa,
**todas as transações são reais** — cada pagamento de teste move dinheiro verdadeiro.
Recomenda-se testar primeiro com valores muito pequenos (ex: reservas de 1-5 MT)
antes de confiares no fluxo por completo.

### Como ativar

1. Cria uma conta em **paysuite.co.mz** e ativa-a (processo de verificação da própria PaySuite).
2. No painel, vai a **Settings → API Access** para obteres o teu token, e configura
   um "webhook secret" para assinar as notificações.
3. Define estas variáveis de ambiente antes de correr `python app.py` (ou no
   painel de "Environment variables" da tua plataforma de deploy):
   ```powershell
   $env:PAYSUITE_TOKEN="o-teu-token-de-producao"
   $env:PAYSUITE_WEBHOOK_SECRET="o-teu-webhook-secret"
   $env:PUBLIC_BASE_URL="https://oteudominio.pythonanywhere.com"
   python app.py
   ```
   O `PUBLIC_BASE_URL` **tem de ser um endereço público e acessível pela internet**
   (não funciona com `localhost`) — a PaySuite precisa de conseguir chamar o teu
   servidor para confirmar os pagamentos. Ou seja, isto só funciona depois de
   publicares a aplicação num servidor real (ver secção de deploy abaixo).
4. Ao criar uma conta/reserva, o cliente é redireccionado para a página de checkout
   da PaySuite, escolhe M-Pesa, e-Mola ou cartão, confirma no telemóvel (PIN) ou
   introduz os dados do cartão — a RideMatch fica automaticamente a aguardar a
   confirmação e atualiza a reserva assim que o pagamento é validado.

### Sobre a comissão da tua plataforma

A PaySuite cobra uma taxa de processamento (~6% à data desta escrita — confirma
sempre na página de tarifários deles). Essa taxa é o **custo** de aceitar o
pagamento; a tua comissão de 8-15% é simplesmente a tua margem sobre o preço do
aluguer — não precisas de nenhuma configuração extra para isso **enquanto todos os
veículos forem da própria RideMatch**. Só precisarás de "split de pagamento" (dividir
automaticamente entre ti e donos de veículos externos) se e quando abrires a
plataforma a frotistas independentes — nessa altura, confirma diretamente com a
PaySuite se e como suportam divisão automática de pagamentos.

## Configurar emails reais (opcional)

Por defeito, os emails ficam apenas registados (modo simulado — vê-los em
Admin → Emails). Para enviar emails de verdade, defina estas variáveis de
ambiente antes de correr `python app.py`:

```powershell
$env:SMTP_HOST="smtp.gmail.com"
$env:SMTP_PORT="587"
$env:SMTP_USER="o-seu-email@gmail.com"
$env:SMTP_PASSWORD="a-sua-app-password"
$env:SMTP_FROM="RideMatch <o-seu-email@gmail.com>"
python app.py
```

Com o Gmail, `SMTP_PASSWORD` tem de ser uma "App Password" gerada na sua conta
Google (não a senha normal) — pesquise "Gmail app passwords" para gerar uma.
Qualquer outro fornecedor SMTP (SendGrid, Mailgun, Outlook, etc.) funciona da
mesma forma, só muda o `SMTP_HOST`/`SMTP_PORT`.

## Estrutura

```
ridematch/
├── app.py              # Backend Flask (API REST + serve o frontend)
├── requirements.txt
├── static/
│   └── index.html      # Frontend SPA (login, painel cliente, operador, admin)
└── ridematch.db         # Criado automaticamente (SQLite)
```

## O que está implementado

- **Busca e filtros de veículos**: barra de pesquisa livre (nome/marca/descrição) +
  filtros por categoria, província e marca — categorias agora incluem também Camião e
  Carrinha, além de Económico/SUV/Pickup/Luxo. Cada veículo pode ter marca e cilindrada
  registadas, visíveis nos cartões, na ficha e na comparação.
- **Marketplace de donos (P2P)**: o papel "Dono" (antigo "Operador") regista os seus
  próprios veículos na plataforma. Cada reserva paga gera automaticamente um "ledger"
  (livro-razão imutável, só com inserções) a dividir o valor entre o Dono e a comissão
  da plataforma (8–15%, configurável por Dono pelo Admin, com 12% por defeito).
  O Dono vê o seu saldo em "A minha carteira" e pede levantamentos (M-Pesa, e-Mola ou
  transferência bancária); o Admin processa esses pedidos manualmente em "Levantamentos"
  (não há ainda nenhum gateway moçambicano com API de payout automático confirmada —
  ver nota abaixo).
- **Modo mobile**: landing page, autenticação e toda a aplicação (sidebar, tabelas,
  formulários) adaptados para ecrãs pequenos — menu lateral em painel deslizante, tabelas
  com deslize horizontal em vez de ficarem cortadas.
- **Página pública (landing page)**: antes do login, com animações, contadores, frota em
  destaque e modo escuro — pensada para converter visitantes em contas novas.
- **PostgreSQL em produção** (opcional, recomendado no Render — ver secção própria abaixo),
  com SQLite como padrão local.
- **Pagamentos reais** (M-Pesa, e-Mola, Visa/Mastercard) via integração com a PaySuite —
  fluxo de checkout real com confirmação por webhook, com fallback automático para modo
  simulado quando não configurado (ver secção própria abaixo).
- **Chat**: conversa por reserva entre cliente e Operador/Admin, com notificação automática
  de mensagens novas. Admin/Operador têm uma vista "Mensagens" com todas as conversas ativas.
- **Emails**: envio real via SMTP (configurável por variáveis de ambiente — ver secção
  "Configurar emails reais" abaixo). Sem configuração, os emails ficam em modo simulado
  (apenas registados, visíveis ao Admin em "Emails"). Disparado no registo de conta,
  confirmação de pagamento e emissão de multa.
- **Reserva completa**: local de levantamento e devolução personalizáveis, entrega do
  veículo ao domicílio (taxa fixa MT 500), e código de cupão de desconto (percentagem
  ou valor fixo) aplicado automaticamente ao total.
- **Cupões & descontos**: Admin cria/desativa cupões com validade e limite de utilizações;
  o desconto é validado e aplicado no momento da reserva.
- **Calendário de ocupação**: grelha mensal por veículo (Admin/Operador) mostrando os dias
  reservados, com navegação entre meses.
- **Manutenção da frota**: registo de troca de óleo, pneus, revisão, seguro, inspeção — com
  data feita e próxima data, alerta de itens em atraso ou a vencer nos próximos 30 dias.
- **Ficha completa do veículo**: especificações (lugares, portas, transmissão, combustível,
  ar condicionado, ano, descrição), galeria de fotos reais (upload pelo Operador/Admin),
  avaliações do veículo, tudo num ecrã de detalhe acessível ao clicar em qualquer cartão.
- **Comparação lado a lado**: o cliente seleciona até 3 veículos na página de veículos
  disponíveis e compara preço, specs e avaliação numa tabela.
- **Autenticação** com JWT, senhas com hash (werkzeug), 3 níveis de acesso e
  bloqueio de contas suspensas.
- **Veículos**: listagem pública com filtros, criação/edição (Operador/Admin),
  mudança de estado (disponível / alugado / manutenção).
- **Reservas**: criação pelo cliente, pagamento obrigatório para confirmar (aluguer + caução
  combinados), confirmação/cancelamento/conclusão pelo Operador/Admin, cálculo automático do total.
- **Alteração e cancelamento de reserva**: o cliente pode mudar as datas enquanto a reserva
  ainda não foi paga, e cancelar em qualquer estado anterior a "concluída".
- **Comprovativo digital**: ecrã com todos os detalhes da reserva e histórico de pagamentos,
  pronto para consultar ou imprimir/guardar como PDF.
- **Caução**: calculada automaticamente (2 dias de aluguer) em cada reserva, cobrada junto com
  o aluguer, e devolvida/retida pelo Operador/Admin após a conclusão da reserva (com nota).
- **Inspeção digital do veículo**: Operador/Admin registam odómetro, nível de combustível,
  notas e fotos (upload real, guardadas em `static/uploads/inspections/`) na entrega e na
  devolução — visível ao cliente na sua reserva.
- **Avaliações**: o cliente avalia (1–5 estrelas + comentário) uma reserva concluída, uma vez
  por reserva; a média aparece nos cartões de veículo, e o Admin/Operador vê a lista completa.
- **Pagamentos (simulados)**: M-Pesa, e-Mola e Cartão — gera referência de transação,
  confirma a reserva/multa automaticamente e fica visível no painel Admin/Operador
  em "Pagamentos" (com totais por método).
- **Multas (segurança rodoviária)**: Operador/Admin registam infrações associadas
  a um cliente e veículo; o cliente paga através do mesmo fluxo de pagamento.
- **Localização GPS com mapa real (Leaflet + OpenStreetMap)**: cada veículo guarda
  `lat`/`lng` e hora da última atualização; o cliente só vê a localização de um
  veículo que tenha reservado ativo, com mapa próprio.
- **Notificações in-app**: sino no topo com contagem de não lidas, gerado
  automaticamente em eventos-chave (reserva criada, pagamento confirmado, multa
  emitida, mudança de estado), com verificação periódica (polling).
- **Auditoria/Segurança**: todos os logins, registos, mudanças de estado e
  ações administrativas ficam gravados em `security_logs` e visíveis ao Admin.
- **Painel Admin com barra lateral** (Visão geral, Veículos, Reservas, Clientes,
  Operadores, Multas, Pagamentos, Avaliações, Localização, Segurança).
- **Painel Operador** (subconjunto operacional: Veículos, Reservas, Multas, Pagamentos, Localização).
- **Painel Cliente** (Veículos, Minhas reservas, Multas, Perfil).
- **Modo escuro** persistente na interface, mesma identidade azul/branco em ambos os modos.

## Base de dados: PostgreSQL em produção (recomendado no Render)

Por defeito, a aplicação usa **SQLite** (um único ficheiro `ridematch.db`) — ótimo para
correr localmente, mas em muitas plataformas de deploy (incluindo o Render) o sistema
de ficheiros **não é permanente**: a cada novo deploy ou reinício, o ficheiro perde-se e
os dados voltam à estaca zero.

Para dados a sério e permanentes, liga a aplicação a uma base de dados **PostgreSQL**.
Há duas opções — PostgreSQL do próprio Render, ou **Supabase** (recomendado, mais
funcionalidades e um bom plano gratuito):

### Opção A — Supabase (recomendado)

1. Cria uma conta grátis em **supabase.com** e um novo projeto (define uma password forte
   para a base de dados — vais precisar dela).
2. No painel do projeto, clica em **Connect** (topo da página).
3. Escolhe explicitamente o **Session pooler** (porta **5432**) — **não** o "Transaction
   pooler" (porta 6543). O Render não suporta bem ligações diretas IPv6 do Supabase nem
   o modo "transaction", por isso o Session Pooler é o único que funciona sem
   configuração extra.
4. Copia essa connection string (substitui `[YOUR-PASSWORD]` pela password que definiste,
   se necessário).
5. No teu Web Service no Render → **Environment** → cria a variável `DATABASE_URL` com
   essa connection string.
6. Faz **redeploy** (Manual Deploy → Deploy latest commit).

### Opção B — PostgreSQL do Render

1. No painel do Render, cria um novo **PostgreSQL** (Dashboard → New → PostgreSQL, plano
   gratuito serve para começar).
2. Vai ao teu **Web Service** (a app já publicada) → **Environment** → liga a base de
   dados que acabaste de criar, ou copia manualmente o **Internal Database URL** que o
   Render mostra na página da base de dados, e cola-o como variável de ambiente
   `DATABASE_URL` no teu Web Service.
3. Faz **redeploy** do serviço (Manual Deploy → Deploy latest commit).

**É tudo, em ambos os casos.** A aplicação deteta sozinha a presença de `DATABASE_URL` e
passa a usar PostgreSQL automaticamente — cria as tabelas na primeira vez que arranca,
sem precisares de correr nenhum comando manual. Localmente, sem essa variável definida,
continua a usar SQLite normalmente — não precisas de instalar PostgreSQL no teu PC para
continuar a desenvolver/testar aí.

### Nota sobre este ficheiro

O código foi escrito para funcionar com os dois motores através de uma camada de
compatibilidade interna — não precisas de mexer em nada além da variável de ambiente.
Dito isto, esta parte não foi possível testar aqui com um PostgreSQL/Supabase real
(ambiente sem acesso à internet); foi escrita e revista com cuidado, e testada
exaustivamente no modo SQLite (que continua 100% funcional), mas o teste final a sério
só pode ser feito já no Render. Se encontrares algum erro depois de ligares o
PostgreSQL/Supabase, cola-me a mensagem de erro dos logs do Render e ajudo a corrigir.

## Publicar num servidor real (deploy)

Correr `python app.py` no teu PC só funciona enquanto o teu computador está ligado e
só é acessível na tua própria rede. Para teres um endereço público, acessível de
qualquer lugar, precisas de publicar num servidor. Aqui vai a opção mais simples,
sem precisar de Git nem linha de comandos complexa:

### Opção recomendada: PythonAnywhere (grátis, tudo pelo navegador)

1. Cria uma conta grátis em **pythonanywhere.com** (plano "Beginner").
2. No painel, vai a **Files** e cria uma pasta, ex: `ridematch`.
3. Faz upload de `app.py`, `requirements.txt` e da pasta `static` (com o `index.html`
   lá dentro) para essa pasta — usa o botão "Upload a file" tantas vezes quantas
   precisares, ou comprime tudo num `.zip` e usa "Upload a file" seguido de um
   terminal Bash (ver passo 4) para o extrair.
4. Abre um **Bash console** (menu "Consoles" → "Bash") e corre:
   ```bash
   cd ridematch
   pip install --user -r requirements.txt
   ```
5. Vai a **Web** → "Add a new web app" → escolhe "Manual configuration" → Python 3.10+.
6. Em "Code", define:
   - **Source code**: `/home/OTEUUSUARIO/ridematch`
   - **Working directory**: `/home/OTEUUSUARIO/ridematch`
7. Abre o ficheiro **WSGI configuration file** (link na mesma página) e substitui o
   conteúdo por:
   ```python
   import sys
   path = '/home/OTEUUSUARIO/ridematch'
   if path not in sys.path:
       sys.path.append(path)
   from app import app as application
   ```
   (troca `OTEUUSUARIO` pelo teu nome de utilizador do PythonAnywhere, visível no
   canto superior direito do painel)
8. Na secção **Static files**, adiciona:
   - URL: `/uploads/` → Directory: `/home/OTEUUSUARIO/ridematch/static/uploads/`
9. Clica **Reload** no topo da página Web.
10. O teu site fica disponível em `https://OTEUUSUARIO.pythonanywhere.com` — já
    podes partilhar este link com quem quiseres.

Para configurar emails reais neste ambiente, vai a **Web** → secção "Environment
variables" e adiciona `SMTP_HOST`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM` (ver
secção acima). Faz o mesmo para `SECRET_KEY` com um valor novo e secreto.

### Alternativa: Render.com (precisa de conta GitHub)

Se preferires uma plataforma que faz deploy automático a partir de um repositório
Git: cria um repositório no GitHub com estes ficheiros (incluindo o `Procfile` já
incluído neste projeto), liga-o a uma conta em **render.com**, escolhe "Web
Service", runtime Python, comando de build `pip install -r requirements.txt`,
comando de arranque `gunicorn app:app`. O Render lê o `Procfile` automaticamente.

### Nota sobre a base de dados em produção

O SQLite (`ridematch.db`) funciona bem para começar, mas em muitas plataformas
gratuitas (incluindo o Render) o sistema de ficheiros não é permanente entre
reinícios — os dados podem perder-se. O PythonAnywhere no plano gratuito mantém
os ficheiros, por isso é a opção mais segura para já. Quando o projeto crescer,
considera migrar para PostgreSQL (ver secção seguinte).

## Fase B/C — schema para particulares vs. empresas (Setembro 2026)

Preparação de base de dados para distinguir donos particulares de empresas/rent-a-car,
com verificação (KYC) e documentos — sem alterar nenhuma funcionalidade existente.

- `users`: novos campos `owner_type` (`individual`/`company`), `verification_status`
  (`pending`/`under_review`/`verified`/`rejected`/`suspended`), `nuit`, `bi_number`,
  `province`, `address`. Operadores já existentes com veículos atribuídos ficam
  automaticamente `individual` + `verified` (não são suspensos pela migração); o Admin
  pode reclassificar/rever manualmente.
- Nova tabela `companies`: dados legais da empresa (nome legal/comercial, NUIT,
  representante, estado de verificação), ligada 1:1 a um `user` com `owner_type='company'`.
- Nova tabela `documents`: documentos de identificação/verificação (tipo, número, estado,
  validade, referência de armazenamento) — nunca guarda o ficheiro em texto, só a
  referência.
- Nova tabela `verification_audit_log`: histórico de decisões de verificação (quem,
  ação, estado anterior→novo, motivo).
- Nova tabela `document_rules`: regras de validação de formato centralizadas por tipo de
  documento/país, em vez de regex espalhadas pelo código. **NUIT confirmado em 9 dígitos
  numéricos** (fonte: Autoridade Tributária de Moçambique). BI, carta de condução e
  matrícula ficam com limites largos e não bloqueantes — os formatos oficiais exatos
  ainda **requerem validação oficial** antes de serem apertados.
- `vehicles`: novos campos `color`, `body_type` (carroçaria), `with_driver` (com/sem
  motorista), `price_per_week`, `price_per_month`, `km_limit`, `fuel_policy`.
- Migrações testadas em base nova e em base já existente (SQLite) — dados antigos
  preservados, nenhuma tabela/coluna removida.

**Ainda por fazer** (próximas fases, ver conversa): endpoints de cadastro/gestão de
particulares e empresas, ecrã de KYC no Admin, exposição destes campos no frontend
(`static/index.html`), e passar a validação de `document_rules` a ser efetivamente
aplicada nos endpoints de registo.

## Fase D/E — cadastro de particular e empresa (Setembro 2026)

- `POST /api/auth/register`: Donos escolhem no registo se são `individual` ou `company`.
  Particular pode indicar NUIT/BI/província; empresa é obrigada a indicar nome legal e
  os restantes dados ficam na tabela `companies`. Validação de formato via
  `document_rules` (NUIT: 9 dígitos).
- Novo `GET/PUT /api/owner/profile`: o Dono revê e edita o seu cadastro a qualquer
  momento (trocar entre particular/empresa, completar dados que faltavam). Cada edição
  fica registada em `verification_audit_log`; editar depois de "rejected" volta o estado
  a "pending" para nova análise (Admin faz a análise na Fase F, ainda por implementar).
- Novo `GET /api/document-rules` (público, sem dados sensíveis) para o frontend usar os
  mesmos limites de formato sem duplicar números mágicos.
- Frontend: formulário de signup do Dono agora com separador Particular/Empresa e campos
  condicionais; novo ecrã "Perfil / Cadastro" na sidebar do Dono para editar depois.
- Testado: registo particular, registo empresa (incluindo rejeição por NUIT inválido),
  GET/PUT do perfil, e regressão de registo/login de cliente e operador de demonstração —
  tudo a funcionar sem alterar comportamento existente.

**Ainda por fazer:** ecrã do Admin para rever/aprovar/rejeitar particulares e empresas
pendentes (Fase F) — consome o `verification_status` e o `verification_audit_log` já
prontos.

## Fase F — KYC/verificação no Admin (Setembro 2026)

- `PUT /api/admin/owners/<id>/verification`: Admin aprova, rejeita, põe em análise, suspende
  ou reativa a verificação de um particular ou empresa. Rejeitar/suspender exige motivo.
  Atualiza `companies.verification_status` também quando é empresa. Notifica o Dono
  (in-app + email) com o motivo quando aplicável.
- `GET /api/admin/owners/<id>/audit`: histórico completo de decisões de verificação
  (quem, ação, estado anterior→novo, motivo, data).
- `GET /api/admin/owners` agora devolve `owner_type`, `verification_status` e os dados da
  empresa (quando aplicável).
- **Regra 25 do spec aplicada**: `POST /api/vehicles` bloqueia a publicação se o Dono (ou
  a empresa, quando `owner_type='company'`) não estiver com `verification_status='verified'`
  — testado nos dois sentidos (bloqueia pendente, liberta depois de aprovado).
- Frontend: página "Donos" do Admin agora mostra tipo (Particular/Empresa), nome da
  empresa, badge de estado de verificação, botões Aprovar/Rejeitar/Pôr em análise/
  Suspender/Reativar (com motivo obrigatório onde faz sentido) e um modal de histórico.
- Testado: aprovação/rejeição com e sem motivo, estado inválido, dono inexistente,
  acesso negado a não-admin, bloqueio/desbloqueio de publicação de veículo, e listagem
  de empresa com os dados corretos.

**Ainda por fazer** (fora do âmbito desta fase, marcado no spec como não inventável sem
validação oficial): upload real de documentos (ficheiro/foto do BI, carta de condução,
etc.) — hoje o cadastro é só texto (números, não ficheiros); a tabela `documents` já
existe no schema (Fase B/C) pronta para essa funcionalidade quando for confirmado o
formato oficial de armazenamento pretendido.

## Fase G — pesquisa e filtros avançados (Setembro 2026)

- `GET /api/vehicles` ganhou filtros novos: `min_price`, `transmission`, `fuel_type`,
  `color`, `cilindrada`, `body_type`, `seats`, `year`, `with_driver`, `owner_type`
  (particular/empresa), e **disponibilidade por datas** (`start_date`/`end_date`) — exclui
  veículos com reserva pendente/confirmada/em curso que se sobreponha ao período pedido.
- `GET /api/vehicles/filters` passou a devolver também transmissões, combustíveis, cores,
  cilindradas e lugares realmente existentes na frota (para preencher os `<select>` sem
  hardcode).
- Frontend: barra de pesquisa simplificada — **Onde / O que procuras / Quando** (secção 16
  do spec) — com um botão "Filtros avançados" que revela categoria, marca, transmissão,
  combustível, cor, cilindrada, lugares, com/sem motorista, tipo de fornecedor e faixa de
  preço, só depois da primeira pesquisa.
- Selo "**Particular verificado**" / "**Rent-a-car verificada**" no cartão de cada veículo
  (secção 17 do spec), e indicação "Com motorista" quando aplicável.
- Dados de demonstração (`seed_data`) atualizados com marca, província, cor, cilindrada,
  carroçaria e com/sem motorista, para os filtros terem opções reais para testar.
- Testado: cada filtro isoladamente, filtro por datas (exclui corretamente um veículo já
  reservado no período), `owner_type` a devolver o fornecedor certo, e regressão da
  homepage/listagem sem quebrar nada da Fase F.

**Nota:** o campo "modelo" da secção 13 do spec não existe como coluna própria — o
`name` do veículo já inclui marca+modelo (ex: "Toyota Corolla") e a pesquisa livre (`q`)
já procura dentro dele; separar marca/modelo em colunas distintas fica marcado como
possível refinamento futuro, não inventado agora.

## Correção de taxonomia — categoria vs. segmento (Setembro 2026)

Havia uma confusão entre **categoria** (carroçaria) e **segmento de preço**: "Económico" e
"Luxo" apareciam misturados na mesma lista que SUV/Pickup/Camião, o que não faz sentido —
um SUV pode ser económico ou de luxo, não é uma alternativa a "ser SUV".

- `vehicles.category` passou a ser **só carroçaria**: Hatchback, Sedan, SUV, Pickup,
  Carrinha, Camião, Minivan, Coupé, Convertível, Outros.
- Novo `vehicles.tier` (segmento): **Económico / Conforto / Luxo** — compete só consigo
  mesmo, nunca com a carroçaria.
- `POST`/`PUT /api/vehicles` validam ambos os campos e devolvem erro claro se inválidos.
- `GET /api/vehicles` e `/api/vehicles/filters` ganharam o filtro/opções de `tier`.
- Frontend: filtro "Segmento" separado de "Categoria" na pesquisa, selo de segmento no
  cartão do veículo, coluna no comparador, e campo no formulário de criação (Admin).
- **Migração automática** (SQLite e Postgres): qualquer veículo antigo com
  categoria='economico' ou 'luxo' é reclassificado — esse valor passa a `tier`, e a
  categoria (carroçaria) usa `body_type` se já estiver preenchido, ou um valor por
  defeito (sedan/suv) caso contrário. Cada reclassificação fica registada em
  `security_logs` com "REVER MANUALMENTE" para o Admin confirmar a carroçaria certa —
  nenhum dado é apagado, só corrigido de forma auditável.
- Painel "Filtros avançados" também ficou visualmente mais destacado (botão principal
  com contador de filtros ativos, painel com borda de destaque), a pedido do cliente.
- Testado: seed novo, migração de base antiga com categorias legadas (confirma
  reclassificação certa e log de auditoria), filtro por segmento, filtro por categoria
  pura, e rejeição de categoria/segmento inválido na criação de veículo.

## Cadastro obrigatório do Dono + carta de condução na reserva (Setembro 2026)

- **Registo do Dono**: a primeira coisa que se escolhe é Particular vs. Empresa/Rent-a-car
  (antes de nome, telefone, etc.). Particular passou a exigir **BI e carta de condução
  obrigatórios** — não é possível criar a conta sem estes dois campos (validado no
  frontend e no backend). Empresa passou a exigir nome legal, NUIT e nome+contacto do
  representante legal.
- **Registo do Cliente** ficou mais simples: a carta de condução deixou de ser obrigatória
  no registo — só é pedida mais tarde, se necessário.
- **Reserva**: novo passo "Com motorista / Sem motorista" no momento de reservar
  (`bookings.with_driver`). Se o cliente escolher "Sem motorista", a carta de condução do
  condutor passa a ser obrigatória nesse momento — não é possível avançar sem preencher.
  Uma carta fornecida numa reserva fica guardada no perfil do cliente, para não ter de a
  repetir da próxima vez.
- `PUT /api/owner/profile` aplica as mesmas obrigatoriedades (BI+carta para particular,
  nome legal+NUIT+representante para empresa) sempre que o Dono edita o cadastro depois.
- Testado: cliente sem carta regista-se normalmente; dono particular incompleto é
  rejeitado com mensagem específica por campo em falta; dono particular completo e
  empresa completa funcionam; reserva sem motorista sem carta falha, com carta funciona
  e grava a carta no perfil; reserva com motorista nunca exige carta.

## Correção crítica: filtros avançados não encontravam veículos (Setembro 2026)

**Causa raiz encontrada**: `traction` e `driver_fee_per_day` nunca estavam na lista
`VEHICLE_SPEC_FIELDS` usada para gravar o veículo na base de dados — por isso, mesmo
preenchendo esses campos no formulário, ficavam sempre `NULL` na BD, e o filtro de
tração nunca encontrava nada. Corrigido.

- **Marca padronizada**: no formulário de veículo passou a ser uma lista fixa de marcas
  (Toyota, Honda, Hyundai, Nissan, Mitsubishi, Mazda, Ford, Volkswagen, Kia, BMW,
  Mercedes-Benz, Suzuki, Isuzu, Land Rover, Chevrolet, Renault, Peugeot, Fiat, Jeep, Audi,
  Outra) — e a pesquisa passou a filtrar por essa mesma lista (dados reais da frota), em
  vez de texto livre.
- **Todos os campos que os filtros usam passaram a obrigatórios** ao adicionar um
  veículo: marca, cilindrada, cor, transmissão, combustível, lugares, província,
  cidade, tração. Sem eles o veículo fica invisível a quem pesquisa — o formulário já não
  deixa gravar sem os preencher (bloqueio no frontend + validação no backend, que lista
  exatamente que campos faltam).
- **Tração** (novo filtro): 4x4, 2 rodas motrizes (2WD), ou tração simples/não
  especificada — substituiu "Segmento" no painel de filtros avançados (o Segmento
  económico/conforto/luxo continua a existir nos cartões e na comparação, só deixou de
  estar no painel de filtros).
- **Cidade** passou a ser um filtro próprio nos filtros avançados (dados reais da frota),
  além da Província já existente na barra principal.
- **Preço com/sem motorista comunica-se de facto**: o Dono define, ao publicar o veículo,
  se oferece motorista e a que custo extra por dia; se não oferecer, o cliente só pode
  reservar sem motorista. O valor exato do motorista é mostrado ao cliente antes de pagar
  e à Dono na notificação da nova reserva — o mesmo número nos dois lados.
- Testado: veículo incompleto rejeitado com lista exata de campos em falta; veículo
  completo grava corretamente `traction`/`driver_fee_per_day`; filtro de tração encontra
  o veículo assim que este é criado; reserva com motorista cobra o valor certo e a
  notificação ao Dono mostra o mesmo valor.

## Ajustes de UX, segurança e documentos (Setembro 2026)

- **Registo de Donos aberto**: já não precisam de código de convite — a segurança passa
  a assentar inteiramente na verificação (BI/carta/NUIT obrigatórios + aprovação manual
  do Admin, Fase F) e na possibilidade de o Admin suspender qualquer conta.
- **Segmento (tier) removido** de toda a interface — carroçaria (categoria) e tração
  (4x4/2WD/sem tração) já cobrem o que interessa; a coluna fica na base de dados mas
  invisível e não usada.
- **Província/Cidade unificadas**: um único campo em vez de dois, tanto ao adicionar um
  veículo como na pesquisa ("Onde" já procura nas duas colunas de uma vez).
- **Fotos reais obrigatórias**: um veículo sem pelo menos 1 foto **não aparece** na
  pesquisa dos clientes (continua visível ao Dono para ele poder adicionar as fotos). O
  fluxo de "Adicionar veículo" já abre automaticamente o gestor de fotos a seguir.
- **Upload de documentos** (BI, carta de condução, NUIT, registo de empresa): novo em
  Perfil/Cadastro do Dono. Ficam fora da pasta pública (`static/`), só acessíveis pelo
  próprio Dono ou pelo Admin — testei e confirmei que um ficheiro de documento **não é**
  acessível publicamente e que outro utilizador (ex: cliente) recebe 403 ao tentar aceder
  ao documento de outra pessoa. Admin já pode ver os documentos de cada Dono no painel
  "Donos" → "Documentos".
- **Regras de documentos parametrizáveis**: novo ecrã Admin → "Regras de documentos" —
  o Admin pode ajustar o nº mínimo/máximo de caracteres (e o padrão) exigido para NUIT,
  BI, carta de condução e matrícula, sem mexer na base de dados. A matrícula e a carta
  de condução do Dono passaram também a ser validadas por este sistema (antes só NUIT/BI
  eram validados desta forma).
- **Notificação ao Dono** quando chega uma reserva já é instantânea (in-app + email, com
  o valor exato e a modalidade com/sem motorista). Notificação por SMS/push no telemóvel
  precisa de um fornecedor externo (Twilio, Africa's Talking, push do browser, etc.) —
  não configurada por não haver credenciais reais; a app está pronta para ligar a um
  assim que houver decisão sobre qual usar.

## Fase J — Segurança (Setembro 2026)

- **Proteção contra força bruta no login**: depois de 5 tentativas falhadas seguidas para
  o mesmo email, a conta fica bloqueada durante 15 minutos (aviso já nas últimas 2
  tentativas antes do bloqueio). Não afeta outras contas. Testado.
- **Falhas de autorização corrigidas** (ver secção anterior): qualquer Dono conseguia
  antes ver/alterar veículos, reservas, manutenção, mensagens e estatísticas de outros
  Donos — corrigido em todos os pontos e testado com dois Donos diferentes + Admin.
- **XSS**: adicionada função `escapeHtml()` e aplicada aos campos de texto livre mais
  visíveis a outros utilizadores — descrição do veículo, comentários de avaliação, e
  mensagens de chat — que antes eram inseridos sem escape no HTML.

**Ainda por fazer nesta fase** (fica registado para não esquecer):
- Cobertura de escape HTML mais alargada (nomes de utilizador/empresa em painéis admin,
  etc.) — feito só nos pontos de maior risco por limitação de tempo.
- Rate limiting geral da API (não só login) e CSRF (baixo risco aqui por usar JWT em
  header, não cookies, mas vale rever).

- **Cobertura de escape de HTML alargada**: aplicado a nomes de veículo/cliente/empresa,
  motivos de multa, e ao label mostrado no modal de pagamento — cobrindo praticamente
  toda a interface, não só os três pontos da parte anterior.
- **Rate limiting geral da API**: qualquer rota `/api/*` passa a estar limitada a ~180
  pedidos/minuto por IP (independente do bloqueio específico do login), devolvendo 429
  quando excedido. Testado: bloqueia a partir do pedido 181, não afeta a homepage nem
  volta a bloquear depois de a janela de 60s passar.

## Integração de GPS gratuito (Setembro 2026)

- **Mapa**: já usava Leaflet + OpenStreetMap — 100% gratuito, sem chave de API nem
  faturação (ao contrário do Google Maps).
- **Captura de posição**: até agora não havia nenhuma forma real de enviar coordenadas —
  só existia um botão "Simular sinal GPS" que gerava valores aleatórios. Adicionado um
  botão **"📍 Partilhar GPS"** (na frota e em "Localização em tempo real") que usa a API de
  Geolocalização do browser (`navigator.geolocation.watchPosition`) — nativa em qualquer
  telemóvel ou computador, sem custos nem chaves de API. O Dono carrega em "Começar a
  partilhar" com o telemóvel no carro, e a posição real vai sendo enviada automaticamente
  para `PUT /api/vehicles/<id>/location` (já existia, agora tem uma fonte real de dados).
- Trata erros de permissão negada, GPS indisponível ou tempo esgotado, com mensagens
  claras.
- **Vista do cliente**: o mapa de localização de uma reserva confirmada passou a
  atualizar-se sozinho a cada 12 segundos e mostra "Atualizado há X segundos/minutos".
- **Correção**: a página "Localização em tempo real" mostrava a frota de TODOS os Donos
  a qualquer Dono — agora cada Dono só vê os seus próprios veículos (o Admin continua a
  ver tudo).
- Testado: atualização de posição pelo Dono, e bloqueio correto de um cliente sem
  reserva confirmada a tentar ver a localização de um veículo.

**Nota:** a precisão do GPS do browser depende do dispositivo e de HTTPS (em `localhost`
funciona sem HTTPS; em produção precisa de certificado, o que o Procfile/deploy típico
em serviços como Render/Railway já trata automaticamente).

## Postgres real, recuperação de senha e aprovação inteligente (Setembro 2026)

- **Testado contra um Postgres real** (não só SQLite): instalei um servidor PostgreSQL 16
  neste ambiente e corri a app ligada a ele via `DATABASE_URL` — schema completo (20
  tabelas), registo com validação, listagem pública de veículos, tudo confirmado a
  funcionar sem alterações de código. Basta definir `DATABASE_URL` no ambiente de
  produção (Render define isto automaticamente).
- **Recuperação de senha por email** (como o Google): `POST /api/auth/forgot-password`
  gera um link de uso único válido 1 hora; a resposta é sempre igual, exista ou não o
  email, para não revelar contas registadas. `POST /api/auth/reset-password` valida o
  token e expiração. Link "Esqueceu a senha?" no login; o link do email abre o ecrã de
  nova senha automaticamente. Testado: token inválido, token válido, reutilização do
  mesmo token (bloqueada), e login com a senha nova — tudo confirmado.
- **Aprovação inteligente de Donos**: uma conta de Dono fica automaticamente "verified"
  assim que os dados obrigatórios passam todas as validações de formato (BI+carta para
  particular; nome legal+NUIT+representante para empresa) — sem esperar o Admin estar
  online. O Admin é notificado ("Novo Dono aprovado automaticamente") e pode rever e
  suspender/rejeitar a qualquer momento; fica tudo registado no histórico de auditoria
  como decisão automática, distinta de uma revisão humana. **Importante**: isto valida
  só o FORMATO dos dados, não confirma que os documentos são autênticos — continua a ser
  o Admin a fazer essa verificação de identidade a sério, só que depois, não antes.
- Sobre notificações no telemóvel: in-app e email já são gratuitos; SMS/push reais continuam a precisar de um fornecedor externo pago (ou push do browser, gratuito mas exige o site aberto/instalado) — decisão ainda pendente.

## Correção do GPS + ciclo de viagem estilo Yango (Setembro 2026)

- **Bug do GPS corrigido**: o mapa "Localização em tempo real" (Admin/Dono) nunca se
  atualizava sozinho — só mostrava a posição do momento em que a página tinha sido
  aberta. Agora atualiza-se sozinho a cada 8 segundos, sem recriar o mapa (não pisca,
  mantém o zoom), tal como o mapa da reserva do cliente (já corrigido antes).
- Melhorada a mensagem de erro do GPS para o caso mais comum de "não funciona": o site
  tem de estar em **https://** (ligação segura) para o browser permitir aceder ao GPS —
  em `localhost` funciona sem isso, mas num servidor real sem certificado, o browser
  bloqueia sempre, com uma mensagem agora mais clara sobre a causa.
- **Ciclo de viagem explícito (como no Yango)**: em vez de só um menu genérico de
  estados, o Dono/Admin agora tem botões diretos **"🚗 Iniciar viagem"** (quando a
  reserva está confirmada) e **"🏁 Concluir (devolução)"** (quando está em curso). Cada
  um regista a **posição GPS exata do veículo nesse momento** (`trip_started_at/lat/lng`
  e `trip_ended_at/lat/lng`), tal como um levantamento/devolução registados num serviço
  de transporte a sério — testei com o carro a "mover-se" entre o início e o fim, e as
  coordenadas gravadas são as corretas em cada momento.
- O cliente vê agora um botão destacado **"🔴 Viagem em curso — Ver localização"**
  enquanto a viagem decorre, distinto do botão simples de "Localização" antes de a
  viagem começar.

## Mais segurança: código de recuperação, dígitos completos, indicativo de país (Setembro 2026)

- **Recuperação de senha agora é por código de 6 dígitos** (como o Gmail/Google), em vez
  de link — enviado por email, válido 15 minutos. Bloqueia depois de 5 tentativas de
  código errado (proteção contra força bruta, já que só há 1 milhão de combinações).
  Testado: 5 erros seguidos bloqueiam mesmo o código certo na 6ª tentativa; fluxo
  completo de sucesso confirmado (pedir código → repor senha → login com a senha nova).
  SMS/WhatsApp para o código fica para mais tarde, como o cliente indicou.
- **Campos de documento (BI, carta, NUIT) só aceitam dígitos e o número certo deles**:
  já não é possível escrever letras ou mais dígitos do que o permitido — as regras vêm
  do backend (Admin → "Regras de documentos"), nunca fixas no código.
- **Telefone com seletor de país**: em vez de um campo de texto livre, agora há uma
  mini-tag com bandeira + indicativo (ex: 🇲🇿 +258) para escolher o país, e só se escreve
  o número local — reduz erros de formato em todos os campos de contacto (registo,
  perfil do Dono, representante da empresa).

## Correção crítica + Fase 1: aprovação de veículos pelo Admin (Setembro 2026)

- **Bug grave corrigido**: o `app.py` tinha a coluna `approval_status` (e relacionadas)
  duplicada na definição da tabela `vehicles`, o que impedia o servidor de sequer
  arrancar numa base de dados nova (`sqlite3.OperationalError: duplicate column name`).
  Corrigido e testado — o servidor arranca normalmente outra vez.
- **Aprovação de veículos pelo Admin** (o que faltava, além da foto obrigatória): cada
  veículo novo nasce **"pending"** e só fica visível aos clientes depois de o Admin
  aprovar (e ter pelo menos 1 foto). Veículos que já existiam antes desta funcionalidade
  continuam visíveis automaticamente (não se esconde o que já estava publicado).
  - `PUT /api/admin/vehicles/<id>/approval` — aprovar, rejeitar (motivo obrigatório) ou
    repor como pendente.
  - Um Dono que edita um veículo rejeitado reenvia-o automaticamente para revisão, e o
    Admin é notificado.
  - Admin é notificado sempre que um veículo novo aguarda aprovação.
  - Frontend: badge de estado (Pendente/Aprovado/Rejeitado) com o motivo visível ao
    Dono, e botões Aprovar/Rejeitar na frota (só para Admin).
  - Testado de ponta a ponta: veículo nasce pendente → invisível → Admin aprova →
    continua invisível por falta de foto (regra já existente) → rejeição sem motivo
    falha, com motivo funciona → edição depois de rejeitado volta a pendente → Dono não
    consegue aprovar o seu próprio veículo (403).
- **Revisão do campo de telefone**: confirmei que o seletor de país (bandeira +
  indicativo) está a funcionar corretamente no registo e nos contactos — testei o
  preenchimento e o envio do valor completo (ex: "+258 84 000 0000") sem erros.

## Preparação para produção (Outubro 2026)

- **Segredos obrigatórios em produção**: com `DATABASE_URL` ou `RIDEMATCH_ENV=production`, a app recusa arrancar sem `SECRET_KEY` (32+ caracteres) e `ADMIN_INVITE_CODE` (12+). Antes, uma chave por defeito pública permitiria forjar um login de Admin.
- **Sem contas de demonstração em produção** (`SEED_DEMO_DATA` desligado): evita `admin123` conhecido numa base real. Primeiro Admin criado com o `ADMIN_INVITE_CODE` secreto.
- **`DATA_DIR`**: fotos e documentos podem ficar num disco persistente (servido por `/uploads/...`; documentos continuam privados).
- `Procfile` com `gunicorn --preload` (evita corrida a criar tabelas com vários workers).
- Testado com gunicorn + PostgreSQL real: arranque, ausência de contas demo, rejeição do código de Admin antigo, criação do primeiro Admin, veículo, upload e serviço da foto, código-fonte e base não expostos.
- Ver `DEPLOY.md` (passo a passo) e `DATABASE.md`.

- **Bug de PostgreSQL corrigido**: duas consultas usavam `datetime('now')` (função do SQLite) e davam erro 500 em Postgres — aprovar uma empresa no painel Admin e um Dono-empresa a editar o perfil. O adaptador passou a traduzir esta função. Teste alargado em Postgres real (gunicorn): 53 chamadas cobrindo reservas, pagamentos, caução, avaliações, chat, multas, manutenção, GPS, aprovação de veículos, KYC de empresa, documentos, recuperação de senha — todas OK, 0 erros no servidor.

- **PostgreSQL passou a ser a única base de dados**: sem `DATABASE_URL` a app não arranca (deixou de usar SQLite em silêncio). Adicionados `.env.example`, `docker-compose.yml` (Postgres local), `.gitignore` (impede enviar `.env` e dados para o GitHub) e leitura automática do `.env`. Com `DATABASE_URL` o modo por defeito é **produção** (seguro); para trabalhar localmente, `RIDEMATCH_ENV=development`.

- **Painel de Admin fora da vista do público**: o separador Admin e o código de convite deixaram de aparecer na página pública. O Admin entra por um **endereço secreto** (`ADMIN_PATH`; em local é `http://localhost:5000/admin`, em produção é obrigatório definir um valor aleatório). O servidor recusa logins/registos de Admin sem o token dessa página, mesmo via API. Adicionados cabeçalhos de segurança (anti-clickjacking, nosniff, HSTS em https). Testado: 15 verificações em dev + 8 em modo produção.

## Próximos passos recomendados antes de produção

- Mover `SECRET_KEY` e os códigos de convite para variáveis de ambiente.
- Usar um servidor WSGI de produção (gunicorn/uwsgi) em vez do servidor de desenvolvimento do Flask.
- Substituir a simulação de pagamento por integração real com as APIs do M-Pesa/e-Mola/gateway de cartão.
- Substituir a simulação de GPS por integração real com um dispositivo/telemetria no veículo.
- Considerar armazenamento de fotos de inspeção num serviço externo (S3, Cloudinary) em vez
  do disco local, e limitar o tamanho/tipo de ficheiro no lado do Nginx/proxy também.
- Trocar o polling de notificações por WebSockets se quiser tempo real instantâneo.
- Adicionar verificação de email e recuperação de senha.
- Migrar de SQLite para PostgreSQL se o volume de utilizadores crescer.
