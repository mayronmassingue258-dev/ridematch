"""
RideMatch — operação diária de uma Rent-a-Car (regras puras, sem base de dados).

  - today_board: o ecrã da manhã ("o que tenho hoje?") — levantamentos e devoluções de hoje e amanhã,
    devoluções atrasadas, levantamentos falhados (possível no-show) e carros disponíveis agora por categoria;
  - reprice_period: novo valor quando se prolonga/encurta um aluguer, mantendo o preço por dia combinado.

Datas: as reservas usam [início, fim) — o dia de devolução fica livre para o cliente seguinte; os bloqueios
do Dono são inclusivos nas duas pontas.
"""
import datetime
import re

SOURCES = {"online": "Online (RideMatch)", "balcao": "Balcão", "telefone": "Telefone", "whatsapp": "WhatsApp",
           "widget": "Site / widget", "broker": "Broker / agência", "outro": "Outro"}
MANUAL_SOURCES = ("balcao", "telefone", "whatsapp", "widget", "broker", "outro")
ACTIVE = ("pendente", "confirmada", "em_curso")
TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def clean_time(value):
    """'9:5' / '09:05' / '' → '09:05' ou None. Levanta ValueError se não for uma hora válida."""
    if value in (None, ""):
        return None
    v = str(value).strip()
    m = re.match(r"^(\d{1,2}):(\d{1,2})$", v)
    if m:
        v = f"{int(m.group(1)):02d}:{int(m.group(2)):02d}"
    if not TIME_RE.match(v):
        raise ValueError("Hora inválida (use HH:MM, ex: 09:30).")
    return v


def _d(v):
    return v if isinstance(v, datetime.date) else datetime.date.fromisoformat(str(v)[:10])


def _covers(b, day):
    return _d(b["start_date"]) <= day < _d(b["end_date"])


def today_board(bookings, vehicles, blocks, today, now_hm):
    """bookings: reservas da frota (dicts com id, vehicle_id, status, start_date, end_date, pickup_time, return_time,
    customer_name, customer_phone, vehicle_name, plate, source). vehicles: {id, name, marca, plate, category, status}.
    blocks: {vehicle_id, start_date, end_date}. now_hm: 'HH:MM' (hora local)."""
    tomorrow = today + datetime.timedelta(days=1)
    item = lambda b, when, hm: {"booking_id": b["id"], "when": when, "time": hm, "status": b["status"],
                                "customer_name": b.get("customer_name"), "customer_phone": b.get("customer_phone"),
                                "vehicle_id": b["vehicle_id"], "vehicle_name": b.get("vehicle_name"),
                                "plate": b.get("plate"), "source": b.get("source"),
                                "start_date": str(b["start_date"])[:10], "end_date": str(b["end_date"])[:10],
                                "pickup_time": b.get("pickup_time"), "return_time": b.get("return_time")}
    pickups, returns, overdue, missed = [], [], [], []
    for b in bookings:
        st, s, e = b["status"], _d(b["start_date"]), _d(b["end_date"])
        if st == "confirmada":
            if s in (today, tomorrow):
                pickups.append(item(b, "hoje" if s == today else "amanhã", b.get("pickup_time")))
            elif s < today:
                missed.append({**item(b, "atrasado", b.get("pickup_time")), "days_late": (today - s).days})
        if st in ("confirmada", "em_curso") and e in (today, tomorrow):
            returns.append(item(b, "hoje" if e == today else "amanhã", b.get("return_time")))
        if st == "em_curso":
            late_day = e < today
            late_hour = e == today and b.get("return_time") and b["return_time"] < now_hm
            if late_day or late_hour:
                overdue.append({**item(b, "atrasada", b.get("return_time")), "days_late": (today - e).days})
    key = lambda x: (x["when"] != "hoje", x["time"] or "99:99")
    pickups.sort(key=key)
    returns.sort(key=key)
    overdue.sort(key=lambda x: -x["days_late"])
    returns = [r for r in returns if r["booking_id"] not in {o["booking_id"] for o in overdue}]
    busy = {b["vehicle_id"] for b in bookings if b["status"] in ("confirmada", "em_curso") and _covers(b, today)}
    busy |= {b["vehicle_id"] for b in bookings if b["status"] == "em_curso"}          # ainda não devolvido
    busy |= {bl["vehicle_id"] for bl in blocks if _d(bl["start_date"]) <= today <= _d(bl["end_date"])}
    by_cat = {}
    for v in vehicles:
        if v["id"] in busy or v.get("status") in ("manutencao", "inativo"):
            continue
        by_cat.setdefault(v.get("category") or "outro", []).append(
            {"id": v["id"], "name": f"{v.get('marca') or ''} {v['name']}".strip(), "plate": v["plate"]})
    return {"pickups": pickups, "returns": returns, "overdue": overdue, "missed_pickups": missed,
            "available": [{"category": c, "count": len(vs), "vehicles": vs} for c, vs in sorted(by_cat.items())],
            "available_total": sum(len(vs) for vs in by_cat.values()),
            "fleet_total": len(vehicles)}


def reprice_period(total_price, driver_fee, old_days, new_days):
    """Prolongar/encurtar mantendo o preço por dia combinado (e o do motorista, se houver)."""
    old_days = max(1, int(old_days))
    per_day = float(total_price or 0) / old_days
    per_day_driver = float(driver_fee or 0) / old_days
    return round(per_day * new_days, 2), round(per_day_driver * new_days, 2)
