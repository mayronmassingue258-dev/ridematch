"""Planos e arquitetura comercial: planos configuráveis, Parceiros Fundadores, comissão por plano e limites de IA —
sem cobranças e sem bloquear nada na fase de validação. Os testes de API precisam de TEST_DATABASE_URL."""
import pytest

from services import plans as ps


# ---------- regras puras (sem base de dados) ----------
def test_comissao_individual_depois_plano_depois_geral():
    assert ps.effective_commission(10, 8, 12) == 10
    assert ps.effective_commission(None, 8, 12) == 8
    assert ps.effective_commission(None, None, 12) == 12
    assert ps.effective_commission("", None, 12.5) == 12.5


def test_validacao_nunca_bloqueia_funcionalidades():
    assert ps.enforcement_on(False, "ligada") is False           # faturação desligada → nada é bloqueado
    assert ps.enforcement_on(True, "desligada") is False
    assert ps.enforcement_on(True, "ligada") is True
    assert ps.allows(ps.BASIC_FEATURES, "exportacao", enforced=False) is True
    assert ps.allows(ps.BASIC_FEATURES, "exportacao", enforced=True) is False
    assert ps.allows(ps.PRO_FEATURES, "exportacao", enforced=True) is True


def test_limites_de_ia():
    q = ps.ai_quota(5, 50, 4, 10)
    assert q["allowed"] and q["remaining_today"] == 1 and q["remaining_month"] == 40
    q = ps.ai_quota(5, 50, 5, 10)
    assert not q["allowed"] and "diário" in q["reason"]
    q = ps.ai_quota(None, 50, 99, 50)
    assert not q["allowed"] and "mensal" in q["reason"]
    assert ps.ai_quota(None, None, 1000, 1000)["allowed"]
    assert not ps.ai_quota(0, None, 0, 0)["allowed"]                 # 0 = IA desligada no plano


def test_catalogo_limpo_e_profissional_inclui_basico():
    assert ps.clean_features(["exportacao", "inventado", "calendario", "calendario"]) == ["calendario", "exportacao"]
    assert set(ps.BASIC_FEATURES) < set(ps.PRO_FEATURES)


# ---------- API ----------
@pytest.fixture(scope="module")
def ctx(client):
    from conftest import login, set_billing
    c = client
    admin = login(c, "admin@ridematch.co.mz", "admin123", "admin")
    other = login(c, "operador@ridematch.co.mz", "operador123", "operador")
    r = c.post("/api/auth/register", json={
        "name": "Rui Planos", "email": "rui.planos@exemplo.co.mz", "password": "segredo123", "role": "operador",
        "phone": "+258 84 555 0071", "city": "Maputo", "province": "Maputo Cidade", "owner_type": "individual",
        "bi_number": "110100765471C", "license_number": "CD765471"})
    assert r.status_code == 201, r.get_json()
    owner = {"Authorization": "Bearer " + r.get_json()["token"]}
    yield {"c": c, "admin": admin, "owner": owner, "oid": r.get_json()["user"]["id"], "other": other,
           "set_billing": lambda s: set_billing(c.app_module, s)}
    c.put("/api/admin/plans-enforcement", headers=admin, json={"enforcement": "desligada"})
    c.put("/api/admin/plans/profissional", headers=admin, json={"commission_rate": None, "monthly_price": None})
    set_billing(c.app_module, "ativa")


def test_planos_iniciais_e_novo_dono_no_basico(ctx):
    c = ctx["c"]
    data = c.get("/api/admin/plans", headers=ctx["admin"]).get_json()
    codes = [p["code"] for p in data["plans"]]
    assert codes[:2] == ["basico", "profissional"] and data["enforcement"] == "desligada" and data["enforced"] is False
    pro = data["plans"][1]
    assert pro["monthly_price"] is None and "assistente_ia" in pro["features"]       # preço "a definir", nada fixo
    me = c.get("/api/owner/plan", headers=ctx["owner"]).get_json()
    assert me["plan"]["code"] == "basico" and me["founding_partner"] is False
    assert me["all_features_unlocked"] is True and me["subscription_status"] == "sem_subscricao"
    assert me["commission_rate"] == c.app_module.DEFAULT_COMMISSION_RATE
    assert me["ai"]["daily_limit"] == 5 and me["ai"]["used_today"] == 0


def test_so_o_admin_configura_planos(ctx):
    c = ctx["c"]
    assert c.get("/api/admin/plans", headers=ctx["owner"]).status_code == 403
    assert c.put("/api/admin/plans/basico", headers=ctx["owner"], json={"commission_rate": 1}).status_code == 403
    assert c.put(f"/api/admin/owners/{ctx['oid']}/plan", headers=ctx["other"],
                 json={"plan_code": "profissional"}).status_code == 403


def test_admin_altera_preco_comissao_e_valida(ctx):
    c, a = ctx["c"], ctx["admin"]
    r = c.put("/api/admin/plans/profissional", headers=a, json={"monthly_price": 2500, "commission_rate": 8})
    assert r.status_code == 200 and r.get_json()["commission_rate"] == 8 and r.get_json()["monthly_price"] == 2500
    assert c.put("/api/admin/plans/profissional", headers=a, json={"commission_rate": 50}).status_code == 400
    assert c.put("/api/admin/plans/basico", headers=a, json={"active": False}).status_code == 400
    r = c.post("/api/admin/plans", headers=a, json={"code": "empresa_plus", "name": "Empresa Plus",
                                                   "features": ["calendario", "exportacao", "xyz"], "ai_daily_limit": 50})
    assert r.status_code == 201 and r.get_json()["features"] == ["calendario", "exportacao"]
    assert c.post("/api/admin/plans", headers=a, json={"code": "empresa_plus", "name": "Outra"}).status_code == 400
    sec = c.get("/api/admin/security-logs", headers=a)
    if sec.status_code == 200:
        assert any("plano_alterado" in str(x) for x in sec.get_json())


def test_parceiro_fundador_passa_ao_profissional_sem_cobranca(ctx):
    c, a, oid = ctx["c"], ctx["admin"], ctx["oid"]
    r = c.put(f"/api/admin/owners/{oid}/plan", headers=a, json={"founding_partner": True, "note": "Primeiros parceiros"})
    assert r.status_code == 200 and r.get_json()["plan_code"] == "profissional"
    me = c.get("/api/owner/plan", headers=ctx["owner"]).get_json()
    assert me["plan"]["code"] == "profissional" and me["founding_partner"] and "Fundador" in me["founder_benefit"]
    assert me["commission_rate"] == 8                                  # a do plano (estimativa, não cobrada)
    assert me["subscription_status"] == "sem_subscricao"
    notes = c.get("/api/notifications", headers=ctx["owner"]).get_json()["items"]
    assert any("Parceiros Fundadores" in n["message"] and "não há qualquer cobrança" in n["message"] for n in notes)
    hist = c.get(f"/api/admin/owners/{oid}/plan-history", headers=a).get_json()
    assert hist[0]["previous_plan"] == "basico" and hist[0]["new_plan"] == "profissional" and hist[0]["founding_partner"] == 1
    owners = {o["id"]: o for o in c.get("/api/admin/owners", headers=a).get_json()}
    assert owners[oid]["plan"]["code"] == "profissional" and owners[oid]["founding_partner"] is True
    assert owners[oid]["effective_commission_rate"] == 8
    assert c.get("/api/admin/plans", headers=a).get_json()["founders"] >= 1


def test_planos_so_limitam_com_faturacao_ativa_e_autorizacao(ctx):
    c, a, oid = ctx["c"], ctx["admin"], ctx["oid"]
    c.put(f"/api/admin/owners/{oid}/plan", headers=a, json={"plan_code": "basico", "founding_partner": False})
    ctx["set_billing"]("nao_ativada")
    r = c.put("/api/admin/plans-enforcement", headers=a, json={"enforcement": "ligada"})
    assert r.status_code == 409 and "validação" in r.get_json()["error"]
    # validação: o Básico continua a ter relatórios e exportação
    assert c.get("/api/owner/profitability", headers=ctx["owner"]).status_code == 200
    assert c.get("/api/owner/reports/bookings.csv", headers=ctx["owner"]).status_code == 200
    # fase futura (faturação ativa + aplicação dos planos ligada): o Básico deixa de ter exportação
    ctx["set_billing"]("ativa")
    assert c.put("/api/admin/plans-enforcement", headers=a, json={"enforcement": "ligada"}).get_json()["enforced"] is True
    r = c.get("/api/owner/reports/bookings.csv", headers=ctx["owner"])
    assert r.status_code == 403 and r.get_json()["upgrade_required"] is True
    assert c.get("/api/calendar", headers=ctx["owner"]).status_code == 200          # funcionalidades do Básico
    assert c.get("/api/owner/plan", headers=ctx["owner"]).get_json()["all_features_unlocked"] is False
    c.put(f"/api/admin/owners/{oid}/plan", headers=a, json={"plan_code": "profissional"})
    assert c.get("/api/owner/reports/bookings.csv", headers=ctx["owner"]).status_code == 200
    # se a faturação voltar a ser desligada, os planos deixam de limitar sozinhos
    ctx["set_billing"]("suspensa")
    c.put(f"/api/admin/owners/{oid}/plan", headers=a, json={"plan_code": "basico"})
    assert c.get("/api/owner/reports/bookings.csv", headers=ctx["owner"]).status_code == 200
    ctx["set_billing"]("ativa")
    c.put("/api/admin/plans-enforcement", headers=a, json={"enforcement": "desligada"})


def test_uso_da_ia_conta_por_dono(ctx):
    app_module = ctx["c"].app_module
    with app_module.app.app_context():
        db = app_module.get_db()
        for _ in range(5):
            app_module.record_ai_usage(db, ctx["oid"], ctx["oid"], "assistente", "anthropic", "modelo-x", 100, 50)
        q = app_module.ai_usage_status(db, ctx["oid"])
        assert q["used_today"] == 5 and q["allowed"] is False                       # Básico: 5 por dia
        other = db.execute("SELECT id FROM users WHERE email='operador@ridematch.co.mz'").fetchone()["id"]
        assert app_module.ai_usage_status(db, other)["used_today"] == 0             # cada empresa conta à parte
