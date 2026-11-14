"""Integração — Fase 2A (Dono): pedidos com aprovação, bloqueios, despesas, rentabilidade,
relatórios CSV, painel, inspeções e isolamento entre Donos. Precisa de TEST_DATABASE_URL."""
import io

import pytest

from conftest import d, login


@pytest.fixture(scope="module")
def ctx(client):
    c = client
    owner = login(c, "operador@ridematch.co.mz", "operador123", "operador")
    cli = login(c, "cliente@ridematch.co.mz", "cliente123", "cliente")
    r = c.post("/api/auth/register", json={
        "name": "Rui Langa", "email": "rui.langa@exemplo.co.mz", "password": "segredo123", "role": "operador",
        "phone": "+258 84 555 0001", "city": "Beira", "province": "Sofala", "owner_type": "individual",
        "bi_number": "110100765432C", "license_number": "CD765432"})
    assert r.status_code == 201, r.get_json()
    other = {"Authorization": "Bearer " + r.get_json()["token"]}
    vehicles = {v["plate"]: v for v in c.get("/api/vehicles", headers=owner).get_json()}
    return {"c": c, "owner": owner, "cli": cli, "other": other, "v": vehicles}


def book(c, h, vid, s, e, **kw):
    return c.post("/api/bookings", headers=h, json={"vehicle_id": vid, "start_date": s, "end_date": e, "with_driver": 0, "accept_contract": True,
                                                     "driver_license_number": "CD123456", **kw})


def test_pedido_com_aprovacao_aceite(ctx):
    c, vid = ctx["c"], ctx["v"]["AAB-404-MP"]["id"]
    assert c.put(f"/api/vehicles/{vid}", headers=ctx["owner"], json={"reservation_mode": "request"}).status_code == 200
    r = book(c, ctx["cli"], vid, d(60), d(62))
    assert r.status_code == 201 and r.get_json()["requires_owner_approval"] is True
    bid = r.get_json()["id"]
    assert c.post("/api/payments", headers=ctx["cli"], json={"booking_id": bid, "method": "mpesa"}).status_code == 409
    assert c.put(f"/api/bookings/{bid}/dates", headers=ctx["cli"], json={"start_date": d(63), "end_date": d(64)}).status_code == 409
    assert c.put(f"/api/bookings/{bid}/decision", headers=ctx["other"], json={"decision": "aceite"}).status_code == 403
    assert c.put(f"/api/bookings/{bid}/decision", headers=ctx["owner"], json={"decision": "aceite"}).status_code == 200
    assert c.put(f"/api/bookings/{bid}/decision", headers=ctx["owner"], json={"decision": "recusado"}).status_code == 409
    assert c.post("/api/payments", headers=ctx["cli"], json={"booking_id": bid, "method": "mpesa"}).status_code == 201
    rec = c.get(f"/api/bookings/{bid}/receipt", headers=ctx["cli"]).get_json()["booking"]
    assert rec["status"] == "confirmada" and rec["owner_decision"] == "aceite"


def test_pedido_recusado_cancela_e_avisa(ctx):
    c, vid = ctx["c"], ctx["v"]["AAB-404-MP"]["id"]
    bid = book(c, ctx["cli"], vid, d(70), d(71)).get_json()["id"]
    r = c.put(f"/api/bookings/{bid}/decision", headers=ctx["owner"], json={"decision": "recusado", "note": "Carro na oficina"})
    assert r.status_code == 200
    rec = c.get(f"/api/bookings/{bid}/receipt", headers=ctx["cli"]).get_json()["booking"]
    assert rec["status"] == "cancelada" and "oficina" in rec["cancel_reason"]
    notes = c.get("/api/notifications", headers=ctx["cli"]).get_json()["items"]
    assert any("não aceite" in n["title"].lower() for n in notes)
    # reserva imediata continua a funcionar como antes
    c.put(f"/api/vehicles/{vid}", headers=ctx["owner"], json={"reservation_mode": "instant"})
    r = book(c, ctx["cli"], vid, d(80), d(81))
    assert r.get_json()["requires_owner_approval"] is False


def test_bloqueio_de_datas(ctx):
    c, vid = ctx["c"], ctx["v"]["AAB-303-MP"]["id"]
    assert c.post(f"/api/vehicles/{vid}/blocks", headers=ctx["other"],
                  json={"start_date": d(40), "end_date": d(42)}).status_code == 403
    r = c.post(f"/api/vehicles/{vid}/blocks", headers=ctx["owner"],
               json={"start_date": d(40), "end_date": d(42), "reason": "uso_pessoal"})
    assert r.status_code == 201
    block_id = r.get_json()["id"]
    assert book(c, ctx["cli"], vid, d(41), d(44)).status_code == 409          # dentro do bloqueio
    assert book(c, ctx["cli"], vid, d(38), d(40)).status_code == 201          # devolve no dia em que o bloqueio começa: permitido
    assert book(c, ctx["cli"], vid, d(43), d(45)).status_code == 201          # "até" é inclusive: d(43) já está livre
    sm = c.post("/api/smartmatch", json={"purpose": "cidade", "passengers": 2, "start_date": d(41), "end_date": d(42)}).get_json()
    assert vid not in [it["vehicle"]["id"] for it in sm["recommended"] + sm["possible"]]
    av = c.get(f"/api/vehicles/{vid}/availability").get_json()["busy"]
    assert {"start": d(40), "end": d(43)} in av
    # não se pode bloquear por cima de uma reserva existente
    assert c.post(f"/api/vehicles/{vid}/blocks", headers=ctx["owner"], json={"start_date": d(44), "end_date": d(44)}).status_code == 409
    assert c.delete(f"/api/vehicles/{vid}/blocks/{block_id}", headers=ctx["other"]).status_code == 403
    assert c.delete(f"/api/vehicles/{vid}/blocks/{block_id}", headers=ctx["owner"]).status_code == 200
    assert book(c, ctx["cli"], vid, d(41), d(42)).status_code == 201


def test_despesas_e_rentabilidade(ctx):
    c, vid = ctx["c"], ctx["v"]["AAB-101-MP"]["id"]
    bid = book(c, ctx["cli"], vid, d(1), d(3)).get_json()["id"]
    assert c.post("/api/payments", headers=ctx["cli"], json={"booking_id": bid, "method": "mpesa"}).status_code == 201
    bad = c.post("/api/owner/expenses", headers=ctx["owner"], json={"vehicle_id": vid, "category": "combustivel",
                                                                     "amount": 1000, "expense_date": d(5)})
    assert bad.status_code == 400 and bad.get_json()["field"] == "expense_date"
    assert c.post("/api/owner/expenses", headers=ctx["other"], json={"vehicle_id": vid, "category": "combustivel",
                                                                      "amount": 1000, "expense_date": d(0)}).status_code == 403
    r = c.post("/api/owner/expenses", headers=ctx["owner"], json={"vehicle_id": vid, "category": "combustivel",
                                                                   "amount": 1000, "expense_date": d(0)})
    assert r.status_code == 201
    exp_id = r.get_json()["id"]
    p = c.get(f"/api/owner/profitability?from={d(0)}&to={d(9)}&vehicle_id={vid}", headers=ctx["owner"]).get_json()
    v = p["vehicles"][0]
    assert v["period_days"] == 10 and v["rented_days"] == 2 and v["utilization"] == 20.0
    assert v["gross"] == 7000 and round(v["commission"] + v["net"], 2) == 7000
    assert v["expenses"] == 1000 and v["result"] == round(v["net"] - 1000, 2)
    assert "Estimativa" in p["note"]
    # isolamento: o outro Dono não vê nem apaga
    assert c.get("/api/owner/expenses", headers=ctx["other"]).get_json() == []
    assert c.get("/api/owner/profitability", headers=ctx["other"]).get_json()["vehicles"] == []
    assert c.delete(f"/api/owner/expenses/{exp_id}", headers=ctx["other"]).status_code == 403


def test_relatorios_csv(ctx):
    c = ctx["c"]
    r = c.get(f"/api/owner/reports/bookings.csv?from={d(0)}&to={d(90)}", headers=ctx["owner"])
    assert r.status_code == 200 and r.mimetype == "text/csv"
    text = r.get_data(as_text=True)
    assert text.startswith("﻿") and "Reserva;Criada em" in text and "AAB-101-MP" in text
    r2 = c.get(f"/api/owner/reports/profitability.csv?from={d(0)}&to={d(9)}", headers=ctx["owner"])
    assert "Utilização (%)" in r2.get_data(as_text=True) and "TOTAL" in r2.get_data(as_text=True)
    other = c.get(f"/api/owner/reports/bookings.csv?from={d(0)}&to={d(90)}", headers=ctx["other"]).get_data(as_text=True)
    assert "AAB-101-MP" not in other
    assert c.get("/api/owner/reports/bookings.csv", headers=ctx["cli"]).status_code == 403


def test_painel_do_dono(ctx):
    c, vid = ctx["c"], ctx["v"]["AAB-505-MP"]["id"]
    c.put(f"/api/vehicles/{vid}", headers=ctx["owner"], json={"reservation_mode": "request"})
    book(c, ctx["cli"], vid, d(20), d(22))
    dash = c.get("/api/owner/dashboard", headers=ctx["owner"]).get_json()
    assert dash["vehicles"]["total"] >= 7 and isinstance(dash["vehicles"]["available_today"], int)
    assert any(r["plate"] == "AAB-505-MP" for r in dash["requests"])
    assert "customer_phone" in dash["requests"][0]
    assert c.get("/api/owner/dashboard", headers=ctx["other"]).get_json()["vehicles"]["total"] == 0


def test_inspecoes_com_quilometragem(ctx):
    c, vid = ctx["c"], ctx["v"]["AAB-606-MP"]["id"]
    bid = book(c, ctx["cli"], vid, d(2), d(4)).get_json()["id"]
    c.post("/api/payments", headers=ctx["cli"], json={"booking_id": bid, "method": "mpesa"})
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 2000
    form = lambda **kw: {"type": "entrega", "odometer": "50000", "fuel_level": "cheio", "notes": "Risco na porta",
                         "photos": (io.BytesIO(png), "frente.png"), **kw}
    assert c.post(f"/api/bookings/{bid}/inspection", headers=ctx["other"], data=form(),
                  content_type="multipart/form-data").status_code == 403
    r = c.post(f"/api/bookings/{bid}/inspection", headers=ctx["owner"], data=form(), content_type="multipart/form-data")
    assert r.status_code == 201 and len(r.get_json()["photos"]) == 1
    r = c.post(f"/api/bookings/{bid}/inspection", headers=ctx["owner"], content_type="multipart/form-data",
               data={"type": "devolucao", "odometer": "49000", "fuel_level": "1/2"})
    assert r.status_code == 400 and r.get_json()["field"] == "odometer"
    assert c.post(f"/api/bookings/{bid}/inspection", headers=ctx["owner"], content_type="multipart/form-data",
                  data={"type": "devolucao", "odometer": "50480", "fuel_level": "1/2"}).status_code == 201
    insp = c.get(f"/api/bookings/{bid}/inspections", headers=ctx["cli"]).get_json()
    assert [i["type"] for i in insp] == ["entrega", "devolucao"]
    assert c.get(f"/api/vehicles/{vid}", headers=ctx["owner"]).get_json()["odometer_km"] == 50480


def test_calendario_mostra_bloqueios(ctx):
    c, vid = ctx["c"], ctx["v"]["AAB-202-MP"]["id"]
    c.post(f"/api/vehicles/{vid}/blocks", headers=ctx["owner"], json={"start_date": d(3), "end_date": d(4), "reason": "manutencao"})
    month = d(3)[:7]
    cal = c.get(f"/api/calendar?month={month}", headers=ctx["owner"]).get_json()
    v = next(x for x in cal["vehicles"] if x["id"] == vid)
    assert v["blocks"] and v["blocks"][0]["reason"] == "manutencao"


def test_lista_do_que_falta_para_publicar(ctx):
    """Dono novo: o carro só aparece com 3 fotos reais e a foto do BI; a lista diz exatamente o que falta."""
    import io
    import random
    import struct
    import zlib

    def png(seed):
        random.seed(seed)
        raw = b"".join(b"\x00" + bytes(random.randrange(256) for _ in range(180 * 3)) for _ in range(180))
        ch = lambda t, dd: struct.pack(">I", len(dd)) + t + dd + struct.pack(">I", zlib.crc32(t + dd) & 0xffffffff)
        return (b"\x89PNG\r\n\x1a\n" + ch(b"IHDR", struct.pack(">IIBBBBB", 180, 180, 8, 2, 0, 0, 0)) +
                ch(b"IDAT", zlib.compress(raw)) + ch(b"IEND", b""))
    c, h = ctx["c"], ctx["other"]
    v = c.post("/api/vehicles", headers=h, json={
        "name": "Corolla", "marca": "Toyota", "category": "sedan", "plate": "NPL-123-MC", "price_per_day": 3500, "year": 2018,
        "location": "Beira", "provincia": "Sofala", "cilindrada": "1.6", "color": "Branco", "transmission": "manual",
        "fuel_type": "gasolina", "seats": 5, "traction": "2wd", "with_driver": 0,
        "description": "Toyota Corolla bem conservado, ideal para a cidade."}).get_json()
    st = c.get(f"/api/vehicles/{v['id']}/publish-status", headers=h).get_json()
    assert not st["visible"] and st["can_upload_id"] and {x["key"]: x["ok"] for x in st["steps"]} == \
        {"photos": False, "id_document": False, "account": True}
    assert c.get(f"/api/vehicles/{v['id']}/publish-status", headers=ctx["owner"]).status_code == 403
    notes = c.get("/api/notifications", headers=h).get_json()["items"]
    assert any(n["title"] == "Anúncio ainda não publicado" and "BI" in n["message"] for n in notes)
    files = {"photos": [(io.BytesIO(png(i)), f"f{i}.png") for i in range(3)]}
    assert c.post(f"/api/vehicles/{v['id']}/photos", headers=h, data=files, content_type="multipart/form-data").status_code == 201
    assert c.post("/api/owner/documents", headers=h, content_type="multipart/form-data",
                  data={"document_type": "bi", "file": (io.BytesIO(png(9)), "bi.png")}).status_code == 201
    st = c.get(f"/api/vehicles/{v['id']}/publish-status", headers=h).get_json()
    assert st["visible"] and all(x["ok"] for x in st["steps"])
    assert v["id"] in [x["id"] for x in c.get("/api/vehicles?public_only=1").get_json()]


def test_admin_nao_aprova_veiculo_sem_fotos(ctx):
    c = ctx["c"]
    admin = login(c, "admin@ridematch.co.mz", "admin123", "admin")
    vid = c.post("/api/vehicles", headers=ctx["other"], json={
        "name": "Hilux", "marca": "Toyota", "category": "pickup", "plate": "NPL-124-MC", "price_per_day": 5000, "year": 2019,
        "location": "Beira", "provincia": "Sofala", "cilindrada": "2.4", "color": "Branco", "transmission": "manual",
        "fuel_type": "diesel", "seats": 5, "traction": "4x4", "with_driver": 0,
        "description": "Toyota Hilux 4x4 para estrada de terra e trabalho."}).get_json()["id"]
    r = c.put(f"/api/admin/vehicles/{vid}/approval", headers=admin, json={"status": "approved"})
    assert r.status_code == 409 and "fotos" in r.get_json()["error"]
