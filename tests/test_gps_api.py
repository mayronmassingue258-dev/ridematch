"""Integração — Fase 5 (GPS): dispositivos, Traccar, histórico, trajetos, zonas e privacidade.
Precisa de TEST_DATABASE_URL."""
import datetime

import pytest

from conftest import d, login

SECRET = "segredo-traccar-de-teste-123"
MAPUTO = (-25.9692, 32.5732)
MATOLA = (-25.9622, 32.4589)


def ts(minutes):
    return (datetime.datetime.utcnow() + datetime.timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")


def traccar(c, uid, lat, lng, minutes=0, token=SECRET, speed=20):
    return c.post(f"/api/integrations/traccar/positions?token={token}", json={
        "position": {"latitude": lat, "longitude": lng, "speed": speed, "course": 45, "fixTime": ts(minutes), "valid": True},
        "device": {"id": 1, "uniqueId": uid, "name": "rastreador"}})


@pytest.fixture(scope="module")
def ctx(client):
    c = client
    owner = login(c, "operador@ridematch.co.mz", "operador123", "operador")
    cli = login(c, "cliente@ridematch.co.mz", "cliente123", "cliente")
    admin = login(c, "admin@ridematch.co.mz", "admin123", "admin")
    r = c.post("/api/auth/register", json={
        "name": "Tomás Cossa", "email": "tomas.cossa@exemplo.co.mz", "password": "segredo123", "role": "operador",
        "phone": "+258 84 555 0003", "city": "Tete", "province": "Tete", "owner_type": "individual",
        "bi_number": "110100765434C", "license_number": "CD765434"})
    other = {"Authorization": "Bearer " + r.get_json()["token"]}
    vehicles = {v["plate"]: v for v in c.get("/api/vehicles", headers=owner).get_json()}
    vid = vehicles["AAB-303-MP"]["id"]
    c.put(f"/api/vehicles/{vid}", headers=owner, json={"reservation_mode": "instant"})
    return {"c": c, "owner": owner, "cli": cli, "admin": admin, "other": other, "vid": vid}


def test_traccar_desligado_sem_segredo(ctx):
    assert traccar(ctx["c"], "868000000000001", *MAPUTO).status_code == 404


def test_dispositivo_e_posicoes_do_traccar(ctx, monkeypatch):
    c, vid = ctx["c"], ctx["vid"]
    monkeypatch.setattr(c.app_module, "TRACCAR_WEBHOOK_SECRET", SECRET)
    body = {"vehicle_id": vid, "provider": "traccar", "identifier": "868000000000001", "name": "Hiace"}
    assert c.post("/api/gps/devices", headers=ctx["other"], json=body).status_code == 403
    assert c.post("/api/gps/devices", headers=ctx["owner"], json={**body, "identifier": "x"}).get_json()["field"] == "identifier"
    assert c.post("/api/gps/devices", headers=ctx["owner"], json=body).status_code == 201
    assert c.post("/api/gps/devices", headers=ctx["owner"], json=body).status_code == 400          # repetido
    assert traccar(c, "868000000000001", *MAPUTO, token="errado").status_code == 401
    assert traccar(c, "999999999", *MAPUTO).get_json() == {"ok": True, "stored": 0, "ignored": 1}  # desconhecido
    assert traccar(c, "868000000000001", *MAPUTO, minutes=-30).get_json()["stored"] == 1
    assert traccar(c, "868000000000001", *MAPUTO, minutes=-30).get_json()["stored"] == 0          # repetido
    devs = c.get("/api/gps/devices", headers=ctx["owner"]).get_json()["devices"]
    assert devs[0]["online"] and devs[0]["provider_label"] == "Rastreador (Traccar)"
    assert c.get("/api/gps/devices", headers=ctx["other"]).get_json()["devices"] == []
    loc = c.get(f"/api/vehicles/{vid}/location", headers=ctx["owner"]).get_json()
    assert loc["lat"] == MAPUTO[0]
    fleet = c.get("/api/gps/fleet", headers=ctx["owner"]).get_json()["vehicles"]
    mine = next(v for v in fleet if v["id"] == vid)
    assert mine["source"] == "traccar" and mine["device"] == "868000000000001" and "owner_id" not in mine
    assert c.get("/api/gps/fleet", headers=ctx["other"]).get_json()["vehicles"] == []
    assert all("lat" not in v for v in c.get("/api/vehicles?public_only=1").get_json())     # nunca público


def test_posicao_do_telemovel_e_validada(ctx):
    c, vid = ctx["c"], ctx["vid"]
    r = c.put(f"/api/vehicles/{vid}/location", headers=ctx["owner"], json={"lat": 200, "lng": 10})
    assert r.status_code == 400 and r.get_json()["field"] == "lat"
    assert c.put(f"/api/vehicles/{vid}/location", headers=ctx["other"], json={"lat": MAPUTO[0], "lng": MAPUTO[1]}).status_code == 403
    assert c.put(f"/api/vehicles/{vid}/location", headers=ctx["owner"],
                 json={"lat": MAPUTO[0] + 0.002, "lng": MAPUTO[1], "accuracy": 8, "speed_ms": 3}).status_code == 200


def test_zona_avisa_quando_o_veiculo_sai(ctx, monkeypatch):
    c, vid = ctx["c"], ctx["vid"]
    monkeypatch.setattr(c.app_module, "TRACCAR_WEBHOOK_SECRET", SECRET)
    bad = c.post("/api/gps/geofences", headers=ctx["owner"], json={"name": "Maputo", "center_lat": MAPUTO[0],
                                                                    "center_lng": MAPUTO[1], "radius_m": 10})
    assert bad.status_code == 400 and bad.get_json()["field"] == "radius_m"
    assert c.post("/api/gps/geofences", headers=ctx["other"], json={"name": "Maputo", "vehicle_id": vid, "center_lat": MAPUTO[0],
                                                                     "center_lng": MAPUTO[1], "radius_m": 5000}).status_code == 403
    gid = c.post("/api/gps/geofences", headers=ctx["owner"], json={"name": "Cidade de Maputo", "vehicle_id": vid,
                 "center_lat": MAPUTO[0], "center_lng": MAPUTO[1], "radius_m": 5000, "alert_on": "saida"}).get_json()["id"]
    traccar(c, "868000000000001", *MAPUTO, minutes=1)                # dentro: só fixa o estado
    traccar(c, "868000000000001", *MATOLA, minutes=2)                # fora: alerta
    alerts = c.get("/api/gps/alerts", headers=ctx["owner"]).get_json()
    assert alerts and alerts[0]["event"] == "saida" and alerts[0]["zone"] == "Cidade de Maputo"
    notes = c.get("/api/notifications", headers=ctx["owner"]).get_json()["items"]
    assert any(n["title"] == "Alerta de zona" and "saiu da zona" in n["message"] for n in notes)
    assert c.get("/api/gps/alerts", headers=ctx["other"]).get_json() == []
    assert c.delete(f"/api/gps/geofences/{gid}", headers=ctx["other"]).status_code == 404
    assert c.delete(f"/api/gps/geofences/{gid}", headers=ctx["owner"]).status_code == 200
    assert c.get("/api/gps/alerts", headers=ctx["owner"]).get_json()                   # o histórico fica


def test_trajeto_e_privacidade_do_cliente(ctx, monkeypatch):
    c, vid = ctx["c"], ctx["vid"]
    monkeypatch.setattr(c.app_module, "TRACCAR_WEBHOOK_SECRET", SECRET)
    assert c.get(f"/api/vehicles/{vid}/track", headers=ctx["cli"]).status_code == 403          # sem viagem
    tr = c.get(f"/api/vehicles/{vid}/track", headers=ctx["owner"]).get_json()
    assert tr["summary"]["points"] >= 3 and tr["summary"]["distance_km"] > 10
    assert c.get(f"/api/vehicles/{vid}/track", headers=ctx["other"]).status_code == 403
    assert c.get(f"/api/vehicles/{vid}/track?from={d(-40)}&to={d(0)}", headers=ctx["owner"]).status_code == 400
    bid = c.post("/api/bookings", headers=ctx["cli"], json={"vehicle_id": vid, "start_date": d(0), "end_date": d(2),
                 "with_driver": 0, "driver_license_number": "CD123456", "accept_contract": True}).get_json()["id"]
    assert c.post("/api/payments", headers=ctx["cli"], json={"booking_id": bid, "method": "mpesa"}).status_code == 201
    assert c.put(f"/api/bookings/{bid}/status", headers=ctx["owner"], json={"status": "em_curso"}).status_code == 200
    traccar(c, "868000000000001", MATOLA[0] + 0.01, MATOLA[1], minutes=3)
    traccar(c, "868000000000001", MATOLA[0] + 0.02, MATOLA[1], minutes=4)
    mine = c.get(f"/api/vehicles/{vid}/track", headers=ctx["cli"]).get_json()
    assert mine["summary"]["points"] == 2                            # só os pontos da sua viagem, não os anteriores
    assert c.get(f"/api/vehicles/{vid}/location", headers=ctx["cli"]).status_code == 200


def test_retencao_apaga_posicoes_antigas(ctx):
    c, vid = ctx["c"], ctx["vid"]
    mod = c.app_module
    db = mod._raw_connect()
    db.execute("INSERT INTO gps_positions (vehicle_id, source, lat, lng, recorded_at) VALUES (?,?,?,?,?)",
               (vid, "traccar", MAPUTO[0], MAPUTO[1], "2020-01-01 00:00:00"))
    db.commit()
    mod._last_gps_purge = 0
    mod._purge_old_positions(db)
    db.commit()
    assert db.execute("SELECT COUNT(*) c FROM gps_positions WHERE recorded_at < '2021-01-01'").fetchone()["c"] == 0
    db.close()


def test_admin_ve_instrucoes_sem_o_segredo(ctx, monkeypatch):
    c = ctx["c"]
    monkeypatch.setattr(c.app_module, "TRACCAR_WEBHOOK_SECRET", SECRET)
    r = c.get("/api/admin/gps/setup", headers=ctx["admin"]).get_json()
    assert r["traccar_enabled"] and SECRET not in str(r) and "/api/integrations/traccar/positions" in r["forward_url"]
    assert c.get("/api/admin/gps/setup", headers=ctx["owner"]).status_code == 403


def test_telemovel_no_carro_com_app_traccar_client(ctx):
    c, vid = ctx["c"], ctx["vid"]
    r = c.post("/api/gps/devices", headers=ctx["owner"], json={"vehicle_id": vid, "provider": "telemovel", "identifier": "ignorado"})
    assert r.status_code == 201
    ident = r.get_json()["identifier"]
    assert ident.startswith("rm-") and len(ident) == 19 and r.get_json()["server_url"].endswith("/api/gps/osmand")
    assert c.get("/api/gps/osmand?lat=1&lon=1").status_code == 400
    assert c.get("/api/gps/osmand?id=rm-desconhecido&lat=-25.9&lon=32.5").get_json()["stored"] is False
    q = f"/api/gps/osmand?id={ident}&lat=-25.9500&lon=32.5900&timestamp={int(datetime.datetime.utcnow().timestamp()) + 290}&speed=12&accuracy=5"
    assert c.post(q).get_json()["stored"] is True
    assert c.post("/api/gps/osmand", json={"device_id": ident, "location": {"timestamp": ts(5), "coords": {
        "latitude": -25.9400, "longitude": 32.5900, "speed": 8, "heading": 10, "accuracy": 7}}}).get_json()["stored"] is True
    fleet = next(v for v in c.get("/api/gps/fleet", headers=ctx["owner"]).get_json()["vehicles"] if v["id"] == vid)
    assert fleet["lat"] == -25.94 and fleet["source"] == "telemovel"
    dev_id = next(d["id"] for d in c.get("/api/gps/devices", headers=ctx["owner"]).get_json()["devices"] if d["identifier"] == ident)
    assert c.put(f"/api/gps/devices/{dev_id}", headers=ctx["owner"], json={"status": "inativo"}).status_code == 200
    assert c.get(f"/api/gps/osmand?id={ident}&lat=-25.93&lon=32.59").get_json()["stored"] is False


def test_teste_de_ligacao_e_diagnostico_do_telemovel(ctx):
    c, vid = ctx["c"], ctx["vid"]
    db = c.app_module._raw_connect()
    db.execute("UPDATE gps_devices SET status='inativo' WHERE vehicle_id=? AND provider='telemovel'", (vid,))
    db.commit()
    db.close()
    r = c.post("/api/gps/devices", headers=ctx["owner"], json={"vehicle_id": vid, "provider": "telemovel"}).get_json()
    ident, did = r["identifier"], r["id"]
    before = c.get(f"/api/vehicles/{vid}/track", headers=ctx["owner"]).get_json()["summary"]["points"]
    t = c.get(f"/api/gps/osmand?id={ident}&teste=1").get_json()
    assert t["teste"] and "AAB-303-MP" in t["veiculo"]
    assert c.get(f"/api/vehicles/{vid}/track", headers=ctx["owner"]).get_json()["summary"]["points"] == before   # nada gravado
    assert "motivo" in c.get("/api/gps/osmand?id=rm-errado&teste=1").get_json()
    diag = c.get(f"/api/gps/devices/{did}/diagnostics", headers=ctx["owner"]).get_json()
    assert diag["last_contact_note"] == "teste de ligação" and diag["test_url"].endswith(f"?id={ident}&teste=1")
    assert not diag["online"] and diag["last_position"] is None
    c.post(f"/api/gps/osmand?id={ident}")                                  # app sem posição GPS
    diag = c.get(f"/api/gps/devices/{did}/diagnostics", headers=ctx["owner"]).get_json()
    assert diag["last_contact_note"] == "pedido sem posição GPS válida"
    assert c.get(f"/api/gps/devices/{did}/diagnostics", headers=ctx["other"]).status_code == 404
    admin = c.get(f"/api/gps/devices/{did}/diagnostics", headers=ctx["admin"]).get_json()
    assert any(u["identifier"] == "rm-erra…" for u in admin["unknown_recent"])
