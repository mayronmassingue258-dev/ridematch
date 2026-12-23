"""Entrega (check-out) e devolução (check-in) ao balcão: documentos, assinatura, caução, extras e fecho do contrato.
Os testes de API precisam de TEST_DATABASE_URL."""
import base64
import datetime
import io

import pytest

from services import checkin as ck


def test_extras_atraso_km_combustivel_e_danos():
    rules = {**ck.DEFAULT_RULES, "km_per_day": 100, "extra_km_fee": 10, "fuel_fee_per_quarter": 500, "late_grace_hours": 1}
    end = datetime.date(2026, 12, 10)
    r = ck.compute_extras(end_date=end, return_time="10:00", returned_at=datetime.datetime(2026, 12, 10, 14, 0), days=3,
                          total_price=9000, km_out=1000, km_in=1450, fuel_out="cheio", fuel_in="1/2", rules=rules,
                          damages=[{"description": "Risco na porta", "amount": 3000}], other=[{"description": "", "amount": 0}])
    kinds = {x["kind"]: x["amount"] for x in r["lines"]}
    assert kinds == {"atraso": 3000.0, "km": 1500.0, "combustivel": 1000.0, "dano": 3000.0}
    assert r["total"] == 8500.0 and r["km_driven"] == 450 and r["late_hours"] == 4.0
    # dentro da tolerância e sem regras de km/combustível → sem extras
    r = ck.compute_extras(end_date=end, return_time="10:00", returned_at=datetime.datetime(2026, 12, 10, 10, 50), days=3,
                          total_price=9000, km_out=1000, km_in=2000, fuel_out="cheio", fuel_in="vazio", rules=ck.DEFAULT_RULES)
    assert r["lines"] == [] and r["total"] == 0
    # sem hora na reserva usa a hora por defeito (12:00)
    r = ck.compute_extras(end_date=end, return_time=None, returned_at=datetime.datetime(2026, 12, 11, 13, 30), days=2,
                          total_price=4000, km_out=None, km_in=None, fuel_out=None, fuel_in=None, rules=ck.DEFAULT_RULES)
    assert r["late_days"] == 2 and r["total"] == 4000.0


def test_acerto_da_caucao():
    assert ck.settle_deposit(10000, 4000) == {"deposit": 10000.0, "retained": 4000.0, "to_return": 6000.0, "balance_due": 0.0}
    assert ck.settle_deposit(5000, 8000) == {"deposit": 5000.0, "retained": 5000.0, "to_return": 0.0, "balance_due": 3000.0}
    assert ck.settle_deposit(10000, 4000, retain=0)["to_return"] == 10000.0          # a equipa decide não reter
    assert ck.settle_deposit(10000, 0, retain=99999)["retained"] == 10000.0


def test_regras_validadas():
    assert ck.clean_rules({"km_per_day": "", "extra_km_fee": "12.5"})["km_per_day"] is None
    with pytest.raises(ValueError):
        ck.clean_rules({"default_return_time": "25:00"})
    with pytest.raises(ValueError):
        ck.clean_rules({"late_grace_hours": 100})


# ---------- API ----------
def _png_dataurl():
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (300, 120), "white").save(buf, "PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def _d(n):
    return (datetime.date.today() + datetime.timedelta(days=n)).isoformat()


@pytest.fixture(scope="module")
def ctx(client):
    from conftest import login
    c = client
    owner = login(c, "operador@ridematch.co.mz", "operador123", "operador")
    v = {x["plate"]: x for x in c.get("/api/vehicles", headers=owner).get_json()}
    bid = c.post("/api/owner/bookings", headers=owner, json={
        "vehicle_id": v["AAB-202-MP"]["id"], "start_date": _d(0), "end_date": _d(3), "source": "balcao",
        "deposit_amount": 10000, "customer": {"name": "Carla Entrega", "phone": "+258 84 555 0201", "license_number": "CD889900"}}).get_json()["id"]
    return {"c": c, "owner": owner, "v": v, "bid": bid, "cli": login(c, "cliente@ridematch.co.mz", "cliente123", "cliente")}


FORM = {"documents_checked": "1", "id_document": "BI 110100123456B", "license_number": "CD889900",
        "odometer": "50000", "fuel_level": "cheio", "accessories": ["macaco", "triangulo"],
        "deposit_received": "10000", "deposit_method": "mpesa", "deposit_reference": "MP123ABC", "signed_by": "Carla Entrega"}


def test_entrega_exige_documentos_carta_valida_e_assinatura(ctx):
    c, bid = ctx["c"], ctx["bid"]
    post = lambda data: c.post(f"/api/bookings/{bid}/checkout", headers=ctx["owner"], content_type="multipart/form-data", data=data)
    r = post({**FORM, "documents_checked": "", "license_expiry": _d(400), "signature": _png_dataurl()})
    assert r.status_code == 400 and r.get_json()["field"] == "documents_checked"
    r = post({**FORM, "license_expiry": _d(1), "signature": _png_dataurl()})
    assert r.status_code == 400 and "caduca" in r.get_json()["error"]
    r = post({**FORM, "license_expiry": _d(400)})
    assert r.status_code == 400 and r.get_json()["field"] == "signature"
    r = post({**FORM, "license_expiry": _d(400), "signature": _png_dataurl(), "deposit_method": "cheque"})
    assert r.status_code == 400 and r.get_json()["field"] == "deposit_method"
    assert c.post(f"/api/bookings/{bid}/checkout", headers=ctx["cli"], content_type="multipart/form-data",
                  data={**FORM, "license_expiry": _d(400), "signature": _png_dataurl()}).status_code == 403
    r = post({**FORM, "license_expiry": _d(400), "signature": _png_dataurl()})
    assert r.status_code == 200, r.get_json()
    b = next(x for x in c.get("/api/bookings", headers=ctx["owner"]).get_json() if x["id"] == bid)
    assert b["status"] == "em_curso" and b["deposit_received"] == 10000 and b["deposit_method"] == "mpesa"
    assert b["signature_path"].startswith("sig:") and b["contract_accepted_at"]
    import os
    assert os.path.isfile(os.path.join(c.app_module.SIGNATURES_FOLDER, b["signature_path"][4:]))
    assert c.get("/uploads/inspections/" + b["signature_path"][4:]).status_code == 404       # nunca pública
    insp = c.get(f"/api/bookings/{bid}/inspections", headers=ctx["owner"]).get_json()
    assert insp[0]["type"] == "entrega" and insp[0]["odometer"] == 50000
    assert post({**FORM, "license_expiry": _d(400), "signature": _png_dataurl()}).status_code == 409   # já entregue


def test_devolucao_calcula_extras_e_fecha_o_contrato(ctx):
    c, bid = ctx["c"], ctx["bid"]
    r = c.put("/api/owner/rental-rules", headers=ctx["owner"], json={"km_per_day": 100, "extra_km_fee": 10,
                                                                    "fuel_fee_per_quarter": 500})
    assert r.status_code == 200 and r.get_json()["rules"]["extra_km_fee"] == 10
    assert c.put("/api/owner/rental-rules", headers=ctx["owner"], json={"default_return_time": "99:00"}).status_code == 400
    returned = f"{_d(3)} 12:00"
    pv = c.post(f"/api/bookings/{bid}/checkin/preview", headers=ctx["owner"], json={
        "odometer": 50450, "fuel_level": "1/2", "returned_at": returned,
        "damages": [{"description": "Risco no para-choques", "amount": 3000}]}).get_json()
    kinds = {x["kind"]: x["amount"] for x in pv["extras"]["lines"]}
    assert kinds == {"km": 1500.0, "combustivel": 1000.0, "dano": 3000.0}            # 450 km − 300 incluídos; 2/4
    assert pv["settle"] == {"deposit": 10000.0, "retained": 5500.0, "to_return": 4500.0, "balance_due": 0.0}
    r = c.post(f"/api/bookings/{bid}/checkin", headers=ctx["owner"], content_type="multipart/form-data", data={
        "odometer": "50450", "fuel_level": "1/2", "returned_at": returned, "accessories": ["macaco"],
        "damages": '[{"description": "Risco no para-choques", "amount": 3000}]', "other": "[]"})
    assert r.status_code == 200, r.get_json()
    b = next(x for x in c.get("/api/bookings", headers=ctx["owner"]).get_json() if x["id"] == bid)
    assert b["status"] == "concluida" and b["extras_total"] == 5500 and b["deposit_retained"] == 5500
    assert b["deposit_returned"] == 4500 and b["deposit_status"] == "retida" and b["contract_closed_at"]
    dmg = c.get(f"/api/customers/{b['user_id']}/damages", headers=ctx["owner"]).get_json()
    assert dmg and dmg[0]["description"] == "Risco no para-choques" and dmg[0]["amount"] == 3000
    ops = c.get(f"/api/bookings/{bid}/contract", headers=ctx["owner"]).get_json()["operation"]
    assert ops["km_driven"] == 450 and ops["missing_accessories"] == ["Triângulo de sinalização"]
    pdf = c.get(f"/api/bookings/{bid}/document.pdf", headers=ctx["owner"])
    assert pdf.status_code == 200 and pdf.data[:5] == b"%PDF-"
    assert c.post(f"/api/bookings/{bid}/checkin/preview", headers=ctx["owner"], json={}).status_code == 409
    c.put("/api/owner/rental-rules", headers=ctx["owner"], json={"km_per_day": None, "extra_km_fee": 0, "fuel_fee_per_quarter": 0})
