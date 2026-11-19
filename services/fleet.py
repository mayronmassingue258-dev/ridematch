"""
RideMatch Owner/Business — indicadores de frota (Python puro, sem base de dados).

Utilização = dias alugados ÷ dias disponíveis (dias do período menos os dias bloqueados pelo Dono).
Rentabilidade = valor líquido do Dono (do livro-razão) − despesas registadas. É sempre uma
ESTIMATIVA de gestão: só conta o que foi registado na plataforma; não é contabilidade oficial.
"""
import datetime

RENTED_STATUSES = ("confirmada", "em_curso", "concluida")


def _d(x):
    return x if isinstance(x, datetime.date) else datetime.date.fromisoformat(str(x)[:10])


def days_in_range(start, end_excl, period_start, period_end_excl):
    """Conjunto de dias de [start, end_excl) que caem dentro do período."""
    s, e = max(_d(start), period_start), min(_d(end_excl), period_end_excl)
    out = set()
    while s < e:
        out.add(s)
        s += datetime.timedelta(days=1)
    return out


def vehicle_stats(period_from, period_to, bookings, blocks, expenses, maintenance, ledger,
                  commission_rate=None, billing_active=True):
    """Indicadores de UM veículo no período [period_from, period_to] (inclusive).

    bookings:    [{id, start_date, end_date, status, total_price, discount_amount, driver_fee_amount}]
    blocks:      [{start_date, end_date, reason}]  (end_date inclusive)
    expenses:    [{amount, expense_date}]
    maintenance: [{cost, done_at}]
    ledger:      {booking_id: {"fee": comissão líquida, "net": valor líquido do Dono}}
    billing_active=False (fase de validação): o cliente paga diretamente ao Dono, por isso o líquido do Dono
    é a receita da reserva e a comissão é só uma ESTIMATIVA (commission_estimate), nunca um valor cobrado.
    """
    p_start = _d(period_from)
    p_end_excl = _d(period_to) + datetime.timedelta(days=1)
    period_days = (p_end_excl - p_start).days

    blocked, maint_days = set(), set()
    for b in blocks:
        days = days_in_range(b["start_date"], _d(b["end_date"]) + datetime.timedelta(days=1), p_start, p_end_excl)
        blocked |= days
        if b.get("reason") == "manutencao":
            maint_days |= days

    rented, counted = set(), []
    for b in bookings:
        if b["status"] not in RENTED_STATUSES:
            continue
        rented |= days_in_range(b["start_date"], b["end_date"], p_start, p_end_excl)
        if p_start <= _d(b["start_date"]) < p_end_excl:     # a receita conta no período em que a reserva começa
            counted.append(b)
    rented -= blocked
    available = period_days - len(blocked)

    gross = sum(round((b["total_price"] or 0) - (b["discount_amount"] or 0) + (b["driver_fee_amount"] or 0), 2)
                for b in counted)
    booking_gross = lambda b: round((b["total_price"] or 0) - (b["discount_amount"] or 0) + (b["driver_fee_amount"] or 0), 2)
    fee = sum((ledger.get(b["id"]) or {}).get("fee", 0) for b in counted)
    net = sum((ledger.get(b["id"]) or {}).get("net", 0) for b in counted)
    unpaid = [b for b in counted if b["id"] not in ledger]
    estimate = 0.0
    if billing_active:
        without_payment = len(unpaid)
    else:
        without_payment = 0
        net += sum(booking_gross(b) for b in unpaid)               # recebido diretamente pelo Dono
        estimate = sum(booking_gross(b) for b in unpaid) * (commission_rate or 0) / 100

    exp_total = sum(float(e["amount"] or 0) for e in expenses if p_start <= _d(e["expense_date"]) < p_end_excl)
    maint_total = sum(float(m["cost"] or 0) for m in maintenance
                      if m.get("cost") and m.get("done_at") and p_start <= _d(m["done_at"]) < p_end_excl)
    costs = round(exp_total + maint_total, 2)
    return {
        "period_days": period_days,
        "blocked_days": len(blocked),
        "maintenance_days": len(maint_days),
        "available_days": available,
        "rented_days": len(rented),
        "utilization": round(len(rented) / available * 100, 1) if available > 0 else None,
        "bookings": len(counted),
        "gross": round(gross, 2),
        "commission": round(fee, 2),
        "commission_estimate": round(estimate, 2),
        "net": round(net, 2),
        "expenses": round(exp_total, 2),
        "maintenance_costs": round(maint_total, 2),
        "costs": costs,
        "result": round(net - costs, 2),
        "bookings_without_payment": without_payment,
    }


def totals(rows):
    keys = ("period_days", "blocked_days", "available_days", "rented_days", "bookings", "gross", "commission", "commission_estimate",
            "net", "expenses", "maintenance_costs", "costs", "result", "bookings_without_payment")
    t = {k: round(sum(r[k] for r in rows), 2) for k in keys}
    t["utilization"] = round(t["rented_days"] / t["available_days"] * 100, 1) if t["available_days"] > 0 else None
    return t


# ---------------------------------------------------------------------------
# Calendário da frota: conflitos de disponibilidade
# ---------------------------------------------------------------------------
ACTIVE_BOOKING_STATUSES = ("pendente", "confirmada", "em_curso")


def find_conflicts(bookings, blocks, vehicle_status=None, today=None):
    """Conflitos de UM veículo, só com dados reais:
      * duas reservas ativas sobrepostas (pode acontecer com estados forçados pelo Admin ou dados antigos);
      * reserva ativa em dias bloqueados pelo Dono;
      * reserva confirmada a começar com o veículo marcado "em manutenção".
    As reservas usam fim exclusivo (o dia da devolução fica livre); os bloqueios usam fim inclusivo."""
    today = _d(today or datetime.date.today())
    active = sorted((b for b in bookings if b["status"] in ACTIVE_BOOKING_STATUSES), key=lambda b: str(b["start_date"]))
    out = []
    for i, a in enumerate(active):
        for b in active[i + 1:]:
            if _d(b["start_date"]) >= _d(a["end_date"]):
                break
            out.append({"type": "reservas_sobrepostas", "booking_ids": [a["id"], b["id"]],
                        "start": str(max(_d(a["start_date"]), _d(b["start_date"]))),
                        "end": str(min(_d(a["end_date"]), _d(b["end_date"])))})
        for bl in blocks:
            if _d(a["start_date"]) <= _d(bl["end_date"]) and _d(bl["start_date"]) < _d(a["end_date"]):
                out.append({"type": "reserva_em_bloqueio", "booking_ids": [a["id"]], "block_id": bl.get("id"),
                            "start": str(max(_d(a["start_date"]), _d(bl["start_date"]))),
                            "end": str(min(_d(a["end_date"]) - datetime.timedelta(days=1), _d(bl["end_date"])))})
        if vehicle_status == "manutencao" and a["status"] == "confirmada" and \
                today <= _d(a["start_date"]) <= today + datetime.timedelta(days=7):
            out.append({"type": "manutencao_com_reserva", "booking_ids": [a["id"]], "start": str(a["start_date"]),
                        "end": str(a["end_date"])})
    return out


def occupied_on(booking, day):
    """Uma reserva ocupa o veículo de start_date (inclusive) a end_date (exclusive)."""
    return _d(booking["start_date"]) <= _d(day) < _d(booking["end_date"])
