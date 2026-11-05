# Changelog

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
- Fase 2: aceitar/recusar pedidos pelo Dono, bloqueio de datas, painel do Dono, funcionários de empresa,
  despesas, rentabilidade e relatórios CSV, inspeções na interface.
- Fase 3: documentos de veículo com validade, reputação, contestação, contratos digitais.
- Fase 4: SmartMatch por conversa (IA), usando o mesmo motor.
- Fase 5: integração GPS (Traccar).
