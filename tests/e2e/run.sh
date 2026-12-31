#!/usr/bin/env bash
# Testes de ponta a ponta (API + interface) contra um servidor RideMatch local.
# A base indicada é APAGADA em cada cenário: use sempre uma base descartável (o nome tem de ter "test" ou "e2e").
#
#   E2E_DATABASE_URL=postgresql://ridematch:ridematch@localhost:5432/ridematch_e2e tests/e2e/run.sh
#
# Requisitos: Python com requirements.txt, Node com o pacote "playwright" e o Chromium instalado, psql.
# Opcional: LEAFLET_DIR (pasta dist do leaflet@1.9.4) para o mapa funcionar sem internet; PYTHON (default python3).
set -uo pipefail
: "${E2E_DATABASE_URL:?defina E2E_DATABASE_URL (base descartável)}"
case "$E2E_DATABASE_URL" in
  *test*|*e2e*) ;;
  *) echo "Recusado: o nome da base em E2E_DATABASE_URL tem de conter 'test' ou 'e2e' (é apagada)."; exit 2 ;;
esac
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
PY="${PYTHON:-python3}"
PORT="${E2E_PORT:-5055}"
export E2E_BASE="http://localhost:$PORT" E2E_DATABASE_URL E2E_OUT="${E2E_OUT:-$HERE/shots}"
mkdir -p "$E2E_OUT"
cd "$ROOT"
FAILED=0
SERVER_PID=""
EXTRA_ENV=""

export PGOPTIONS="--client-min-messages=warning"
reset_db() { psql -q "$E2E_DATABASE_URL" -c "DROP SCHEMA public CASCADE" -c "CREATE SCHEMA public" >/dev/null; }
port_busy() { curl -s -o /dev/null "$E2E_BASE/api/config"; }

start_server() {   # $1 = estado da faturação para este cenário
  stop_server
  if port_busy; then echo "A porta $PORT já está ocupada por outro servidor — pare-o ou defina E2E_PORT."; exit 2; fi
  reset_db
  env $EXTRA_ENV DATABASE_URL="$E2E_DATABASE_URL" RIDEMATCH_ENV=development SEED_DEMO_DATA=1 PAYMENT_MODE=simulado \
    ADMIN_PATH=admin TRACCAR_WEBHOOK_SECRET=segredo-traccar-ui-123 GOOGLE_CLIENT_ID=test-client.apps.googleusercontent.com \
    GOOGLE_TOKENINFO_URL=http://127.0.0.1:5098/tokeninfo PORT="$PORT" "$PY" -W ignore app.py >"$E2E_OUT/server.log" 2>&1 &
  SERVER_PID=$!
  for _ in $(seq 1 60); do port_busy && break; sleep 1; done
  psql -q "$E2E_DATABASE_URL" -c "INSERT INTO app_meta (key, value) VALUES ('billing_status', '$1') ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value" >/dev/null
}

stop_server() {
  if [ -n "$SERVER_PID" ]; then
    kill "$SERVER_PID" 2>/dev/null
    for _ in $(seq 1 40); do port_busy || break; sleep 0.25; done
    wait "$SERVER_PID" 2>/dev/null
  fi
  SERVER_PID=""
}

run() {  # $1 = nome, resto = comando
  local name="$1"; shift
  local ok=1
  "$@" >"$E2E_OUT/$name.log" 2>&1 || ok=0
  # os scripts mais antigos só escrevem as falhas: procura os marcadores no registo
  grep -Eq "^FALHOU|^FALHA |FALHAS: [1-9]|ERROS JS: \[|^FAIL " "$E2E_OUT/$name.log" && ok=0
  if [ $ok = 1 ]; then echo "OK     $name"; else echo "FALHOU $name (ver $E2E_OUT/$name.log)"; FAILED=1; fi
  if grep -q "Traceback" "$E2E_OUT/server.log"; then echo "       erro no servidor durante $name (ver server.log)"; FAILED=1; fi
}

"$PY" "$HERE/mockgoogle.py" >/dev/null 2>&1 &
MOCK_PID=$!
"$PY" "$HERE/mockgemini.py" >/dev/null 2>&1 &
MOCK_AI_PID=$!
trap 'stop_server; kill $MOCK_PID $MOCK_AI_PID 2>/dev/null' EXIT

# Fase atual: faturação desligada
start_server nao_ativada; run billing-ui node "$HERE/billing-ui.js"
start_server nao_ativada; run gestao-ui node "$HERE/gestao-ui.js"
start_server nao_ativada; run operacao-ui node "$HERE/operacao-ui.js"
start_server nao_ativada; run balcao-ui node "$HERE/balcao-ui.js"
start_server nao_ativada; run whatsapp-ui node "$HERE/whatsapp-ui.js"
start_server nao_ativada; run faturas-ui node "$HERE/faturas-ui.js"
start_server nao_ativada; run frota-ui node "$HERE/frota-ui.js"
start_server nao_ativada; run clientes-ui node "$HERE/clientes-ui.js"
start_server nao_ativada; run tarifas-ui node "$HERE/tarifas-ui.js"
start_server nao_ativada; run financas-ui node "$HERE/financas-ui.js"
start_server nao_ativada; run definicoes-ui node "$HERE/definicoes-ui.js"
start_server nao_ativada; run planos-ui node "$HERE/planos-ui.js"
EXTRA_ENV="GEMINI_API_KEY=chave-de-teste GEMINI_API_URL=http://127.0.0.1:5097/v1beta"
start_server nao_ativada; run ai-ui node "$HERE/ai-ui.js"
start_server nao_ativada; run fase4-ui node "$HERE/fase4-ui.js"
EXTRA_ENV=""

# Fluxos com faturação ativa (fase futura de monetização): API completa e interfaces
start_server ativa; run saldo-ui node "$HERE/saldo-ui.js"
start_server ativa; run e2e-api "$PY" "$HERE/e2e.py"
for t in ui owner-ui team-ui trust-ui nl-ui publish-ui sm-ui pwa-ui; do
  start_server ativa; run "$t" node "$HERE/$t.js"
done
start_server ativa; run gps-ui node "$HERE/gps-ui.js"

exit $FAILED
