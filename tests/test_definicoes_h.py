"""Fase H — definições: filiais, logótipo, modelos de mensagens, função Mecânico e registo de atividade."""
import datetime
import io

import pytest

from services import company_settings as cset


def _d(n):
    return (datetime.date.today() + datetime.timedelta(days=n)).isoformat()


def _sql(c, q, params=()):
    db = c.app_module._raw_connect()
    r = db.execute(q, params).fetchall() if q.lstrip().upper().startswith("SELECT") else db.execute(q, params)
    db.commit()
    db.close()
    return r


def test_regras_puras():
    with pytest.raises(cset.SettingsError) as e:
        cset.clean_template("confirmada", "Olá {cliente}, o {carrro} está pronto.")
    assert "{carrro}" in str(e.value)
    with pytest.raises(cset.SettingsError):
        cset.clean_template("confirmada", "Bom dia, a sua reserva está confirmada.")       # sem {cliente}
    with pytest.raises(cset.SettingsError):
        cset.clean_template("inventado", "Olá {cliente}, tudo bem?")
    assert cset.clean_template("obrigado", "   ") is None
    body = cset.clean_template("confirmada", "Olá {cliente}, o {carro} espera por si em {local_levantamento}.")
    assert cset.render(body, {"cliente": "Ana", "carro": "Hilux (AAA-1)", "local_levantamento": "Aeroporto"}) == \
        "Olá Ana, o Hilux (AAA-1) espera por si em Aeroporto."
    with pytest.raises(cset.SettingsError) as e:
        cset.clean_branch({"name": "Baixa", "city": ""})
    assert e.value.field == "city"
    assert cset.clean_detail("utilizador=ana@x.co.mz função=mecanico") == "Mecânico"
    assert cset.clean_detail("veiculo id=3 tipo=troca_oleo", {3: "AAB-101-MP"}) == "AAB-101-MP troca oleo"
    assert cset.clean_detail("login bem-sucedido") == ""
    assert cset.action_label("manutencao_registada") and cset.action_label("fatura_pdf") is None


def _register(c, name, email, nuit, phone):
    r = c.post("/api/auth/register", json={
        "name": name, "email": email, "password": "segredo123", "role": "operador", "phone": phone, "city": "Maputo",
        "owner_type": "company", "company": {"legal_name": name + ", Lda", "nuit": nuit, "representative_name": name,
                                             "representative_contact": phone, "province": "Maputo Cidade"}})
    assert r.status_code == 201, r.get_json()
    return {"Authorization": "Bearer " + r.get_json()["token"]}


@pytest.fixture(scope="module")
def ctx(client):
    from conftest import login
    c = client
    owner = _register(c, "Frota Este", "dono@frotaeste.co.mz", "400777111", "+258 84 700 1111")
    other = _register(c, "Frota Oeste", "dono@frotaoeste.co.mz", "400777222", "+258 84 700 2222")
    oid = _sql(c, "SELECT id FROM users WHERE email='dono@frotaeste.co.mz'")[0]["id"]
    for plate in ("AHH-111-MP", "AHH-222-MP"):
        _sql(c, "INSERT INTO vehicles (owner_id, name, marca, category, plate, price_per_day, location, approval_status, status) "
                "VALUES (?,?,?,?,?,?,?,?,?)", (oid, "Hilux", "Toyota", "pickup", plate, 4000, "Maputo", "approved", "disponivel"))
    vids = [r["id"] for r in _sql(c, "SELECT id FROM vehicles WHERE owner_id=? ORDER BY id", (oid,))]
    r = c.post("/api/business/members", headers=owner, json={"name": "Carlos Mecânico", "email": "carlos@frotaeste.co.mz",
                                                             "phone": "+258 84 700 3333", "role": "mecanico", "password": "oficina123"})
    assert r.status_code == 201, r.get_json()
    mech_id = r.get_json()["id"]
    mech = login(c, "carlos@frotaeste.co.mz", "oficina123", "operador")
    return {"c": c, "owner": owner, "other": other, "oid": oid, "vids": vids, "mech": mech, "mech_id": mech_id}


def test_mecanico_so_ve_a_oficina(ctx):
    c, mech, vids = ctx["c"], ctx["mech"], ctx["vids"]
    me = c.get("/api/auth/me", headers=mech).get_json()
    assert me["team"]["role"] == "mecanico" and set(me["team"]["permissions"]) == {"vehicles.view", "maintenance", "damages", "calendar"}
    assert c.get("/api/vehicles", headers=mech).status_code == 200
    assert c.post(f"/api/vehicles/{vids[0]}/maintenance", headers=mech,
                  json={"type": "troca_oleo", "done_at": _d(0), "cost": 2500, "odometer_km": 52000}).status_code in (200, 201)
    r = c.post(f"/api/vehicles/{vids[0]}/damages", headers=mech, json={"description": "Risco na porta traseira", "severity": "ligeiro"})
    assert r.status_code == 201, r.get_json()
    did = r.get_json()["id"]
    assert c.put(f"/api/damages/{did}", headers=mech, json={"status": "reparado", "repair_cost": 1500}).status_code == 200
    f = c.get(f"/api/vehicles/{vids[0]}/file", headers=mech).get_json()
    assert f["bookings"] == [] and f["money"] is None            # sem clientes nem valores
    for url in ("/api/bookings", "/api/owner/finance", "/api/owner/customers", "/api/fines", "/api/owner/settings",
                "/api/owner/activity", "/api/business/members"):
        assert c.get(url, headers=mech).status_code == 403, url
    assert c.put(f"/api/vehicles/{vids[0]}/branch", headers=mech, json={"branch_id": None}).status_code == 403


def test_filiais_logotipo_e_modelos(ctx):
    c, owner, other, vids = ctx["c"], ctx["owner"], ctx["other"], ctx["vids"]
    r = c.post("/api/owner/branches", headers=owner, json={"name": "Aeroporto", "city": "Maputo", "address": "Av. Acordos de Lusaka",
                                                          "phone": "+258 84 700 4444"})
    assert r.status_code == 201
    b1 = r.get_json()["id"]
    assert c.post("/api/owner/branches", headers=owner, json={"name": "aeroporto", "city": "Maputo"}).get_json()["field"] == "name"
    b2 = c.post("/api/owner/branches", headers=owner, json={"name": "Matola", "city": "Matola"}).get_json()["id"]
    ob = c.post("/api/owner/branches", headers=other, json={"name": "Sede", "city": "Beira"}).get_json()["id"]
    assert c.put(f"/api/owner/branches/{b1}", headers=other, json={"active": False}).status_code == 404
    assert c.put(f"/api/vehicles/{vids[0]}/branch", headers=owner, json={"branch_id": ob}).get_json()["field"] == "branch_id"
    assert c.put(f"/api/vehicles/{vids[0]}/branch", headers=owner, json={"branch_id": b1}).status_code == 200
    assert c.put(f"/api/vehicles/{vids[1]}/branch", headers=owner, json={"branch_id": b2}).status_code == 200
    assert c.put(f"/api/vehicles/{vids[0]}/branch", headers=other, json={"branch_id": ob}).status_code in (403, 404)
    assert c.put(f"/api/business/members/{ctx['mech_id']}", headers=owner, json={"branch_id": b1}).status_code == 200
    st = c.get("/api/owner/settings", headers=owner).get_json()
    by = {b["name"]: b for b in st["branches"]}
    assert by["Aeroporto"]["vehicles"] == 1 and by["Aeroporto"]["members"] == 1 and st["is_company"] and st["logo_url"] is None
    assert c.get("/api/owner/settings", headers=other).get_json()["branches"][0]["name"] == "Sede"
    members = c.get("/api/business/members", headers=owner).get_json()["members"]
    assert members[0]["branch_name"] == "Aeroporto"
    # finanças só de uma filial
    cid = _sql(c, "SELECT id FROM users WHERE email='cliente@ridematch.co.mz'")[0]["id"]
    for vid, total in ((vids[0], 8000), (vids[1], 5000)):
        _sql(c, "INSERT INTO bookings (user_id, vehicle_id, start_date, end_date, total_price, status, with_driver, source, owner_decision) "
                "VALUES (?,?,?,?,?,?,?,?,?)", (cid, vid, _d(-3), _d(-1), total, "concluida", 0, "balcao", "aceite"))
    q = {"from": _d(-10), "to": _d(0)}
    assert c.get("/api/owner/finance", headers=owner, query_string=q).get_json()["totals"]["value"] == 13000
    assert c.get("/api/owner/finance", headers=owner, query_string={**q, "branch_id": b2}).get_json()["totals"]["value"] == 5000
    assert c.get("/api/owner/finance", headers=owner, query_string={**q, "branch_id": ob}).status_code == 400
    # logótipo
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (600, 200), (20, 80, 200)).save(buf, "PNG")
    assert c.post("/api/owner/logo", headers=owner, data={"logo": (io.BytesIO(b"nao sou imagem"), "x.png")},
                  content_type="multipart/form-data").status_code == 400
    r = c.post("/api/owner/logo", headers=owner, data={"logo": (io.BytesIO(buf.getvalue()), "logo.png")}, content_type="multipart/form-data")
    assert r.status_code == 201
    img = c.get(r.get_json()["logo_url"])
    assert img.status_code == 200 and img.mimetype.startswith("image/")
    assert Image.open(io.BytesIO(img.data)).size[0] <= 480
    assert c.get(f"/api/owners/{ctx['oid']}/logo").status_code == 200
    # o logótipo entra na fatura e no documento da reserva
    bid = _sql(c, "SELECT b.id FROM bookings b JOIN vehicles v ON v.id=b.vehicle_id WHERE v.owner_id=? ORDER BY b.id LIMIT 1", (ctx["oid"],))[0]["id"]
    d = c.get(f"/api/bookings/{bid}/invoice-draft", headers=owner).get_json()
    r = c.post(f"/api/bookings/{bid}/invoice", headers=owner, json={"customer": {"name": "Amélia Cliente"}, "lines": d["lines"]})
    assert r.status_code == 201, r.get_json()
    pdf = c.get(f"/api/invoices/{r.get_json()['id']}/pdf", headers=owner)
    assert pdf.status_code == 200 and pdf.data[:4] == b"%PDF" and b"/Subtype /Image" in pdf.data
    doc = c.get(f"/api/bookings/{bid}/document.pdf", headers=owner)
    assert doc.status_code == 200 and doc.data.count(b"/Subtype /Image") >= 2         # RideMatch + empresa
    assert c.delete("/api/owner/logo", headers=other).status_code == 200      # apaga só o da própria frota
    assert c.get(f"/api/owners/{ctx['oid']}/logo").status_code == 200
    # modelos de mensagens
    r = c.put("/api/owner/message-templates/confirmada", headers=owner, json={"body": "Olá {cliente}, {matricula} pronto"})
    assert r.status_code == 400 and r.get_json()["field"] == "confirmada"
    assert c.put("/api/owner/message-templates/confirmada", headers=owner,
                 json={"body": "Olá {cliente}! O {carro} fica pronto no {local_levantamento}. Até já — {empresa}"}).status_code == 200
    t = c.get("/api/owner/message-templates", headers=owner).get_json()
    assert t["templates"]["confirmada"].startswith("Olá {cliente}! O {carro}") and "{devolucao}" in t["templates"]["lembrete_devolucao"]
    assert c.get("/api/owner/message-templates", headers=other).get_json()["templates"]["confirmada"] == cset.TEMPLATES["confirmada"]["default"]
    assert c.put("/api/owner/message-templates/confirmada", headers=owner, json={"body": ""}).get_json()["body"] is None
    assert c.get("/api/owner/message-templates", headers=owner).get_json()["templates"]["confirmada"] == cset.TEMPLATES["confirmada"]["default"]


def test_registo_de_atividade(ctx):
    c, owner, other = ctx["c"], ctx["owner"], ctx["other"]
    a = c.get("/api/owner/activity", headers=owner).get_json()
    acts = {(x["name"], x["action"]) for x in a["items"]}
    assert ("Carlos Mecânico", "manutencao_registada") in acts and ("Carlos Mecânico", "dano_atualizado") in acts
    assert ("Frota Este", "filial_criada") in acts and ("Carlos Mecânico", "login") in acts
    assert all(x["label"] for x in a["items"]) and all("@" not in (x["detail"] or "") for x in a["items"])
    assert any(x["detail"].startswith("AHH-111-MP") for x in a["items"] if x["action"] == "manutencao_registada")
    only = c.get("/api/owner/activity", headers=owner, query_string={"user_id": ctx["mech_id"]}).get_json()["items"]
    assert only and all(x["user_id"] == ctx["mech_id"] for x in only)
    assert {p["role"] for p in a["people"]} == {"Dono", "Mecânico"}
    o = c.get("/api/owner/activity", headers=other, query_string={"user_id": ctx["mech_id"]}).get_json()
    assert all(x["name"] != "Carlos Mecânico" for x in o["items"])
