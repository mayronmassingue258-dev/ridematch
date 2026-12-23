"""Saldo pré-pago: carregamentos confirmados pelo Admin, comissão só das reservas vindas da RideMatch (uma vez),
carros sem saldo deixam de receber pedidos novos — e nada disto atua sem a faturação ativa. Precisa de TEST_DATABASE_URL."""
import datetime

import pytest

from services import credits as cr


def test_regras_puras():
    b = {"total_price": 10000, "discount_amount": 1000, "driver_fee_amount": 2000, "source": "online"}
    assert cr.commission_base(b) == 11000 and cr.commission_amount(b, 12) == 1320.0
    assert cr.attribution(b, False) == "online"
    assert cr.attribution({**b, "source": "balcao"}, True) == "cliente_ridematch"
    assert cr.attribution({**b, "source": "whatsapp"}, False) is None            # cliente próprio do Dono: não paga
    assert cr.balance_state(0) == "esgotado" and cr.balance_state(100) == "baixo" and cr.balance_state(5000) == "ok"


def _d(n):
    return (datetime.date.today() + datetime.timedelta(days=n)).isoformat()


@pytest.fixture(scope="module")
def ctx(client):
    from conftest import login, set_billing
    c = client
    owner = login(c, "operador@ridematch.co.mz", "operador123", "operador")
    admin = login(c, "admin@ridematch.co.mz", "admin123", "admin")
    yield {"c": c, "owner": owner, "admin": admin, "cli": login(c, "cliente@ridematch.co.mz", "cliente123", "cliente"),
           "v": {x["plate"]: x for x in c.get("/api/vehicles", headers=owner).get_json()},
           "set_billing": lambda s: set_billing(c.app_module, s)}
    set_billing(c.app_module, "ativa")
    c.put("/api/admin/credit/settings", headers=admin, json={"enabled": False})


def _sql(ctx, q, params=()):
    db = ctx["c"].app_module._raw_connect()
    r = db.execute(q, params).fetchall() if q.lstrip().upper().startswith("SELECT") else db.execute(q, params)
    db.commit()
    db.close()
    return r


def test_so_liga_com_faturacao_ativa(ctx):
    c = ctx["c"]
    assert c.post("/api/owner/credit/topups", headers=ctx["owner"], json={"amount": 1000, "method": "mpesa",
                                                                         "reference": "AAA111"}).status_code == 409
    ctx["set_billing"]("nao_ativada")
    r = c.put("/api/admin/credit/settings", headers=ctx["admin"], json={"enabled": True})
    assert r.status_code == 409 and "faturação ativa" in r.get_json()["error"]
    ctx["set_billing"]("ativa")
    assert c.put("/api/admin/credit/settings", headers=ctx["owner"], json={"enabled": True}).status_code == 403
    r = c.put("/api/admin/credit/settings", headers=ctx["admin"], json={"enabled": True, "low_balance": 500,
              "payment_details": {"mpesa_number": "84 000 1111", "mpesa_name": "RideMatch Lda"}})
    assert r.status_code == 200 and r.get_json()["active"] is True
    me = c.get("/api/owner/credit", headers=ctx["owner"]).get_json()
    assert me["active"] and me["balance"] == 0 and me["state"] == "esgotado"
    assert me["payment_details"]["mpesa_number"] == "84 000 1111"


def test_sem_saldo_os_carros_nao_recebem_pedidos_novos(ctx):
    c = ctx["c"]
    public = [v for v in c.get("/api/vehicles").get_json() if v["plate"] in ctx["v"]]
    assert public == []
    r = c.post("/api/bookings", headers=ctx["cli"], json={"vehicle_id": ctx["v"]["AAB-404-MP"]["id"], "start_date": _d(800),
               "end_date": _d(801), "with_driver": 0, "driver_license_number": "CD123456", "accept_contract": True})
    assert r.status_code in (404, 409)


def test_carregamento_confirmado_pelo_admin_uma_so_vez(ctx):
    c = ctx["c"]
    r = c.post("/api/owner/credit/topups", headers=ctx["owner"], json={"amount": 5000, "method": "mpesa", "reference": "mp 9x7 abc"})
    assert r.status_code == 201
    tid = r.get_json()["id"]
    dup = c.post("/api/owner/credit/topups", headers=ctx["owner"], json={"amount": 5000, "method": "mpesa", "reference": "MP9X7ABC"})
    assert dup.status_code == 400 and dup.get_json()["field"] == "reference"
    assert c.post("/api/owner/credit/topups", headers=ctx["owner"], json={"amount": 50, "method": "mpesa", "reference": "ZZZ999"}).status_code == 400
    assert c.get("/api/owner/credit", headers=ctx["owner"]).get_json()["balance"] == 0          # ainda não confirmado
    assert c.put(f"/api/admin/credit/topups/{tid}", headers=ctx["owner"], json={"decision": "confirmar"}).status_code == 403
    assert c.put(f"/api/admin/credit/topups/{tid}", headers=ctx["admin"], json={"decision": "rejeitar"}).status_code == 400
    assert c.put(f"/api/admin/credit/topups/{tid}", headers=ctx["admin"], json={"decision": "confirmar"}).status_code == 200
    assert c.put(f"/api/admin/credit/topups/{tid}", headers=ctx["admin"], json={"decision": "confirmar"}).status_code == 409
    me = c.get("/api/owner/credit", headers=ctx["owner"]).get_json()
    assert me["balance"] == 5000 and me["state"] == "ok" and me["ledger"][0]["kind"] == "carregamento"
    assert any(v["plate"] == "AAB-404-MP" for v in c.get("/api/vehicles").get_json())            # voltou a aparecer


def test_comissao_so_das_reservas_da_ridematch_e_uma_vez(ctx):
    c, a = ctx["c"], ctx["app"] if "app" in ctx else ctx["c"].app_module
    vid = ctx["v"]["AAB-505-MP"]["id"]
    cli = _sql(ctx, "SELECT id FROM users WHERE email='cliente@ridematch.co.mz'")[0]["id"]
    # 1) reserva que veio da RideMatch (online), concluída → comissão = 12% de 10 000
    _sql(ctx, "INSERT INTO bookings (user_id, vehicle_id, start_date, end_date, total_price, status, with_driver, source) "
              "VALUES (?,?,?,?,?,'em_curso',0,'online')", (cli, vid, _d(-3), _d(-1), 10000))
    b1 = _sql(ctx, "SELECT MAX(id) m FROM bookings")[0]["m"]
    assert c.put(f"/api/bookings/{b1}/status", headers=ctx["owner"], json={"status": "concluida"}).status_code == 200
    me = c.get("/api/owner/credit", headers=ctx["owner"]).get_json()
    assert me["balance"] == 5000 - 1200 and me["ledger"][0]["kind"] == "comissao" and "veio da RideMatch" in me["ledger"][0]["note"]
    with a.app.app_context():
        assert a.charge_prepaid_commission(a.get_db(), b1) is None                               # nunca duas vezes
    # 2) cliente próprio do Dono (balcão, cliente novo) → não paga
    r = c.post("/api/owner/bookings", headers=ctx["owner"], json={"vehicle_id": vid, "start_date": _d(0), "end_date": _d(1),
               "source": "balcao", "customer": {"name": "Cliente Próprio", "phone": "+258 84 555 0501"}})
    b2 = r.get_json()["id"]
    c.put(f"/api/bookings/{b2}/status", headers=ctx["owner"], json={"status": "em_curso"})
    c.put(f"/api/bookings/{b2}/status", headers=ctx["owner"], json={"status": "concluida"})
    assert c.get("/api/owner/credit", headers=ctx["owner"]).get_json()["balance"] == 3800
    # 3) cliente que a RideMatch trouxe, agora por WhatsApp → paga (cliente RideMatch)
    r = c.post("/api/owner/bookings", headers=ctx["owner"], json={"vehicle_id": vid, "start_date": _d(2), "end_date": _d(3),
               "source": "whatsapp", "customer_id": cli, "price_per_day": 5000})
    b3 = r.get_json()["id"]
    _sql(ctx, "UPDATE bookings SET status='em_curso' WHERE id=?", (b3,))
    c.put(f"/api/bookings/{b3}/status", headers=ctx["owner"], json={"status": "concluida"})
    me = c.get("/api/owner/credit", headers=ctx["owner"]).get_json()
    assert me["balance"] == 3800 - 600 and "cliente trazido pela RideMatch" in me["ledger"][0]["note"]


def test_bonus_e_ajustes_do_admin(ctx):
    c = ctx["c"]
    oid = _sql(ctx, "SELECT id FROM users WHERE email='operador@ridematch.co.mz'")[0]["id"]
    assert c.post(f"/api/admin/owners/{oid}/credit", headers=ctx["admin"], json={"kind": "bonus", "amount": 500, "note": "x"}).status_code == 400
    r = c.post(f"/api/admin/owners/{oid}/credit", headers=ctx["admin"], json={"kind": "bonus", "amount": 500, "note": "Parceiro Fundador"})
    assert r.status_code == 200 and r.get_json()["balance"] == 3700
    assert c.post(f"/api/admin/owners/{oid}/credit", headers=ctx["owner"], json={"kind": "bonus", "amount": 9999, "note": "fraude"}).status_code == 403
    led = c.get(f"/api/admin/owners/{oid}/credit", headers=ctx["admin"]).get_json()
    assert led["balance"] == 3700 and [x["kind"] for x in led["ledger"][:2]] == ["bonus", "comissao"]
