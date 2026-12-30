"""Fase G — finanças da frota: multas ligadas ao contrato, taxas de falta e relatório por canal.

Funções puras (sem base de dados): o app.py lê as linhas e chama estas regras, para que os testes as possam
verificar diretamente.
"""
import datetime

# Tipos de multa. "no_periodo" = a infração tem de ter acontecido durante o aluguer (é isso que a liga ao contrato);
# as outras são cobradas na devolução e só precisam da reserva.
FINE_KINDS = {
    "transito": {"label": "Infração de trânsito", "no_periodo": True},
    "estacionamento": {"label": "Estacionamento", "no_periodo": True},
    "portagem": {"label": "Portagem não paga", "no_periodo": True},
    "combustivel": {"label": "Combustível em falta", "no_periodo": False},
    "limpeza": {"label": "Limpeza", "no_periodo": False},
    "atraso": {"label": "Atraso na devolução", "no_periodo": False},
    "km_extra": {"label": "Quilómetros a mais", "no_periodo": False},
    "outro": {"label": "Outro", "no_periodo": False},
}
PAY_METHODS = {"dinheiro": "Dinheiro", "mpesa": "M-Pesa", "emola": "e-Mola", "transferencia": "Transferência",
               "caucao": "Descontada da caução"}
CHANNELS = {"online": "RideMatch (online)", "balcao": "Balcão", "telefone": "Telefone", "whatsapp": "WhatsApp",
            "widget": "Site / widget", "broker": "Broker", "outro": "Outro"}
FINE_DUE_DAYS = 15
NO_SHOW_PCT = (0, 100)


class FinanceError(ValueError):
    def __init__(self, msg, field=None):
        super().__init__(msg)
        self.field = field


def _day(value, field, label):
    try:
        return datetime.date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        raise FinanceError(f"Indique {label} (AAAA-MM-DD).", field)


def check_fine(kind, occurred_at, booking_start, booking_end, today, due_date=None):
    """Valida o tipo, a data da infração (dentro do aluguer, quando o tipo o exige) e o prazo de pagamento.
    Devolve (kind, occurred_at ISO ou None, due_date ISO)."""
    if kind not in FINE_KINDS:
        raise FinanceError("Escolha o tipo de multa.", "kind")
    start, end = _day(booking_start, "booking_id", "a reserva"), _day(booking_end, "booking_id", "a reserva")
    occ = None
    if occurred_at:
        occ = _day(occurred_at, "occurred_at", "a data da infração")
        if occ > today:
            raise FinanceError("A data da infração não pode ser no futuro.", "occurred_at")
    if FINE_KINDS[kind]["no_periodo"]:
        if not occ:
            raise FinanceError("Indique a data da infração: é ela que mostra que aconteceu durante o aluguer.", "occurred_at")
        # o dia da devolução conta (o carro só volta a meio do dia)
        if occ < start or occ > end:
            raise FinanceError(
                f"A infração foi a {occ.strftime('%d/%m/%Y')}, fora do aluguer ({start.strftime('%d/%m/%Y')} a "
                f"{end.strftime('%d/%m/%Y')}). Pelo contrato só pode ser atribuída a este cliente uma infração desse período.",
                "occurred_at")
    if due_date:
        due = _day(due_date, "due_date", "o prazo de pagamento")
        if due < today:
            raise FinanceError("O prazo de pagamento não pode ser no passado.", "due_date")
    else:
        due = today + datetime.timedelta(days=FINE_DUE_DAYS)
    return kind, occ.isoformat() if occ else None, due.isoformat()


def no_show_fee(policy, base):
    """Taxa de falta (cliente não apareceu) pela política da frota: % do aluguer. 0 sem regra."""
    pct = (policy or {}).get("no_show_fee_pct")
    if not pct:
        return 0.0
    return round(max(0.0, float(base)) * float(pct) / 100, 2)


def booking_value(b):
    """Valor de uma reserva para os relatórios: aluguer − desconto + motorista + extras e seguro (sem caução nem entrega)."""
    g = lambda k: float(b.get(k) or 0)
    return round(g("total_price") - g("discount_amount") + g("driver_fee_amount") + g("extras_amount"), 2)


def _days(b):
    try:
        return max(1, (datetime.date.fromisoformat(str(b["end_date"])[:10]) - datetime.date.fromisoformat(str(b["start_date"])[:10])).days)
    except (TypeError, ValueError, KeyError):
        return 0


def channel_report(bookings):
    """Agrupa as reservas por canal de venda. Conta como venda as reservas confirmadas, em curso ou concluídas;
    mostra à parte cancelamentos e faltas e as taxas que geraram."""
    out = {}
    for b in bookings:
        ch = b.get("source") or "online"
        if ch not in CHANNELS:
            ch = "outro"
        r = out.setdefault(ch, {"channel": ch, "label": CHANNELS[ch], "requests": 0, "bookings": 0, "days": 0, "value": 0.0,
                                "cancelled": 0, "no_shows": 0, "fees": 0.0})
        r["requests"] += 1
        st = b.get("status")
        if st in ("confirmada", "em_curso", "concluida"):
            r["bookings"] += 1
            r["days"] += _days(b)
            r["value"] += booking_value(b)
        elif st == "cancelada":
            r["cancelled"] += 1
        elif st == "no_show":
            r["no_shows"] += 1
        if st in ("cancelada", "no_show") and b.get("fee_status") != "perdoada":
            r["fees"] += float(b.get("cancellation_fee") or 0)
    rows = sorted(out.values(), key=lambda r: (-r["value"], r["label"]))
    total_value = sum(r["value"] for r in rows)
    for r in rows:
        r["value"] = round(r["value"], 2)
        r["fees"] = round(r["fees"], 2)
        r["avg"] = round(r["value"] / r["bookings"], 2) if r["bookings"] else 0.0
        r["share"] = round(100 * r["value"] / total_value, 1) if total_value else 0.0
        lost = r["cancelled"] + r["no_shows"]
        r["loss_rate"] = round(100 * lost / r["requests"], 1) if r["requests"] else 0.0
    tot = {k: sum(r[k] for r in rows) for k in ("requests", "bookings", "days", "cancelled", "no_shows")}
    tot["value"] = round(total_value, 2)
    tot["fees"] = round(sum(r["fees"] for r in rows), 2)
    tot["avg"] = round(total_value / tot["bookings"], 2) if tot["bookings"] else 0.0
    online = next((r for r in rows if r["channel"] == "online"), None)
    tot["ridematch_value"] = online["value"] if online else 0.0
    tot["ridematch_share"] = online["share"] if online else 0.0
    return rows, tot


def overdue(due_date, today):
    try:
        return bool(due_date) and datetime.date.fromisoformat(str(due_date)[:10]) < today
    except ValueError:
        return False
