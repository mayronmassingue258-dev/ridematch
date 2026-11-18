"""Fase de validação: faturação DESLIGADA (sem pagamentos nem comissões pela RideMatch) e selo de
identidade só depois de verificação por um Admin. Precisa de TEST_DATABASE_URL."""
import io

import pytest

from conftest import d, login, set_billing

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 12000


@pytest.fixture(scope="module")
def ctx(client):
    c = client
    set_billing(c.app_module, "nao_ativada")
    owner = login(c, "operador@ridematch.co.mz", "operador123", "operador")
    cli = login(c, "cliente@ridematch.co.mz", "cliente123", "cliente")
    admin = login(c, "admin@ridematch.co.mz", "admin123", "admin")
    vehicles = {v["plate"]: v for v in c.get("/api/vehicles", headers=owner).get_json()}
    for v in vehicles.values():
        c.put(f"/api/vehicles/{v['id']}", headers=owner, json={"reservation_mode": "instant"})
    yield {"c": c, "owner": owner, "cli": cli, "admin": admin, "v": vehicles}
    set_billing(c.app_module, "ativa")


def book(ctx, plate, s, e):
    return ctx["c"].post("/api/bookings", headers=ctx["cli"], json={
        "vehicle_id": ctx["v"][plate]["id"], "start_date": s, "end_date": e, "with_driver": 0,
        "driver_license_number": "CD123456", "accept_contract": True})


def test_sem_faturacao_a_reserva_e_um_pedido_confirmado_pelo_dono(ctx):
    c = ctx["c"]
    cfg = c.get("/api/config").get_json()
    assert cfg["billing_active"] is False and cfg["billing_status"] == "nao_ativada"
    r = book(ctx, "AAB-101-MP", d(200), d(203))
    assert r.status_code == 201 and r.get_json()["requires_owner_approval"] is True   # mesmo em "reserva imediata"
    bid = r.get_json()["id"]
    p = c.post("/api/payments", headers=ctx["cli"], json={"booking_id": bid, "method": "mpesa"})
    assert p.status_code == 409 and p.get_json()["billing_active"] is False
    dash = c.get("/api/owner/dashboard", headers=ctx["owner"]).get_json()
    assert any(x["id"] == bid for x in dash["requests"]) and dash["awaiting_payment"] == 0 and not dash["billing_active"]
    r = c.put(f"/api/bookings/{bid}/decision", headers=ctx["owner"], json={"decision": "aceite", "note": "Levante às 9h"})
    assert r.status_code == 200 and r.get_json()["status"] == "confirmada"
    rec = c.get(f"/api/bookings/{bid}/receipt", headers=ctx["cli"]).get_json()
    assert rec["booking"]["status"] == "confirmada" and rec["payments"] == []
    notes = c.get("/api/notifications", headers=ctx["cli"]).get_json()["items"]
    assert any(n["title"] == "Reserva confirmada pelo Dono" and "diretamente com o Dono" in n["message"] for n in notes)
    # a viagem segue normalmente, sem nenhum pagamento pela plataforma
    assert c.put(f"/api/bookings/{bid}/status", headers=ctx["owner"], json={"status": "em_curso"}).status_code == 200
    assert c.put(f"/api/bookings/{bid}/status", headers=ctx["owner"], json={"status": "concluida"}).status_code == 200


def test_recusar_cancela_sem_cobrar(ctx):
    c = ctx["c"]
    bid = book(ctx, "AAB-202-MP", d(210), d(211)).get_json()["id"]
    assert c.put(f"/api/bookings/{bid}/decision", headers=ctx["owner"], json={"decision": "recusado"}).status_code == 200
    assert c.get(f"/api/bookings/{bid}/receipt", headers=ctx["cli"]).get_json()["booking"]["status"] == "cancelada"


def test_rentabilidade_mostra_comissao_so_como_estimativa(ctx):
    c = ctx["c"]
    vid = ctx["v"]["AAB-101-MP"]["id"]
    p = c.get(f"/api/owner/profitability?from={d(200)}&to={d(209)}&vehicle_id={vid}", headers=ctx["owner"]).get_json()
    v = p["vehicles"][0]
    assert p["billing_active"] is False and "não cobra comissões" in p["note"]
    assert v["gross"] == 3 * 3500 and v["net"] == v["gross"] and v["commission"] == 0
    assert v["commission_estimate"] == round(v["gross"] * 12 / 100, 2) and v["bookings_without_payment"] == 0
    csv = c.get(f"/api/owner/reports/profitability.csv?from={d(200)}&to={d(209)}", headers=ctx["owner"]).get_data(as_text=True)
    assert "Comissão estimada, não cobrada (MT)" in csv and "Comissão cobrada (MT)" in csv


def test_admin_nao_ativa_cobrancas_sem_autorizacao_no_servidor(ctx):
    c = ctx["c"]
    st = c.get("/api/admin/billing", headers=ctx["admin"]).get_json()
    assert st["status"] == "nao_ativada" and st["activation_allowed"] is False
    r = c.put("/api/admin/billing", headers=ctx["admin"], json={"status": "ativa", "confirm": "ATIVAR COBRANÇAS"})
    assert r.status_code == 409 and "bloqueada" in r.get_json()["error"]
    assert c.put("/api/admin/billing", headers=ctx["owner"], json={"status": "preparada"}).status_code == 403
    assert c.put("/api/admin/billing", headers=ctx["admin"], json={"status": "preparada"}).get_json()["status"] == "preparada"
    assert c.get("/api/config").get_json()["billing_active"] is False                # "preparada" continua sem cobrar
    hist = c.get("/api/admin/billing", headers=ctx["admin"]).get_json()["history"]
    assert hist and "nao_ativada -> preparada" in hist[0]["detail"]
    c.put("/api/admin/billing", headers=ctx["admin"], json={"status": "nao_ativada"})


def test_selo_so_depois_de_verificacao_pelo_admin(ctx):
    c = ctx["c"]
    r = c.post("/api/auth/register", json={
        "name": "Inês Macuácua", "email": "ines.macuacua@exemplo.co.mz", "password": "segredo123", "role": "operador",
        "phone": "+258 84 555 0009", "city": "Maputo", "province": "Maputo Cidade", "owner_type": "individual",
        "bi_number": "110100765439C", "license_number": "CD765439"})
    assert r.status_code == 201 and r.get_json()["user"]["verification_status"] == "verified"   # pode publicar
    h, oid = {"Authorization": "Bearer " + r.get_json()["token"]}, r.get_json()["user"]["id"]
    v = c.post("/api/vehicles", headers=h, json={
        "name": "Fortuner", "marca": "Toyota", "category": "suv", "plate": "SEL-100-MC", "price_per_day": 6000, "year": 2020,
        "location": "Maputo", "provincia": "Maputo Cidade", "cilindrada": "2.8", "color": "Preto", "transmission": "automatica",
        "fuel_type": "diesel", "seats": 7, "traction": "4x4", "with_driver": 0,
        "description": "Toyota Fortuner 4x4 para família e estrada."}).get_json()
    assert c.get(f"/api/vehicles/{v['id']}", headers=h).get_json()["trust"]["owner_verified"] is False   # registo ≠ selo
    doc = c.post("/api/owner/documents", headers=h, content_type="multipart/form-data",
                 data={"document_type": "bi", "file": (io.BytesIO(PNG), "bi.png")})
    assert doc.status_code == 201
    did = next(x["id"] for x in c.get(f"/api/admin/owners/{oid}/documents", headers=ctx["admin"]).get_json())
    assert c.put(f"/api/admin/documents/{did}", headers=ctx["admin"], json={"status": "verified"}).status_code == 200
    assert c.get(f"/api/vehicles/{v['id']}", headers=h).get_json()["trust"]["owner_verified"] is True
    assert c.put(f"/api/admin/owners/{oid}/verification", headers=ctx["admin"],
                 json={"status": "suspended", "reason": "Documento falso"}).status_code == 200
    assert c.get(f"/api/vehicles/{v['id']}", headers=h).get_json()["trust"]["owner_verified"] is False
    owners = c.get("/api/admin/owners", headers=ctx["admin"]).get_json()
    assert all("reset_token" not in o and "password_hash" not in o for o in owners)
