"""Fase F — tarifas: épocas, extras e seguro, idade mínima/anos de carta e política de cancelamento."""
import datetime

import pytest

from services import tariffs


def _d(n):
    return (datetime.date.today() + datetime.timedelta(days=n)).isoformat()


def _sql(c, q, params=()):
    db = c.app_module._raw_connect()
    r = db.execute(q, params).fetchall() if q.lstrip().upper().startswith("SELECT") else db.execute(q, params)
    db.commit()
    db.close()
    return r


def test_regras_puras():
    D = datetime.date
    seasons = [{"id": 1, "name": "Alta", "start_date": "2027-12-20", "end_date": "2027-12-31", "pct": 20, "vehicle_id": None},
               {"id": 2, "name": "Só este carro", "start_date": "2027-12-24", "end_date": "2027-12-25", "pct": 50, "vehicle_id": 7}]
    # 19→23 dez: 19 normal, 20-22 alta (3 dias) = 1000 + 3×1200
    total, note, _ = tariffs.season_total(1000, D(2027, 12, 19), D(2027, 12, 23), seasons, 7)
    assert total == 4600 and "Alta +20% (3 dias)" in note
    # o carro com época própria ganha à da frota
    total, note, _ = tariffs.season_total(1000, D(2027, 12, 24), D(2027, 12, 26), seasons, 7)
    assert total == 3000 and "Só este carro" in note
    total, _n, _ = tariffs.season_total(1000, D(2027, 12, 24), D(2027, 12, 26), seasons, 8)
    assert total == 2400
    extras = [{"id": 1, "kind": "extra", "name": "Cadeira", "price": 300, "charge": "dia", "max_qty": 2, "excess_amount": None},
              {"id": 2, "kind": "seguro", "name": "Todos os riscos", "price": 1500, "charge": "reserva", "max_qty": 1, "excess_amount": 20000}]
    lines = tariffs.choose_extras(extras, [{"id": 1, "qty": 2}], 2, 3)
    assert [x["amount"] for x in lines] == [1800, 1500]
    with pytest.raises(tariffs.TariffError):
        tariffs.choose_extras(extras, [{"id": 1, "qty": 3}], None, 3)
    with pytest.raises(tariffs.TariffError):
        tariffs.choose_extras(extras, [], 1, 3)          # um extra não é um seguro
    assert tariffs.recompute_lines(lines, 5)[0]["amount"] == 3000 and tariffs.recompute_lines(lines, 5)[1]["amount"] == 1500
    pol = {"min_age": 25, "min_license_years": 2}
    assert tariffs.check_driver(pol, None, None, D(2027, 1, 1))[1] == "birth_date"
    assert tariffs.check_driver(pol, D(2003, 6, 1), D(2020, 1, 1), D(2027, 1, 1))[1] == "birth_date"     # 23 anos
    assert tariffs.check_driver(pol, D(1990, 6, 1), D(2026, 1, 1), D(2027, 1, 1))[1] == "license_issued_at"
    assert tariffs.check_driver(pol, D(1990, 6, 1), D(2020, 1, 1), D(2027, 1, 1)) is None
    cp = {"cancel_free_hours": 48, "cancel_fee_pct": 50}
    start = datetime.datetime(2027, 1, 10, 9, 0)
    assert tariffs.cancellation_fee(cp, start, start - datetime.timedelta(hours=72), 6000)[0] == 0
    assert tariffs.cancellation_fee(cp, start, start - datetime.timedelta(hours=10), 6000)[0] == 3000
    assert tariffs.cancellation_fee(None, start, start, 6000)[0] == 0
    for bad, field in [({"name": "X", "start_date": "2027-01-01", "end_date": "2027-01-02", "pct": 10}, "name"),
                       ({"name": "Alta", "start_date": "2027-01-05", "end_date": "2027-01-02", "pct": 10}, "end_date"),
                       ({"name": "Alta", "start_date": "2027-01-01", "end_date": "2027-01-02", "pct": 0}, "pct"),
                       ({"name": "Alta", "start_date": "2027-01-01", "end_date": "2027-01-02", "pct": 500}, "pct")]:
        with pytest.raises(tariffs.TariffError) as e:
            tariffs.clean_season(bad)
        assert e.value.field == field
    with pytest.raises(tariffs.TariffError) as e:
        tariffs.clean_policy({"cancel_free_hours": 48})
    assert e.value.field == "cancel_fee_pct"
    assert tariffs.clean_policy({"min_age": "", "cancel_free_hours": 0})["min_age"] is None


@pytest.fixture(scope="module")
def ctx(client):
    from conftest import login, set_billing
    c = client
    prev = _sql(c, "SELECT value FROM app_meta WHERE key='billing_status'")
    set_billing(c.app_module, "nao_ativada")
    owner = login(c, "operador@ridematch.co.mz", "operador123", "operador")
    r = c.post("/api/auth/register", json={
        "name": "Paulo Tembe", "email": "paulo@frotanorte.co.mz", "password": "segredo123", "role": "operador",
        "phone": "+258 84 777 0505", "city": "Nampula", "owner_type": "company",
        "company": {"legal_name": "Frota Norte, Lda", "nuit": "400123888", "representative_name": "Paulo Tembe",
                    "representative_contact": "+258 84 777 0505", "province": "Nampula"}})
    assert r.status_code == 201, r.get_json()
    other = {"Authorization": "Bearer " + r.get_json()["token"]}
    cli = login(c, "cliente@ridematch.co.mz", "cliente123", "cliente")
    cid = _sql(c, "SELECT id FROM users WHERE email='cliente@ridematch.co.mz'")[0]["id"]
    oid = _sql(c, "SELECT id FROM users WHERE email='operador@ridematch.co.mz'")[0]["id"]
    _sql(c, "INSERT INTO vehicles (owner_id, name, marca, category, plate, price_per_day, location, approval_status, status, with_driver) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)", (oid, "Prado", "Toyota", "suv", "AFF-303-MP", 5000, "Maputo", "approved", "disponivel", 0))
    vid = _sql(c, "SELECT id FROM vehicles WHERE plate='AFF-303-MP'")[0]["id"]
    _sql(c, "INSERT INTO vehicle_photos (vehicle_id, url) VALUES (?, ?)", (vid, "/uploads/vehicles/teste3.jpg"))
    old = _sql(c, "SELECT birth_date, license_issued_at FROM users WHERE id=?", (cid,))[0]
    yield {"c": c, "owner": owner, "other": other, "cli": cli, "cid": cid, "oid": oid, "vid": vid}
    _sql(c, "UPDATE bookings SET status='cancelada' WHERE vehicle_id=?", (vid,))
    _sql(c, "UPDATE rate_seasons SET active=0 WHERE owner_id=?", (oid,))
    _sql(c, "UPDATE rental_extras SET active=0 WHERE owner_id=?", (oid,))
    _sql(c, "UPDATE rental_policies SET min_age=NULL, min_license_years=NULL, cancel_free_hours=0, cancel_fee_pct=0 WHERE owner_id=?", (oid,))
    _sql(c, "UPDATE users SET birth_date=?, license_issued_at=? WHERE id=?", (old["birth_date"], old["license_issued_at"], cid))
    set_billing(c.app_module, prev[0]["value"] if prev else "nao_ativada")


def test_configurar_tarifas_e_privacidade(ctx):
    c, owner, other, vid = ctx["c"], ctx["owner"], ctx["other"], ctx["vid"]
    r = c.post("/api/owner/seasons", headers=owner, json={"name": "Época alta", "start_date": _d(40), "end_date": _d(41), "pct": 20})
    assert r.status_code == 201, r.get_json()
    ctx["season"] = r.get_json()["id"]
    assert c.post("/api/owner/seasons", headers=owner, json={"name": "Alta", "start_date": _d(40), "end_date": _d(41),
                                                              "pct": 20, "vehicle_id": 999999}).get_json()["field"] == "vehicle_id"
    r = c.post("/api/owner/extras", headers=owner, json={"kind": "extra", "name": "Cadeira de bebé", "price": 300, "charge": "dia", "max_qty": 2})
    assert r.status_code == 201
    ctx["chair"] = r.get_json()["id"]
    r = c.post("/api/owner/extras", headers=owner, json={"kind": "seguro", "name": "Todos os riscos", "price": 1500,
                                                         "charge": "reserva", "excess_amount": 20000})
    ctx["ins"] = r.get_json()["id"]
    r = c.put("/api/owner/rental-policy", headers=owner, json={"min_age": 25, "min_license_years": 2, "cancel_free_hours": 48,
                                                              "cancel_fee_pct": 50})
    assert r.status_code == 200 and len(r.get_json()["policy_text"]) == 3
    # outra empresa não vê nem mexe
    assert c.put(f"/api/owner/seasons/{ctx['season']}", headers=other, json={"active": False}).status_code == 404
    assert c.put(f"/api/owner/extras/{ctx['chair']}", headers=other, json={"active": False}).status_code == 404
    assert c.get("/api/owner/tariffs", headers=other).get_json()["seasons"] == []
    t = c.get("/api/owner/tariffs", headers=owner).get_json()
    assert any(s["name"] == "Época alta" for s in t["seasons"]) and len([x for x in t["extras"] if x["active"]]) >= 2
    # público: o que o cliente vê antes de reservar
    pub = c.get(f"/api/vehicles/{vid}/terms").get_json()
    assert [x["name"] for x in pub["extras"]] == ["Cadeira de bebé"] and pub["insurance"][0]["excess_amount"] == 20000
    assert pub["seasons"][0]["pct"] == 20 and pub["policy"]["min_age"] == 25
    q = c.post(f"/api/vehicles/{vid}/quote", json={"start_date": _d(39), "end_date": _d(42),
                                                   "extras": [{"id": ctx["chair"], "qty": 2}], "insurance_id": ctx["ins"]}).get_json()
    # 3 noites: 1×5000 + 2×6000 (época alta) ; cadeira 2×300×3 ; seguro 1500
    assert q["rental"] == 17000 and q["extras_total"] == 3300 and q["total"] == 20300, q


def test_pedido_com_idade_extras_e_contrato(ctx):
    c, cli, vid = ctx["c"], ctx["cli"], ctx["vid"]
    _sql(c, "UPDATE users SET birth_date=NULL, license_issued_at=NULL WHERE id=?", (ctx["cid"],))
    body = {"vehicle_id": vid, "start_date": _d(39), "end_date": _d(42), "driver_license_number": "CD123456",
            "accept_contract": True, "extras": [{"id": ctx["chair"], "qty": 2}], "insurance_id": ctx["ins"]}
    r = c.post("/api/bookings", headers=cli, json=body)
    assert r.status_code == 400 and r.get_json()["field"] == "birth_date"
    young = (datetime.date.today() - datetime.timedelta(days=365 * 22)).isoformat()
    r = c.post("/api/bookings", headers=cli, json={**body, "birth_date": young, "license_issued_at": _d(-365 * 3)})
    assert r.status_code == 400 and r.get_json()["field"] == "birth_date"
    r = c.post("/api/bookings", headers=cli, json={**body, "birth_date": "1990-05-10", "license_issued_at": _d(-200)})
    assert r.status_code == 400 and r.get_json()["field"] == "license_issued_at"
    r = c.post("/api/bookings", headers=cli, json={**body, "birth_date": "1990-05-10", "license_issued_at": "2015-01-01"})
    assert r.status_code == 201, r.get_json()
    d = r.get_json()
    assert d["total_price"] == 17000 and d["extras_amount"] == 3300 and "Época alta" in d["season_note"]
    bid = d["id"]
    rows = _sql(c, "SELECT name, amount, kind FROM booking_extras WHERE booking_id=? ORDER BY kind", (bid,))
    assert [(x["name"], x["amount"]) for x in rows] == [("Cadeira de bebé", 1800), ("Todos os riscos", 1500)]
    # a data de nascimento fica no perfil: o próximo pedido já não a pede
    assert _sql(c, "SELECT birth_date FROM users WHERE id=?", (ctx["cid"],))[0]["birth_date"] == "1990-05-10"
    # contrato e fatura mostram as condições
    owner = ctx["owner"]
    assert c.put(f"/api/bookings/{bid}/decision", headers=owner, json={"decision": "aceite"}).status_code == 200
    txt = c.get(f"/api/bookings/{bid}/contract", headers=cli).get_json()["text"]
    assert "CONDIÇÕES DA FROTA" in txt and "Todos os riscos" in txt and "franquia" in txt and "25 anos" in txt
    lines = c.get(f"/api/bookings/{bid}/invoice-draft", headers=owner).get_json()["lines"]
    assert any("Cadeira de bebé" in x["description"] for x in lines) and any("Época alta" in x["description"] for x in lines)
    assert round(sum(x["qty"] * x["unit_price"] for x in lines), 2) == 20300
    ctx["bid"] = bid


def test_cancelamento_com_taxa(ctx):
    c, cli, owner, vid = ctx["c"], ctx["cli"], ctx["owner"], ctx["vid"]
    # longe do levantamento: grátis
    assert c.get(f"/api/bookings/{ctx['bid']}/cancel-preview", headers=cli).get_json()["fee"] == 0
    # amanhã (menos de 48 h): paga 50 % do aluguer
    r = c.post("/api/bookings", headers=cli, json={"vehicle_id": vid, "start_date": _d(1), "end_date": _d(3),
                                                    "driver_license_number": "CD123456", "accept_contract": True})
    assert r.status_code == 201, r.get_json()
    bid = r.get_json()["id"]
    pend = c.get(f"/api/bookings/{bid}/cancel-preview", headers=cli).get_json()
    assert pend["fee"] == 0                      # ainda é só um pedido: cancelar não custa nada
    assert c.put(f"/api/bookings/{bid}/decision", headers=owner, json={"decision": "aceite"}).status_code == 200
    pv = c.get(f"/api/bookings/{bid}/cancel-preview", headers=cli).get_json()
    assert pv["fee"] == 5000 and any("48 h" in t for t in pv["policy_text"])
    r = c.put(f"/api/bookings/{bid}/cancel", headers=cli, json={"reason": "mudança de planos"})
    assert r.status_code == 200 and r.get_json()["cancellation_fee"] == 5000
    assert _sql(c, "SELECT cancellation_fee FROM bookings WHERE id=?", (bid,))[0]["cancellation_fee"] == 5000
    # outra pessoa não vê a pré-visualização
    assert c.get(f"/api/bookings/{bid}/cancel-preview", headers=owner).status_code == 403


def test_balcao_aplica_epocas_e_extras(ctx):
    c, owner, vid = ctx["c"], ctx["owner"], ctx["vid"]
    _sql(c, "UPDATE bookings SET status='cancelada' WHERE id=?", (ctx["bid"],))     # liberta as datas do teste anterior
    r = c.post("/api/owner/bookings", headers=owner, json={
        "vehicle_id": vid, "start_date": _d(40), "end_date": _d(42), "source": "balcao",
        "customer": {"name": "Dércio Balcão", "phone": "+258 84 555 6677"}, "extras": [{"id": ctx["chair"], "qty": 1}]})
    assert r.status_code == 201, r.get_json()
    d = r.get_json()
    assert d["total_price"] == 12000 and d["extras_amount"] == 600     # 2 noites em época alta (2×6000) ; cadeira 300×2
    # preço escrito à mão pela equipa vale tal e qual
    r = c.post("/api/owner/bookings", headers=owner, json={
        "vehicle_id": vid, "start_date": _d(50), "end_date": _d(52), "source": "telefone", "price_per_day": 4500,
        "customer": {"name": "Dércio Balcão", "phone": "+258 84 555 6677"}})
    assert r.get_json()["total_price"] == 9000
    # época desligada deixa de contar
    assert c.put(f"/api/owner/seasons/{ctx['season']}", headers=owner, json={"active": False}).status_code == 200
    q = c.post(f"/api/vehicles/{vid}/quote", json={"start_date": _d(60), "end_date": _d(62)}).get_json()
    assert q["rental"] == 10000 and not q["season_note"]
    q = c.post(f"/api/vehicles/{vid}/quote", json={"start_date": _d(40), "end_date": _d(42)}).get_json()
    assert q["rental"] == 10000 and not q["season_note"]
