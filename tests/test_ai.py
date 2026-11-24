"""RideMatch AI: fornecedores (Gemini/Claude), regras do assistente, limites por plano e isolamento entre empresas.
Os testes de API precisam de TEST_DATABASE_URL. Nenhum teste chama a internet: o Gemini é simulado localmente."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from services import ai_provider, assistant


# ---------- fornecedor ----------
def test_escolha_do_fornecedor(monkeypatch):
    for k in ("AI_PROVIDER", "GEMINI_API_KEY", "ANTHROPIC_API_KEY", "AI_DISABLED", "GEMINI_MODEL"):
        monkeypatch.delenv(k, raising=False)
    assert ai_provider.provider() is None and ai_provider.status()["enabled"] is False
    with pytest.raises(ai_provider.AIUnavailable):
        ai_provider.generate("s", "u")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    assert ai_provider.provider() == "anthropic"
    monkeypatch.setenv("GEMINI_API_KEY", "y")
    assert ai_provider.provider() == "gemini" and ai_provider.model() == "gemini-2.5-flash"   # automático: Gemini
    monkeypatch.setenv("AI_PROVIDER", "anthropic")
    assert ai_provider.provider() == "anthropic"
    monkeypatch.setenv("AI_DISABLED", "1")
    assert ai_provider.provider() is None


class _FakeGemini(BaseHTTPRequestHandler):
    calls = []
    reply = {}
    code = 200

    def do_POST(self):  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        _FakeGemini.calls.append({"path": self.path, "key": self.headers.get("x-goog-api-key"), "body": body})
        self.send_response(_FakeGemini.code)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(_FakeGemini.reply).encode())

    def log_message(self, *a):
        pass


@pytest.fixture()
def fake_gemini(monkeypatch):
    srv = HTTPServer(("127.0.0.1", 0), _FakeGemini)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(ai_provider, "GEMINI_API_URL", f"http://127.0.0.1:{srv.server_port}/v1beta")
    monkeypatch.setattr(ai_provider.urllib.request, "getproxies", lambda: {})     # ligação direta, como no Render
    monkeypatch.setenv("GEMINI_API_KEY", "chave-de-teste")
    monkeypatch.delenv("AI_PROVIDER", raising=False)
    monkeypatch.delenv("AI_DISABLED", raising=False)
    _FakeGemini.calls, _FakeGemini.code = [], 200
    yield _FakeGemini
    srv.shutdown()


def test_gemini_pedido_e_resposta(fake_gemini):
    fake_gemini.reply = {"candidates": [{"content": {"parts": [{"text": "Olá Dono"}]}, "finishReason": "STOP"}],
                         "usageMetadata": {"promptTokenCount": 120, "candidatesTokenCount": 8}}
    r = ai_provider.generate("sistema", "pergunta", max_tokens=300)
    assert r == {"text": "Olá Dono", "input_tokens": 120, "output_tokens": 8, "provider": "gemini", "model": "gemini-2.5-flash"}
    call = fake_gemini.calls[0]
    assert call["path"] == "/v1beta/models/gemini-2.5-flash:generateContent" and call["key"] == "chave-de-teste"
    assert call["body"]["systemInstruction"]["parts"][0]["text"] == "sistema"
    assert call["body"]["generationConfig"]["maxOutputTokens"] == 300


def test_gemini_json_e_quota_esgotada(fake_gemini):
    fake_gemini.reply = {"candidates": [{"content": {"parts": [{"text": '{"a": 1}'}]}, "finishReason": "STOP"}]}
    r = ai_provider.generate("s", "u", json_schema={"type": "object"})
    assert json.loads(r["text"]) == {"a": 1}
    assert fake_gemini.calls[0]["body"]["generationConfig"]["responseMimeType"] == "application/json"
    fake_gemini.code = 429
    with pytest.raises(ai_provider.AIUnavailable, match="limite gratuito"):
        ai_provider.generate("s", "u")


def test_smartmatch_texto_com_gemini(fake_gemini):
    from services.nl_parser import interpret
    import datetime
    fake_gemini.reply = {"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": json.dumps({
        "purpose": "grupo", "passengers": 8, "start_date": "2026-11-21", "end_date": "2026-11-23", "city": "Maputo",
        "destination": "Xai-Xai", "driver": "com", "terrain": "asfalto", "luggage": None, "luggage_is_estimate": False,
        "cargo_kg": None, "budget_total_mt": None, "budget_is_maximum": False, "automatic_only": False})}]}}]}
    r = interpret("8 pessoas de Maputo para Xai-Xai no sábado, 2 dias, com motorista",
                  today=datetime.date(2026, 11, 19), provinces=["Maputo Cidade", "Gaza"], use_ai=True)
    assert r["source"] == "ia" and r["fields"]["passengers"] == 8 and r["fields"]["driver"] == "com"


# ---------- regras do assistente ----------
def _veh(i, price, util, cat="suv", tier="conforto"):
    return {"vehicle_id": i, "name": f"Carro {i}", "plate": f"AAA-00{i}-MP", "category": cat, "tier": tier,
            "price_per_day": price, "utilization": util, "bookings": 1}


def test_recomendacoes_de_preco():
    market = {("suv", "conforto"): [4000, 4200, 4500, 5000]}            # mediana 4350
    recs = {r["vehicle_id"]: r for r in assistant.price_recommendations(
        [_veh(1, 6000, 10), _veh(2, 4000, 90), _veh(3, 4300, 15), _veh(4, 4400, 50), _veh(5, 3000, 10, cat="pickup")], market)}
    assert recs[1]["action"] == "descer" and recs[1]["suggested"] == 5100 and "acima da mediana" in recs[1]["reason"]
    assert recs[2]["action"] == "subir" and recs[2]["suggested"] == 4400
    assert recs[3]["action"] == "rever_anuncio"
    assert recs[4]["action"] == "manter" and recs[4]["median"] == 4350
    assert recs[5]["action"] == "sem_dados"                              # menos de 3 semelhantes


def test_resumo_semanal_so_com_numeros_reais():
    facts = {"week": {"bookings": 3, "value": 30000}, "previous_week": {"bookings": 2, "value": 20000},
             "kpis": {"utilization": 55.0, "previous_utilization": 40.0},
             "vehicles": [{"name": "Hilux", "plate": "AAB-101-MP", "utilization": 80.0, "gross": 24000},
                          {"name": "Vitz", "plate": "AAB-202-MP", "utilization": 10.0, "gross": 3000}],
             "upcoming": {"pickups": 2, "returns": 1}, "pending_requests": 1,
             "alerts": [{"severity": "alta", "title": "Pedido à espera"}]}
    s = assistant.weekly_summary(facts)
    text = " ".join(s["points"])
    assert s["headline"] == "Boa semana: a receita subiu."
    assert "confirmada(s), 30 000 MT (+50%" in text and "Hilux" in text and "Vitz (10%)" in text and "2 levantamento" in text
    assert "1 pedido(s)" in text and "Pedido à espera" in text


# ---------- API ----------
@pytest.fixture(scope="module")
def ctx(client):
    from conftest import login
    c = client
    return {"c": c, "owner": login(c, "operador@ridematch.co.mz", "operador123", "operador"),
            "admin": login(c, "admin@ridematch.co.mz", "admin123", "admin"),
            "cli": login(c, "cliente@ridematch.co.mz", "cliente123", "cliente")}


def test_insights_funcionam_sem_ia(ctx):
    c = ctx["c"]
    r = c.get("/api/owner/ai/insights", headers=ctx["owner"])
    assert r.status_code == 200, r.get_json()
    d = r.get_json()
    assert d["summary"]["points"] and isinstance(d["prices"], list) and d["suggested_questions"]
    assert d["ai"]["quota"]["daily_limit"] == 5
    assert c.get("/api/owner/ai/insights", headers=ctx["cli"]).status_code == 403


def test_pergunta_sem_chave_responde_com_regras(ctx, monkeypatch):
    monkeypatch.setattr(ctx["c"].app_module, "AI_ENABLED", False)
    r = ctx["c"].post("/api/owner/ai/ask", headers=ctx["owner"], json={"question": "Como correu a semana?"})
    d = r.get_json()
    assert r.status_code == 200 and d["source"] == "regras" and "ainda não está ligada" in d["notice"]
    assert "Últimos 7 dias" in d["answer"]
    assert ctx["c"].post("/api/owner/ai/ask", headers=ctx["owner"], json={"question": ""}).status_code == 400


def test_pergunta_com_ia_regista_uso_e_respeita_limite(ctx, monkeypatch):
    app_module = ctx["c"].app_module
    seen = []

    def fake_generate(system, user, **kw):
        seen.append(user)
        return {"text": "Resposta da IA", "input_tokens": 500, "output_tokens": 40, "provider": "gemini", "model": "gemini-2.5-flash"}
    monkeypatch.setattr(app_module, "AI_ENABLED", True)
    monkeypatch.setattr(app_module.ai_provider, "generate", fake_generate)
    db = app_module._raw_connect()
    db.executescript("DELETE FROM ai_usage")
    db.close()
    r = ctx["c"].post("/api/owner/ai/ask", headers=ctx["owner"], json={"question": "Devo mudar algum preço?"})
    d = r.get_json()
    assert d["source"] == "ia" and d["answer"] == "Resposta da IA" and d["quota"]["used_today"] == 1
    # o contexto enviado à IA tem só a frota de quem pergunta e nenhum dado pessoal de clientes
    ctxt = seen[0]
    assert "<dados_da_frota>" in ctxt and "Devo mudar algum preço?" in ctxt
    assert "Amélia" not in ctxt and "@" not in ctxt and "+258" not in ctxt
    db = app_module._raw_connect()
    own = {r["plate"] for r in db.execute("SELECT v.plate FROM vehicles v JOIN users u ON u.id=v.owner_id "
                                          "WHERE u.email='operador@ridematch.co.mz'").fetchall()}
    others = {r["plate"] for r in db.execute("SELECT v.plate FROM vehicles v JOIN users u ON u.id=v.owner_id "
                                             "WHERE u.email<>'operador@ridematch.co.mz'").fetchall()}
    row = db.execute("SELECT * FROM ai_usage ORDER BY id DESC LIMIT 1").fetchone()
    db.close()
    assert any(p in ctxt for p in own) and not any(p in ctxt for p in others - own)
    assert row["feature"] == "assistente" and row["provider"] == "gemini" and row["input_tokens"] == 500
    for _ in range(4):
        ctx["c"].post("/api/owner/ai/ask", headers=ctx["owner"], json={"question": "Outra pergunta?"})
    d = ctx["c"].post("/api/owner/ai/ask", headers=ctx["owner"], json={"question": "Mais uma?"}).get_json()
    assert d["source"] == "regras" and "limite diário" in d["notice"] and len(seen) == 5     # Básico: 5 por dia
    st = ctx["c"].get("/api/admin/ai", headers=ctx["admin"]).get_json()
    assert st["requests_today"] >= 5 and st["input_tokens_month"] >= 2500
    assert ctx["c"].get("/api/admin/ai", headers=ctx["owner"]).status_code == 403
    db = app_module._raw_connect()
    db.executescript("DELETE FROM ai_usage")
    db.close()


def test_falha_do_fornecedor_volta_as_regras(ctx, monkeypatch):
    app_module = ctx["c"].app_module

    def broken(*a, **k):
        raise app_module.ai_provider.AIUnavailable("quota do Gemini esgotada (limite gratuito)")
    monkeypatch.setattr(app_module, "AI_ENABLED", True)
    monkeypatch.setattr(app_module.ai_provider, "generate", broken)
    d = ctx["c"].post("/api/owner/ai/ask", headers=ctx["owner"], json={"question": "Como estou?"}).get_json()
    assert d["source"] == "regras" and "não respondeu" in d["notice"] and d["answer"]
    db = app_module._raw_connect()
    db.executescript("DELETE FROM ai_usage")
    db.close()


class _GeminiErrors(BaseHTTPRequestHandler):
    """Responde 404 para modelos "retirados" e um erro configurável para os outros."""
    retired = set()
    error = None
    seen = []

    def do_POST(self):  # noqa: N802
        self.rfile.read(int(self.headers["Content-Length"]))
        model = self.path.split("/models/")[1].split(":")[0]
        _GeminiErrors.seen.append(model)
        if model in _GeminiErrors.retired:
            code, body = 404, {"error": {"code": 404, "message": f"models/{model} is not found for API version v1beta"}}
        elif _GeminiErrors.error:
            code, body = _GeminiErrors.error
        else:
            code, body = 200, {"candidates": [{"content": {"parts": [{"text": "OK"}]}, "finishReason": "STOP"}]}
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(body).encode())

    def log_message(self, *a):
        pass


@pytest.fixture()
def gemini_errors(monkeypatch):
    srv = HTTPServer(("127.0.0.1", 0), _GeminiErrors)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(ai_provider, "GEMINI_API_URL", f"http://127.0.0.1:{srv.server_port}/v1beta")
    monkeypatch.setattr(ai_provider, "_working_gemini_model", None)
    monkeypatch.setattr(ai_provider.urllib.request, "getproxies", lambda: {})
    monkeypatch.setenv("GEMINI_API_KEY", "chave-de-teste")
    for k in ("AI_PROVIDER", "AI_DISABLED", "GEMINI_MODEL"):
        monkeypatch.delenv(k, raising=False)
    _GeminiErrors.retired, _GeminiErrors.error, _GeminiErrors.seen = set(), None, []
    yield _GeminiErrors
    srv.shutdown()


def test_modelo_retirado_passa_ao_seguinte(gemini_errors):
    gemini_errors.retired = {"gemini-2.5-flash"}
    r = ai_provider.generate("s", "u")
    assert r["model"] == "gemini-flash-latest" and gemini_errors.seen == ["gemini-2.5-flash", "gemini-flash-latest"]
    ai_provider.generate("s", "u")                                   # lembra-se do modelo que funcionou
    assert gemini_errors.seen[-1] == "gemini-flash-latest" and ai_provider.model() == "gemini-flash-latest"


@pytest.mark.parametrize("code,message,expected", [
    (400, "API key not valid. Please pass a valid API key.", "chave do Gemini não é válida"),
    (429, "Resource has been exhausted (e.g. check quota).", "limite gratuito"),
    (403, "Generative Language API has not been used in project 123 before or it is disabled.", "não está ativada"),
    (400, "User location is not supported for the API use.", "região do servidor"),
])
def test_erros_do_gemini_explicados(gemini_errors, code, message, expected):
    gemini_errors.error = (code, {"error": {"code": code, "message": message}})
    res = ai_provider.test_connection()
    assert res["ok"] is False and expected in res["detail"] and "chave-de-teste" not in res["detail"]


def test_admin_testa_ligacao_e_ve_a_ultima_falha(ctx, gemini_errors):
    gemini_errors.error = (400, {"error": {"code": 400, "message": "API key not valid. Please pass a valid API key."}})
    r = ctx["c"].post("/api/admin/ai/test", headers=ctx["admin"]).get_json()
    assert r["ok"] is False and "não é válida" in r["detail"]
    st = ctx["c"].get("/api/admin/ai", headers=ctx["admin"]).get_json()
    assert "não é válida" in st["last_error"]["error"]
    assert ctx["c"].post("/api/admin/ai/test", headers=ctx["owner"]).status_code == 403
    gemini_errors.error = None
    assert ctx["c"].post("/api/admin/ai/test", headers=ctx["admin"]).get_json()["ok"] is True
    db = ctx["c"].app_module._raw_connect()
    db.executescript("DELETE FROM ai_usage")
    db.close()


def test_gemini_lento_explica_onde_parou(monkeypatch):
    import time

    class Slow(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            self.rfile.read(int(self.headers["Content-Length"]))
            time.sleep(2)

        def log_message(self, *a):
            pass
    srv = HTTPServer(("127.0.0.1", 0), Slow)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(ai_provider, "GEMINI_API_URL", f"http://localhost:{srv.server_port}/v1beta")
    monkeypatch.setattr(ai_provider.urllib.request, "getproxies", lambda: {})
    monkeypatch.setattr(ai_provider, "TIMEOUT", 0.5)
    monkeypatch.setattr(ai_provider, "_working_gemini_model", None)
    monkeypatch.setenv("GEMINI_API_KEY", "x")
    for k in ("AI_PROVIDER", "AI_DISABLED", "GEMINI_MODEL"):
        monkeypatch.delenv(k, raising=False)
    res = ai_provider.test_connection()
    srv.shutdown()
    assert res["ok"] is False and "não respondeu em 0 s" in res["detail"] and "ligação por IPv4" in res["detail"]


def test_sem_ligacao_explica(monkeypatch):
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()                                                        # porta fechada: ligação recusada
    monkeypatch.setattr(ai_provider, "GEMINI_API_URL", f"http://127.0.0.1:{port}/v1beta")
    monkeypatch.setattr(ai_provider.urllib.request, "getproxies", lambda: {})
    monkeypatch.setattr(ai_provider, "_working_gemini_model", None)
    monkeypatch.setenv("GEMINI_API_KEY", "x")
    for k in ("AI_PROVIDER", "AI_DISABLED", "GEMINI_MODEL"):
        monkeypatch.delenv(k, raising=False)
    res = ai_provider.test_connection()
    assert res["ok"] is False and "não consegue ligar ao Gemini (IPv4: ConnectionRefusedError" in res["detail"]
