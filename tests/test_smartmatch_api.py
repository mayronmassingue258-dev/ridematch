"""Testes de integração da API (SmartMatch, disponibilidade, privacidade, novas categorias).

Precisam de um PostgreSQL de TESTE (nunca o de produção) — a base é apagada e recriada:
    TEST_DATABASE_URL=postgresql://ridematch:ridematch@localhost:5432/ridematch_test pytest tests/
Sem TEST_DATABASE_URL estes testes são saltados. Por segurança, o nome da base tem de conter "test".
"""
import os

import pytest

TEST_DB = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not TEST_DB, reason="defina TEST_DATABASE_URL para correr os testes de integração")


from conftest import d, login  # noqa: E402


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
    r = client.post("/api/bookings", headers=h, json={"vehicle_id": minibus_id, "start_date": d(30), "end_date": d(33), "accept_contract": True,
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


def test_pedido_escrito_interpretado_sem_ia_e_pesquisado(client, minibus_id):
    """Fase 4: sem ANTHROPIC_API_KEY o texto é interpretado pelas regras e a pesquisa usa o mesmo motor."""
    assert client.get("/api/config").get_json()["ai_enabled"] is False
    r = client.post("/api/smartmatch/interpret", json={"text": "curto"})
    assert r.status_code == 400 and r.get_json()["field"] == "text"
    r = client.post("/api/smartmatch/interpret", json={
        "text": f"Preciso de transportar oito funcionários de Maputo para Xai-Xai de {d(15)[8:10].lstrip('0')}/"
                f"{d(15)[5:7]} a {d(17)[8:10].lstrip('0')}/{d(17)[5:7]}, com bagagem e motorista."})
    body = r.get_json()
    assert r.status_code == 200 and body["source"] == "texto-regras" and body["missing"] == []
    f = body["fields"]
    assert f["passengers"] == 8 and f["driver"] == "com" and f["province"] == "Maputo Cidade"
    assert (f["start_date"], f["end_date"]) == (d(15), d(17)) and body["understood"] and body["assumptions"]
    res = client.post("/api/smartmatch", json={**f, "source": body["source"]}).get_json()
    assert minibus_id in [it["vehicle"]["id"] for it in res["recommended"] + res["possible"]]
    assert all(it["vehicle"]["seats"] >= 8 for it in res["recommended"] + res["possible"])
    db = client.app_module._raw_connect()
    assert db.execute("SELECT COUNT(*) c FROM smartmatch_requests WHERE source='texto-regras'").fetchone()["c"] >= 1
    db.close()
    partial = client.post("/api/smartmatch/interpret", json={"text": "quero um carro para passear"}).get_json()
    assert "passengers" in partial["missing"] and "quantas pessoas vão" in partial["missing_labels"]


def test_ia_falha_volta_as_regras_e_respeita_limite(client, monkeypatch):
    mod = client.app_module
    monkeypatch.setattr(mod, "AI_ENABLED", True)
    monkeypatch.setattr(mod, "AI_REQUESTS_PER_HOUR", 1)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)       # sem chave real: o cliente da IA falha logo
    calls = []
    real = mod.nl_interpret
    monkeypatch.setattr(mod, "nl_interpret", lambda *a, **kw: calls.append(kw["use_ai"]) or real(*a, **kw))
    mod._ai_usage.update(day=None)
    for _ in range(2):
        r = client.post("/api/smartmatch/interpret", json={"text": "4 pessoas amanhã por 2 dias em Maputo"})
        assert r.status_code == 200 and r.get_json()["source"] == "texto-regras"
    assert calls == [True, False]                                  # 2.º pedido na mesma hora já não usa a IA
