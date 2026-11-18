# Testes de ponta a ponta (API + interface)

Correm contra um servidor RideMatch local, com dados de demonstração, numa base **descartável**
(é apagada em cada cenário — o nome tem de conter `test` ou `e2e`).

```bash
createdb ridematch_e2e
E2E_DATABASE_URL=postgresql://ridematch:ridematch@localhost:5432/ridematch_e2e tests/e2e/run.sh
```

Requisitos: Python com `requirements.txt`, Node com o pacote `playwright` (e o Chromium instalado), `psql`.

| Variável | Para quê |
|---|---|
| `E2E_DATABASE_URL` | Base descartável (obrigatória) |
| `PYTHON` | Python a usar (por defeito `python3`) |
| `E2E_PORT` | Porta do servidor de teste (por defeito 5055) |
| `E2E_OUT` | Pasta para registos e capturas (por defeito `tests/e2e/shots`) |
| `LEAFLET_DIR` | Pasta `dist` do `leaflet@1.9.4` para o mapa funcionar sem internet (opcional) |

Cenários:
- `billing-ui.js` — **fase atual**: faturação desligada (pedido ao Dono, sem pagamento pela plataforma,
  comissão só estimada, sem carteira, ativação bloqueada no Admin, selo de identidade).
- `e2e.py` (152 verificações da API) e os restantes `*-ui.js` — fluxos com faturação **ativa** (fase futura de
  monetização), para garantir que continuam a funcionar quando forem ligados.
