"""Operação diária: painel de hoje, reserva manual (balcão/telefone/WhatsApp), trocar carro, alterar período e
no-show. Os testes de API precisam de TEST_DATABASE_URL."""
import datetime

import pytest

from services import operations as ops

T = datetime.date(2026, 12, 10)


def _b(i, vid, st, s, e, **kw):
    return {"id": i, "vehicle_id": vid, "status": st, "start_date": s, "end_date": e, "customer_name": f"C{i}", **kw}


def test_painel_de_hoje():
    bookings = [
        _b(1, 1, "confirmada", "2026-12-10", "2026-12-12", pickup_time="10:00"),   # levanta hoje
        _b(2, 2, "confirmada", "2026-12-11", "2026-12-13", pickup_time="08:00"),   # levanta amanhã
        _b(3, 3, "em_curso", "2026-12-05", "2026-12-10", return_time="09:00"),     # devolve hoje às 9h → atrasada às 11h
        _b(4, 4, "em_curso", "2026-12-01", "2026-12-08"),                          # atrasada 2 dias
        _b(5, 5, "em_curso", "2026-12-07", "2026-12-11", return_time="17:00"),     # devolve amanhã
        _b(6, 6, "confirmada", "2026-12-08", "2026-12-12"),                        # não levantou: possível no-show
    ]
    vehicles = [{"id": i, "name": f"V{i}", "plate": f"P{i}", "category": "suv" if i % 2 else "sedan", "status": "disponivel"}
                for i in range(1, 10)]
    vehicles[7]["status"] = "manutencao"                                            # V8
    blocks = [{"vehicle_id": 9, "start_date": "2026-12-09", "end_date": "2026-12-10"}]
    b = ops.today_board(bookings, vehicles, blocks, T, "11:00")
    assert [(x["booking_id"], x["when"]) for x in b["pickups"]] == [(1, "hoje"), (2, "amanhã")]
    assert [x["booking_id"] for x in b["overdue"]] == [4, 3] and b["overdue"][0]["days_late"] == 2
    assert [(x["booking_id"], x["when"]) for x in b["returns"]] == [(5, "amanhã")]
    assert [x["booking_id"] for x in b["missed_pickups"]] == [6]
    free = {v["id"] for c in b["available"] for v in c["vehicles"]}
    assert free == {2, 7}            # 1 sai hoje, 3/4/5 em viagem, 6 reservado, 8 em manutenção, 9 bloqueado
    assert b["available_total"] == 2 and b["fleet_total"] == 9


def test_reprice_e_horas():
    assert ops.reprice_period(9000, 1500, 3, 5) == (15000.0, 2500.0)
    assert ops.reprice_period(9000, 0, 3, 2) == (6000.0, 0.0)
    assert ops.clean_time("9:5") == "09:05" and ops.clean_time("") is None
    with pytest.raises(ValueError):
        ops.clean_time("25:00")


# ---------- API ----------
@pytest.fixture(scope="module")
def ctx(client):
    from conftest import login
    c = client
    owner = login(c, "operador@ridematch.co.mz", "operador123", "operador")
    v = {x["plate"]: x for x in c.get("/api/vehicles", headers=owner).get_json()}
    return {"c": c, "owner": owner, "v": v, "admin": login(c, "admin@ridematch.co.mz", "admin123", "admin"),
            "cli": login(c, "cliente@ridematch.co.mz", "cliente123", "cliente")}


def _d(n):
    return (datetime.date.today() + datetime.timedelta(days=n)).isoformat()


def test_reserva_manual_com_cliente_novo_sem_email(ctx):
    c, vid = ctx["c"], ctx["v"]["AAB-404-MP"]["id"]
    body = {"vehicle_id": vid, "start_date": _d(700), "end_date": _d(703), "source": "whatsapp", "pickup_time": "9:30",
            "return_time": "18:00", "customer": {"name": "Joaquim Balcão", "phone": "+258 84 555 0123"}, "notes": "Pediu cadeira de bebé"}
    r = c.post("/api/owner/bookings", headers=ctx["owner"], json=body)
    assert r.status_code == 201, r.get_json()
    bid = r.get_json()["id"]
    b = next(x for x in c.get("/api/bookings", headers=ctx["owner"]).get_json() if x["id"] == bid)
    assert b["status"] == "confirmada" and b["source"] == "whatsapp" and b["pickup_time"] == "09:30"
    assert b["customer_name"] == "Joaquim Balcão" and b["total_price"] == 3 * ctx["v"]["AAB-404-MP"]["price_per_day"]
    # o mesmo carro nas mesmas datas é recusado; o cliente fica na lista desta frota
    r2 = c.post("/api/owner/bookings", headers=ctx["owner"], json={**body, "customer": {"name": "Outro Cliente", "phone": "+258 84 555 0124"}})
    assert r2.status_code == 409
    found = c.get("/api/owner/customers?q=joaquim", headers=ctx["owner"]).get_json()
    assert found and found[0]["email"] is None and found[0]["phone"]
    # validações
    assert c.post("/api/owner/bookings", headers=ctx["owner"], json={**body, "source": "x"}).status_code == 400
    assert c.post("/api/owner/bookings", headers=ctx["owner"], json={**body, "pickup_time": "31:00"}).status_code == 400
    assert c.post("/api/owner/bookings", headers=ctx["cli"], json=body).status_code == 403
    ev = c.get(f"/api/bookings/{bid}/events", headers=ctx["owner"]).get_json()
    assert ev[0]["kind"] == "criada_manual" and "whatsapp" in ev[0]["detail"]


def test_trocar_carro_e_alterar_periodo(ctx):
    c = ctx["c"]
    a, b = ctx["v"]["AAB-505-MP"], ctx["v"]["AAB-303-MP"]
    bid = c.post("/api/owner/bookings", headers=ctx["owner"], json={
        "vehicle_id": a["id"], "start_date": _d(710), "end_date": _d(712), "source": "balcao",
        "customer": {"name": "Rita Troca", "phone": "+258 84 555 0125"}}).get_json()["id"]
    # trocar para outro carro livre (mantém o preço combinado)
    r = c.put(f"/api/bookings/{bid}/vehicle", headers=ctx["owner"], json={"vehicle_id": b["id"]})
    assert r.status_code == 200 and r.get_json()["total_price"] == 2 * a["price_per_day"]
    # o carro antigo fica livre: outra reserva nele nas mesmas datas é aceite
    other = c.post("/api/owner/bookings", headers=ctx["owner"], json={
        "vehicle_id": a["id"], "start_date": _d(710), "end_date": _d(712), "source": "telefone",
        "customer": {"name": "Paulo Livre", "phone": "+258 84 555 0126"}})
    assert other.status_code == 201
    # e já não se pode trocar de volta para ele (ocupado)
    assert c.put(f"/api/bookings/{bid}/vehicle", headers=ctx["owner"], json={"vehicle_id": a["id"]}).status_code == 409
    # prolongar 2 dias: mesmo preço por dia
    r = c.put(f"/api/bookings/{bid}/period", headers=ctx["owner"], json={"end_date": _d(714), "return_time": "17:30"})
    assert r.status_code == 200 and r.get_json()["total_price"] == 4 * a["price_per_day"]
    assert c.put(f"/api/bookings/{bid}/period", headers=ctx["owner"], json={"end_date": _d(709)}).status_code == 400
    assert c.put(f"/api/bookings/{bid}/period", headers=ctx["cli"], json={"end_date": _d(715)}).status_code == 403
    kinds = [e["kind"] for e in c.get(f"/api/bookings/{bid}/events", headers=ctx["owner"]).get_json()]
    assert kinds[:2] == ["periodo_alterado", "carro_trocado"]


def test_no_show_so_a_partir_do_dia_e_liberta_o_carro(ctx):
    c, vid = ctx["c"], ctx["v"]["AAB-606-MP"]["id"]
    future = c.post("/api/owner/bookings", headers=ctx["owner"], json={
        "vehicle_id": vid, "start_date": _d(720), "end_date": _d(722), "source": "telefone",
        "customer": {"name": "Futuro Cliente", "phone": "+258 84 555 0127"}}).get_json()["id"]
    assert c.post(f"/api/bookings/{future}/no-show", headers=ctx["owner"]).status_code == 409
    today_b = c.post("/api/owner/bookings", headers=ctx["owner"], json={
        "vehicle_id": vid, "start_date": _d(0), "end_date": _d(2), "source": "balcao", "pickup_time": "08:00",
        "customer": {"name": "Cliente Faltou", "phone": "+258 84 555 0128"}})
    assert today_b.status_code == 201, today_b.get_json()
    tid = today_b.get_json()["id"]
    board = c.get("/api/owner/today", headers=ctx["owner"]).get_json()
    assert any(p["booking_id"] == tid and p["when"] == "hoje" for p in board["pickups"])
    assert "week_occupancy" in board["kpis"] and "month_revenue" in board["kpis"]
    r = c.post(f"/api/bookings/{tid}/no-show", headers=ctx["owner"], json={"note": "Não atendeu o telefone"})
    assert r.status_code == 200
    b = next(x for x in c.get("/api/bookings", headers=ctx["owner"]).get_json() if x["id"] == tid)
    assert b["status"] == "no_show"
    again = c.post("/api/owner/bookings", headers=ctx["owner"], json={
        "vehicle_id": vid, "start_date": _d(0), "end_date": _d(2), "source": "balcao",
        "customer": {"name": "Cliente Seguinte", "phone": "+258 84 555 0129"}})
    assert again.status_code == 201                                           # carro livre outra vez


def test_cancelar_com_valor_a_devolver(ctx):
    c, vid = ctx["c"], ctx["v"]["AAB-707-MP"]["id"]
    bid = c.post("/api/owner/bookings", headers=ctx["owner"], json={
        "vehicle_id": vid, "start_date": _d(730), "end_date": _d(731), "source": "balcao",
        "customer": {"name": "Cancela Cliente", "phone": "+258 84 555 0130"}}).get_json()["id"]
    r = c.put(f"/api/bookings/{bid}/cancel", headers=ctx["owner"], json={"reason": "Cliente desistiu", "refund_amount": 2000})
    assert r.status_code == 200
    b = next(x for x in c.get("/api/bookings", headers=ctx["owner"]).get_json() if x["id"] == bid)
    assert b["status"] == "cancelada" and b["refund_amount"] == 2000


def test_contacto_do_cliente_so_depois_de_confirmar(ctx):
    """Pedido online pendente: o Dono não vê o telefone do cliente (nem no contrato) até confirmar."""
    from conftest import set_billing
    c = ctx["c"]
    set_billing(c.app_module, "nao_ativada")
    try:
        vid = ctx["v"]["AAB-202-MP"]["id"]
        r = c.post("/api/bookings", headers=ctx["cli"], json={"vehicle_id": vid, "start_date": _d(740), "end_date": _d(742),
                   "with_driver": 0, "driver_license_number": "CD123456", "accept_contract": True})
        bid = r.get_json()["id"]
        b = next(x for x in c.get("/api/bookings", headers=ctx["owner"]).get_json() if x["id"] == bid)
        assert b["status"] == "pendente" and b["customer_phone"] is None and b["customer_name"]
        mine = next(x for x in c.get("/api/bookings", headers=ctx["cli"]).get_json() if x["id"] == bid)
        assert mine["owner_phone"] is None                                  # o cliente também só vê depois
        k = c.get(f"/api/bookings/{bid}/contract", headers=ctx["owner"]).get_json()
        assert "+258" not in k["text"] and "visível depois de confirmar" in k["text"]
        assert c.put(f"/api/bookings/{bid}/decision", headers=ctx["owner"], json={"decision": "aceite"}).status_code == 200
        b = next(x for x in c.get("/api/bookings", headers=ctx["owner"]).get_json() if x["id"] == bid)
        assert b["customer_phone"] and b["customer_phone"].startswith("+258")
        mine = next(x for x in c.get("/api/bookings", headers=ctx["cli"]).get_json() if x["id"] == bid)
        assert mine["owner_phone"] and mine["owner_phone"].startswith("+258") and mine["owner_display_name"]
        assert "+258" in c.get(f"/api/bookings/{bid}/contract", headers=ctx["owner"]).get_json()["text"]
    finally:
        set_billing(c.app_module, "ativa")
