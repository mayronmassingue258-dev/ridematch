"""
RideMatch — entrega (check-out) e devolução (check-in) ao balcão: cálculo dos extras e acerto da caução.

Regras puras e explicáveis (cada linha diz porquê). Os valores por defeito são configuráveis por frota
("Regras de devolução") e podem ser ajustados em cada devolução — a decisão final é sempre da equipa.
"""
import datetime
import math

FUEL_ORDER = ["vazio", "1/4", "1/2", "3/4", "cheio"]
DEPOSIT_METHODS = {"dinheiro": "Dinheiro", "mpesa": "M-Pesa", "emola": "e-Mola", "tpa": "Cartão / TPA",
                   "transferencia": "Transferência bancária", "outro": "Outro"}
DEFAULT_RULES = {
    "late_grace_hours": 1,          # tolerância antes de cobrar atraso
    "km_per_day": None,             # km incluídos por dia (None = ilimitado)
    "extra_km_fee": 0,              # MT por km a mais
    "fuel_fee_per_quarter": 0,      # MT por cada 1/4 de depósito em falta
    "default_return_time": "12:00",  # hora de devolução quando a reserva não tem hora
}


def clean_rules(data, base=None):
    """Valida as regras de devolução de uma frota. Levanta ValueError(campo, mensagem)."""
    out = dict(base or DEFAULT_RULES)

    def num(k, lo, hi, allow_none=False, integer=False):
        if k not in data:
            return
        v = data[k]
        if v in (None, ""):
            if allow_none:
                out[k] = None
                return
            raise ValueError(k, "Indique um valor.")
        try:
            v = int(v) if integer else round(float(v), 2)
        except (TypeError, ValueError):
            raise ValueError(k, "Valor inválido.")
        if not lo <= v <= hi:
            raise ValueError(k, f"Deve estar entre {lo} e {hi}.")
        out[k] = v
    num("late_grace_hours", 0, 48, integer=True)
    num("km_per_day", 1, 5000, allow_none=True, integer=True)
    num("extra_km_fee", 0, 10000)
    num("fuel_fee_per_quarter", 0, 100000)
    if "default_return_time" in data:
        t = str(data["default_return_time"] or "").strip()
        if len(t) != 5 or t[2] != ":" or not (t[:2].isdigit() and t[3:].isdigit()) or int(t[:2]) > 23 or int(t[3:]) > 59:
            raise ValueError("default_return_time", "Hora inválida (HH:MM).")
        out["default_return_time"] = t
    return out


def _money(v):
    return round(float(v or 0) + 1e-9, 2)


def compute_extras(*, end_date, return_time, returned_at, days, total_price, km_out, km_in, fuel_out, fuel_in,
                   rules, km_per_day_vehicle=None, damages=(), other=()):
    """Devolve {"lines": [{kind, label, detail, amount}], "total", "late_hours", "km_driven", ...}.
    end_date: data prevista (date); return_time 'HH:MM' ou None; returned_at: datetime local da devolução."""
    rules = {**DEFAULT_RULES, **(rules or {})}
    lines = []
    days = max(1, int(days))
    daily = float(total_price or 0) / days
    planned = datetime.datetime.combine(end_date, datetime.time.fromisoformat(return_time or rules["default_return_time"]))
    late_hours = max(0.0, (returned_at - planned).total_seconds() / 3600)
    late_days = math.ceil((late_hours - rules["late_grace_hours"]) / 24) if late_hours > rules["late_grace_hours"] else 0
    if late_days:
        lines.append({"kind": "atraso", "label": "Atraso na devolução",
                      "detail": f"{late_hours:.1f} h depois do previsto (tolerância {rules['late_grace_hours']} h) → "
                                f"{late_days} dia(s) extra a MT {daily:,.2f}".replace(",", " "),
                      "amount": _money(late_days * daily)})
    km_driven = None
    if km_out is not None and km_in is not None:
        km_driven = int(km_in) - int(km_out)
        per_day = km_per_day_vehicle or rules["km_per_day"]
        if per_day and rules["extra_km_fee"]:
            included = per_day * days
            extra = max(0, km_driven - included)
            if extra:
                lines.append({"kind": "km", "label": "Quilómetros a mais",
                              "detail": f"{km_driven} km feitos, {included} incluídos ({per_day}/dia) → {extra} km a "
                                        f"MT {rules['extra_km_fee']:g}", "amount": _money(extra * rules["extra_km_fee"])})
    if fuel_out in FUEL_ORDER and fuel_in in FUEL_ORDER:
        missing = FUEL_ORDER.index(fuel_out) - FUEL_ORDER.index(fuel_in)
        if missing > 0 and rules["fuel_fee_per_quarter"]:
            lines.append({"kind": "combustivel", "label": "Combustível em falta",
                          "detail": f"Entregue com {fuel_out}, devolvido com {fuel_in} → {missing}/4 de depósito",
                          "amount": _money(missing * rules["fuel_fee_per_quarter"])})
    for kind, items, label in (("dano", damages, "Dano"), ("outro", other, "Extra")):
        for it in items or []:
            desc = " ".join(str(it.get("description") or "").split())[:200]
            amount = _money(it.get("amount"))
            if not desc and not amount:
                continue
            if amount < 0 or amount > 10_000_000:
                raise ValueError("amount", "Valor de um extra inválido.")
            lines.append({"kind": kind, "label": label, "detail": desc or label, "amount": amount})
    return {"lines": lines, "total": _money(sum(x["amount"] for x in lines)), "late_hours": round(late_hours, 1),
            "late_days": late_days, "km_driven": km_driven, "planned_return": planned.strftime("%Y-%m-%d %H:%M")}


def settle_deposit(deposit_received, extras_total, retain=None):
    """Quanto da caução fica retido, quanto se devolve e quanto o cliente ainda deve."""
    dep = _money(deposit_received)
    retained = min(dep, _money(extras_total)) if retain in (None, "") else min(dep, max(0.0, _money(retain)))
    return {"deposit": dep, "retained": _money(retained), "to_return": _money(dep - retained),
            "balance_due": _money(max(0.0, _money(extras_total) - retained))}
