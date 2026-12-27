"""Fase D — frota: estado inativo, planos de manutenção, danos e ficha do veículo. Nenhuma empresa vê ou mexe na frota de
outra. Precisa de TEST_DATABASE_URL."""
import datetime
import io

import pytest

from services import fleet_care as care


def test_regras_puras():
    assert care.add_months("2027-01-31", 1) == datetime.date(2027, 2, 28)
    assert care.add_months("2026-11-15", 3) == datetime.date(2027, 2, 15)
    p = {"every_km": 10000, "every_months": 6, "last_done_at": "2027-01-10", "last_done_km": 50000}
    d = care.plan_due(p, 55000, "2027-03-01")
    assert d["next_date"] == "2027-07-10" and d["next_km"] == 60000 and d["status"] == "em_dia"
    assert care.plan_due(p, 59200, "2027-03-01")["status"] == "proxima"          # faltam 800 km
    assert care.plan_due(p, 55000, "2027-06-20")["status"] == "proxima"          # faltam 20 dias
    assert care.plan_due(p, 61000, "2027-03-01")["status"] == "atrasada"         # passou nos km
    assert care.plan_due(p, 55000, "2027-07-11")["status"] == "atrasada"         # passou na data
    assert care.plan_due({"every_km": 10000, "every_months": None}, 1000)["status"] == "sem_registo"
    assert care.plan_rule_label(p) == "A cada 10 000 km ou 6 meses (o que chegar primeiro)"
    for bad in ({"type": "x", "every_km": 1000}, {"type": "pneus"}, {"type": "pneus", "every_km": "abc"},
                {"type": "pneus", "every_km": 10000, "last_done_at": "2999-01-01"}):
        with pytest.raises(care.FleetCareError):
            care.clean_plan(bad, "2027-01-01")
    with pytest.raises(care.FleetCareError):
        care.clean_damage({"description": "x"})
    assert care.clean_damage({"description": " risco  na porta ", "part": "zzz"}) == {
        "description": "risco na porta", "part": "outro", "severity": "ligeiro"}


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
        "name": "Dércio Langa", "email": "dercio@frotasul.co.mz", "password": "segredo123", "role": "operador",
        "phone": "+258 84 777 0302", "city": "Maputo", "owner_type": "company",
        "company": {"legal_name": "Frota Sul, Lda", "nuit": "400123888", "representative_name": "Dércio Langa",
                    "representative_contact": "+258 84 777 0302", "province": "Maputo Cidade"}})
    assert r.status_code == 201, r.get_json()
    other = {"Authorization": "Bearer " + r.get_json()["token"]}
    v = {x["plate"]: x for x in c.get("/api/vehicles", headers=owner).get_json()}
    yield {"c": c, "owner": owner, "other": other, "cli": login(c, "cliente@ridematch.co.mz", "cliente123", "cliente"),
           "admin": login(c, "admin@ridematch.co.mz", "admin123", "admin"), "v": v}
    _sql(c, "UPDATE vehicles SET status='disponivel', inactive_reason=NULL, inactive_note=NULL, inactive_since=NULL WHERE status='inativo'")
    c.app_module._rate_limit_buckets.clear()


def test_inativo_some_do_site_e_nao_se_aluga(ctx):
    c, owner = ctx["c"], ctx["owner"]
    oid = _sql(c, "SELECT id FROM users WHERE email='operador@ridematch.co.mz'")[0]["id"]
    _sql(c, "INSERT INTO vehicles (owner_id, name, marca, category, plate, price_per_day, location, approval_status, status) "
            "VALUES (?,?,?,?,?,?,?,?,?)", (oid, "Corolla", "Toyota", "sedan", "AFD-101-MP", 3000, "Maputo", "approved", "disponivel"))
    car = {"id": _sql(c, "SELECT id FROM vehicles WHERE plate='AFD-101-MP'")[0]["id"]}
    _sql(c, "INSERT INTO vehicle_photos (vehicle_id, url) VALUES (?, ?)", (car["id"], "/uploads/vehicles/teste.jpg"))
    public = lambda: {x["id"] for x in c.get("/api/vehicles").get_json()}
    assert car["id"] in public()
    r = c.put(f"/api/vehicles/{car['id']}", headers=owner, json={"status": "inativo"})
    assert r.status_code == 400 and r.get_json()["field"] == "inactive_reason"
    # com uma reserva por cumprir não se inativa
    cli_id = _sql(c, "SELECT id FROM users WHERE email='cliente@ridematch.co.mz'")[0]["id"]
    _sql(c, "INSERT INTO bookings (user_id, vehicle_id, start_date, end_date, total_price, status, with_driver, source, owner_decision) "
            "VALUES (?,?,?,?,?,?,?,?,?)", (cli_id, car["id"], _d(40), _d(42), 9000, "confirmada", 0, "online", "aceite"))
    r = c.put(f"/api/vehicles/{car['id']}", headers=owner, json={"status": "inativo", "inactive_reason": "vendido"})
    assert r.status_code == 409 and "por cumprir" in r.get_json()["error"]
    _sql(c, "UPDATE bookings SET status='cancelada' WHERE vehicle_id=? AND start_date=?", (car["id"], _d(40)))
    r = c.put(f"/api/vehicles/{car['id']}", headers=owner, json={"status": "inativo", "inactive_reason": "vendido", "inactive_note": "Vendido ao Sr. Tembe"})
    assert r.status_code == 200 and r.get_json()["status"] == "inativo" and r.get_json()["inactive_since"]
    assert car["id"] not in public()
    r = c.post("/api/owner/bookings", headers=owner, json={"vehicle_id": car["id"], "start_date": _d(50), "end_date": _d(52),
                                                           "customer_name": "Balcão Teste", "customer_phone": "+258 84 111 2222"})
    assert r.status_code == 400 and "inativo" in r.get_json()["error"]
    f = c.get(f"/api/vehicles/{car['id']}/file", headers=owner).get_json()
    assert f["vehicle"]["inactive_reason_label"] == "Vendido"
    assert c.get("/api/owner/dashboard", headers=owner).get_json()["vehicles"]["inactive"] == 1
    # reativar limpa o motivo
    r = c.put(f"/api/vehicles/{car['id']}", headers=owner, json={"status": "disponivel"})
    assert r.status_code == 200 and r.get_json()["inactive_reason"] is None
    assert car["id"] in public()


def test_planos_de_manutencao(ctx):
    c, owner = ctx["c"], ctx["owner"]
    a, b = ctx["v"]["AAB-505-MP"], ctx["v"]["AAB-606-MP"]
    _sql(c, "UPDATE vehicles SET odometer_km=? WHERE id=?", (59200, a["id"]))
    _sql(c, "UPDATE vehicles SET odometer_km=? WHERE id=?", (20000, b["id"]))
    r = c.post("/api/maintenance/plans", headers=owner, json={"type": "troca_oleo", "every_km": 10000, "every_months": 6,
                                                             "last_done_at": _d(-30), "last_done_km": 50000, "vehicle_ids": [a["id"], b["id"]]})
    assert r.status_code == 400 and r.get_json()["field"] == "last_done_km"      # os mesmos km para vários carros: não
    r = c.post("/api/maintenance/plans", headers=owner, json={"type": "troca_oleo", "every_km": 10000, "every_months": 6,
                                                             "last_done_at": _d(-30), "last_done_km": 50000, "vehicle_ids": [a["id"]]})
    assert r.status_code == 201 and r.get_json()["created"] == 1
    r = c.post("/api/maintenance/plans", headers=owner, json={"type": "troca_oleo", "every_km": 10000, "every_months": 6,
                                                             "last_done_at": _d(-30), "vehicle_ids": [b["id"]]})
    assert r.status_code == 201
    pb = next(x for x in r.get_json()["plans"] if x["vehicle_id"] == b["id"] and x["type"] == "troca_oleo")
    assert pb["last_done_km"] is None and pb["next_km"] is None and pb["next_date"]     # sem adivinhar os km
    plans = {p["vehicle_id"]: p for p in c.get("/api/maintenance/plans", headers=owner).get_json()["plans"] if p["type"] == "troca_oleo"}
    assert plans[a["id"]]["status"] == "proxima" and plans[a["id"]]["km_left"] == 800
    # o mesmo tipo outra vez atualiza (não duplica)
    r = c.post("/api/maintenance/plans", headers=owner, json={"type": "troca_oleo", "every_km": 8000, "every_months": 6, "vehicle_ids": [a["id"]]})
    assert r.get_json() and r.get_json()["updated"] == 1 and r.get_json()["created"] == 0
    p = next(x for x in c.get("/api/maintenance/plans", headers=owner).get_json()["plans"] if x["vehicle_id"] == a["id"] and x["type"] == "troca_oleo")
    assert p["next_km"] == 58000 and p["status"] == "atrasada"
    # aviso à equipa, uma vez por ciclo
    with c.app_module.app.app_context():
        c.app_module.check_maintenance_due(c.app_module.get_db(), force=True)
        c.app_module.check_maintenance_due(c.app_module.get_db(), force=True)
    oid = _sql(c, "SELECT id FROM users WHERE email='operador@ridematch.co.mz'")[0]["id"]
    assert len(_sql(c, "SELECT id FROM notifications WHERE user_id=? AND title='Manutenção em atraso'", (oid,))) == 1
    # registar a manutenção atualiza o plano e o conta-quilómetros
    r = c.post(f"/api/vehicles/{a['id']}/maintenance", headers=owner, json={"type": "troca_oleo", "done_at": _d(0), "odometer_km": 59300, "cost": 3500})
    assert r.status_code == 201
    p = next(x for x in c.get("/api/maintenance/plans", headers=owner).get_json()["plans"] if x["vehicle_id"] == a["id"] and x["type"] == "troca_oleo")
    assert p["last_done_km"] == 59300 and p["next_km"] == 67300 and p["status"] == "em_dia"
    assert c.get(f"/api/vehicles/{a['id']}", headers=owner).get_json()["odometer_km"] == 59300
    # outra empresa não vê nem mexe
    assert not c.get("/api/maintenance/plans", headers=ctx["other"]).get_json()["plans"]
    assert c.post("/api/maintenance/plans", headers=ctx["other"], json={"type": "pneus", "every_km": 40000, "vehicle_ids": [a["id"]]}).status_code == 403
    assert c.delete(f"/api/maintenance/plans/{p['id']}", headers=ctx["other"]).status_code == 403
    assert c.get("/api/maintenance/plans", headers=ctx["cli"]).status_code == 403
    assert c.delete(f"/api/maintenance/plans/{p['id']}", headers=owner).status_code == 200
    assert _sql(c, "SELECT active FROM maintenance_plans WHERE id=?", (p["id"],))[0]["active"] == 0   # fica guardado


def test_danos_e_reparacao(ctx):
    c, owner = ctx["c"], ctx["owner"]
    a = ctx["v"]["AAB-505-MP"]
    assert c.post(f"/api/vehicles/{a['id']}/damages", headers=owner, data={"description": "x"}).status_code == 400
    png = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\x0f"
           b"\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82")
    r = c.post(f"/api/vehicles/{a['id']}/damages", headers=owner, content_type="multipart/form-data",
               data={"description": "Risco na porta da frente", "part": "lado_esq", "severity": "medio", "photos": (io.BytesIO(png), "risco.png")})
    assert r.status_code == 201, r.get_json()
    d = r.get_json()
    assert d["status"] == "registado" and d["open"] and d["part_label"] == "Lado esquerdo" and len(d["photos"]) == 1
    # valor cobrado só com reserva
    r = c.post(f"/api/vehicles/{a['id']}/damages", headers=owner, data={"description": "Jante riscada", "amount": "500"})
    assert r.status_code == 400 and r.get_json()["field"] == "amount"
    # a entrega mostra os danos que o carro já tem
    assert [x["id"] for x in c.get(f"/api/vehicles/{a['id']}/damages?open=1", headers=owner).get_json()["damages"]] == [d["id"]]
    # outra empresa não vê nem altera
    assert c.get(f"/api/vehicles/{a['id']}/damages", headers=ctx["other"]).status_code == 403
    assert c.put(f"/api/damages/{d['id']}", headers=ctx["other"], json={"status": "reparado"}).status_code == 403
    assert c.get(f"/api/vehicles/{a['id']}/file", headers=ctx["other"]).status_code == 403
    # reparado com custo lançado nas despesas
    r = c.put(f"/api/damages/{d['id']}", headers=owner, json={"status": "reparado", "repair_cost": 2800, "add_expense": True})
    assert r.status_code == 200 and r.get_json()["status"] == "reparado" and r.get_json()["expense_id"]
    exp = _sql(c, "SELECT category, amount FROM vehicle_expenses WHERE id=?", (r.get_json()["expense_id"],))[0]
    assert exp["category"] == "manutencao" and exp["amount"] == 2800
    assert c.put(f"/api/damages/{d['id']}", headers=owner, json={"status": "reparado", "repaired_at": "2999-01-01"}).status_code == 400
    assert not c.get(f"/api/vehicles/{a['id']}/damages?open=1", headers=owner).get_json()["damages"]


def test_ficha_do_veiculo(ctx):
    c, owner = ctx["c"], ctx["owner"]
    a = ctx["v"]["AAB-505-MP"]
    f = c.get(f"/api/vehicles/{a['id']}/file", headers=owner)
    assert f.status_code == 200
    f = f.get_json()
    assert f["vehicle"]["plate"] == "AAB-505-MP" and f["open_damages"] == 0 and f["damages"]
    assert any(m["type"] == "troca_oleo" and m["odometer_km"] == 59300 for m in f["maintenance"])
    assert f["money"] and f["money"]["maintenance"] >= 3500 and f["money"]["expenses"] >= 2800
    assert c.get(f"/api/vehicles/{a['id']}/file", headers=ctx["cli"]).status_code == 403
    assert c.get(f"/api/vehicles/{a['id']}/file", headers=ctx["admin"]).status_code == 200
