"""Testes da lógica de GPS (posições, Traccar, zonas e trajetos) — sem base de dados."""
import datetime

from services.gps import (clean_position, geofence_transitions, haversine_m, parse_traccar_payload, should_store,
                          track_summary, valid_coords)

NOW = datetime.datetime(2026, 11, 13, 10, 0, 0)
MAPUTO = (-25.9692, 32.5732)
MATOLA = (-25.9622, 32.4589)


def test_distancia_maputo_matola():
    assert 11000 < haversine_m(*MAPUTO, *MATOLA) < 12500


def test_coordenadas_invalidas_ou_sem_sinal_sao_rejeitadas():
    assert valid_coords(91, 10) is None and valid_coords("x", 1) is None and valid_coords(0, 0) is None
    assert valid_coords("-25.96921234", 32.5732) == (-25.969212, 32.5732)


def test_posicao_do_telemovel_normaliza_velocidade_e_hora():
    p = clean_position({"lat": MAPUTO[0], "lng": MAPUTO[1], "speed_ms": 10, "accuracy": 12,
                        "recorded_at": "2026-11-13T09:59:30Z"}, NOW)
    assert p["speed_kmh"] == 36.0 and p["accuracy_m"] == 12 and p["recorded_at"] == "2026-11-13 09:59:30"
    futuro = clean_position({"lat": MAPUTO[0], "lng": MAPUTO[1], "recorded_at": "2027-01-01T00:00:00Z"}, NOW)
    assert futuro["recorded_at"] == "2026-11-13 10:00:00"           # relógio errado do dispositivo: usa a receção


def test_formato_de_reencaminhamento_do_traccar():
    payload = {"position": {"latitude": MAPUTO[0], "longitude": MAPUTO[1], "speed": 10, "course": 90,
                            "fixTime": "2026-11-13T11:59:00.000+02:00", "valid": True},
               "device": {"id": 7, "uniqueId": "868123456789012", "name": "Hiace"}}
    uid, p = parse_traccar_payload(payload, NOW)
    assert uid == "868123456789012" and p["speed_kmh"] == 18.52 and p["heading"] == 90
    assert p["recorded_at"] == "2026-11-13 09:59:00"                  # convertido para UTC
    assert parse_traccar_payload({**payload, "position": {**payload["position"], "valid": False}}, NOW)[1] is None


def test_filtro_de_pontos_repetidos():
    last = {"lat": MAPUTO[0], "lng": MAPUTO[1], "recorded_at": "2026-11-13 10:00:00"}
    same = {"lat": MAPUTO[0], "lng": MAPUTO[1], "recorded_at": "2026-11-13 10:00:05"}
    later = {**same, "recorded_at": "2026-11-13 10:00:20"}
    moved = {"lat": MAPUTO[0] + 0.001, "lng": MAPUTO[1], "recorded_at": "2026-11-13 10:00:05"}
    old = {**same, "recorded_at": "2026-11-13 09:50:00"}
    assert should_store(None, same) and not should_store(last, same) and should_store(last, later)
    assert should_store(last, moved) and not should_store(last, old)


def test_zona_so_avisa_na_mudanca_e_conforme_a_regra():
    fences = [{"id": 1, "center_lat": MAPUTO[0], "center_lng": MAPUTO[1], "radius_m": 5000, "alert_on": "saida"},
              {"id": 2, "center_lat": MATOLA[0], "center_lng": MATOLA[1], "radius_m": 3000, "alert_on": "entrada"}]
    first = geofence_transitions(fences, {}, *MAPUTO)
    assert [(f, e) for f, e, _ in first] == [(1, None), (2, None)]       # 1.ª posição só fixa o estado
    out = geofence_transitions(fences, {1: True, 2: False}, *MATOLA)
    assert [(f, e, i) for f, e, i in out] == [(1, "saida", False), (2, "entrada", True)]
    back = geofence_transitions(fences, {1: False, 2: True}, *MAPUTO)
    assert [e for _, e, _ in back] == [None, None]                    # entrada em 1 / saída de 2 não pedidas


def test_resumo_do_trajeto_usa_so_pontos_reais():
    pts = [{"lat": MAPUTO[0], "lng": MAPUTO[1], "speed_kmh": 0, "recorded_at": "2026-11-13 10:00:00"},
           {"lat": MATOLA[0], "lng": MATOLA[1], "speed_kmh": 62.5, "recorded_at": "2026-11-13 10:20:00"}]
    s = track_summary(pts)
    assert 11 < s["distance_km"] < 12.5 and s["duration_min"] == 20 and s["max_speed_kmh"] == 62.5
    assert track_summary(pts[:1])["distance_km"] == 0.0


def test_app_traccar_client_formato_osmand():
    from services.gps import parse_osmand
    dev, p = parse_osmand({"id": "rm-abc123", "lat": "-25.9692", "lon": "32.5732", "timestamp": str(int(datetime.datetime(2026, 11, 13, 10, tzinfo=datetime.timezone.utc).timestamp())),
                           "speed": "10", "bearing": "45", "accuracy": "6"}, now=NOW)
    assert dev == "rm-abc123" and p["speed_kmh"] == 18.52 and p["recorded_at"] == "2026-11-13 10:00:00"
    dev, p = parse_osmand({}, {"device_id": "rm-abc123", "location": {"timestamp": "2026-11-13T09:59:00.000Z",
                          "coords": {"latitude": MAPUTO[0], "longitude": MAPUTO[1], "speed": 5, "heading": 90, "accuracy": 8}}}, NOW)
    assert dev == "rm-abc123" and p["speed_kmh"] == 18.0 and p["recorded_at"] == "2026-11-13 09:59:00"
    assert parse_osmand({"id": "rm-abc123", "lat": "0", "lon": "0"}, now=NOW)[1] is None
