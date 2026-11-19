"""Integração — gestão empresarial: calendário (semana/dia e conflitos), indicadores, alertas e PDF."""
import pytest

from conftest import d, login


@pytest.fixture(scope="module")
def ctx(client):
    c = client
    owner = login(c, "operador@ridematch.co.mz", "operador123", "operador")
    cli = login(c, "cliente@ridematch.co.mz", "cliente123", "cliente")
    admin = login(c, "admin@ridematch.co.mz", "admin123", "admin")
    vehicles = {v["plate"]: v for v in c.get("/api/vehicles", headers=owner).get_json()}
    return {"c": c, "owner": owner, "cli": cli, "admin": admin, "v": vehicles}


def test_calendario_por_intervalo_e_conflitos(ctx):
    c, vid = ctx["c"], ctx["v"]["AAB-707-MP"]["id"]
    bid = c.post("/api/bookings", headers=ctx["cli"], json={"vehicle_id": vid, "start_date": d(300), "end_date": d(303),
                 "with_driver": 0, "driver_license_number": "CD123456", "accept_contract": True}).get_json()["id"]
    c.post("/api/payments", headers=ctx["cli"], json={"booking_id": bid, "method": "mpesa"})
    # bloqueio forçado por cima da reserva (dados antigos / Admin): tem de aparecer como conflito
    db = c.app_module._raw_connect()
    db.execute("INSERT INTO vehicle_blocks (vehicle_id, start_date, end_date, reason) VALUES (?,?,?,?)", (vid, d(302), d(304), "manutencao"))
    db.commit()
    db.close()
    r = c.get(f"/api/calendar?from={d(299)}&to={d(305)}", headers=ctx["owner"]).get_json()
    assert r["from"] == d(299) and r["to"] == d(305)
    v = next(x for x in r["vehicles"] if x["id"] == vid)
    assert any(b["id"] == bid for b in v["bookings"]) and v["blocks"] and v["conflicts"] == 1
    assert any(x["type"] == "reserva_em_bloqueio" and x["plate"] == "AAB-707-MP" for x in r["conflicts"])
    assert c.get(f"/api/calendar?from={d(1)}&to={d(90)}", headers=ctx["owner"]).status_code == 400
    assert c.get("/api/calendar?month=2026-11", headers=ctx["owner"]).get_json()["days_in_month"] == 30
    assert c.get(f"/api/calendar?from={d(299)}&to={d(305)}", headers=ctx["cli"]).status_code == 403


def test_painel_com_indicadores_dos_ultimos_30_dias(ctx):
    k = ctx["c"].get("/api/owner/dashboard", headers=ctx["owner"]).get_json()["last_30_days"]
    assert set(k) >= {"utilization", "previous_utilization", "gross", "bookings", "result"}


def test_alertas_da_frota(ctx):
    c = ctx["c"]
    db = c.app_module._raw_connect()
    # veículo publicado há 40 dias e nunca alugado; avaliação negativa sem resposta
    vid = ctx["v"]["AAB-606-MP"]["id"]
    db.execute("UPDATE vehicles SET approved_at=? WHERE id=?", (d(-40) + " 10:00:00", vid))
    db.execute("DELETE FROM bookings WHERE vehicle_id=?", (vid,))
    db.commit()
    db.close()
    r = c.get("/api/owner/alerts", headers=ctx["owner"]).get_json()
    idle = [a for a in r["alerts"] if a["type"] == "veiculo_parado" and a["vehicle_id"] == vid]
    assert idle and "40 dias" in idle[0]["message"] and idle[0]["action"]["view"] == "vehicles"
    other = c.post("/api/auth/register", json={
        "name": "Lúcia Bila", "email": "lucia.bila@exemplo.co.mz", "password": "segredo123", "role": "operador",
        "phone": "+258 84 555 0011", "city": "Maputo", "province": "Maputo Cidade", "owner_type": "individual",
        "bi_number": "110100765411C", "license_number": "CD765411"}).get_json()["token"]
    assert c.get("/api/owner/alerts", headers={"Authorization": "Bearer " + other}).get_json()["alerts"] == []   # só a sua frota
    assert c.get("/api/owner/alerts", headers=ctx["cli"]).status_code == 403


def test_relatorios_pdf(ctx):
    c = ctx["c"]
    for kind in ("profitability", "bookings"):
        r = c.get(f"/api/owner/reports/{kind}.pdf?from={d(-30)}&to={d(30)}", headers=ctx["owner"])
        assert r.status_code == 200 and r.mimetype == "application/pdf" and r.data[:5] == b"%PDF-" and len(r.data) > 2000
        assert "attachment" in r.headers["Content-Disposition"]
        assert c.get(f"/api/owner/reports/{kind}.pdf", headers=ctx["cli"]).status_code == 403
    assert c.get(f"/api/owner/reports/bookings.pdf?from={d(5)}&to={d(1)}", headers=ctx["owner"]).status_code == 400
