"""
RideMatch GPS — lógica de posições, trajetos e zonas (geofences), sem Flask nem base de dados.

Fontes de posição (nunca se inventam posições):
  * "telemovel": o telemóvel que está no carro envia a posição pelo browser ("Partilhar GPS").
  * "traccar":   um servidor Traccar (https://www.traccar.org) reencaminha as posições dos rastreadores
                 físicos (forward.url / forward.json). Ver parse_traccar_payload.

Fora de âmbito de propósito: corte remoto de motor / imobilização (exige autorização, auditoria e garantias
de segurança próprias — não existe nenhum comando para o dispositivo neste módulo).
"""
import datetime
import math
import re

KNOT_TO_KMH = 1.852
EARTH_RADIUS_M = 6371000.0


def haversine_m(lat1, lng1, lat2, lng2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(math.sqrt(a))


def valid_coords(lat, lng):
    try:
        lat, lng = float(lat), float(lng)
    except (TypeError, ValueError):
        return None
    if math.isnan(lat) or math.isnan(lng) or not (-90 <= lat <= 90 and -180 <= lng <= 180):
        return None
    if abs(lat) < 1e-6 and abs(lng) < 1e-6:      # (0,0) = rastreador sem sinal, não é uma posição real
        return None
    return round(lat, 6), round(lng, 6)


def _opt_float(value, lo, hi):
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return round(v, 2) if lo <= v <= hi and not math.isnan(v) else None


def _parse_time(value):
    """ISO 8601 (com ou sem fuso) -> 'AAAA-MM-DD HH:MM:SS' em UTC; None se inválido."""
    if not value:
        return None
    try:
        s = str(value).replace("Z", "+00:00")
        dt = datetime.datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo:
        dt = dt.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def clean_position(data, now=None):
    """Valida uma posição vinda do telemóvel. Devolve dict ou None."""
    coords = valid_coords(data.get("lat"), data.get("lng"))
    if not coords:
        return None
    now = now or datetime.datetime.utcnow()
    recorded = _parse_time(data.get("recorded_at")) or now.strftime("%Y-%m-%d %H:%M:%S")
    # hora do dispositivo muito no futuro ou muito antiga: usa a hora de receção
    rec_dt = datetime.datetime.fromisoformat(recorded)
    if rec_dt > now + datetime.timedelta(minutes=5) or rec_dt < now - datetime.timedelta(days=7):
        recorded = now.strftime("%Y-%m-%d %H:%M:%S")
    speed = _opt_float(data.get("speed_kmh"), 0, 400)
    if speed is None and data.get("speed_ms") is not None:
        ms = _opt_float(data.get("speed_ms"), 0, 120)
        speed = round(ms * 3.6, 2) if ms is not None else None
    return {"lat": coords[0], "lng": coords[1], "speed_kmh": speed,
            "heading": _opt_float(data.get("heading"), 0, 360), "accuracy_m": _opt_float(data.get("accuracy"), 0, 100000),
            "recorded_at": recorded}


def parse_traccar_payload(data, now=None):
    """Formato de reencaminhamento do Traccar (forward.json=true):
       {"position": {"latitude", "longitude", "speed" (nós), "course", "accuracy", "fixTime", "valid", ...},
        "device":   {"id", "uniqueId", "name", ...}}
    Devolve (unique_id, posição) — posição None quando o rastreador diz que a posição não é válida."""
    data = data or {}
    pos, dev = data.get("position") or {}, data.get("device") or {}
    unique_id = str(dev.get("uniqueId") or "").strip() or None
    if pos.get("valid") is False:
        return unique_id, None
    coords = valid_coords(pos.get("latitude"), pos.get("longitude"))
    if not coords:
        return unique_id, None
    speed = _opt_float(pos.get("speed"), 0, 250)
    return unique_id, clean_position({"lat": coords[0], "lng": coords[1],
                                      "speed_kmh": round(speed * KNOT_TO_KMH, 2) if speed is not None else None,
                                      "heading": pos.get("course"), "accuracy": pos.get("accuracy"),
                                      "recorded_at": pos.get("fixTime") or pos.get("deviceTime")}, now)


def should_store(last, new, min_seconds=15, min_meters=25):
    """Evita encher a base com pontos repetidos: guarda se passou tempo suficiente ou se o veículo se moveu."""
    if not last:
        return True
    try:
        dt = (datetime.datetime.fromisoformat(new["recorded_at"]) -
              datetime.datetime.fromisoformat(str(last["recorded_at"])[:19])).total_seconds()
    except ValueError:
        return True
    if dt < 0:
        return False                                   # posição atrasada (fora de ordem) já ultrapassada
    moved = haversine_m(float(last["lat"]), float(last["lng"]), new["lat"], new["lng"])
    return dt >= min_seconds or moved >= min_meters


def geofence_transitions(fences, inside_before, lat, lng):
    """fences: [{id, center_lat, center_lng, radius_m, alert_on}], inside_before: {fence_id: bool|None}.
    Devolve [(fence_id, 'entrada'|'saida'|None, inside_now)]. A primeira posição só fixa o estado (sem alerta)."""
    out = []
    for f in fences:
        inside = haversine_m(float(f["center_lat"]), float(f["center_lng"]), lat, lng) <= float(f["radius_m"])
        before = inside_before.get(f["id"])
        event = None
        if before is not None and before != inside:
            event = "entrada" if inside else "saida"
            if f.get("alert_on") not in ("ambos", event):
                event = None
        out.append((f["id"], event, inside))
    return out


def track_summary(points):
    """Distância (km), duração e velocidade máxima de um trajeto, só com os pontos reais recebidos."""
    if len(points) < 2:
        return {"points": len(points), "distance_km": 0.0, "duration_min": 0, "max_speed_kmh": None}
    dist = sum(haversine_m(float(a["lat"]), float(a["lng"]), float(b["lat"]), float(b["lng"]))
               for a, b in zip(points, points[1:]))
    t0 = datetime.datetime.fromisoformat(str(points[0]["recorded_at"])[:19])
    t1 = datetime.datetime.fromisoformat(str(points[-1]["recorded_at"])[:19])
    speeds = [float(p["speed_kmh"]) for p in points if p.get("speed_kmh") is not None]
    return {"points": len(points), "distance_km": round(dist / 1000, 2),
            "duration_min": int((t1 - t0).total_seconds() // 60), "max_speed_kmh": max(speeds) if speeds else None}


def _epoch_or_iso(value):
    """Hora no formato OsmAnd: segundos ou milissegundos desde 1970, ou ISO 8601."""
    if value in (None, ""):
        return None
    s = str(value).strip()
    if re.fullmatch(r"\d{9,13}", s):
        secs = int(s) / (1000 if len(s) == 13 else 1)
        return datetime.datetime.fromtimestamp(secs, datetime.timezone.utc).isoformat()
    return s


def parse_osmand(args, body=None, now=None):
    """Protocolo OsmAnd, usado pela app gratuita "Traccar Client" (Android/iOS), que transforma o telemóvel do
    carro num rastreador que funciona em segundo plano. Aceita os dois formatos que a app envia:
      * parâmetros: ?id=ID&lat=..&lon=..&timestamp=..&speed=(nós)&bearing=..&accuracy=..
      * JSON (versões recentes): {"device_id": ID, "location": {"timestamp", "coords": {latitude, longitude,
        speed (m/s), heading, accuracy}}}
    Devolve (device_id, posição|None)."""
    body = body if isinstance(body, dict) else {}
    loc = body.get("location")
    if isinstance(loc, list):
        loc = loc[-1] if loc else None
    if isinstance(loc, dict):
        coords = loc.get("coords") or {}
        dev = body.get("device_id") or body.get("id") or args.get("id") or args.get("deviceid")
        return (str(dev).strip() or None) if dev else None, clean_position({
            "lat": coords.get("latitude"), "lng": coords.get("longitude"), "speed_ms": coords.get("speed"),
            "heading": coords.get("heading"), "accuracy": coords.get("accuracy"),
            "recorded_at": _epoch_or_iso(loc.get("timestamp"))}, now)
    src = {**args, **{k: v for k, v in body.items() if not isinstance(v, (dict, list))}}
    dev = src.get("id") or src.get("deviceid")
    knots = _opt_float(src.get("speed"), 0, 250)
    return (str(dev).strip() or None) if dev else None, clean_position({
        "lat": src.get("lat"), "lng": src.get("lon") or src.get("lng"),
        "speed_kmh": round(knots * KNOT_TO_KMH, 2) if knots is not None else None,
        "heading": src.get("bearing") or src.get("heading"), "accuracy": src.get("accuracy"),
        "recorded_at": _epoch_or_iso(src.get("timestamp"))}, now)
