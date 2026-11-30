"""Duas pessoas a reservar o mesmo carro ao mesmo tempo: só uma pode ficar com as datas (bloqueio por veículo na
base de dados). Precisa de TEST_DATABASE_URL."""
import threading
import time

from conftest import d, login


def _race(client, monkeypatch, calls):
    """Corre os pedidos em paralelo; a verificação de datas fica artificialmente lenta para garantir que ambos
    chegam lá ao mesmo tempo (sem o bloqueio, os dois passariam)."""
    app_module = client.app_module
    original = app_module.vehicle_has_overlap

    def slow(*a, **k):
        r = original(*a, **k)
        time.sleep(0.4)
        return r
    monkeypatch.setattr(app_module, "vehicle_has_overlap", slow)
    barrier, results = threading.Barrier(len(calls)), [None] * len(calls)

    def run(i, fn):
        with app_module.app.test_client() as c:
            barrier.wait()
            results[i] = fn(c)
    threads = [threading.Thread(target=run, args=(i, fn)) for i, fn in enumerate(calls)]
    [t.start() for t in threads]
    [t.join(20) for t in threads]
    return results


def test_duas_reservas_simultaneas_so_uma_fica_com_as_datas(client, monkeypatch):
    cli = login(client, "cliente@ridematch.co.mz", "cliente123", "cliente")
    r = client.post("/api/auth/register", json={"name": "Marta Simultânea", "email": "marta.sim@exemplo.co.mz",
                    "password": "segredo123", "role": "cliente", "phone": "+258 84 555 0099", "license_number": "CD765499"})
    cli2 = {"Authorization": "Bearer " + r.get_json()["token"]}
    owner = login(client, "operador@ridematch.co.mz", "operador123", "operador")
    vid = next(v["id"] for v in client.get("/api/vehicles", headers=owner).get_json() if v["plate"] == "AAB-606-MP")
    body = {"vehicle_id": vid, "start_date": d(500), "end_date": d(503), "with_driver": 0,
            "driver_license_number": "CD123456", "accept_contract": True}
    res = _race(client, monkeypatch, [lambda c: c.post("/api/bookings", headers=cli, json=body),
                                      lambda c: c.post("/api/bookings", headers=cli2, json=body)])
    codes = sorted(x.status_code for x in res)
    assert codes == [201, 409], [x.get_json() for x in res]
    loser = next(x for x in res if x.status_code == 409)
    assert "já está reservado" in loser.get_json()["error"]
    db = client.app_module._raw_connect()
    n = db.execute("SELECT COUNT(*) c FROM bookings WHERE vehicle_id=? AND start_date=? AND status IN "
                   "('pendente','confirmada','em_curso')", (vid, d(500))).fetchone()["c"]
    db.close()
    assert n == 1


def test_reserva_e_bloqueio_do_dono_ao_mesmo_tempo(client, monkeypatch):
    cli = login(client, "cliente@ridematch.co.mz", "cliente123", "cliente")
    owner = login(client, "operador@ridematch.co.mz", "operador123", "operador")
    vid = next(v["id"] for v in client.get("/api/vehicles", headers=owner).get_json() if v["plate"] == "AAB-606-MP")
    body = {"vehicle_id": vid, "start_date": d(520), "end_date": d(522), "with_driver": 0,
            "driver_license_number": "CD123456", "accept_contract": True}
    res = _race(client, monkeypatch, [
        lambda c: c.post("/api/bookings", headers=cli, json=body),
        lambda c: c.post(f"/api/vehicles/{vid}/blocks", headers=owner,
                         json={"start_date": d(520), "end_date": d(521), "reason": "uso_pessoal"})])
    assert sorted(x.status_code for x in res) == [201, 409], [x.get_json() for x in res]
