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


def test_escaloes_da_mensalidade_por_frota():
    t = ps.clean_tiers([{"up_to": 5, "price": 1500}, {"up_to": "20", "price": ""}, {"up_to": None, "price": 9000}])
    assert ps.tier_for(t, 3)["price"] == 1500 and ps.tier_for(t, 12)["price"] is None and ps.tier_for(t, 80)["price"] == 9000
    assert ps.tier_label(t, ps.tier_for(t, 12)) == "6 a 20 veículos" and ps.tier_label(t, ps.tier_for(t, 80)) == "21 ou mais veículos"
    for bad in ([{"up_to": 20}, {"up_to": 5}, {"up_to": None}], [{"up_to": 5}], [{"up_to": None}, {"up_to": None}], []):
        with pytest.raises(ValueError):
            ps.clean_tiers(bad)


def test_quem_pode_ter_cada_plano():
    assert ps.default_plan_for("company") == "profissional" and ps.default_plan_for("individual") == "basico"
    assert ps.audience_allows("todos", "individual") and ps.audience_allows("todos", "company")
    assert not ps.audience_allows("empresa", "individual") and ps.audience_allows("empresa", "company")
    assert not ps.audience_allows("particular", "company")


def test_catalogo_limpo_e_profissional_inclui_basico():
    assert ps.clean_features(["exportacao", "inventado", "calendario", "calendario"]) == ["calendario", "exportacao"]
    assert set(ps.BASIC_FEATURES) < set(ps.PRO_FEATURES)


# ---------- API ----------
COMPANY = {"name": "Helena Planos", "email": "helena@frotaplanos.co.mz", "password": "segredo123", "role": "operador",
           "phone": "+258 84 555 0072", "city": "Maputo", "owner_type": "company",
           "company": {"legal_name": "Frota Planos, Lda", "nuit": "400765472", "representative_name": "Helena Planos",
                       "representative_contact": "+258 84 555 0072", "province": "Maputo Cidade"}}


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
    rc = c.post("/api/auth/register", json=COMPANY)
    assert rc.status_code == 201, rc.get_json()
    yield {"c": c, "admin": admin, "other": other, "set_billing": lambda s: set_billing(c.app_module, s),
           "part": {"Authorization": "Bearer " + r.get_json()["token"]}, "pid": r.get_json()["user"]["id"],
           "comp": {"Authorization": "Bearer " + rc.get_json()["token"]}, "cid": rc.get_json()["user"]["id"]}
    c.put("/api/admin/plans-enforcement", headers=admin, json={"enforcement": "desligada"})
    c.put("/api/admin/plans/profissional", headers=admin, json={"commission_rate": 4, "price_tiers": ps.DEFAULT_TIERS})
    c.put("/api/admin/plans-settings", headers=admin, json={"particular_max_vehicles": 4})
    set_billing(c.app_module, "ativa")


def test_planos_iniciais_particular_e_empresa(ctx):
    c = ctx["c"]
    data = c.get("/api/admin/plans", headers=ctx["admin"]).get_json()
    plans = {p["code"]: p for p in data["plans"]}
    assert list(plans)[:2] == ["basico", "profissional"] and data["enforced"] is False
    b, e = plans["basico"], plans["profissional"]
    assert b["billing_model"] == "percentagem" and b["audience"] == "todos" and b["price_tiers"] is None
    assert e["billing_model"] == "mensalidade" and e["audience"] == "empresa" and e["commission_rate"] == 4
    assert [t["up_to"] for t in e["price_tiers"]] == [5, 20, None] and all(t["price"] is None for t in e["price_tiers"])
    assert e["name"] == "Empresa" and "monthly_price" not in e
    # particular → Básico (só percentagem); não vê o plano de empresas
    me = c.get("/api/owner/plan", headers=ctx["part"]).get_json()
    assert me["plan"]["code"] == "basico" and me["owner_type"] == "individual" and me["all_features_unlocked"]
    assert [p["code"] for p in me["catalog"]] == ["basico"] and me["commission_rate"] == c.app_module.DEFAULT_COMMISSION_RATE
    # empresa → plano Empresa por defeito (mensalidade a definir + 4%); pode escolher o Básico
    me = c.get("/api/owner/plan", headers=ctx["comp"]).get_json()
    assert me["plan"]["code"] == "profissional" and me["commission_rate"] == 4 and me["can_change"]
    cat = {p["code"]: p for p in me["catalog"]}
    assert set(cat) == {"basico", "profissional"} and cat["profissional"]["monthly_for_fleet"] is None
    assert cat["profissional"]["tier_label"] == "1 a 5 veículos"


def test_so_o_admin_configura_planos(ctx):
    c = ctx["c"]
    assert c.get("/api/admin/plans", headers=ctx["comp"]).status_code == 403
    assert c.put("/api/admin/plans/basico", headers=ctx["comp"], json={"commission_rate": 1}).status_code == 403
    assert c.put(f"/api/admin/owners/{ctx['pid']}/plan", headers=ctx["other"], json={"plan_code": "basico"}).status_code == 403
    assert c.put("/api/admin/plans-settings", headers=ctx["comp"], json={"particular_max_vehicles": 9}).status_code == 403


def test_admin_configura_escaloes_e_valida(ctx):
    c, a = ctx["c"], ctx["admin"]
    tiers = [{"up_to": 5, "price": 1500}, {"up_to": 20, "price": 4000}, {"up_to": None, "price": 9000}]
    r = c.put("/api/admin/plans/profissional", headers=a, json={"price_tiers": tiers, "commission_rate": 3})
    assert r.status_code == 200 and r.get_json()["price_tiers"][1]["price"] == 4000 and r.get_json()["commission_rate"] == 3
    me = c.get("/api/owner/plan", headers=ctx["comp"]).get_json()
    pro = next(p for p in me["catalog"] if p["code"] == "profissional")
    assert pro["monthly_for_fleet"] == 1500                                     # frota de 0 veículos → 1.º escalão
    bad = c.put("/api/admin/plans/profissional", headers=a, json={"price_tiers": [{"up_to": 20}, {"up_to": 5}, {"up_to": None}]})
    assert bad.status_code == 400 and bad.get_json()["field"] == "price_tiers"
    assert c.put("/api/admin/plans/profissional", headers=a, json={"commission_rate": 50}).status_code == 400
    assert c.put("/api/admin/plans/basico", headers=a, json={"active": False}).status_code == 400
    assert c.put("/api/admin/plans/profissional", headers=a, json={"active": False}).status_code == 400
    assert c.put("/api/admin/plans/basico", headers=a, json={"billing_model": "mensalidade"}).status_code == 400
    r = c.post("/api/admin/plans", headers=a, json={"code": "empresa_plus", "name": "Empresa Plus", "billing_model": "mensalidade",
                                                   "audience": "empresa", "features": ["calendario", "exportacao", "xyz"]})
    assert r.status_code == 201 and r.get_json()["features"] == ["calendario", "exportacao"]
    assert len(r.get_json()["price_tiers"]) == 3                                 # escalões por defeito
    assert c.post("/api/admin/plans", headers=a, json={"code": "empresa_plus", "name": "Outra"}).status_code == 400


def test_empresa_pequena_escolhe_so_percentagem_e_particular_nao_tem_plano_de_empresa(ctx):
    c, a = ctx["c"], ctx["admin"]
    r = c.put("/api/owner/plan", headers=ctx["comp"], json={"plan_code": "basico"})
    assert r.status_code == 200 and c.get("/api/owner/plan", headers=ctx["comp"]).get_json()["plan"]["code"] == "basico"
    hist = c.get(f"/api/admin/owners/{ctx['cid']}/plan-history", headers=a).get_json()
    assert hist[0]["new_plan"] == "basico" and "próprio Dono" in hist[0]["note"]
    r = c.put("/api/owner/plan", headers=ctx["part"], json={"plan_code": "profissional"})
    assert r.status_code == 400 and "só para empresas" in r.get_json()["error"]
    r = c.put(f"/api/admin/owners/{ctx['pid']}/plan", headers=a, json={"plan_code": "profissional"})
    assert r.status_code == 400
    c.put("/api/owner/plan", headers=ctx["comp"], json={"plan_code": "profissional"})


def test_parceiro_fundador_empresa_sem_cobranca(ctx):
    c, a, cid = ctx["c"], ctx["admin"], ctx["cid"]
    c.put("/api/owner/plan", headers=ctx["comp"], json={"plan_code": "basico"})
    r = c.put(f"/api/admin/owners/{cid}/plan", headers=a, json={"founding_partner": True, "note": "Primeiros parceiros"})
    assert r.status_code == 200 and r.get_json()["plan_code"] == "profissional"
    me = c.get("/api/owner/plan", headers=ctx["comp"]).get_json()
    assert me["plan"]["code"] == "profissional" and me["founding_partner"] and "Fundador" in me["founder_benefit"]
    notes = c.get("/api/notifications", headers=ctx["comp"]).get_json()["items"]
    assert any("Parceiros Fundadores" in n["message"] and "não há qualquer cobrança" in n["message"] for n in notes)
    owners = {o["id"]: o for o in c.get("/api/admin/owners", headers=a).get_json()}
    assert owners[cid]["plan"]["code"] == "profissional" and owners[cid]["founding_partner"] is True
    assert c.get("/api/admin/plans", headers=a).get_json()["founders"] >= 1


def test_particular_com_muitos_veiculos_e_assinalado(ctx):
    c, a = ctx["c"], ctx["admin"]
    oper = next(o for o in c.get("/api/admin/owners", headers=a).get_json() if o["email"] == "operador@ridematch.co.mz")
    assert oper["vehicle_count"] >= 5 and oper["over_particular_limit"] is True          # demo: particular com 7 carros
    me = c.get("/api/owner/plan", headers=ctx["other"]).get_json()
    assert me["over_particular_limit"] is True and me["particular_max_vehicles"] == 4
    assert c.put("/api/admin/plans-settings", headers=a, json={"particular_max_vehicles": 50}).status_code == 200
    assert c.get("/api/owner/plan", headers=ctx["other"]).get_json()["over_particular_limit"] is False
    assert c.put("/api/admin/plans-settings", headers=a, json={"particular_max_vehicles": 0}).status_code == 400
    c.put("/api/admin/plans-settings", headers=a, json={"particular_max_vehicles": 4})


def test_planos_so_limitam_com_faturacao_ativa_e_autorizacao(ctx):
    c, a, cid, comp = ctx["c"], ctx["admin"], ctx["cid"], ctx["comp"]
    c.put(f"/api/admin/owners/{cid}/plan", headers=a, json={"plan_code": "basico", "founding_partner": False})
    ctx["set_billing"]("nao_ativada")
    r = c.put("/api/admin/plans-enforcement", headers=a, json={"enforcement": "ligada"})
    assert r.status_code == 409 and "validação" in r.get_json()["error"]
    assert c.get("/api/owner/profitability", headers=comp).status_code == 200
    assert c.get("/api/owner/reports/bookings.csv", headers=comp).status_code == 200
    ctx["set_billing"]("ativa")
    assert c.put("/api/admin/plans-enforcement", headers=a, json={"enforcement": "ligada"}).get_json()["enforced"] is True
    r = c.get("/api/owner/reports/bookings.csv", headers=comp)
    assert r.status_code == 403 and r.get_json()["upgrade_required"] is True
    assert c.get("/api/calendar", headers=comp).status_code == 200
    assert c.get("/api/owner/plan", headers=comp).get_json()["all_features_unlocked"] is False
    c.put(f"/api/admin/owners/{cid}/plan", headers=a, json={"plan_code": "profissional"})
    assert c.get("/api/owner/reports/bookings.csv", headers=comp).status_code == 200
    ctx["set_billing"]("suspensa")
    c.put(f"/api/admin/owners/{cid}/plan", headers=a, json={"plan_code": "basico"})
    assert c.get("/api/owner/reports/bookings.csv", headers=comp).status_code == 200
    ctx["set_billing"]("ativa")
    c.put("/api/admin/plans-enforcement", headers=a, json={"enforcement": "desligada"})


def test_uso_da_ia_conta_por_dono(ctx):
    app_module = ctx["c"].app_module
    with app_module.app.app_context():
        db = app_module.get_db()
        for _ in range(5):
            app_module.record_ai_usage(db, ctx["pid"], ctx["pid"], "assistente", "gemini", "modelo-x", 100, 50)
        q = app_module.ai_usage_status(db, ctx["pid"])
        assert q["used_today"] == 5 and q["allowed"] is False                       # Básico: 5 por dia
        assert app_module.ai_usage_status(db, ctx["cid"])["used_today"] == 0        # cada empresa conta à parte
        db.execute("DELETE FROM ai_usage WHERE owner_id=?", (ctx["pid"],))
        db.commit()
