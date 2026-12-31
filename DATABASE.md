# Base de dados da RideMatch — guia rápido

## Onde está

A RideMatch usa **PostgreSQL** em todo o lado (computador e servidor), definido pela variável `DATABASE_URL`. Sem ela a app **não arranca** e explica o que falta — já não cai em silêncio para SQLite.

| Ambiente | Como obter o Postgres | `RIDEMATCH_ENV` |
|---|---|---|
| Local | `docker compose up -d` (usa o `docker-compose.yml`), **ou** instalar o PostgreSQL, **ou** uma base grátis na nuvem (Neon/Supabase) — não exige instalar nada | `development` |
| Produção | Postgres do fornecedor (Render, Railway, VPS…) | não definir (ou `production`) |

**Arranque local, passo a passo:**
1. `docker compose up -d` (ou use outro Postgres e ajuste a `DATABASE_URL`)
2. `cp .env.example .env`
3. `pip install -r requirements.txt` e `python3 app.py`

Com `RIDEMATCH_ENV=development` a app cria contas de demonstração e aceita segredos de teste. **Em produção isso fica desligado** e a app recusa arrancar sem `SECRET_KEY` e `ADMIN_INVITE_CODE` fortes.

> O código ainda contém o suporte antigo a SQLite apenas como recurso de teste (`ALLOW_SQLITE=1`). Não é usado em produção.

Datas são guardadas como texto UTC `AAAA-MM-DD HH:MM:SS`. Bases criadas por versões anteriores são atualizadas sozinhas ao arrancar (só valores por defeito e índices — nenhum dado é apagado).

## Como funciona ao arrancar

1. `init_db()` cria as tabelas que faltam (`CREATE TABLE IF NOT EXISTS`).
2. `migrate_db()` / `migrate_db_postgres()` acrescenta colunas novas a bases já existentes (só adiciona, nunca apaga dados).
3. `seed_data()` só corre se a base estiver vazia: cria 3 contas de demonstração, 6 veículos e 1 reserva de exemplo.

Contas de demonstração: `admin@ridematch.co.mz / admin123`, `operador@ridematch.co.mz / operador123`, `cliente@ridematch.co.mz / cliente123` — **mudar ou apagar antes de ir para produção**.

## As tabelas

**Pessoas e verificação:** `users` (todos os papéis: cliente, operador/Dono, admin; guarda também BI, NUIT, carta, telefone, estado de verificação), `companies` (dados da empresa de um Dono do tipo empresa), `documents` (registo dos documentos enviados), `verification_audit_log` (histórico de quem aprovou/rejeitou quem), `document_rules` (nº mínimo/máximo de dígitos por documento).

**Veículos:** `vehicles` (dados do carro + estado de aprovação; `luggage_capacity` = nº de malas grandes e `cargo_capacity_kg` = carga útil, ambos opcionais e indicados pelo Dono), `vehicle_photos`, `maintenance_records`. Categorias: hatchback, sedan, suv, pickup, carrinha, minivan, minibus (Hiace), autocarro (Coaster), camião, coupé, cabrio, outro.

**Gestão do Dono (Fase 2):** `vehicle_blocks` (dias indisponíveis; "até" inclusive), `vehicle_expenses` (despesas por veículo). Novas colunas: `vehicles.reservation_mode` ('instant' ou 'request'), `vehicles.odometer_km`, `bookings.owner_decision` ('aguarda', 'aceite', 'recusado'), `bookings.owner_decided_at`, `bookings.owner_decision_note`.

**Equipas de empresa (Fase 2B):** `business_members` (liga um utilizador `operador` à empresa de um Dono: `owner_id`, `user_id` único, `role` = admin_empresa / gestor_frota / operador_reservas / motorista, `status` ativo/suspenso, `invited_by`). Nova coluna `bookings.assigned_driver_id` (motorista da equipa atribuído à viagem).

**Confiança (Fase 3):** `appeals` (contestações: tipo, alvo, motivo, decisão e resposta do Admin), `customer_reviews` (avaliação do cliente pelo Dono), `contract_templates` (modelos de contrato versionados). Novas colunas: `documents.rejection_reason`, `documents.expiry_notified` (documentos de veículo usam `documents.vehicle_id`), `reviews.status` ('publicada'/'removida'), `reviews.owner_reply`, `reviews.owner_replied_at`, `inspections.accessories` (JSON), `inspections.damages`, `inspections.customer_response`/`customer_note`/`customer_responded_at`, `bookings.cancelled_by` (cliente/dono/admin/sistema), `bookings.cancelled_from`, `bookings.contract_version`, `bookings.contract_accepted_at`.

**GPS (Fase 5):** `gps_devices` (rastreador ↔ veículo: `provider` traccar/telemovel, `identifier` único por fornecedor, `status`, `last_seen_at`), `gps_positions` (pontos reais: `source`, lat/lng, velocidade, rumo, precisão, `recorded_at`, `booking_id` da viagem em curso), `geofences` (zona circular por frota ou veículo, `alert_on`), `geofence_states` (dentro/fora por zona e veículo) e `geofence_events` (alertas). `vehicles.lat/lng/last_location_update` continua a guardar a última posição.

**Faturação e selo:** `app_meta.billing_status` (estado global da faturação, "nao_ativada" por defeito); `users.identity_verified_at` / `identity_verified_by` (selo de identidade dado por um Admin — diferente de `verification_status`, que indica o cadastro completo).

**Planos (sem cobranças na fase de validação):** tabela `plans` (código, nome, `billing_model` — "percentagem" ou "mensalidade", `audience` — particular/empresa/todos, `price_tiers` — escalões da mensalidade por nº de veículos em JSON, comissão do plano — NULL = geral; `monthly_price` antiga sem uso, funcionalidades em JSON, limites de IA por dia/mês, limite de veículos, ativo); `plan_changes` (histórico de mudanças de plano e de Parceiro Fundador, com quem mudou); `ai_usage` (registo de pedidos à IA por Dono: funcionalidade, fornecedor, modelo, tokens, estado). Em `users`: `plan_code` (NULL = Básico para particulares, Empresa para empresas), `plan_started_at`, `plan_renews_at`, `subscription_status` ("sem_subscricao"), `founding_partner`, `founding_partner_since`. Em `app_meta`: `plan_enforcement` ("desligada" por defeito; só pode ser "ligada" com a faturação ativa), `particular_max_vehicles` (limite de veículos de um particular, 4 por defeito) e `plans_hybrid_model` (conversão única para o modelo híbrido). Comissão usada nas estimativas: a individual do Dono → a do plano → `DEFAULT_COMMISSION_RATE`.

**Clientes (Fase E) — privado de cada frota:** `customer_profiles` (uma linha por frota e cliente: `vip` = frequente, `blacklisted` + `blacklist_reason`/`blacklisted_at`/`blacklisted_by` = lista negra, `business_client_id` = empresa a que o condutor pertence); `customer_notes` (notas da equipa sobre o cliente, com autor e data); `business_clients` (empresas clientes B2B: nome, NUIT, morada, contacto, `payment_terms_days` = prazo de pagamento das faturas, `discount_pct` = desconto combinado, notas, `active`). Em `bookings`: `business_client_id` (reserva feita para uma empresa: a fatura sai em nome dela, com o prazo combinado). O cliente nunca vê estas tabelas; outra frota também não.

**Definições da frota (Fase H) — privado de cada frota:** `branches` (filiais: `owner_id`, `name`, `city`, `address`, `phone`, `active` — desativar não apaga nem desliga os carros), `vehicles.branch_id` e `business_members.branch_id` (filial do carro e do funcionário; NULL = sem filial), `company_logos` (uma linha por frota: `mime` e `data` = imagem otimizada em base64 — fica na base de dados porque os ficheiros enviados se perdem a cada reinício no plano gratuito do Render; aparece nas faturas e no documento da reserva), `message_templates` (`owner_id` + `key` únicos: confirmada, lembrete_devolucao, atraso, obrigado; sem linha = texto da RideMatch). `business_members.role` aceita também `mecanico` (vê a frota, manutenção, danos e calendário — sem reservas, clientes nem valores). O "Registo de atividade" lê `security_logs` do Dono e dos seus funcionários (só ações de trabalho; sem e-mails nem códigos internos).

**Finanças (Fase G):** em `fines` (multas, sempre ligadas a uma reserva/contrato): `kind` (transito, estacionamento, portagem — estas só com `occurred_at` dentro do período do aluguer —, combustivel, limpeza, atraso, km_extra, outro), `occurred_at`, `reference` (n.º do auto), `due_date` (prazo, 15 dias por defeito), `paid_at`/`paid_method` (dinheiro, mpesa, emola, transferencia, caucao)/`paid_by`, `contest_reason`/`contested_at` (contestação do cliente), `resolution_note`/`resolved_at`/`resolved_by` (resposta ou motivo da anulação); `status` aceita também `anulada`. Em `bookings`: `fee_kind` (cancelamento ou falta) e `fee_status`/`fee_settled_at`/`fee_method` para a taxa guardada em `cancellation_fee`; `balance_status`/`balance_settled_at`/`balance_method` para o `balance_due` da devolução (pendente, paga ou perdoada). Em `rental_policies`: `no_show_fee_pct` (taxa de falta, % do aluguer).

**Tarifas (Fase F) — privado de cada frota:** `rate_seasons` (épocas: `name`, `start_date`/`end_date` inclusive, `pct` = variação do preço, −50 a +200; `vehicle_id` NULL = toda a frota; `active`); `rental_extras` (`kind` = extra ou seguro, `name`, `description`, `price`, `charge` = dia ou reserva, `excess_amount` = franquia do seguro, `max_qty`, `active`); `booking_extras` (cópia do que o cliente escolheu em cada reserva: nome, preço, quantidade, valor e franquia **no momento do pedido** — mudar o preço depois não mexe nas reservas feitas); `rental_policies` (uma linha por frota: `min_age`, `min_license_years`, `cancel_free_hours`, `cancel_fee_pct`, `cancel_note`). Em `bookings`: `extras_amount` (extras e seguro, à parte do aluguer e somado em todos os totais), `season_note` (ex: "Época alta +20% (2 dias)") e `cancellation_fee` (o que o cliente deve ao Dono por cancelar fora do prazo). Em `users`: `birth_date` e `license_issued_at` (para a idade mínima e os anos de carta).

**Frota (Fase D):** `vehicles.status` aceita também `inativo` (vendido, avariado… — não aparece aos clientes, não se aluga no balcão e não conta para o escalão da mensalidade), com `inactive_reason`, `inactive_note`, `inactive_since`. `maintenance_plans` — planos "a cada X km ou Y meses" por veículo e tipo (`every_km`, `every_months`, `last_done_at`, `last_done_km`, `active`, `notified_for` = último aviso enviado; um plano ativo por veículo e tipo; parar um plano só o desativa). `maintenance_records.odometer_km` (km no dia). Em `damages` (danos do carro, da devolução ou registados à mão): `part` (zona), `severity` (ligeiro/médio/grave), `status` (registado = por reparar / em_reparacao / reparado / sem_reparacao), `repair_cost`, `repaired_at`, `notes`, `updated_at`.

**Faturas (Fase C):** `invoices` — faturas e recibos. `issuer_id` = Dono que emite (0 = RideMatch), `series` (FT = fatura, RC = recibo), `year`/`seq`/`number` (ex: "FT 2026/0007", único por emissor+série+ano), `kind` (aluguer / mensalidade / carregamento), `booking_id`, `customer_id` (cliente ou empresa faturada), dados do cliente (`customer_name`, `customer_nuit`, `customer_address`, `customer_contact`), **fotografia no momento da emissão** do emitente (`issuer_json`), dos dados de pagamento (`payment_json`) e das linhas (`lines_json`), `subtotal`/`vat_mode`/`vat_rate`/`vat_amount`/`total`, `issue_date`/`due_date`, `period` (mês da mensalidade), `topup_id` (carregamento), `status` (emitida / pagamento_declarado / paga / anulada) e quem/como/quando pagou, declarou ou anulou. Índices únicos: uma fatura válida por reserva, por empresa e mês, e um recibo por carregamento. `owner_billing` — perfil de faturação do Dono (JSON: M-Pesa, e-Mola, banco, modo de IVA, taxa, prazo, morada, nota). Em `bookings`: `invoice_requested_at`, `invoice_name`, `invoice_nuit`, `invoice_address` (pedido de fatura do cliente). Em `app_meta`: `ridematch_company` (nome, NUIT, morada e contactos da RideMatch nas suas faturas).

**SmartMatch:** `smartmatch_requests` — cada pesquisa (critérios em JSON, veículos recomendados/possíveis). Não guarda dados pessoais além do id do utilizador, quando autenticado.

**Sistema:** `app_meta` — versão do esquema (as migrações só correm quando o esquema muda).

**Reservas e dinheiro:** `bookings` (inclui com/sem motorista, início/fim da viagem com GPS), `payments` (`provider`: paysuite / manual / simulado; no modo manual, `external_id` guarda o código da transação M-Pesa/e-Mola), `ledger_entries` (contabilidade por Dono), `payouts` (levantamentos dos Donos), `coupons`, `fines` (multas), `inspections` (inspeções de entrega/devolução).

**Comunicação e segurança:** `messages` (chat por reserva), `notifications`, `email_log`, `security_logs` (logins, tentativas falhadas, acções importantes), `reviews`.

## Como as tabelas se ligam

```
users ──┬─< vehicles (owner_id) ──┬─< vehicle_photos
        │                         ├─< maintenance_records
        │                         └─< bookings (vehicle_id) >── users (user_id = cliente)
        ├─< companies, documents, verification_audit_log
        ├─< notifications, payouts, ledger_entries
        └─< fines, messages, reviews
bookings ──< payments, messages, inspections, reviews, fines, ledger_entries
```

Regra de ouro do sistema: um Dono — ou um funcionário da sua empresa, dentro das permissões da função — só vê e altera o que tem `owner_id` igual ao do Dono; o Admin vê tudo.

## O que NÃO está na base de dados (importante)

A base guarda só **referências**; os ficheiros ficam em disco:

- Fotos de veículos → `static/uploads/vehicles/` (públicas, a base guarda o caminho).
- Documentos (BI, carta…) → `private_uploads/documents/` (fora da pasta pública; só o próprio Dono e o Admin acedem através da API).

⚠️ Em serviços como o Render (plano gratuito) o disco é **apagado a cada novo deploy** — as fotos e documentos desapareceriam, ficando a base a apontar para ficheiros que já não existem. Antes de produção é preciso um **disco persistente** ou armazenamento de ficheiros externo (ex: Supabase Storage, S3, Cloudinary). A base PostgreSQL em si é persistente.

## Como ver os dados

- **PostgreSQL:** `psql "$DATABASE_URL"` → `\dt`, `SELECT * FROM users;`; ou pgAdmin / painel do Supabase/Render.

## Cópias de segurança

- PostgreSQL: `pg_dump "$DATABASE_URL" > backup.sql` (e restaurar com `psql "$DATABASE_URL" < backup.sql`); a maioria dos serviços gerida (Render, Supabase) faz backups automáticos nos planos pagos.

**Operação diária (Rent-a-Car):** `bookings.source` (online, balcao, telefone, whatsapp, widget, broker, outro), `pickup_time` / `return_time` (HH:MM), `created_by` (membro da equipa que criou uma reserva manual), `internal_notes`, `refund_amount` (valor a devolver combinado ao cancelar), `no_show_at`; estado `no_show` ("não compareceu"); `users.created_by_owner` (cliente registado pelo balcão de uma frota — pode não ter email: recebe um endereço no domínio reservado `.invalid`, que nunca recebe mensagens); tabela `booking_events` (histórico de cada reserva: criada pela equipa, carro trocado, datas alteradas, no-show, cancelamento com valor a devolver).

**Entrega/devolução (fase B):** em `bookings`: `checkout_at/by`, `id_document`, `license_expiry`, `signature_path`, `signed_by/at`, `deposit_received`, `deposit_method`, `deposit_reference`, `checkin_at/by`, `extras_json`, `extras_total`, `deposit_retained`, `deposit_returned`, `balance_due`, `contract_closed_at`. Tabela `damages` (danos ligados ao carro, à reserva e ao cliente) e `owner_settings` (regras de devolução da frota, JSON).

**Saldo pré-pago:** `credit_ledger` (livro de movimentos que só cresce: carregamento, comissão, bónus, ajuste, estorno — o saldo é sempre `SUM(amount)`; índice único garante uma só comissão por reserva) e `credit_topups` (carregamentos registados pelo Dono, confirmados/rejeitados por um Admin; índice único impede reutilizar a mesma referência). `app_meta`: `prepaid_credit` (ligado/desligado), `ridematch_payment_details` (JSON com as contas da RideMatch), `credit_low_balance`.
