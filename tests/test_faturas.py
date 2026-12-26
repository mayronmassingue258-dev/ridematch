"""Fase C — faturas: o Dono fatura ao cliente com os seus dados de pagamento; a RideMatch fatura a mensalidade às
empresas e passa recibos dos carregamentos. Números seguidos, sem duplicados, e nenhuma empresa/cliente vê faturas de
outros. Precisa de TEST_DATABASE_URL."""
import datetime

import pytest

from services import invoices as inv

YEAR = (datetime.datetime.utcnow() + datetime.timedelta(hours=2)).year


def test_regras_puras():
    lines = inv.clean_lines([{"description": "Aluguer", "qty": 2, "unit_price": 5800}])
    assert inv.totals(lines, "sem", 16) == {"subtotal": 11600, "vat_rate": 0.0, "vat_amount": 0.0, "total": 11600}
    assert inv.totals(lines, "acrescer", 16) == {"subtotal": 11600, "vat_rate": 16, "vat_amount": 1856.0, "total": 13456.0}
    t = inv.totals(lines, "incluido", 16)
    assert t["total"] == 11600 and t["vat_amount"] == 1600.0 and t["subtotal"] == 10000.0
    for bad in ([], [{"description": "", "qty": 1, "unit_price": 1}], [{"description": "Linha", "qty": 0, "unit_price": 1}]):
        with pytest.raises(inv.InvoiceError):
            inv.clean_lines(bad)
    b = {"start_date": "2027-03-01", "end_date": "2027-03-04", "total_price": 9000, "discount_amount": 500,
         "coupon_code": "BEMVINDO", "driver_fee_amount": 3000, "delivery_fee": 400}
    ls = inv.booking_lines(b, "Hilux (AAB-202-MP)", [{"label": "Combustível em falta", "amount": 1200}, {"label": "Nada", "amount": 0}])
    assert [round(x["qty"] * x["unit_price"], 2) for x in ls] == [9000, -500, 3000, 400, 1200]
    assert "3 dias" not in ls[0]["description"] and ls[0]["qty"] == 3 and "(cupão BEMVINDO)" in ls[1]["description"]
    with pytest.raises(inv.InvoiceError):
        inv.clean_profile({"payment": {"mpesa_number": "abc"}})
    assert inv.clean_period("2027-02") == "2027-02" and inv.period_label("2027-02") == "fevereiro de 2027"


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
    from conftest import login, set_billing
    c = client
    set_billing(c.app_module, "ativa")
    owner = login(c, "operador@ridematch.co.mz", "operador123", "operador")
    cli = login(c, "cliente@ridematch.co.mz", "cliente123", "cliente")
    r = c.post("/api/auth/register", json={"name": "Outra Cliente", "email": "outra.fatura@exemplo.co.mz",
                                           "password": "segredo123", "role": "cliente", "phone": "+258 84 555 0177",
                                           "license_number": "CD765177"})
    assert r.status_code == 201, r.get_json()
    cli2 = {"Authorization": "Bearer " + r.get_json()["token"]}
    r = c.post("/api/auth/register", json={
        "name": "Celso Mabjaia", "email": "celso@frotanorte.co.mz", "password": "segredo123", "role": "operador",
        "phone": "+258 84 777 0201", "city": "Maputo", "owner_type": "company",
        "company": {"legal_name": "Frota Norte, Lda", "nuit": "400123999", "representative_name": "Celso Mabjaia",
                    "representative_contact": "+258 84 777 0201", "province": "Maputo Cidade"}})
    assert r.status_code == 201, r.get_json()
    company = {"Authorization": "Bearer " + r.get_json()["token"]}
    v = {x["plate"]: x for x in c.get("/api/vehicles", headers=owner).get_json()}
    yield {"c": c, "owner": owner, "cli": cli, "cli2": cli2, "company": company, "company_id": r.get_json()["user"]["id"],
           "admin": login(c, "admin@ridematch.co.mz", "admin123", "admin"), "v": v, "set_billing": lambda s: set_billing(c.app_module, s)}
    set_billing(c.app_module, "ativa")
    c.put("/api/admin/credit/settings", headers=login(c, "admin@ridematch.co.mz", "admin123", "admin"), json={"enabled": False})
    _sql(c, "UPDATE plans SET price_tiers=? WHERE code='profissional'",
         ('[{"up_to": 5, "price": null}, {"up_to": 20, "price": null}, {"up_to": null, "price": null}]',))
    c.app_module._rate_limit_buckets.clear()     # estes testes fazem muitos pedidos: não gastar o limite dos seguintes


def test_dados_de_pagamento_do_dono(ctx):
    c = ctx["c"]
    assert c.get("/api/owner/billing-profile", headers=ctx["cli"]).status_code == 403
    r = c.put("/api/owner/billing-profile", headers=ctx["owner"], json={"payment": {"mpesa_number": "não é número"}})
    assert r.status_code == 400 and r.get_json()["field"] == "mpesa_number"
    assert c.put("/api/owner/billing-profile", headers=ctx["owner"], json={"vat_mode": "x"}).status_code == 400
    r = c.put("/api/owner/billing-profile", headers=ctx["owner"], json={
        "payment": {"mpesa_number": "84 123 4567", "mpesa_name": "Mário Operador", "bank_name": "BCI", "bank_nib": "000800001234567890123"},
        "vat_mode": "sem", "due_days": 7, "note": "Obrigado pela preferência."})
    assert r.status_code == 200 and r.get_json()["has_payment"]
    me = c.get("/api/owner/billing-profile", headers=ctx["owner"]).get_json()
    assert me["profile"]["payment"]["mpesa_number"] == "84 123 4567" and me["profile"]["due_days"] == 7
    assert me["issuer"]["name"]


def _manual_booking(ctx, plate, start, days, name):
    r = ctx["c"].post("/api/owner/bookings", headers=ctx["owner"], json={
        "vehicle_id": ctx["v"][plate]["id"], "start_date": _d(start), "end_date": _d(start + days), "source": "balcao",
        "customer": {"name": name, "phone": "+258 84 555 0" + str(300 + start)[-3:]}})
    assert r.status_code == 201, r.get_json()
    return r.get_json()["id"]


def test_emitir_fatura_de_uma_reserva(ctx):
    c = ctx["c"]
    bid = _manual_booking(ctx, "AAB-404-MP", 900, 3, "Lurdes Fatura")
    d = c.get(f"/api/bookings/{bid}/invoice-draft", headers=ctx["owner"]).get_json()
    assert d["allowed"] and d["existing"] is None and d["customer"]["name"] == "Lurdes Fatura" and d["has_payment"]
    assert round(sum(x["qty"] * x["unit_price"] for x in d["lines"]), 2) == 3 * ctx["v"]["AAB-404-MP"]["price_per_day"]
    body = {"customer": {"name": "Lurdes Fatura", "nuit": "123456789", "address": "Av. Julius Nyerere, Maputo"},
            "lines": d["lines"] + [{"description": "Cadeira de bebé", "qty": 3, "unit_price": 150}]}
    assert c.post(f"/api/bookings/{bid}/invoice", headers=ctx["owner"], json={**body, "customer": {"name": "Lurdes", "nuit": "12"}}).status_code == 400
    assert c.post(f"/api/bookings/{bid}/invoice", headers=ctx["cli"], json=body).status_code == 403
    r = c.post(f"/api/bookings/{bid}/invoice", headers=ctx["owner"], json=body)
    assert r.status_code == 201, r.get_json()
    first = r.get_json()
    assert first["number"] == f"FT {YEAR}/0001" and first["total"] == 3 * ctx["v"]["AAB-404-MP"]["price_per_day"] + 450
    # uma fatura válida por reserva
    assert c.post(f"/api/bookings/{bid}/invoice", headers=ctx["owner"], json=body).status_code == 409
    # números seguidos
    bid2 = _manual_booking(ctx, "AAB-404-MP", 910, 1, "Pedro Fatura")
    d2 = c.get(f"/api/bookings/{bid2}/invoice-draft", headers=ctx["owner"]).get_json()
    r2 = c.post(f"/api/bookings/{bid2}/invoice", headers=ctx["owner"], json={"customer": d2["customer"], "lines": d2["lines"]})
    assert r2.get_json()["number"] == f"FT {YEAR}/0002"
    lst = c.get("/api/owner/invoices", headers=ctx["owner"]).get_json()
    assert lst["open_count"] == 2 and {x["number"] for x in lst["invoices"]} >= {first["number"], r2.get_json()["number"]}
    one = next(x for x in lst["invoices"] if x["id"] == first["id"])
    assert one["payment"]["mpesa_number"] == "84 123 4567" and one["customer_nuit"] == "123456789" and one["due_date"]
    row = next(x for x in c.get("/api/bookings", headers=ctx["owner"]).get_json() if x["id"] == bid)
    assert row["invoice_number"] == first["number"] and row["invoice_status"] == "emitida"
    pdf = c.get(f"/api/invoices/{first['id']}/pdf", headers=ctx["owner"])
    assert pdf.status_code == 200 and pdf.data[:4] == b"%PDF"
    ctx["inv1"], ctx["inv2"], ctx["bid1"] = first["id"], r2.get_json()["id"], bid
    # a fatura é uma fotografia: mudar os dados de pagamento depois não altera faturas emitidas
    c.put("/api/owner/billing-profile", headers=ctx["owner"], json={"payment": {"mpesa_number": "85 999 0000"}})
    again = next(x for x in c.get("/api/owner/invoices", headers=ctx["owner"]).get_json()["invoices"] if x["id"] == first["id"])
    assert again["payment"]["mpesa_number"] == "84 123 4567"


def test_ninguem_ve_faturas_de_outros(ctx):
    c = ctx["c"]
    iid = ctx["inv1"]
    assert c.get(f"/api/invoices/{iid}/pdf", headers=ctx["company"]).status_code == 403
    assert c.get(f"/api/invoices/{iid}/pdf", headers=ctx["cli2"]).status_code == 403
    assert c.post(f"/api/invoices/{iid}/pay", headers=ctx["company"], json={"method": "mpesa"}).status_code == 403
    assert c.post(f"/api/invoices/{iid}/cancel", headers=ctx["company"], json={"reason": "teste"}).status_code == 403
    assert c.post(f"/api/invoices/{iid}/pay", headers=ctx["admin"], json={"method": "mpesa"}).status_code == 403
    assert ctx["inv1"] not in [x["id"] for x in c.get("/api/owner/invoices", headers=ctx["company"]).get_json()["invoices"]]
    assert c.get(f"/api/bookings/{ctx['bid1']}/invoice-draft", headers=ctx["company"]).status_code == 403
    assert c.post(f"/api/bookings/{ctx['bid1']}/invoice", headers=ctx["company"], json={}).status_code == 403
    assert c.get("/api/my/invoices", headers=ctx["cli2"]).get_json()["invoices"] == []


def test_pagar_e_anular(ctx):
    c = ctx["c"]
    assert c.post(f"/api/invoices/{ctx['inv1']}/pay", headers=ctx["owner"], json={"method": "bitcoin"}).status_code == 400
    r = c.post(f"/api/invoices/{ctx['inv1']}/pay", headers=ctx["owner"], json={"method": "mpesa", "reference": "8A7B6C"})
    assert r.status_code == 200 and r.get_json()["status"] == "paga"
    assert c.post(f"/api/invoices/{ctx['inv1']}/pay", headers=ctx["owner"], json={"method": "mpesa"}).status_code == 409
    assert c.post(f"/api/invoices/{ctx['inv1']}/cancel", headers=ctx["owner"], json={"reason": "erro"}).status_code == 409
    assert c.post(f"/api/invoices/{ctx['inv2']}/cancel", headers=ctx["owner"], json={"reason": ""}).status_code == 400
    assert c.post(f"/api/invoices/{ctx['inv2']}/cancel", headers=ctx["owner"], json={"reason": "Valor errado"}).get_json()["status"] == "anulada"
    pdf = c.get(f"/api/invoices/{ctx['inv2']}/pdf", headers=ctx["owner"])
    assert pdf.status_code == 200
    # depois de anulada pode emitir-se outra para a mesma reserva, com o número seguinte
    bid2 = _sql(c, "SELECT booking_id FROM invoices WHERE id=?", (ctx["inv2"],))[0]["booking_id"]
    d = c.get(f"/api/bookings/{bid2}/invoice-draft", headers=ctx["owner"]).get_json()
    r = c.post(f"/api/bookings/{bid2}/invoice", headers=ctx["owner"], json={"customer": d["customer"], "lines": d["lines"]})
    assert r.status_code == 201 and r.get_json()["number"] == f"FT {YEAR}/0003"


def test_cliente_pede_e_recebe_a_fatura(ctx):
    c = ctx["c"]
    vid = ctx["v"]["AAB-303-MP"]["id"]
    r = c.post("/api/bookings", headers=ctx["cli"], json={"vehicle_id": vid, "start_date": _d(920), "end_date": _d(922),
                                                          "with_driver": 1, "accept_contract": True})
    assert r.status_code == 201, r.get_json()
    bid = r.get_json()["id"]
    _sql(c, "UPDATE bookings SET status='pendente' WHERE id=?", (bid,))
    assert c.post(f"/api/bookings/{bid}/invoice-request", headers=ctx["cli"], json={}).status_code == 409   # ainda pendente
    _sql(c, "UPDATE bookings SET status='confirmada' WHERE id=?", (bid,))
    assert c.post(f"/api/bookings/{bid}/invoice-request", headers=ctx["cli2"], json={}).status_code == 403
    assert c.post(f"/api/bookings/{bid}/invoice-request", headers=ctx["cli"], json={"nuit": "12"}).status_code == 400
    r = c.post(f"/api/bookings/{bid}/invoice-request", headers=ctx["cli"],
               json={"name": "Empresa do Cliente, Lda", "nuit": "400555111", "address": "Rua da Sé, 10"})
    assert r.status_code == 200
    lst = c.get("/api/owner/invoices", headers=ctx["owner"]).get_json()
    assert any(x["id"] == bid for x in lst["requested"])
    d = c.get(f"/api/bookings/{bid}/invoice-draft", headers=ctx["owner"]).get_json()
    assert d["requested"] and d["customer"]["name"] == "Empresa do Cliente, Lda" and d["customer"]["nuit"] == "400555111"
    r = c.post(f"/api/bookings/{bid}/invoice", headers=ctx["owner"], json={"customer": d["customer"], "lines": d["lines"]})
    assert r.status_code == 201
    iid = r.get_json()["id"]
    mine = c.get("/api/my/invoices", headers=ctx["cli"]).get_json()["invoices"]
    assert [x["id"] for x in mine if x["booking_id"] == bid] == [iid]
    assert next(x for x in c.get("/api/bookings", headers=ctx["cli"]).get_json() if x["id"] == bid)["invoice_id"] == iid
    assert c.get(f"/api/invoices/{iid}/pdf", headers=ctx["cli"]).data[:4] == b"%PDF"
    assert c.post(f"/api/bookings/{bid}/invoice-request", headers=ctx["cli"], json={}).status_code == 409
    assert c.post(f"/api/invoices/{iid}/pay", headers=ctx["cli"], json={"method": "mpesa"}).status_code == 403
    assert not any(x["id"] == bid for x in c.get("/api/owner/invoices", headers=ctx["owner"]).get_json()["requested"])


def test_recibo_do_carregamento_de_saldo(ctx):
    c = ctx["c"]
    assert c.put("/api/admin/credit/settings", headers=ctx["admin"], json={"enabled": True}).status_code == 200
    tid = c.post("/api/owner/credit/topups", headers=ctx["company"], json={"amount": 2500, "method": "emola",
                                                                           "reference": "EM55FAT"}).get_json()["id"]
    assert c.put(f"/api/admin/credit/topups/{tid}", headers=ctx["admin"], json={"decision": "confirmar"}).status_code == 200
    rm = c.get("/api/owner/ridematch-invoices", headers=ctx["company"]).get_json()["invoices"]
    rec = next(x for x in rm if x["kind"] == "carregamento")
    assert rec["number"].startswith(f"RC {YEAR}/") and rec["status"] == "paga" and rec["total"] == 2500 and rec["title"] == "Recibo"
    assert c.get(f"/api/invoices/{rec['id']}/pdf", headers=ctx["company"]).data[:4] == b"%PDF"
    assert c.get(f"/api/invoices/{rec['id']}/pdf", headers=ctx["owner"]).status_code == 403
    assert c.post(f"/api/invoices/{rec['id']}/cancel", headers=ctx["admin"], json={"reason": "teste"}).status_code == 409
    assert c.get("/api/owner/ridematch-invoices", headers=ctx["owner"]).get_json()["invoices"] == [] or \
        all(x["customer_id"] != ctx["company_id"] for x in c.get("/api/owner/ridematch-invoices", headers=ctx["owner"]).get_json()["invoices"])


def test_mensalidade_das_empresas(ctx):
    c = ctx["c"]
    period = (datetime.date.today().replace(day=1)).strftime("%Y-%m")
    _sql(c, "UPDATE plans SET price_tiers=? WHERE code='profissional'",
         ('[{"up_to": 5, "price": 2500}, {"up_to": 20, "price": 6000}, {"up_to": null, "price": 12000}]',))
    ctx["set_billing"]("nao_ativada")
    r = c.post("/api/admin/plan-invoices", headers=ctx["admin"], json={"period": period, "owner_ids": [ctx["company_id"]]})
    assert r.status_code == 409
    ctx["set_billing"]("ativa")
    assert c.post("/api/admin/plan-invoices", headers=ctx["company"], json={"period": period, "owner_ids": [ctx["company_id"]]}).status_code == 403
    adm = c.get(f"/api/admin/invoices?period={period}", headers=ctx["admin"]).get_json()
    cand = next(x for x in adm["candidates"] if x["owner_id"] == ctx["company_id"])
    assert cand["price"] == 2500 and cand["invoice"] is None
    r = c.post("/api/admin/plan-invoices", headers=ctx["admin"], json={"period": period, "owner_ids": [ctx["company_id"]]})
    assert r.status_code == 200 and len(r.get_json()["issued"]) == 1
    again = c.post("/api/admin/plan-invoices", headers=ctx["admin"], json={"period": period, "owner_ids": [ctx["company_id"]]})
    assert again.get_json()["issued"] == [] and "já faturado" in again.get_json()["skipped"][0]
    rm = c.get("/api/owner/ridematch-invoices", headers=ctx["company"]).get_json()
    fat = next(x for x in rm["invoices"] if x["kind"] == "mensalidade")
    assert fat["total"] == 2500 and fat["status"] == "emitida" and fat["period"] == period
    iid = fat["id"]
    # a empresa não confirma o próprio pagamento; avisa com a referência e o Admin confirma
    assert c.post(f"/api/invoices/{iid}/pay", headers=ctx["company"], json={"method": "mpesa"}).status_code == 403
    assert c.post(f"/api/invoices/{iid}/declare", headers=ctx["owner"], json={"method": "mpesa", "reference": "ABCD1234"}).status_code == 403
    assert c.post(f"/api/invoices/{iid}/declare", headers=ctx["company"], json={"method": "mpesa", "reference": "x"}).status_code == 400
    r = c.post(f"/api/invoices/{iid}/declare", headers=ctx["company"], json={"method": "mpesa", "reference": "mp 77 ab"})
    assert r.status_code == 200 and r.get_json()["status"] == "pagamento_declarado"
    top = c.get("/api/admin/invoices", headers=ctx["admin"]).get_json()["invoices"][0]
    assert top["id"] == iid and top["declared_reference"] == "MP77AB"
    r = c.post(f"/api/invoices/{iid}/pay", headers=ctx["admin"], json={})
    assert r.status_code == 200 and r.get_json()["status"] == "paga"
    paid = _sql(c, "SELECT paid_method, paid_reference FROM invoices WHERE id=?", (iid,))[0]
    assert paid["paid_method"] == "mpesa" and paid["paid_reference"] == "MP77AB"
