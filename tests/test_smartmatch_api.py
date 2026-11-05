"""Testes de integração da API (SmartMatch, disponibilidade, privacidade, novas categorias).

Precisam de um PostgreSQL de TESTE (nunca o de produção) — a base é apagada e recriada:
    TEST_DATABASE_URL=postgresql://ridematch:ridematch@localhost:5432/ridematch_test pytest tests/
Sem TEST_DATABASE_URL estes testes são saltados. Por segurança, o nome da base tem de conter "test".
"""
import datetime
import os
import re
import sys

import pytest

TEST_DB = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not TEST_DB, reason="defina TEST_DATABASE_URL para correr os testes de integração")


@pytest.fixture(scope="module")
def client():
    if not re.search(r"/[^/]*test[^/]*$", TEST_DB.split("?")[0]):
        pytest.exit("TEST_DATABASE_URL tem de apontar para uma base cujo nome contenha 'test'.", returncode=2)
    import psycopg2
    conn = psycopg2.connect(TEST_DB)
    conn.autocommit = True
    conn.cursor().execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
    conn.close()
    os.environ.update({"DATABASE_URL": TEST_DB, "RIDEMATCH_ENV": "development", "ADMIN_PATH": "admin",
                       "PAYMENT_MODE": "simulado", "SEED_DEMO_DATA": "1"})
    sys.modules.pop("app", None)
    import app as app_module
    app_module.app.testing = True
    with app_module.app.test_client() as c:
        c.app_module = app_module
        yield c


def d(n):
    return (datetime.date.today() + datetime.timedelta(days=n)).isoformat()


def login(c, email, pwd, role):
    r = c.post("/api/auth/login", json={"email": email, "password": pwd, "role": role})
    assert r.status_code == 200, r.get_json()
    return {"Authorization": "Bearer " + r.get_json()["token"]}


@pytest.fixture(scope="module")
def minibus_id(client):
    """Um minibus publicado (inserido como faria o fluxo normal: Dono verificado + foto)."""
    db = client.app_module._raw_connect()
    owner = db.execute("SELECT id FROM users WHERE email='operador@ridematch.co.mz'").fetchone()["id"]
    cur = db.execute(
        "INSERT INTO vehicles (owner_id,name,category,plate,price_per_day,location,provincia,marca,cilindrada,color,"
        "transmission,fuel_type,seats,traction,year,description,with_driver,driver_fee_per_day,luggage_capacity,"
        "approval_status,lat,lng) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (owner, "Hiace", "minibus", "MBS-100-MC", 6000, "Maputo", "Maputo Cidade", "Toyota", "2.5L", "Branco",
         "manual", "diesel", 15, "2wd", 2021, "Minibus de 15 lugares, ideal para grupos e funcionários.",
         1, 1500, 12, "approved", -25.9, 32.6))
    vid = cur.lastrowid
    db.execute("INSERT INTO vehicle_photos (vehicle_id, url) VALUES (?, 'data:image/png;base64,AA==')", (vid,))
    db.commit()
    db.close()
    return vid


def test_smartmatch_publico_recomenda_minibus_para_grupo(client, minibus_id):
    r = client.post("/api/smartmatch", json={"purpose": "grupo", "passengers": 8, "luggage": 8, "driver": "com",
                                             "start_date": d(10), "end_date": d(12), "province": "Maputo Cidade"})
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    rec = [it["vehicle"]["id"] for it in body["recommended"]]
    assert minibus_id in rec
    assert all(it["vehicle"]["seats"] >= 8 and it["vehicle"]["with_driver"] for it in body["recommended"])
    assert body["excluded"]["capacidade"]["count"] >= 1
    top = next(it for it in body["recommended"] if it["vehicle"]["id"] == minibus_id)
    assert "lat" not in top["vehicle"] and "lng" not in top["vehicle"]        # privacidade
    assert top["pricing"]["total"] == 2 * 6000 + 2 * 1500
    assert any("15 lugares para 8 passageiros" in x for x in top["reasons"])


def test_smartmatch_respeita_reservas_existentes(client, minibus_id):
    h = login(client, "cliente@ridematch.co.mz", "cliente123", "cliente")
    r = client.post("/api/bookings", headers=h, json={"vehicle_id": minibus_id, "start_date": d(30), "end_date": d(33),
                                                       "with_driver": 1})
    assert r.status_code == 201, r.get_json()
    r = client.post("/api/smartmatch", json={"purpose": "grupo", "passengers": 8, "start_date": d(31), "end_date": d(32)})
    body = r.get_json()
    assert minibus_id not in [it["vehicle"]["id"] for it in body["recommended"] + body["possible"]]
    assert "datas" in body["excluded"]
    av = client.get(f"/api/vehicles/{minibus_id}/availability").get_json()
    assert {"start": d(30), "end": d(33)} in av["busy"]
    assert set(av["busy"][0].keys()) == {"start", "end"}                     # sem dados do cliente


def test_smartmatch_validacao_indica_campo(client):
    r = client.post("/api/smartmatch", json={"purpose": "grupo", "passengers": 0, "start_date": d(1), "end_date": d(2)})
    assert r.status_code == 400 and r.get_json()["field"] == "passengers"


def test_smartmatch_sem_resultados_explica(client):
    r = client.post("/api/smartmatch", json={"purpose": "grupo", "passengers": 70, "start_date": d(5), "end_date": d(6)})
    body = r.get_json()
    assert body["recommended"] == [] and body["possible"] == [] and body["suggestions"]


def test_pedido_fica_registado(client):
    db = client.app_module._raw_connect()
    n = db.execute("SELECT COUNT(*) c FROM smartmatch_requests").fetchone()["c"]
    db.close()
    assert n >= 3


def test_api_publica_nao_expoe_gps(client, minibus_id):
    lst = client.get("/api/vehicles?public_only=1").get_json()
    assert lst and all("lat" not in v for v in lst)
    assert "lat" not in client.get(f"/api/vehicles/{minibus_id}").get_json()


def test_dono_cria_minibus_com_capacidades(client):
    h = login(client, "operador@ridematch.co.mz", "operador123", "operador")
    base = {"name": "Coaster", "marca": "Toyota", "category": "autocarro", "plate": "ACB 200 mc", "price_per_day": 15000,
            "year": 2018, "location": "Matola", "provincia": "Maputo Província", "cilindrada": "4.0", "color": "Branco",
            "transmission": "manual", "fuel_type": "diesel", "seats": 30, "traction": "2wd",
            "description": "Autocarro de 30 lugares para excursões, eventos e transporte de pessoal.",
            "luggage_capacity": 25, "cargo_capacity_kg": None, "with_driver": 1, "driver_fee_per_day": 2500}
    r = client.post("/api/vehicles", headers=h, json={**base, "seats": 10})
    assert r.status_code == 400 and r.get_json()["field"] == "seats"         # autocarro com 10 lugares
    r = client.post("/api/vehicles", headers=h, json={**base, "category": "sedan", "plate": "ACB 201 mc"})
    assert r.status_code == 400 and r.get_json()["field"] == "category"      # sedan com 30 lugares
    r = client.post("/api/vehicles", headers=h, json=base)
    assert r.status_code == 201, r.get_json()
    v = r.get_json()
    assert v["category"] == "autocarro" and v["luggage_capacity"] == 25 and v["plate"] == "ACB-200-MC"


def test_migracao_mantem_categorias_novas(client, minibus_id):
    """Voltar a correr as migrações não pode reclassificar minibus/autocarro (regressão)."""
    client.app_module.migrate_db_postgres()
    db = client.app_module._raw_connect()
    cat = db.execute("SELECT category FROM vehicles WHERE id=?", (minibus_id,)).fetchone()["category"]
    db.close()
    assert cat == "minibus"
