"""Fase F — tarifas de cada frota: épocas (preço por época), extras, seguros, idade mínima e política de cancelamento.

Funções puras (sem base de dados) para poderem ser testadas sozinhas. O app.py lê as linhas da base e passa-as aqui.
"""
import datetime


class TariffError(ValueError):
    def __init__(self, message, field=None):
        super().__init__(message)
        self.field = field


EXTRA_KINDS = ("extra", "seguro")
CHARGES = {"dia": "por dia", "reserva": "por reserva"}
SEASON_PCT = (-50, 200)        # época baixa até −50 %, época alta até +200 % (ex: fim de ano)
MIN_AGE = (18, 30)
LICENSE_YEARS = (0, 10)
CANCEL_HOURS = (0, 720)        # até 30 dias antes


def _txt(value, limit):
    return " ".join(str(value or "").split())[:limit]


def _date(value, field, label):
    try:
        return datetime.date.fromisoformat(str(value or "")[:10])
    except ValueError:
        raise TariffError(f"Indique {label}.", field) from None


def _num(value, field, label, lo, hi, integer=False):
    try:
        n = float(str(value).replace(",", ".").replace(" ", "")) if value not in (None, "") else None
    except ValueError:
        n = None
    if n is None or n != n or not (lo <= n <= hi):
        raise TariffError(f"Indique {label} entre {lo:g} e {hi:g}.", field)
    if integer and n != int(n):
        raise TariffError(f"Indique {label} sem casas decimais.", field)
    return int(n) if integer else round(n, 2)


def clean_season(data):
    name = _txt(data.get("name"), 60)
    if len(name) < 2:
        raise TariffError("Dê um nome à época (ex: Época alta — fim de ano).", "name")
    start = _date(data.get("start_date"), "start_date", "a data de início")
    end = _date(data.get("end_date"), "end_date", "a data de fim")
    if end < start:
        raise TariffError("A data de fim tem de ser igual ou depois da de início.", "end_date")
    if (end - start).days > 366:
        raise TariffError("Uma época pode durar no máximo um ano. Para preços fixos, mude o preço do carro.", "end_date")
    pct = _num(data.get("pct"), "pct", "a variação do preço (%)", *SEASON_PCT)
    if pct == 0:
        raise TariffError("Uma época de 0 % não muda nada. Use, por exemplo, +20 (alta) ou −10 (baixa).", "pct")
    vid = data.get("vehicle_id")
    vid = int(vid) if vid not in (None, "", "todos", 0, "0") else None
    return {"name": name, "start_date": start.isoformat(), "end_date": end.isoformat(), "pct": pct, "vehicle_id": vid}


def clean_extra(data):
    kind = data.get("kind") or "extra"
    if kind not in EXTRA_KINDS:
        raise TariffError("Escolha se é um extra ou um seguro.", "kind")
    name = _txt(data.get("name"), 60)
    if len(name) < 2:
        raise TariffError("Dê um nome (ex: Cadeira de bebé, Seguro contra todos os riscos).", "name")
    price = _num(data.get("price"), "price", "o preço (MT)", 0, 1_000_000)
    charge = data.get("charge") or "dia"
    if charge not in CHARGES:
        raise TariffError("Escolha se o preço é por dia ou por reserva.", "charge")
    excess = None
    if kind == "seguro" and data.get("excess_amount") not in (None, ""):
        excess = _num(data.get("excess_amount"), "excess_amount", "a franquia (MT)", 0, 10_000_000)
    max_qty = 1 if kind == "seguro" else _num(data.get("max_qty") or 1, "max_qty", "a quantidade máxima", 1, 10, integer=True)
    return {"kind": kind, "name": name, "description": _txt(data.get("description"), 200) or None, "price": price,
            "charge": charge, "excess_amount": excess, "max_qty": max_qty}


def clean_policy(data):
    min_age = data.get("min_age")
    min_age = _num(min_age, "min_age", "a idade mínima", *MIN_AGE, integer=True) if min_age not in (None, "", 0, "0") else None
    years = data.get("min_license_years")
    years = _num(years, "min_license_years", "os anos de carta", *LICENSE_YEARS, integer=True) \
        if years not in (None, "", 0, "0") else None
    hours = _num(data.get("cancel_free_hours") if data.get("cancel_free_hours") not in (None, "") else 0,
                 "cancel_free_hours", "as horas de cancelamento grátis", *CANCEL_HOURS, integer=True)
    fee = _num(data.get("cancel_fee_pct") if data.get("cancel_fee_pct") not in (None, "") else 0,
               "cancel_fee_pct", "a percentagem cobrada (%)", 0, 100)
    if hours and not fee:
        raise TariffError("Indique quanto o cliente paga se cancelar fora do prazo (ex: 50 %).", "cancel_fee_pct")
    if fee and not hours:
        raise TariffError("Indique até quantas horas antes o cancelamento é grátis (ex: 48).", "cancel_free_hours")
    no_show = _num(data.get("no_show_fee_pct") if data.get("no_show_fee_pct") not in (None, "") else 0,
                   "no_show_fee_pct", "a taxa de falta (%)", 0, 100)
    return {"min_age": min_age, "min_license_years": years, "cancel_free_hours": hours, "cancel_fee_pct": fee,
            "cancel_note": _txt(data.get("cancel_note"), 300) or None, "no_show_fee_pct": no_show}


def pick_season(day, seasons, vehicle_id=None):
    """A época que vale num dia: a específica do carro ganha à de toda a frota; entre iguais, a mais recente."""
    best = None
    for s in seasons:
        if not s.get("active", 1) or (s.get("vehicle_id") and s["vehicle_id"] != vehicle_id):
            continue
        if s["start_date"] <= day.isoformat() <= s["end_date"]:
            key = (1 if s.get("vehicle_id") else 0, s.get("id") or 0)
            if best is None or key > best[0]:
                best = (key, s)
    return best[1] if best else None


def season_total(price_per_day, start, end, seasons, vehicle_id=None):
    """Preço do aluguer dia a dia (noite a noite) com as épocas. Devolve (total, nota, detalhe)."""
    price = float(price_per_day)
    days = max(1, (end - start).days)
    total, used = 0.0, {}
    for i in range(days):
        d = start + datetime.timedelta(days=i)
        s = pick_season(d, seasons, vehicle_id)
        pct = float(s["pct"]) if s else 0.0
        total += round(price * (1 + pct / 100), 2)
        if s:
            u = used.setdefault(s["name"], {"name": s["name"], "pct": pct, "days": 0})
            u["days"] += 1
    detail = list(used.values())
    note = "; ".join(f"{u['name']} {u['pct']:+g}% ({u['days']} dia{'s' if u['days'] != 1 else ''})" for u in detail) or None
    return round(total, 2), note, detail


def extra_amount(extra, qty, days):
    return round(float(extra["price"]) * qty * (days if extra["charge"] == "dia" else 1), 2)


def choose_extras(available, wanted, insurance_id, days):
    """available: extras ativos da frota. wanted: [{id, qty}]. Devolve as linhas a gravar na reserva."""
    by_id = {int(x["id"]): x for x in available}
    lines, seen = [], set()
    for w in wanted or []:
        try:
            eid, qty = int(w.get("id")), int(w.get("qty") or 1)
        except (TypeError, ValueError, AttributeError):
            raise TariffError("Extra inválido.", "extras") from None
        x = by_id.get(eid)
        if not x or x["kind"] != "extra":
            raise TariffError("Um dos extras escolhidos já não está disponível. Atualize a página.", "extras")
        if eid in seen or qty < 1:
            continue
        if qty > int(x["max_qty"] or 1):
            raise TariffError(f"{x['name']}: no máximo {x['max_qty']}.", "extras")
        seen.add(eid)
        lines.append({"extra_id": eid, "kind": "extra", "name": x["name"], "price": float(x["price"]), "charge": x["charge"],
                      "qty": qty, "amount": extra_amount(x, qty, days), "excess_amount": None})
    if insurance_id not in (None, "", 0, "0"):
        x = by_id.get(int(insurance_id)) if str(insurance_id).isdigit() else None
        if not x or x["kind"] != "seguro":
            raise TariffError("O seguro escolhido já não está disponível. Atualize a página.", "insurance_id")
        lines.append({"extra_id": int(x["id"]), "kind": "seguro", "name": x["name"], "price": float(x["price"]),
                      "charge": x["charge"], "qty": 1, "amount": extra_amount(x, 1, days), "excess_amount": x["excess_amount"]})
    return lines


def recompute_lines(lines, days):
    """Depois de mudar as datas: os extras "por dia" acompanham os dias."""
    return [{**x, "amount": extra_amount(x, int(x["qty"] or 1), days)} for x in lines]


def years_between(born, on):
    return on.year - born.year - ((on.month, on.day) < (born.month, born.day))


def check_driver(policy, birth_date, license_issued_at, start):
    """Idade mínima e anos de carta no dia do levantamento. Devolve None ou (mensagem, campo)."""
    if not policy:
        return None
    if policy.get("min_age"):
        if not birth_date:
            return (f"Esta frota pede {policy['min_age']} anos no mínimo: indique a sua data de nascimento.", "birth_date")
        if years_between(birth_date, start) < int(policy["min_age"]):
            return (f"Esta frota só aluga a condutores com {policy['min_age']} anos ou mais "
                    "(pode reservar com motorista, se o carro tiver).", "birth_date")
    if policy.get("min_license_years"):
        if not license_issued_at:
            return (f"Esta frota pede carta há {policy['min_license_years']} ano(s) ou mais: indique a data de emissão da carta.",
                    "license_issued_at")
        if years_between(license_issued_at, start) < int(policy["min_license_years"]):
            return (f"Esta frota pede carta de condução há {policy['min_license_years']} ano(s) ou mais.", "license_issued_at")
    return None


def cancellation_fee(policy, start_at, now, base_amount):
    """Taxa de cancelamento do cliente: grátis até X horas antes; depois, Y % do aluguer. Devolve (taxa, horas_que_faltam)."""
    hours_left = (start_at - now).total_seconds() / 3600
    if not policy or not policy.get("cancel_free_hours") or not policy.get("cancel_fee_pct"):
        return 0.0, hours_left
    if hours_left >= float(policy["cancel_free_hours"]):
        return 0.0, hours_left
    return round(float(base_amount) * float(policy["cancel_fee_pct"]) / 100, 2), hours_left


def policy_text(policy):
    """Frases curtas para a ficha do carro, o pedido e o contrato."""
    if not policy:
        return []
    out = []
    if policy.get("min_age"):
        out.append(f"Condutor com {policy['min_age']} anos ou mais.")
    if policy.get("min_license_years"):
        out.append(f"Carta de condução há {policy['min_license_years']} ano(s) ou mais.")
    if policy.get("cancel_free_hours") and policy.get("cancel_fee_pct"):
        out.append(f"Cancelamento grátis até {policy['cancel_free_hours']} h antes do levantamento; depois disso, "
                   f"o cliente paga {policy['cancel_fee_pct']:g}% do aluguer.")
    if policy.get("no_show_fee_pct"):
        out.append(f"Se não comparecer no levantamento sem avisar, o cliente paga {float(policy['no_show_fee_pct']):g}% do aluguer.")
    if policy.get("cancel_note"):
        out.append(policy["cancel_note"])
    return out
