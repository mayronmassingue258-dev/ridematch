"""Integração — Fase 2B (Business): equipas, permissões por função, motoristas e isolamento entre
empresas. Precisa de TEST_DATABASE_URL."""
import pytest

from conftest import d, login

COMPANY = {"name": "Sara Nhantumbo", "email": "sara@frotasul.co.mz", "password": "segredo123", "role": "operador",
           "phone": "+258 84 777 0001", "city": "Maputo", "owner_type": "company",
           "company": {"legal_name": "Frota Sul, Lda", "nuit": "400123456", "representative_name": "Sara Nhantumbo",
                       "representative_contact": "+258 84 777 0001", "province": "Maputo Cidade"}}
VEH = {"name": "Quantum", "marca": "Toyota", "category": "minibus", "plate": "FSL-100-MC", "price_per_day": 7000,
       "year": 2022, "location": "Baixa", "provincia": "Maputo Cidade", "cilindrada": "2.8", "color": "Branco",
       "transmission": "manual", "fuel_type": "diesel", "seats": 15, "traction": "2wd", "with_driver": 1,
       "driver_fee_per_day": 1500, "description": "Minibus da empresa para transferes e excursões em Maputo."}


def member(c, owner_h, email, role, expect=201):
    r = c.post("/api/business/members", headers=owner_h, json={"name": "Equipa " + role.replace("_", " ").title(),
               "email": email, "phone": "+258 84 777 1111", "password": "Temp2026abc", "role": role})
    assert r.status_code == expect, r.get_json()
    return login(c, email, "Temp2026abc", "operador") if expect == 201 else None


@pytest.fixture(scope="module")
def biz(client):
    c = client
    r = c.post("/api/auth/register", json=COMPANY)
    assert r.status_code == 201, r.get_json()
    owner = {"Authorization": "Bearer " + r.get_json()["token"]}
    owner_id = r.get_json()["user"]["id"]
    admin = login(c, "admin@ridematch.co.mz", "admin123", "admin")
    v = c.post("/api/vehicles", headers=owner, json=VEH)
    assert v.status_code == 201, v.get_json()
    vid = v.get_json()["id"]
    db = c.app_module._raw_connect()
    db.execute("INSERT INTO vehicle_photos (vehicle_id, url) VALUES (?, 'data:image/png;base64,AA==')", (vid,))
    db.commit()
    db.close()
    assert c.put(f"/api/admin/vehicles/{vid}/approval", headers=admin, json={"status": "approved"}).status_code == 200
    team = {"gestor": member(c, owner, "gestor@frotasul.co.mz", "gestor_frota"),
            "reservas": member(c, owner, "reservas@frotasul.co.mz", "operador_reservas"),
            "motorista": member(c, owner, "motorista@frotasul.co.mz", "motorista"),
            "motorista2": member(c, owner, "motorista2@frotasul.co.mz", "motorista"),
            "adm": member(c, owner, "adm@frotasul.co.mz", "admin_empresa")}
    cli = login(c, "cliente@ridematch.co.mz", "cliente123", "cliente")
    other_owner = login(c, "operador@ridematch.co.mz", "operador123", "operador")
    b = c.post("/api/bookings", headers=cli, json={"vehicle_id": vid, "start_date": d(10), "end_date": d(12), "with_driver": 1, "accept_contract": True})
    assert b.status_code == 201, b.get_json()
    return {"c": c, "owner": owner, "owner_id": owner_id, "admin": admin, "vid": vid, "cli": cli, "other": other_owner,
            "bid": b.get_json()["id"], **team}


def ids(lst, key="id"):
    return [x[key] for x in lst]


def test_so_empresas_tem_equipa_e_validacao(biz):
    c = biz["c"]
    assert c.get("/api/business/members", headers=biz["other"]).status_code == 409   # Dono particular
    member(c, biz["owner"], "gestor@frotasul.co.mz", "gestor_frota", expect=400)     # email repetido
    r = c.post("/api/business/members", headers=biz["owner"], json={"name": "Ana Bila", "email": "ana@frotasul.co.mz",
               "phone": "+258 84 777 2222", "password": "123", "role": "gestor_frota"})
    assert r.status_code == 400 and r.get_json()["field"] == "password"
    lst = c.get("/api/business/members", headers=biz["owner"]).get_json()
    assert len(lst["members"]) == 5 and lst["company"] == "Frota Sul, Lda"


def test_login_traz_funcao_e_permissoes(biz):
    c = biz["c"]
    me = c.get("/api/auth/me", headers=biz["reservas"]).get_json()
    assert me["team"]["role"] == "operador_reservas" and me["team"]["owner_id"] == biz["owner_id"]
    assert "finance.wallet" not in me["team"]["permissions"] and "bookings.manage" in me["team"]["permissions"]
    assert c.get("/api/auth/me", headers=biz["owner"]).get_json()["team"]["role"] == "dono"


def test_equipa_recebe_notificacao_da_reserva(biz):
    notes = biz["c"].get("/api/notifications", headers=biz["reservas"]).get_json()["items"]
    assert any(n["title"] == "Nova reserva" for n in notes)


def test_operador_de_reservas(biz):
    c, h = biz["c"], biz["reservas"]
    assert biz["bid"] in ids(c.get("/api/bookings", headers=h).get_json())
    assert ids(c.get("/api/vehicles", headers=h).get_json()) == [biz["vid"]]               # só a frota da empresa
    for path in ("/api/owner/profitability", "/api/owner/balance", "/api/owner/profile", "/api/business/members"):
        assert c.get(path, headers=h).status_code == 403, path
    assert c.post("/api/vehicles", headers=h, json={**VEH, "plate": "FSL-101-MC"}).status_code == 403
    assert c.get("/api/owner/dashboard", headers=h).status_code == 200


def test_gestor_de_frota(biz):
    c, h = biz["c"], biz["gestor"]
    assert c.get("/api/owner/profitability", headers=h).status_code == 200
    assert c.get("/api/owner/balance", headers=h).status_code == 403
    r = c.post("/api/vehicles", headers=h, json={**VEH, "plate": "FSL-102-MC"})
    assert r.status_code == 201 and r.get_json()["owner_id"] == biz["owner_id"]          # fica na frota da empresa


def test_motorista_so_ve_viagens_atribuidas(biz):
    c, drv, bid = biz["c"], biz["motorista"], biz["bid"]
    assert c.get("/api/bookings", headers=drv).get_json() == []
    assert c.get(f"/api/bookings/{bid}/receipt", headers=drv).status_code == 403
    drivers = c.get("/api/business/drivers", headers=biz["reservas"]).get_json()
    drv_id = next(x["id"] for x in drivers if x["name"].endswith("Motorista"))
    assert c.put(f"/api/bookings/{bid}/driver", headers=biz["other"], json={"driver_id": drv_id}).status_code == 403
    assert c.put(f"/api/bookings/{bid}/driver", headers=biz["reservas"], json={"driver_id": drv_id}).status_code == 200
    assert any("atribuída" in n["title"] for n in c.get("/api/notifications", headers=drv).get_json()["items"])
    assert c.post("/api/payments", headers=biz["cli"], json={"booking_id": bid, "method": "mpesa"}).status_code == 201
    assert ids(c.get("/api/bookings", headers=drv).get_json()) == [bid]
    assert ids(c.get("/api/vehicles", headers=drv).get_json()) == [biz["vid"]]
    assert c.get(f"/api/vehicles/{biz['vid']}/location", headers=drv).status_code == 200
    assert c.get("/api/owner/dashboard", headers=drv).status_code == 403
    assert c.get("/api/payments", headers=drv).status_code == 403                       # valores pagos não
    assert c.put(f"/api/bookings/{bid}/status", headers=drv, json={"status": "cancelada"}).status_code == 403
    assert c.put(f"/api/bookings/{bid}/status", headers=drv, json={"status": "em_curso"}).status_code == 200
    # o mesmo motorista não pode ter duas viagens sobrepostas
    b2 = c.post("/api/bookings", headers=biz["cli"], json={"vehicle_id": biz["vid"], "start_date": d(11), "end_date": d(13), "accept_contract": True,
                                                            "with_driver": 1})
    assert b2.status_code == 409                                                         # veículo ocupado nessas datas


def test_admin_da_empresa(biz):
    c, h = biz["c"], biz["adm"]
    assert c.get("/api/owner/balance", headers=h).status_code == 200
    assert c.get("/api/business/members", headers=h).status_code == 200
    assert c.get("/api/owner/profile", headers=h).status_code == 403                     # KYC só o Dono
    member(c, h, "outro.adm@frotasul.co.mz", "admin_empresa", expect=403)


def test_isolamento_entre_empresas(biz):
    c = biz["c"]
    assert c.get(f"/api/bookings/{biz['bid']}/receipt", headers=biz["other"]).status_code == 403
    assert biz["bid"] not in ids(c.get("/api/bookings", headers=biz["other"]).get_json())
    other_vid = c.get("/api/vehicles", headers=biz["other"]).get_json()[0]["id"]
    assert c.get(f"/api/vehicles/{other_vid}/blocks", headers=biz["gestor"]).status_code == 403
    assert c.get(f"/api/vehicles/{other_vid}/location", headers=biz["gestor"]).status_code == 403
    assert c.get(f"/api/vehicles/{biz['vid']}/location", headers=biz["other"]).status_code == 403
    assert c.put("/api/business/members/1", headers=biz["owner"], json={"status": "suspenso"}).status_code == 404
    owners = c.get("/api/admin/owners", headers=biz["admin"]).get_json()
    assert all(o["email"].split("@")[0] not in ("gestor", "reservas", "motorista") for o in owners)


def test_suspender_funcionario(biz):
    c = biz["c"]
    me_res = c.get("/api/auth/me", headers=biz["reservas"]).get_json()["id"]
    assert c.put(f"/api/business/members/{me_res}", headers=biz["reservas"], json={"status": "suspenso"}).status_code == 403
    assert c.put(f"/api/business/members/{me_res}", headers=biz["owner"], json={"status": "suspenso"}).status_code == 200
    r = c.get("/api/bookings", headers=biz["reservas"])
    assert r.status_code == 403 and "suspenso" in r.get_json()["error"]
    assert c.put(f"/api/business/members/{me_res}", headers=biz["owner"], json={"status": "ativo"}).status_code == 200
    assert c.get("/api/bookings", headers=biz["reservas"]).status_code == 200


def test_todos_os_endpoints_de_operador_tem_permissao(client):
    client.app_module._check_endpoint_permissions()      # falha se algum endpoint ficar sem regra
