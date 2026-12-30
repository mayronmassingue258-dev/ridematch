"""Fase G — finanças: multas ligadas ao contrato, faltas com taxa, valores por receber e vendas por canal."""
import datetime

import pytest

from services import finance as fin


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
    today = D(2027, 3, 10)
    with pytest.raises(fin.FinanceError) as e:
        fin.check_fine("transito", "2027-03-01", "2027-03-03", "2027-03-06", today)
    assert e.value.field == "occurred_at" and "fora do aluguer" in str(e.value)
    with pytest.raises(fin.FinanceError) as e:
        fin.check_fine("portagem", None, "2027-03-03", "2027-03-06", today)
    assert e.value.field == "occurred_at"
    # o dia da devolução ainda conta; o prazo por defeito é de 15 dias
    assert fin.check_fine("transito", "2027-03-06", "2027-03-03", "2027-03-06", today) == ("transito", "2027-03-06", "2027-03-25")
    # limpeza/combustível são da devolução: não precisam de data
    assert fin.check_fine("limpeza", None, "2027-03-03", "2027-03-06", today)[1] is None
    with pytest.raises(fin.FinanceError):
        fin.check_fine("nada", None, "2027-03-03", "2027-03-06", today)
    with pytest.raises(fin.FinanceError) as e:
        fin.check_fine("limpeza", None, "2027-03-03", "2027-03-06", today, due_date="2027-03-01")
    assert e.value.field == "due_date"
    assert fin.no_show_fee({"no_show_fee_pct": 30}, 10000) == 3000 and fin.no_show_fee(None, 10000) == 0
    rows, tot = fin.channel_report([
        {"source": None, "status": "concluida", "start_date": "2027-03-01", "end_date": "2027-03-03", "total_price": 6000},
        {"source": "whatsapp", "status": "confirmada", "start_date": "2027-03-01", "end_date": "2027-03-02", "total_price": 3000,
         "extras_amount": 500, "discount_amount": 500},
        {"source": "whatsapp", "status": "no_show", "start_date": "2027-03-04", "end_date": "2027-03-05", "total_price": 3000,
         "cancellation_fee": 900, "fee_status": "pendente"},
        {"source": "estranho", "status": "cancelada", "start_date": "2027-03-04", "end_date": "2027-03-05", "total_price": 1}])
    by = {r["channel"]: r for r in rows}
    assert by["online"]["value"] == 6000 and by["online"]["days"] == 2 and by["online"]["share"] == pytest.approx(66.7)
    assert by["whatsapp"]["value"] == 3000 and by["whatsapp"]["no_shows"] == 1 and by["whatsapp"]["fees"] == 900
    assert by["whatsapp"]["loss_rate"] == 50 and by["outro"]["cancelled"] == 1
    assert tot["value"] == 9000 and tot["ridematch_value"] == 6000 and tot["bookings"] == 2


@pytest.fixture(scope="module")
def ctx(client):
    from conftest import login, set_billing
    c = client
    prev = _sql(c, "SELECT value FROM app_meta WHERE key='billing_status'")
    set_billing(c.app_module, "nao_ativada")
    owner = login(c, "operador@ridematch.co.mz", "operador123", "operador")
    r = c.post("/api/auth/register", json={
        "name": "Rita Mabunda", "email": "rita@frotasul.co.mz", "password": "segredo123", "role": "operador",
        "phone": "+258 84 777 0606", "city": "Inhambane", "owner_type": "company",
        "company": {"legal_name": "Frota Sul, Lda", "nuit": "400123999", "representative_name": "Rita Mabunda",
                    "representative_contact": "+258 84 777 0606", "province": "Inhambane"}})
    assert r.status_code == 201, r.get_json()
    other = {"Authorization": "Bearer " + r.get_json()["token"]}
    cli = login(c, "cliente@ridematch.co.mz", "cliente123", "cliente")
    cid = _sql(c, "SELECT id FROM users WHERE email='cliente@ridematch.co.mz'")[0]["id"]
    oid = _sql(c, "SELECT id FROM users WHERE email='operador@ridematch.co.mz'")[0]["id"]
    _sql(c, "INSERT INTO vehicles (owner_id, name, marca, category, plate, price_per_day, location, approval_status, status, with_driver) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)", (oid, "Fortuner", "Toyota", "suv", "AGG-404-MP", 5000, "Maputo", "approved", "disponivel", 0))
    vid = _sql(c, "SELECT id FROM vehicles WHERE plate='AGG-404-MP'")[0]["id"]

    def booking(start, end, status, source="online", total=10000, deposit=2000):
        _sql(c, "INSERT INTO bookings (user_id, vehicle_id, start_date, end_date, total_price, status, with_driver, source, "
                "owner_decision, deposit_amount) VALUES (?,?,?,?,?,?,?,?,?,?)",
             (cid, vid, start, end, total, status, 0, source, "aceite", deposit))
        return _sql(c, "SELECT max(id) AS id FROM bookings WHERE vehicle_id=?", (vid,))[0]["id"]

    yield {"c": c, "owner": owner, "other": other, "cli": cli, "cid": cid, "oid": oid, "vid": vid, "booking": booking}
    _sql(c, "UPDATE bookings SET status='cancelada' WHERE vehicle_id=? AND status IN ('pendente','confirmada','em_curso')", (vid,))
    _sql(c, "UPDATE rental_policies SET no_show_fee_pct=0 WHERE owner_id=?", (oid,))
    set_billing(c.app_module, prev[0]["value"] if prev else "nao_ativada")


def test_multa_ligada_ao_contrato(ctx):
    c, owner, other, cli = ctx["c"], ctx["owner"], ctx["other"], ctx["cli"]
    bid = ctx["booking"](_d(-10), _d(-7), "concluida")
    body = {"booking_id": bid, "kind": "transito", "reason": "Excesso de velocidade na EN1", "amount": 2500,
            "location": "EN1, Marracuene", "reference": "AUTO 4471"}
    r = c.post("/api/fines", headers=owner, json={**body, "occurred_at": _d(-20)})
    assert r.status_code == 400 and r.get_json()["field"] == "occurred_at"
    assert c.post("/api/fines", headers=owner, json=body).get_json()["field"] == "occurred_at"
    assert c.post("/api/fines", headers=other, json={**body, "occurred_at": _d(-8)}).status_code == 403
    r = c.post("/api/fines", headers=owner, json={**body, "occurred_at": _d(-8)})
    assert r.status_code == 201, r.get_json()
    fid = r.get_json()["id"]
    mine = next(f for f in c.get("/api/fines", headers=cli).get_json() if f["id"] == fid)
    assert mine["contract_number"] == f"RM-{bid:06d}" and mine["kind_label"] == "Infração de trânsito"
    assert mine["due_date"] == _d(15) and mine["booking_start"] == _d(-10) and not mine["overdue"]
    # contestar exige motivo; o Dono responde ou anula
    r = c.put(f"/api/fines/{fid}/status", headers=cli, json={"status": "contestada"})
    assert r.status_code == 400 and r.get_json()["field"] == "reason"
    assert c.put(f"/api/fines/{fid}/status", headers=cli,
                 json={"status": "contestada", "reason": "Nesse dia o carro ficou parado no hotel."}).status_code == 200
    assert c.post(f"/api/fines/{fid}/settle", headers=other, json={"action": "anulada", "note": "Sem razão"}).status_code == 404
    assert c.post(f"/api/fines/{fid}/settle", headers=owner, json={"action": "manter"}).get_json()["field"] == "note"
    assert c.post(f"/api/fines/{fid}/settle", headers=owner,
                  json={"action": "manter", "note": "Auto 4471 da PRM com fotografia, às 14h20."}).status_code == 200
    f = next(x for x in c.get("/api/fines", headers=cli).get_json() if x["id"] == fid)
    assert f["status"] == "pendente" and "4471" in f["resolution_note"] and f["contest_reason"].startswith("Nesse dia")
    # caução (MT 2000) não chega para MT 2500
    r = c.post(f"/api/fines/{fid}/settle", headers=owner, json={"action": "paga", "method": "caucao"})
    assert r.status_code == 400 and r.get_json()["field"] == "method"
    assert c.post(f"/api/fines/{fid}/settle", headers=owner, json={"action": "paga", "method": "mpesa"}).status_code == 200
    f = next(x for x in c.get("/api/fines", headers=owner).get_json() if x["id"] == fid)
    assert f["status"] == "paga" and f["paid_method_label"] == "M-Pesa"
    assert c.post(f"/api/fines/{fid}/settle", headers=owner, json={"action": "anulada", "note": "engano"}).status_code == 409
    # limpeza: sem data; anulada deixa de aparecer ao cliente
    r = c.post("/api/fines", headers=owner, json={"booking_id": bid, "kind": "limpeza", "reason": "Lama nos bancos", "amount": 800})
    f2 = r.get_json()["id"]
    assert c.post(f"/api/fines/{f2}/settle", headers=owner, json={"action": "anulada"}).get_json()["field"] == "note"
    assert c.post(f"/api/fines/{f2}/settle", headers=owner, json={"action": "anulada", "note": "Limpeza incluída"}).status_code == 200
    assert all(x["id"] != f2 for x in c.get("/api/fines", headers=cli).get_json())
    ev = _sql(c, "SELECT kind FROM booking_events WHERE booking_id=?", (bid,))
    assert {"multa", "multa_contestada", "multa_manter", "multa_paga", "multa_anulada"} <= {e["kind"] for e in ev}


def test_falta_com_taxa_e_valores_por_receber(ctx):
    c, owner, other = ctx["c"], ctx["owner"], ctx["other"]
    r = c.put("/api/owner/rental-policy", headers=owner, json={"no_show_fee_pct": 30})
    assert r.status_code == 200 and any("não comparecer" in t for t in r.get_json()["policy_text"])
    bid = ctx["booking"](_d(0), _d(2), "confirmada", source="telefone")
    assert c.get(f"/api/bookings/{bid}/no-show-preview", headers=owner).get_json() == {"fee": 3000, "pct": 30}
    assert c.get(f"/api/bookings/{bid}/no-show-preview", headers=other).status_code in (403, 404)
    r = c.post(f"/api/bookings/{bid}/no-show", headers=owner, json={"note": "Não atendeu o telefone"})
    assert r.status_code == 200 and r.get_json()["fee"] == 3000
    # sem taxa, se a equipa decidir não cobrar
    b2 = ctx["booking"](_d(0), _d(1), "confirmada", source="whatsapp", total=4000)
    assert c.post(f"/api/bookings/{b2}/no-show", headers=owner, json={"charge_fee": False}).get_json()["fee"] == 0
    # valor em falta na devolução
    b3 = ctx["booking"](_d(-5), _d(-3), "concluida", source="balcao", total=8000)
    _sql(c, "UPDATE bookings SET balance_due=1200, balance_status='pendente' WHERE id=?", (b3,))
    fz = c.get("/api/owner/finance", headers=owner, query_string={"from": _d(-30), "to": _d(5)}).get_json()
    rec = fz["receivable"]
    assert any(x["id"] == bid and x["amount"] == 3000 and x["fee_kind"] == "falta" for x in rec["fees"])
    assert all(x["id"] != b2 for x in rec["fees"]) and any(x["id"] == b3 for x in rec["balances"])
    assert any(n["id"] == bid and n["fee"] == 3000 for n in fz["no_shows"])
    # acertos
    assert c.post(f"/api/bookings/{bid}/charges/settle", headers=owner, json={"what": "fee", "action": "paga"}).get_json()["field"] == "method"
    assert c.post(f"/api/bookings/{bid}/charges/settle", headers=other, json={"what": "fee", "action": "perdoada"}).status_code in (403, 404)
    assert c.post(f"/api/bookings/{bid}/charges/settle", headers=owner,
                  json={"what": "fee", "action": "paga", "method": "dinheiro"}).status_code == 200
    assert c.post(f"/api/bookings/{bid}/charges/settle", headers=owner,
                  json={"what": "fee", "action": "paga", "method": "dinheiro"}).status_code == 409
    assert c.post(f"/api/bookings/{b3}/charges/settle", headers=owner, json={"what": "balance", "action": "perdoada"}).status_code == 200
    fz = c.get("/api/owner/finance", headers=owner, query_string={"from": _d(-30), "to": _d(5)}).get_json()
    assert all(x["id"] != bid for x in fz["receivable"]["fees"]) and all(x["id"] != b3 for x in fz["receivable"]["balances"])
    assert fz["totals"]["fees_collected"] >= 3000


def test_vendas_por_canal_e_privacidade(ctx):
    c, owner, other = ctx["c"], ctx["owner"], ctx["other"]
    ctx["booking"](_d(-2), _d(1), "em_curso", source="whatsapp", total=15000)
    fz = c.get("/api/owner/finance", headers=owner, query_string={"from": _d(-30), "to": _d(5)}).get_json()
    by = {r["channel"]: r for r in fz["channels"]}
    assert by["whatsapp"]["bookings"] >= 1 and by["whatsapp"]["value"] >= 15000 and by["whatsapp"]["no_shows"] >= 1
    assert by["telefone"]["no_shows"] >= 1 and by["telefone"]["fees"] >= 3000
    assert fz["totals"]["value"] == pytest.approx(sum(r["value"] for r in fz["channels"]))
    o = c.get("/api/owner/finance", headers=other, query_string={"from": _d(-30), "to": _d(5)}).get_json()
    assert o["channels"] == [] and o["receivable"]["total"] == 0 and o["no_shows"] == []
    r = c.get("/api/owner/reports/channels.csv", headers=owner, query_string={"from": _d(-30), "to": _d(5)})
    assert r.status_code == 200 and "WhatsApp" in r.get_data(as_text=True) and "Total" in r.get_data(as_text=True)
    assert c.get("/api/owner/finance", headers=ctx["cli"]).status_code == 403
    assert c.get("/api/owner/finance", headers=owner, query_string={"from": _d(5), "to": _d(1)}).status_code == 400
