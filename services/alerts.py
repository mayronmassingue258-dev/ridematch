"""
RideMatch — alertas de gestão da frota (regras determinísticas, sem IA).

Cada alerta é gerado a partir de dados reais calculados pelo backend e explica os números que o justificam.
Nada é estimado ou inventado: sem dados suficientes, o alerta simplesmente não aparece.
Este módulo não toca na base de dados: recebe os factos já calculados e devolve a lista de alertas.
"""
import datetime

IDLE_DAYS = 14            # veículo publicado sem aluguer há pelo menos estes dias
REQUEST_WARN_HOURS = 6    # pedido por responder há mais de X horas
OCCUPANCY_DROP_POINTS = 15
MIN_PREVIOUS_OCCUPANCY = 20
SEVERITY_ORDER = {"alta": 0, "media": 1, "info": 2}


def _pt(iso):
    """'2026-06-20' -> '20/06/2026'."""
    d = datetime.date.fromisoformat(str(iso)[:10])
    return d.strftime("%d/%m/%Y")


def _days_between(a, b):
    return (datetime.date.fromisoformat(str(b)[:10]) - datetime.date.fromisoformat(str(a)[:10])).days


def build_alerts(facts, today=None):
    """facts = {
         "requests": [{id, vehicle, customer, created_at, hours_waiting, deadline_hours}],
         "vehicles": [{id, name, plate, published, created_or_published_at, last_rental_end, next_booking_start}],
         "occupancy": {"current": %|None, "previous": %|None},
         "cancellations": {"owner_current": n, "client_current": n, "client_previous": n},
         "negative_reviews": [{id, vehicle, rating, comment, created_at}],
         "documents": [{vehicle, plate, type_label, expires_at}],
         "maintenance": [{vehicle, plate, type_label, next_due_at}],
       }"""
    today = today or datetime.date.today()
    out = []

    for r in facts.get("requests", []):
        if r["hours_waiting"] < REQUEST_WARN_HOURS:
            continue
        left = max(0, round(r["deadline_hours"] - r["hours_waiting"]))
        out.append({"type": "pedido_pendente", "severity": "alta" if left <= 6 else "media",
                    "title": "Pedido por responder",
                    "message": f"{r['customer']} pediu {r['vehicle']} há {round(r['hours_waiting'])} h. "
                               f"Se não responder em {left} h, o pedido é cancelado automaticamente.",
                    "action": {"view": "bookings", "label": "Responder"}, "booking_id": r["id"]})

    for v in facts.get("vehicles", []):
        if not v.get("published") or v.get("next_booking_start"):
            continue
        since = v.get("last_rental_end") or v.get("created_or_published_at")
        if not since:
            continue
        idle = _days_between(since, today)
        if idle < IDLE_DAYS:
            continue
        what = (f"não é alugado há {idle} dias (última devolução a {_pt(v['last_rental_end'])})"
                if v.get("last_rental_end") else f"está publicado há {idle} dias e ainda não teve nenhum aluguer")
        out.append({"type": "veiculo_parado", "severity": "media", "title": "Veículo parado",
                    "message": f"{v['name']} ({v['plate']}) {what} e não tem reservas futuras. "
                               "Reveja o preço, as fotos ou a descrição do anúncio.",
                    "action": {"view": "vehicles", "label": "Ver anúncio"}, "vehicle_id": v["id"], "data": {"idle_days": idle}})

    occ = facts.get("occupancy") or {}
    cur, prev = occ.get("current"), occ.get("previous")
    if cur is not None and prev is not None and prev >= MIN_PREVIOUS_OCCUPANCY and prev - cur >= OCCUPANCY_DROP_POINTS:
        out.append({"type": "queda_ocupacao", "severity": "media", "title": "A ocupação da frota desceu",
                    "message": f"Nos últimos 30 dias a ocupação foi de {cur:.0f}%, contra {prev:.0f}% nos 30 dias anteriores "
                               f"({prev - cur:.0f} pontos a menos).",
                    "action": {"view": "profitability", "label": "Ver rentabilidade"}, "data": {"current": cur, "previous": prev}})

    canc = facts.get("cancellations") or {}
    if canc.get("owner_current", 0) >= 2:
        out.append({"type": "cancelamentos_dono", "severity": "alta", "title": "Cancelamentos feitos por si",
                    "message": f"Cancelou {canc['owner_current']} reservas confirmadas nos últimos 30 dias. "
                               "Os cancelamentos do Dono contam na reputação pública. Use os bloqueios de datas para evitar pedidos impossíveis.",
                    "action": {"view": "calendar", "label": "Abrir calendário"}})
    if canc.get("client_current", 0) >= 3 and canc["client_current"] > canc.get("client_previous", 0):
        out.append({"type": "cancelamentos_clientes", "severity": "info", "title": "Mais cancelamentos de clientes",
                    "message": f"{canc['client_current']} reservas confirmadas foram canceladas por clientes nos últimos 30 dias "
                               f"(contra {canc.get('client_previous', 0)} nos 30 dias anteriores).",
                    "action": {"view": "bookings", "label": "Ver reservas"}})

    for rv in facts.get("negative_reviews", []):
        out.append({"type": "avaliacao_negativa", "severity": "media", "title": "Avaliação negativa sem resposta",
                    "message": f"{rv['vehicle']} recebeu {rv['rating']}★"
                               + (f": \"{rv['comment'][:90]}\"" if rv.get("comment") else "") + ". Responder mostra cuidado aos próximos clientes.",
                    "action": {"view": "reviews", "label": "Responder"}, "review_id": rv["id"]})

    for doc in facts.get("documents", []):
        days = _days_between(today, doc["expires_at"])
        expired = days < 0
        out.append({"type": "documento_expira", "severity": "alta" if days <= 7 else "media",
                    "title": "Documento expirado" if expired else "Documento a expirar",
                    "message": f"{doc['type_label']} de {doc['vehicle']} ({doc['plate']}) "
                               + (f"expirou a {_pt(doc['expires_at'])}." if expired else f"expira a {_pt(doc['expires_at'])} (daqui a {days} dias).")
                               + " Envie o documento renovado para manter o selo.",
                    "action": {"view": "vehicles", "label": "Enviar documento"}})

    for m in facts.get("maintenance", []):
        days = _days_between(today, m["next_due_at"])
        out.append({"type": "manutencao", "severity": "alta" if days < 0 else "media",
                    "title": "Manutenção em atraso" if days < 0 else "Manutenção próxima",
                    "message": f"{m['type_label']} de {m['vehicle']} ({m['plate']}) "
                               + (f"devia ter sido feita a {_pt(m['next_due_at'])} ({-days} dias de atraso)." if days < 0
                                  else f"está prevista para {_pt(m['next_due_at'])} (daqui a {days} dias)."),
                    "action": {"view": "maintenance", "label": "Ver manutenção"}})

    return sorted(out, key=lambda a: SEVERITY_ORDER[a["severity"]])
