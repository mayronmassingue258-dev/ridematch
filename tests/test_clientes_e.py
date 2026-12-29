"""Fase E — clientes da frota: notas privadas, frequentes, lista negra e empresas clientes (B2B). Tudo é privado de cada
frota. Precisa de TEST_DATABASE_URL."""
import datetime

import pytest

from services import customers as cust


def test_regras_puras():
    with pytest.raises(cust.CustomerError):
        cust.clean_note(" ")
    with pytest.raises(cust.CustomerError):
        cust.clean_blacklist_reason("mau")
    d = cust.clean_business_client({"name": " Mozal  Serviços ", "nuit": "400 111 222", "payment_terms_days": 30, "discount_pct": "10"})
    assert d["name"] == "Mozal Serviços" and d["nuit"] == "400111222" and d["payment_terms_days"] == 30 and d["discount_pct"] == 10
    for bad in ({"name": ""}, {"name": "X Lda", "nuit": "12"}, {"name": "X Lda", "payment_terms_days": 20},
                {"name": "X Lda", "discount_pct": 70}, {"name": "X Lda", "email": "x@"}):
        with pytest.raises(cust.CustomerError):
            cust.clean_business_client(bad)
    assert cust.discounted(3000, 10) == 2700 and cust.terms_label(0) == "Pronto pagamento" and cust.terms_label(30) == "30 dias"


def _d(n):
    return (datetime.date.today() + datetime.timedelta(days=n)).isoformat()


def _sql(c, q, params=()):
    db = c.app_module._raw_connect()
    r = db.execute(q, params).fetchall() if q.lstrip().upper().startswith("SELECT") else db.execute(q, params)
    db.commit()
    db.close()
    return r


@pytest.fixture(scope="module")
def ctx(client):
    from conftest import login
    c = client
    owner = login(c, "operador@ridematch.co.mz", "operador123", "operador")
    r = c.post("/api/auth/register", json={
        "name": "Ivone Cossa", "email": "ivone@frotacentro.co.mz", "password": "segredo123", "role": "operador",
        "phone": "+258 84 777 0403", "city": "Beira", "owner_type": "company",
        "company": {"legal_name": "Frota Centro, Lda", "nuit": "400123777", "representative_name": "Ivone Cossa",
                    "representative_contact": "+258 84 777 0403", "province": "Sofala"}})
    assert r.status_code == 201, r.get_json()
    other = {"Authorization": "Bearer " + r.get_json()["token"]}
    cli = login(c, "cliente@ridematch.co.mz", "cliente123", "cliente")
    cid = _sql(c, "SELECT id FROM users WHERE email='cliente@ridematch.co.mz'")[0]["id"]
    oid = _sql(c, "SELECT id FROM users WHERE email='operador@ridematch.co.mz'")[0]["id"]
    _sql(c, "INSERT INTO vehicles (owner_id, name, marca, category, plate, price_per_day, location, approval_status, status) "
            "VALUES (?,?,?,?,?,?,?,?,?)", (oid, "Fortuner", "Toyota", "suv", "AFE-202-MP", 4000, "Maputo", "approved", "disponivel"))
    vid = _sql(c, "SELECT id FROM vehicles WHERE plate='AFE-202-MP'")[0]["id"]
    _sql(c, "INSERT INTO vehicle_photos (vehicle_id, url) VALUES (?, ?)", (vid, "/uploads/vehicles/teste2.jpg"))
    # o cliente já alugou nesta frota (concluída)
    _sql(c, "INSERT INTO bookings (user_id, vehicle_id, start_date, end_date, total_price, status, with_driver, source, owner_decision) "
            "VALUES (?,?,?,?,?,?,?,?,?)", (cid, vid, _d(-20), _d(-17), 12000, "concluida", 0, "online", "aceite"))
    yield {"c": c, "owner": owner, "other": other, "cli": cli, "cid": cid, "vid": vid}
    _sql(c, "DELETE FROM customer_profiles WHERE customer_id=?", (cid,))
    # base de testes descartável: a fatura deste teste não pode gastar a numeração que test_faturas espera (FT …/0001)
    _sql(c, "DELETE FROM invoices WHERE customer_name='Mozal Serviços, SA'")
    _sql(c, "UPDATE bookings SET status='cancelada' WHERE vehicle_id=?", (vid,))
    c.app_module._rate_limit_buckets.clear()


def test_lista_e_ficha_do_cliente(ctx):
    c, owner, cid = ctx["c"], ctx["owner"], ctx["cid"]
    r = c.get("/api/owner/clients", headers=owner).get_json()
    me = next(x for x in r["clients"] if x["id"] == cid)
    assert me["done"] >= 1 and me["spent"] >= 12000 and me["phone"]
    f = c.get(f"/api/owner/clients/{cid}", headers=owner).get_json()
    assert f["customer"]["name"] and f["stats"]["done"] >= 1 and not f["profile"]["blacklisted"]
    # outra empresa: o cliente nunca reservou lá — não o vê
    assert all(x["id"] != cid for x in c.get("/api/owner/clients", headers=ctx["other"]).get_json()["clients"])
    assert c.get(f"/api/owner/clients/{cid}", headers=ctx["other"]).status_code == 404
    assert c.get("/api/owner/clients", headers=ctx["cli"]).status_code == 403


def test_notas_privadas(ctx):
    c, owner, cid = ctx["c"], ctx["owner"], ctx["cid"]
    assert c.post(f"/api/owner/clients/{cid}/notes", headers=owner, json={"body": " "}).status_code == 400
    r = c.post(f"/api/owner/clients/{cid}/notes", headers=owner, json={"body": "Prefere levantar no aeroporto. Pontual."})
    assert r.status_code == 201
    nid = r.get_json()["id"]
    assert any(n["id"] == nid for n in c.get(f"/api/owner/clients/{cid}", headers=owner).get_json()["notes"])
    assert c.post(f"/api/owner/clients/{cid}/notes", headers=ctx["other"], json={"body": "intrusa"}).status_code == 404
    assert c.delete(f"/api/owner/clients/{cid}/notes/{nid}", headers=ctx["other"]).status_code == 404
    # o cliente nunca vê as notas: não há nenhum caminho do cliente que as devolva
    assert "aeroporto" not in c.get("/api/me/reputation", headers=ctx["cli"]).get_data(as_text=True)
    assert c.delete(f"/api/owner/clients/{cid}/notes/{nid}", headers=owner).status_code == 200


def test_lista_negra_bloqueia_pedidos(ctx):
    c, owner, cid, vid = ctx["c"], ctx["owner"], ctx["cid"], ctx["vid"]
    r = c.put(f"/api/owner/clients/{cid}", headers=owner, json={"blacklisted": True, "blacklist_reason": "x"})
    assert r.status_code == 400 and r.get_json()["field"] == "blacklist_reason"
    r = c.put(f"/api/owner/clients/{cid}", headers=owner, json={"blacklisted": True, "blacklist_reason": "Danos não pagos na última reserva"})
    assert r.status_code == 200 and r.get_json()["blacklisted"]
    # pedido online: mensagem neutra, sem revelar o motivo
    r = c.post("/api/bookings", headers=ctx["cli"], json={"vehicle_id": vid, "start_date": _d(30), "end_date": _d(32),
                                                          "driver_license_number": "CD123456"})
    assert r.status_code == 409 and "Danos" not in r.get_json()["error"] and "não está a aceitar" in r.get_json()["error"]
    # balcão: a equipa é avisada com o motivo
    r = c.post("/api/owner/bookings", headers=owner, json={"vehicle_id": vid, "start_date": _d(30), "end_date": _d(32),
                                                           "source": "balcao", "customer_id": cid})
    assert r.status_code == 400 and "lista negra" in r.get_json()["error"] and r.get_json()["field"] == "customer_id"
    lst = c.get("/api/owner/clients?filter=lista_negra", headers=owner).get_json()
    assert [x["id"] for x in lst["clients"]] == [cid] and lst["counts"]["lista_negra"] == 1
    assert c.get(f"/api/owner/clients/{cid}", headers=owner).get_json()["profile"]["blacklisted_by"]
    # outra frota não é afetada nem pode mexer
    assert c.put(f"/api/owner/clients/{cid}", headers=ctx["other"], json={"blacklisted": False}).status_code == 404
    r = c.put(f"/api/owner/clients/{cid}", headers=owner, json={"blacklisted": False})
    assert r.status_code == 200 and not r.get_json()["blacklisted"]
    assert not c.get(f"/api/owner/clients/{cid}", headers=owner).get_json()["profile"]["blacklist_reason"]


def test_empresa_cliente_b2b(ctx):
    c, owner, cid, vid = ctx["c"], ctx["owner"], ctx["cid"], ctx["vid"]
    r = c.post("/api/owner/business-clients", headers=owner, json={"name": "Mozal Serviços, SA", "nuit": "400555111",
                                                                  "address": "Beluluane, Maputo", "contact_name": "Rita Nhaca",
                                                                  "payment_terms_days": 30, "discount_pct": 10})
    assert r.status_code == 201, r.get_json()
    bc = r.get_json()
    assert c.post("/api/owner/business-clients", headers=owner, json={"name": "mozal serviços, sa"}).status_code == 400
    assert c.get(f"/api/owner/business-clients/{bc['id']}", headers=ctx["other"]).status_code == 404
    assert c.put(f"/api/owner/clients/{cid}", headers=owner, json={"business_client_id": 999999}).status_code == 400
    # ligar o condutor à empresa: a reserva ao balcão sai com o desconto combinado
    assert c.put(f"/api/owner/clients/{cid}", headers=owner, json={"business_client_id": bc["id"], "vip": True}).status_code == 200
    r = c.post("/api/owner/bookings", headers=owner, json={"vehicle_id": vid, "start_date": _d(40), "end_date": _d(42),
                                                           "source": "telefone", "customer_id": cid})
    assert r.status_code == 201, r.get_json()
    bid = r.get_json()["id"]
    assert r.get_json()["total_price"] == 7200          # 2 dias × (4000 − 10%)
    b = next(x for x in c.get("/api/bookings", headers=owner).get_json() if x["id"] == bid)
    assert b["business_name"] == "Mozal Serviços, SA" and b["customer_vip"]
    # a fatura sai em nome da empresa, com o prazo de 30 dias
    d = c.get(f"/api/bookings/{bid}/invoice-draft", headers=owner).get_json()
    assert d["customer"]["name"] == "Mozal Serviços, SA" and d["customer"]["nuit"] == "400555111"
    r = c.post(f"/api/bookings/{bid}/invoice", headers=owner, json={"customer": d["customer"], "lines": d["lines"]})
    assert r.status_code == 201, r.get_json()
    inv = _sql(c, "SELECT customer_name, issue_date, due_date FROM invoices WHERE id=?", (r.get_json()["id"],))[0]
    assert inv["customer_name"] == "Mozal Serviços, SA"
    assert (datetime.date.fromisoformat(inv["due_date"]) - datetime.date.fromisoformat(inv["issue_date"])).days == 30
    f = c.get(f"/api/owner/business-clients/{bc['id']}", headers=owner).get_json()
    assert f["members"][0]["id"] == cid and f["bookings"][0]["id"] == bid
    assert f["business_client"]["open_invoices"] == 1 and f["business_client"]["open_amount"] == 7200
    assert c.get("/api/owner/clients?filter=empresa", headers=owner).get_json()["clients"][0]["business_name"] == "Mozal Serviços, SA"
    # arquivar a empresa: não aparece para novas reservas
    assert c.put(f"/api/owner/business-clients/{bc['id']}", headers=owner, json={"active": False}).get_json()["active"] == 0
    r = c.post("/api/owner/bookings", headers=owner, json={"vehicle_id": vid, "start_date": _d(50), "end_date": _d(51),
                                                           "source": "telefone", "customer_id": cid, "business_client_id": bc["id"]})
    assert r.status_code == 400 and r.get_json()["field"] == "business_client_id"


def test_cupao_ignorado_sem_cobranca(ctx):
    """Sem cobrança pela plataforma o cliente paga ao Dono: um cupão da RideMatch não pode sair do bolso do Dono."""
    c, vid = ctx["c"], ctx["vid"]
    _sql(c, "DELETE FROM coupons WHERE code='AUDIT50'")
    _sql(c, "INSERT INTO coupons (code, discount_type, discount_value, max_uses) VALUES ('AUDIT50', 'percentagem', 50, 1)")
    prev = _sql(c, "SELECT value FROM app_meta WHERE key='billing_status'")
    from conftest import set_billing
    set_billing(c.app_module, "nao_ativada")
    r = c.post("/api/bookings", headers=ctx["cli"], json={"vehicle_id": vid, "start_date": _d(80), "end_date": _d(82),
                                                         "driver_license_number": "CD123456", "coupon_code": "AUDIT50", "accept_contract": True})
    assert r.status_code == 201, r.get_json()
    bid = r.get_json().get("id") or r.get_json()["booking"]["id"]
    row = _sql(c, "SELECT discount_amount, coupon_code FROM bookings WHERE id=?", (bid,))[0]
    assert row["discount_amount"] == 0 and row["coupon_code"] is None
    _sql(c, "UPDATE bookings SET status='cancelada' WHERE id=?", (bid,))
    _sql(c, "DELETE FROM coupons WHERE code='AUDIT50'")
    set_billing(c.app_module, prev[0]["value"] if prev else "nao_ativada")
