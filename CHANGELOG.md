# Changelog

## RideMatch 2.0 — Fase 2A: RideMatch Owner (Novembro 2026)

**Novo**
- Painel do Dono (primeiro ecrã): disponíveis hoje, em viagem, pedidos por responder, levantamentos e
  devoluções da semana, manutenções previstas, recebido no mês.
- Modo de reserva por veículo: "Reserva imediata" ou "Aprovo cada pedido" (aceitar/recusar com mensagem;
  pagamento só depois de aceite; pedidos sem resposta caducam em 24 h).
- Bloqueio de datas por veículo, respeitado na pesquisa, SmartMatch, reservas e calendários.
- Inspeções de entrega/devolução na interface (km, combustível, danos, fotos), visíveis para o cliente.
- Rentabilidade por veículo (utilização, receita, comissão, líquido, despesas, resultado estimado),
  registo de despesas e exportação CSV de reservas e rentabilidade.
- Calendário de ocupação com pedidos pendentes e dias bloqueados.

**Base de dados (migração automática, só aditiva):** tabelas `vehicle_blocks` e `vehicle_expenses`;
colunas `vehicles.reservation_mode`, `vehicles.odometer_km`, `bookings.owner_decision`,
`bookings.owner_decided_at`, `bookings.owner_decision_note`.

**Testes:** +9 de indicadores de frota e +8 de integração (aprovação de pedidos, bloqueios, despesas,
rentabilidade, CSV, painel, inspeções, isolamento entre Donos).

## RideMatch 2.0 — Fase 1: SmartMatch (Novembro 2026)

**Novo**
- SmartMatch: formulário guiado "Encontrar veículo" com recomendações reais, pontuação de compatibilidade
  e justificação de cada sugestão; secção "possivelmente adequados" para dados não indicados pelo Dono;
  sugestões concretas quando não há resultados.
- Motor de recomendação independente (`services/recommendation.py`) com regras obrigatórias e pesos
  configuráveis (`SMARTMATCH_WEIGHTS`).
- Pesquisa e SmartMatch sem conta (modo visitante); o login só é pedido ao reservar e a reserva continua
  depois do login com as datas e o motorista já preenchidos.
- Calendário de disponibilidade na ficha do veículo (`GET /api/vehicles/<id>/availability`).
- Categorias Minibus/Hiace e Autocarro/Coaster; campos opcionais de bagagem e carga útil no veículo.
- Filtro "lugares (mínimo)" na pesquisa (`min_seats`).
- Testes automáticos no repositório (`tests/`, pytest): 24 do motor + 8 de integração.

**Correções**
- Privacidade: a API pública deixou de enviar a posição GPS dos veículos (publicado antes desta fase).
- Validação: mais de 15 lugares obriga a categoria Minibus/Autocarro; autocarro 16–80 e minibus 8–35 lugares.

**Base de dados (migração automática, só aditiva)**
- `vehicles.luggage_capacity`, `vehicles.cargo_capacity_kg` (novas colunas, opcionais).
- Tabela `smartmatch_requests`.
- Restrição de categorias atualizada (minibus, autocarro). Nenhum dado é apagado ou alterado.

**Ainda não incluído (próximas fases)**
- Fase 2B: funcionários de empresa com permissões e atribuição de motoristas.
- Fase 3: documentos de veículo com validade, reputação, contestação, contratos digitais.
- Fase 4: SmartMatch por conversa (IA), usando o mesmo motor.
- Fase 5: integração GPS (Traccar).
