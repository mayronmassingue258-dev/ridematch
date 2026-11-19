# RideMatch — Smart Mobility Marketplace

*Your ride. Your match.*

Marketplace de aluguer de carros: **Clientes** reservam e pagam, **Donos** (particulares ou rent-a-car)
publicam veículos e recebem o valor líquido, e o **Admin** aprova anúncios, confirma pagamentos e
processa levantamentos.

- Backend: **Flask + PostgreSQL** (`app.py`)
- Frontend: HTML/CSS/JS sem build (`static/index.html`), com modo escuro e versão mobile
- Deploy: `render.yaml` (Render) ou qualquer servidor com Python 3.12 + Postgres

## SmartMatch — encontrar o veículo certo

O cliente (ou um visitante sem conta) diz o que precisa — finalidade, nº de passageiros, malas, datas,
motorista, tipo de estrada, carga e orçamento — e recebe veículos **reais** do catálogo, explicados.

- **Motor:** `services/recommendation.py` (Python puro, sem base de dados, testado em `tests/`).
- **Requisitos obrigatórios = filtros:** lugares, datas livres, motorista, 4x4 para areia/mato, província,
  carga/bagagem e orçamento máximo. Nenhuma pontuação os ultrapassa.
- **Dados em falta nunca são assumidos:** se o Dono não indicou a bagagem/carga, o veículo aparece em
  "Possivelmente adequados — confirme com o Dono", nunca nas recomendações principais.
- **Pontuação** (0–100%) com pesos configuráveis em `SMARTMATCH_WEIGHTS` (JSON), por defeito
  `{"purpose":25,"capacity":25,"budget":20,"rating":10,"location":10,"features":10}`.
- **Sem resultados:** o sistema diz o que mudar (ex: "3 veículos estão ocupados nessas datas").
- **API:** `POST /api/smartmatch` (aberta a visitantes) e `GET /api/vehicles/<id>/availability`.
- Cada pedido fica em `smartmatch_requests` (critérios e resultados, sem dados pessoais) para melhorar
  as recomendações. A IA conversacional (Fase 4) vai usar este mesmo motor.

Visitantes podem pesquisar a frota e usar o SmartMatch **sem conta**; o login só é pedido ao reservar e,
depois de entrar, a reserva continua com as datas e a opção de motorista já preenchidas.

### Pedido escrito (Fase 4)

No topo de *Encontrar veículo* o cliente pode escrever o pedido, ex: *"8 funcionários de Maputo para Xai-Xai no
sábado, 2 dias, com bagagem e motorista"*. O texto é convertido em critérios (finalidade, pessoas, datas, origem,
destino, motorista, malas, carga, terreno, orçamento, caixa automática), mostrados ao cliente em "Entendi: …"
para confirmar, e o formulário fica preenchido. Se faltar algo obrigatório, os campos em falta ficam assinalados;
se estiver completo, a pesquisa corre logo — sempre com o mesmo validador e o mesmo motor de regras.

- **Sem chave de IA:** interpretação por regras em português (`services/nl_parser.py`) — funciona sempre.
- **Com IA** (Gemini ou Claude, ver abaixo): a IA interpreta o texto em JSON; o que deixar vazio é completado pelas
  regras. Qualquer falha, recusa ou limite atingido volta às regras sem erro para o cliente. A IA nunca vê o
  catálogo nem escolhe veículos, preços ou disponibilidade, e o texto do cliente é tratado como dados.
- **Custos:** `AI_REQUESTS_PER_HOUR` por IP (20) e `AI_DAILY_LIMIT` por processo (500). O texto do pedido não é
  guardado; em `smartmatch_requests` fica só a origem (`texto-ia` / `texto-regras`) e os critérios.

## RideMatch AI — assistente de gestão

Menu *RideMatch AI* do Dono: resumo da semana, recomendações de preço (comparação com a mediana de veículos
publicados semelhantes e com a ocupação dos últimos 30 dias, com botão "Aplicar") e perguntas em linguagem
natural. **O backend calcula; a IA só interpreta** (`services/assistant.py`) — sem IA, as respostas vêm das regras.
A IA recebe só os números da frota de quem pergunta, sem nomes, telefones ou emails de clientes.

**Fornecedores** (`services/ai_provider.py`, configurados só por variáveis de ambiente no servidor):

| Variável | Para quê |
|---|---|
| `GEMINI_API_KEY` | Chave do Google AI Studio (aistudio.google.com → *Get API key*). Tem um nível gratuito com limites. |
| `GEMINI_MODEL` | Modelo do Gemini (por defeito `gemini-2.5-flash`). |
| `ANTHROPIC_API_KEY` / `AI_MODEL` | Alternativa: Claude (pago por utilização). |
| `AI_PROVIDER` | `gemini` ou `anthropic`; vazio = Gemini se houver a chave, senão Claude. |
| `AI_DISABLED=1` | Desliga a IA sem afetar o resto da plataforma. |

Limites por plano (pedidos por dia e por mês, em *Faturação e planos*) e registo de cada pedido em `ai_usage`
(fornecedor, modelo, tokens, estado); o Admin vê o consumo no mesmo ecrã.

## RideMatch Owner — gestão para Donos

- **Painel:** veículos disponíveis hoje, em viagem, pedidos à espera de resposta, levantamentos e
  devoluções dos próximos 7 dias, manutenções previstas e valor recebido no mês.
- **Modo de reserva por veículo:** *Reserva imediata* (confirma ao pagar) ou *Aprovo cada pedido* — o
  cliente só paga depois de o Dono aceitar; pedidos sem resposta em `OWNER_RESPONSE_HOURS` (24 h) caducam.
- **Datas indisponíveis:** o Dono bloqueia dias (uso pessoal, manutenção…); contam como ocupados na
  pesquisa, no SmartMatch, na reserva e no calendário público (sem mostrar o motivo).
- **Inspeções de entrega e devolução:** quilometragem, combustível, danos e fotos; a quilometragem da
  devolução não pode ser menor que a da entrega e atualiza o conta-quilómetros do veículo.
- **Rentabilidade:** por veículo e período — utilização (dias alugados ÷ dias disponíveis), receita bruta,
  comissão, líquido do Dono, despesas e manutenções, resultado. Sempre marcado como **estimativa de gestão**.
- **Despesas** por veículo (combustível, seguro, pneus, taxas…) e **relatórios CSV** (reservas e
  rentabilidade) prontos para Excel em português.

## RideMatch Business — equipas de empresa

Disponível para Donos do tipo **empresa** (menu *Equipa*). O Dono cria a conta de cada funcionário com
uma senha temporária; cada pessoa entra com o seu email (como "Dono") e o painel mostra só o que a sua
função permite. O servidor verifica cada pedido — esconder botões é só conforto.

| Função | O que pode fazer |
|---|---|
| Dono | Tudo, incluindo o cadastro/KYC da empresa |
| Administrador da empresa | Tudo menos o cadastro da empresa; não cria nem altera outros administradores |
| Gestor de frota | Veículos, reservas, calendário, manutenção, rentabilidade. Sem carteira nem equipa |
| Operador de reservas | Reservas, calendário, inspeções, mensagens. Sem finanças nem edição de veículos |
| Motorista | Só as viagens que lhe foram atribuídas: iniciar/concluir, inspeções, chat, GPS |

- **Atribuir motorista:** nas *Reservas*, as reservas "com motorista" têm um seletor com os motoristas
  ativos; o sistema impede o mesmo motorista em duas viagens sobrepostas e avisa-o por notificação.
- **Suspender** um funcionário corta o acesso de imediato e retira-o das viagens futuras.
- **Isolamento:** um funcionário só vê a frota da sua empresa; os funcionários não aparecem como Donos no
  painel de administração. Cada endpoint de Dono tem uma regra de permissão — o servidor recusa arrancar
  se algum endpoint novo ficar sem regra (`ENDPOINT_PERMISSIONS` em `app.py`).

## RideMatch Trust — confiança e verificação

- **Documentos do veículo:** livrete, seguro e inspeção periódica (com validade), enviados em *Veículos →
  Documentos*. Ficam privados; uma pessoa da RideMatch verifica cada um em *Verificações* (Admin).
- **Selos no anúncio:** "Dono/Empresa verificada", "Matrícula confirmada" (livrete), "Seguro válido",
  "Inspeção em dia". Nunca se mostram números nem imagens dos documentos. Quando a validade passa, o selo
  desaparece e o Dono é avisado 30 dias antes e no dia.
- **Estados de verificação:** Não verificado, Em análise, Verificado, Rejeitado (com motivo), Documentação expirada.
- **Reputação com dados reais:** alugueres concluídos, avaliações, entregas no dia combinado, cancelamentos de
  reservas pagas pelo Dono, pedidos aceites e tempo de resposta. As percentagens só aparecem a partir de
  `REPUTATION_MIN_SAMPLE` (3) casos — não há pontuações inventadas.
- **Avaliações:** só de reservas concluídas ("Reserva verificada"); o anúncio mostra o primeiro nome e a
  inicial; o Dono responde uma vez, publicamente. O Dono também avalia o cliente (visível para outros Donos
  e para o próprio cliente, em *Perfil*).
- **Contestações:** verificação da conta, documento rejeitado, avaliação, avaliação de cliente e caução
  retida. São decididas pelo Admin em *Contestações*, com resposta registada.
- **Inspeções:** acessórios (pneu sobressalente, macaco, triângulo…), danos e fotos; o cliente confirma ou
  contesta cada inspeção na app.
- **Contrato digital:** o cliente aceita o contrato ao reservar (versão e data ficam guardadas). O texto é
  gerado a partir de um modelo configurável em *Contrato* (Admin) com os dados reais da reserva, e inclui o
  resumo da operação (km percorridos, combustível, acessórios em falta). A validade jurídica está sujeita à
  legislação moçambicana aplicável — recomenda-se revisão do modelo por um jurista.

## RideMatch GPS — localização, trajetos e zonas

- **Fontes reais apenas:** o telemóvel que está no carro ("Partilhar GPS", gratuito) ou rastreadores ligados a um
  servidor **Traccar**. Nunca se inventam posições; um ponto (0,0) ou fora dos limites é rejeitado.
- **Histórico** em `gps_positions` (pontos repetidos são filtrados; apagado ao fim de `GPS_RETENTION_DAYS`, 180).
- **Ecrã Localização:** mapa da frota (cinzento = sem sinal há mais de `GPS_STALE_MINUTES`, 15), fonte, velocidade,
  **trajeto** de um período (distância, duração, velocidade máxima), **dispositivos** (associar IMEI/Identifier a um
  veículo, desativar) e **zonas** circulares com alerta à equipa ao entrar/sair.
- **Privacidade:** coordenadas nunca são públicas. A frota vê os seus veículos (o motorista só o da viagem atribuída);
  o cliente vê a posição e o percurso só durante a sua própria viagem.
- **Telemóvel no carro (recomendado para começar):** em *Localização → Dispositivos GPS* escolha "Telemóvel no carro";
  a RideMatch gera um identificador e mostra como configurar a app gratuita **Traccar Client** (URL do servidor
  `https://o-seu-site/api/gps/osmand`). Funciona em segundo plano e sem servidor Traccar.
- **Traccar:** defina `TRACCAR_WEBHOOK_SECRET` no servidor e, no `traccar.xml`:
  ```xml
  <entry key='forward.enable'>true</entry>
  <entry key='forward.json'>true</entry>
  <entry key='forward.url'>https://o-seu-site/api/integrations/traccar/positions?token=SEGREDO</entry>
  ```
  O Admin vê estas instruções em *Localização* (sem o segredo). Sem segredo, a integração está desligada.
- **Fora de âmbito:** corte remoto de motor/imobilização — não existe nenhum comando para os dispositivos.

## Instalar no telemóvel (PWA)

A RideMatch é uma PWA: no Android (Chrome) aparece "Instalar app"; no iPhone, Safari → Partilhar → "Adicionar ao
ecrã principal". Limitação dos browsers: uma PWA só envia GPS com a app aberta e o ecrã ligado ("Partilhar GPS"
mantém o ecrã ligado). Para seguir o carro com o ecrã desligado use a app Traccar Client (ver RideMatch GPS).

## Testes

```bash
pip install -r requirements-dev.txt
pytest tests/test_recommendation.py            # motor SmartMatch (não precisa de base de dados)
TEST_DATABASE_URL=postgresql://ridematch:ridematch@localhost:5432/ridematch_test pytest tests/
```
Os testes de integração **apagam** a base indicada em `TEST_DATABASE_URL`; por segurança só correm se o
nome da base contiver "test". Nunca aponte para a base de produção.

## Correr no seu computador

```bash
docker compose up -d            # Postgres local (ou use outro e ajuste DATABASE_URL)
cp .env.example .env            # já traz RIDEMATCH_ENV=development
pip install -r requirements.txt
python3 app.py                  # http://localhost:5000
```

Em desenvolvimento são criadas contas de demonstração (nunca em produção):

| Papel | Email | Senha | Onde entrar |
|---|---|---|---|
| Admin | admin@ridematch.co.mz | admin123 | http://localhost:5000/admin |
| Dono | operador@ridematch.co.mz | operador123 | http://localhost:5000 |
| Cliente | cliente@ridematch.co.mz | cliente123 | http://localhost:5000 |

## Publicar (produção)

Ver **DEPLOY.md** (passo a passo no Render) e **DATABASE.md** (base de dados).
A app **recusa arrancar** em produção sem `SECRET_KEY`, `ADMIN_INVITE_CODE` e `ADMIN_PATH` fortes.

## Faturação (fase de validação: desligada)

Enquanto a empresa não estiver formalizada, a RideMatch **não cobra nada**: a faturação global está em
"Não ativada" (Admin → *Faturação e planos*). As reservas são confirmadas pelo Dono e pagas diretamente a ele;
as comissões aparecem só como estimativa. Os modos de pagamento abaixo só têm efeito com a faturação **ativa**, o
que exige `BILLING_ACTIVATION_ALLOWED=1` no servidor e confirmação explícita do Admin.

## Pagamentos — 3 modos

| Modo | Quando | Como funciona |
|---|---|---|
| `paysuite` | `PAYSUITE_TOKEN` + `PAYSUITE_WEBHOOK_SECRET` definidos | Cliente paga na página da PaySuite (M-Pesa, e-Mola, cartão); a reserva confirma-se sozinha pelo webhook. **Dinheiro real.** |
| `manual` | Produção **sem** PaySuite (automático) | Cliente envia o valor por M-Pesa/e-Mola para o número da empresa e escreve o código da transação; o Admin confirma em **Pagamentos → Confirmar**. Configure `MANUAL_PAYMENT_INSTRUCTIONS` com o número e nome da conta. |
| `simulado` | Só desenvolvimento | Confirma na hora sem dinheiro. Em produção só com `ALLOW_SIMULATED_PAYMENTS=1` (não use com clientes reais). |

Regras de dinheiro:
- Total da reserva = aluguer − desconto + motorista + entrega + caução (`DEPOSIT_DAYS` × preço/dia).
- Comissão da plataforma (8–15%, 12% por defeito, ajustável por Dono) incide sobre aluguer − desconto + motorista.
  A entrega fica para a plataforma; a caução não é receita (é devolvida ou retida no fim).
- O saldo do Dono vem do livro-razão (`ledger_entries`), que só recebe inserções. Cancelar uma reserva paga
  cria lançamentos de anulação e avisa o Admin para reembolsar o cliente.
- Reservas por pagar há mais de `PENDING_BOOKING_HOURS` (24h) são canceladas e libertam as datas.

## Aprovação automática de anúncios

Um veículo é **publicado sozinho** quando tudo está conforme:
- Dono ativo e com cadastro completo (BI + carta em formato oficial, ou dados da empresa);
- Dono enviou a foto do **BI** (particular) ou do **registo da empresa / comprovativo de NUIT** (empresa);
- pelo menos **3 fotos reais** do carro (verificadas pelo conteúdo do ficheiro, sem repetidas nem miniaturas);
- todos os campos válidos (matrícula AAA-000-XX única, ano, cilindrada, província, descrição…).

Vai para **revisão manual do Admin** (e o Admin é avisado) quando algo foge do normal: preço/dia fora do
habitual para a categoria, carro com mais de 25 anos, ou anúncio que o Admin já rejeitou antes (um anúncio
rejeitado nunca volta a ser aprovado sozinho). O Admin vê todos os publicados automaticamente e pode
rejeitar a qualquer momento. Limite honesto: a plataforma confirma formatos e conteúdo dos ficheiros, mas
não consegue saber se as fotos são mesmo daquele carro ou se o BI é verdadeiro — faça verificações por
amostragem em Donos → Documentos.

## Regras dos formulários

O servidor recusa dados mal preenchidos e indica o campo (que fica a vermelho no ecrã):
nome e apelido só com letras; email válido; senha com 8+ caracteres, letras e números; telefone
moçambicano com 9 dígitos começados por 82–87 (outros países: indicativo + 6–12 dígitos); BI 12 dígitos +
1 letra; NUIT 9 dígitos; carta 6–15 letras/números; matrícula AAA-000-XX; província da lista; moradas por
extenso. Os formatos dos documentos podem ser ajustados pelo Admin em **Regras de documentos** (se a
realidade for diferente do que está configurado, mude lá — não é preciso alterar código).

## Entrar com Google

Aparece o botão "Continuar com Google" quando `GOOGLE_CLIENT_ID` está definido (ver DEPLOY.md, secção 9).
Uma conta nova criada com Google pede logo o telefone (cliente) ou o cadastro completo (Dono). Contas de
Admin nunca entram com Google.

## Fluxo de uma reserva

`pendente` (criada, por pagar) → `confirmada` (paga) → `em_curso` (Dono carrega "Iniciar viagem") →
`concluida` (devolução) → caução devolvida/retida pelo Dono → cliente avalia.
O Dono não consegue marcar uma reserva como confirmada sem pagamento; só o Admin pode forçar estados.
A disponibilidade é por **datas**: um carro com reserva para dezembro continua reservável para novembro.

## Variáveis de ambiente

| Variável | Obrigatória | Para quê |
|---|---|---|
| `DATABASE_URL` | sim | Postgres |
| `SECRET_KEY` | produção | Assinar logins (32+ caracteres aleatórios) |
| `ADMIN_INVITE_CODE` | produção | Criar a 1.ª conta de Admin (12+ caracteres) |
| `ADMIN_PATH` | produção | Endereço secreto do painel de Admin (10+ caracteres, não "admin") |
| `PUBLIC_BASE_URL` | produção | Endereço público (links de email, retorno da PaySuite) |
| `DATA_DIR` | produção | Disco persistente para fotos e documentos |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM` | recomendado | Emails reais (recuperação de senha!) |
| `PAYSUITE_TOKEN`, `PAYSUITE_WEBHOOK_SECRET` | opcional | Pagamentos automáticos |
| `GOOGLE_CLIENT_ID` | opcional | Botão "Continuar com Google" |
| `MIN_VEHICLE_PHOTOS` | não (3) | Fotos mínimas para publicar um anúncio |
| `SMARTMATCH_WEIGHTS` | não | Pesos da pontuação do SmartMatch (JSON) |
| `OWNER_RESPONSE_HOURS` | não (24) | Tempo do Dono para aceitar/recusar um pedido |
| `MANUAL_PAYMENT_INSTRUCTIONS` | se modo manual | Texto mostrado ao cliente (número M-Pesa/e-Mola e titular) |
| `PENDING_BOOKING_HOURS` | não (24) | Tempo para pagar antes de a reserva expirar |
| `DEFAULT_COMMISSION_RATE` | não (12) | Comissão por defeito |
| `TRUSTED_PROXIES` | não (1) | Nº de proxies à frente da app (Render = 1) |
| `MAX_UPLOAD_MB` | não (16) | Tamanho máximo de upload |

## Estrutura

```
app.py              API Flask + serve o frontend
services/           Lógica independente do Flask (SmartMatch, indicadores de frota)
tests/              Testes (pytest)
static/index.html   Interface (cliente, dono, admin)
render.yaml         Blueprint do Render (web + Postgres + disco)
DEPLOY.md           Guia de publicação
DATABASE.md         Tabelas e cópias de segurança
docs/HISTORICO.md   Histórico antigo de desenvolvimento
```

## Revisão de lançamento (Novembro 2026)

Corrigido nesta revisão:
- **Segurança:** XSS em notificações, chat, registos de segurança, emails, nomes e moradas (um cliente
  conseguia correr código no painel do Admin); Donos viam veículos, pagamentos, multas, comprovativos e
  inspeções de outros Donos e podiam cancelar reservas alheias; o webhook de pagamentos aceitava pedidos
  sem assinatura; tokens e cabeçalhos de autenticação iam parar aos logs; anúncios por aprovar apareciam na
  página pública.
- **Dinheiro:** o valor do motorista era mostrado mas **não era cobrado**; em produção sem PaySuite os
  pagamentos eram "simulados" (reservas grátis com saldo falso para o Dono) — agora há o modo manual;
  webhook repetido não credita duas vezes; valor diferente do esperado não confirma; cancelamentos de
  reservas pagas anulam o saldo do Dono; cupões só contam quando a reserva é paga.
- **Reservas:** validação de datas (passado, fim antes do início), bloqueio de reservas sobrepostas,
  disponibilidade por datas (antes uma reserva por pagar escondia o carro para sempre), expiração de
  reservas não pagas, Dono não pode confirmar sem pagamento.
- **Produção:** IP real atrás do proxy (antes o limite de pedidos bloqueava o site inteiro de uma vez),
  limite de upload, erros sempre em JSON, `/healthz` com verificação da base de dados, datas no formato
  certo no Postgres (as notificações mostravam "há NaN d"), média de avaliações como número (partia a
  página quando existia a primeira avaliação), `.env` com comentários na linha.
- **Interface:** estimativa do preço ao reservar, pagamento manual com código da transação, Admin confirma
  pagamentos, multas ligadas a uma reserva, contestar multa, caução no fim da viagem, números reais na
  página inicial (os anteriores eram inventados).
