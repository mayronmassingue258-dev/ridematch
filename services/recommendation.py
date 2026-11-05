"""
RideMatch SmartMatch — motor de recomendação (regras determinísticas, sem IA).

Princípios:
  * Requisitos obrigatórios (lugares, datas livres, motorista, terreno 4x4, província, carga,
    bagagem, orçamento máximo) são FILTROS: nenhuma pontuação os ultrapassa.
  * Dados que o Dono não indicou (ex: espaço de bagagem) nunca são assumidos: o veículo vai para
    o grupo "possível — confirme com o Dono", nunca para as recomendações principais.
  * Todas as justificações são construídas a partir dos dados reais do veículo.

Este módulo não toca na base de dados nem no Flask: recebe veículos (dicts) e devolve o
resultado. Isso permite testá-lo isoladamente e, mais tarde, alimentá-lo a partir de um pedido
em linguagem natural (Fase 4) sem mudar as regras.
"""
import datetime
import json
import os

PURPOSES = {
    "cidade": "uso na cidade",
    "viagem": "viagem longa / estrada",
    "grupo": "transporte de grupo ou funcionários",
    "familia": "família / turismo",
    "evento": "evento, casamento ou serviço executivo",
    "carga": "mudança ou transporte de mercadorias",
    "obra": "obra, campo ou mato",
}
TERRAINS = {"asfalto": "estrada alcatroada", "terra": "estrada de terra batida", "todo_terreno": "areia, mato ou lama"}
DRIVER_OPTIONS = ("com", "sem", "indiferente")

CATEGORY_LABELS = {"hatchback": "Hatchback", "sedan": "Sedan", "suv": "SUV", "pickup": "Pickup",
                   "carrinha": "Carrinha", "minivan": "Minivan", "minibus": "Minibus / Hiace",
                   "autocarro": "Autocarro / Coaster", "camiao": "Camião", "coupe": "Coupé",
                   "cabrio": "Convertível", "outro": "Outro"}

# Adequação de cada carroçaria a cada finalidade (0 a 1). É só uma das componentes da pontuação.
CATEGORY_FIT = {
    "cidade":  {"hatchback": 1, "sedan": .9, "suv": .7, "coupe": .7, "cabrio": .6, "minivan": .6, "pickup": .5,
                "carrinha": .4, "minibus": .3, "autocarro": .1, "camiao": .1, "outro": .5},
    "viagem":  {"suv": 1, "sedan": .9, "minivan": .9, "pickup": .8, "minibus": .8, "autocarro": .7, "hatchback": .6,
                "carrinha": .6, "coupe": .6, "cabrio": .5, "camiao": .2, "outro": .5},
    "grupo":   {"minibus": 1, "autocarro": 1, "minivan": .9, "carrinha": .7, "suv": .6, "sedan": .3, "pickup": .3,
                "hatchback": .2, "camiao": .1, "coupe": .1, "cabrio": .1, "outro": .4},
    "familia": {"suv": 1, "minivan": 1, "sedan": .8, "minibus": .7, "hatchback": .6, "pickup": .6, "cabrio": .6,
                "carrinha": .5, "coupe": .4, "autocarro": .4, "camiao": .1, "outro": .5},
    "evento":  {"sedan": 1, "cabrio": .9, "coupe": .9, "suv": .9, "minivan": .7, "minibus": .6, "autocarro": .5,
                "hatchback": .4, "pickup": .3, "carrinha": .3, "camiao": .1, "outro": .4},
    "carga":   {"camiao": 1, "carrinha": 1, "pickup": .9, "minivan": .4, "suv": .3, "minibus": .3, "autocarro": .1,
                "sedan": .1, "hatchback": .1, "coupe": .05, "cabrio": .05, "outro": .4},
    "obra":    {"pickup": 1, "suv": .8, "camiao": .8, "carrinha": .5, "minibus": .3, "minivan": .2, "sedan": .2,
                "hatchback": .1, "autocarro": .2, "coupe": .05, "cabrio": .05, "outro": .4},
}
# Carroçarias em que faz sentido "talvez leve a carga" quando o Dono não indicou a carga útil.
CARGO_CATEGORIES = ("pickup", "carrinha", "camiao")

DEFAULT_WEIGHTS = {"purpose": 25, "capacity": 25, "budget": 20, "rating": 10, "location": 10, "features": 10}

EXCLUSION_LABELS = {
    "datas": "ocupados nas datas escolhidas",
    "capacidade": "com lugares insuficientes",
    "motorista": "sem a opção de motorista",
    "transmissao": "só com caixa manual",
    "terreno": "sem tração 4x4",
    "provincia": "noutra província",
    "orcamento": "acima do orçamento máximo",
    "bagagem": "com bagageira pequena para as malas indicadas",
    "carga": "sem capacidade de carga suficiente",
}


class CriteriaError(ValueError):
    def __init__(self, message, field=None):
        super().__init__(message)
        self.message, self.field = message, field


def load_weights(raw=None):
    """Pesos configuráveis pela variável SMARTMATCH_WEIGHTS (JSON), ex: {"budget": 30}."""
    weights = dict(DEFAULT_WEIGHTS)
    raw = raw if raw is not None else os.environ.get("SMARTMATCH_WEIGHTS")
    if raw:
        try:
            for k, v in json.loads(raw).items():
                if k in weights and float(v) >= 0:
                    weights[k] = float(v)
        except (ValueError, TypeError, AttributeError):
            pass  # configuração inválida: ficam os pesos por defeito
    return weights


def _int(value, field, label, lo, hi, default=None):
    if value in (None, ""):
        if default is None:
            raise CriteriaError(f"Indique {label}.", field)
        return default
    try:
        n = float(str(value).replace(",", "."))
    except ValueError:
        raise CriteriaError(f"{label[0].upper() + label[1:]}: escreva só números.", field)
    if n != int(n) or not lo <= n <= hi:
        raise CriteriaError(f"{label[0].upper() + label[1:]} tem de ser um número inteiro entre {lo} e {hi}.", field)
    return int(n)


def _bool(value):
    return str(value).lower() in ("1", "true", "sim", "on", "yes")


def parse_criteria(data, provinces, today=None):
    """Valida o pedido (formulário ou, mais tarde, a IA) e devolve critérios normalizados."""
    data = data or {}
    today = today or datetime.date.today()
    purpose = data.get("purpose")
    if purpose not in PURPOSES:
        raise CriteriaError("Escolha para que precisa do veículo.", "purpose")
    passengers = _int(data.get("passengers"), "passengers", "o número de passageiros", 1, 80)
    try:
        start = datetime.date.fromisoformat(str(data.get("start_date")))
        end = datetime.date.fromisoformat(str(data.get("end_date")))
    except ValueError:
        raise CriteriaError("Escolha as datas de levantamento e de devolução.", "start_date")
    if start < today:
        raise CriteriaError("A data de levantamento não pode ser no passado.", "start_date")
    if end <= start:
        raise CriteriaError("A data de devolução tem de ser depois da de levantamento.", "end_date")
    if (end - start).days > 365:
        raise CriteriaError("O período máximo é de 365 dias.", "end_date")
    province = (data.get("province") or "").strip() or None
    if province:
        match = next((p for p in provinces if p.lower() == province.lower()), None)
        if not match:
            raise CriteriaError("Escolha uma província da lista.", "province")
        province = match
    driver = data.get("driver") or "indiferente"
    if driver not in DRIVER_OPTIONS:
        raise CriteriaError("Escolha se precisa de motorista.", "driver")
    terrain = data.get("terrain") or "asfalto"
    if terrain not in TERRAINS:
        raise CriteriaError("Escolha o tipo de estrada.", "terrain")
    budget = data.get("budget")
    if budget not in (None, ""):
        try:
            budget = float(str(budget).replace(",", "."))
        except ValueError:
            raise CriteriaError("Orçamento: escreva só números.", "budget")
        if not 100 <= budget <= 10_000_000:
            raise CriteriaError("Orçamento entre MT 100 e MT 10 000 000.", "budget")
    else:
        budget = None
    return {
        "purpose": purpose,
        "passengers": passengers,
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "days": (end - start).days,
        "province": province,
        "city": " ".join(str(data.get("city") or "").split())[:80] or None,
        "destination": " ".join(str(data.get("destination") or "").split())[:120] or None,
        "driver": driver,
        "terrain": terrain,
        "luggage": _int(data.get("luggage"), "luggage", "o número de malas grandes", 0, 100, default=0),
        "cargo_kg": _int(data.get("cargo_kg"), "cargo_kg", "a carga (kg)", 0, 60000, default=0),
        "budget": budget,
        "budget_strict": _bool(data.get("budget_strict")) and budget is not None,
        "automatic_only": _bool(data.get("automatic_only")),
    }


def _money(n):
    return f"MT {n:,.0f}".replace(",", " ")


def _fmt_date(iso):
    meses = ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"]
    d = datetime.date.fromisoformat(iso)
    return f"{d.day} {meses[d.month - 1]}"


def price_for(vehicle, criteria, deposit_days):
    """Preço do período, igual ao que a reserva vai calcular (aluguer + motorista; caução à parte)."""
    days = criteria["days"]
    rental = days * float(vehicle["price_per_day"])
    fee = float(vehicle.get("driver_fee_per_day") or 0)
    uses_driver = bool(vehicle.get("with_driver")) and fee > 0 and criteria["driver"] == "com"
    driver_total = days * fee if uses_driver else 0.0
    return {"days": days, "rental": round(rental, 2), "driver": round(driver_total, 2),
            "total": round(rental + driver_total, 2),
            "deposit": round(deposit_days * float(vehicle["price_per_day"]), 2),
            "includes_driver": uses_driver}


def _check(vehicle, criteria, busy_ids, price):
    """Devolve (falhas obrigatórias, desconhecidos). Falha = não pode ser recomendado."""
    fails, unknown = [], []
    if vehicle["id"] in busy_ids:
        fails.append("datas")
    if (vehicle.get("seats") or 0) < criteria["passengers"]:
        fails.append("capacidade")
    has_driver = bool(vehicle.get("with_driver"))
    if criteria["driver"] == "com" and not has_driver:
        fails.append("motorista")
    if criteria["automatic_only"] and vehicle.get("transmission") != "automatica":
        # só é problema se for o cliente a conduzir
        if criteria["driver"] == "sem" or not has_driver:
            fails.append("transmissao")
    if criteria["terrain"] == "todo_terreno" and vehicle.get("traction") != "4x4":
        fails.append("terreno")
    if criteria["province"] and (vehicle.get("provincia") or "") != criteria["province"]:
        fails.append("provincia")
    if criteria["budget_strict"] and price["total"] > criteria["budget"]:
        fails.append("orcamento")
    if criteria["luggage"] > 0:
        cap = vehicle.get("luggage_capacity")
        if cap is None:
            unknown.append("bagagem")
        elif cap < criteria["luggage"]:
            fails.append("bagagem")
    if criteria["cargo_kg"] > 0:
        cap = vehicle.get("cargo_capacity_kg")
        if cap is None:
            if vehicle.get("category") in CARGO_CATEGORIES:
                unknown.append("carga")
            else:
                fails.append("carga")
        elif cap < criteria["cargo_kg"]:
            fails.append("carga")
    return fails, unknown


def _scores(vehicle, criteria, price, price_span):
    s = {}
    s["purpose"] = CATEGORY_FIT[criteria["purpose"]].get(vehicle.get("category"), .4)
    seats = max(1, vehicle.get("seats") or 1)
    s["capacity"] = min(1.0, .4 + criteria["passengers"] / seats)
    if criteria["budget"]:
        over = price["total"] - criteria["budget"]
        s["budget"] = 1.0 if over <= 0 else max(0.0, 1 - over / criteria["budget"])
    else:
        lo, hi = price_span
        s["budget"] = 1.0 if hi <= lo else 1 - .6 * (price["total"] - lo) / (hi - lo)
    n = int(vehicle.get("review_count") or 0)
    if n:
        bayes = (float(vehicle.get("avg_rating") or 0) * n + 3.5 * 3) / (n + 3)
        s["rating"] = (bayes - 1) / 4
    else:
        s["rating"] = .5
    if criteria["city"] and criteria["city"].lower() in (vehicle.get("location") or "").lower():
        s["location"] = 1.0
    elif criteria["province"]:
        s["location"] = .7
    else:
        s["location"] = .6
    f = .5
    if criteria["terrain"] in ("terra", "todo_terreno"):
        if vehicle.get("traction") == "4x4":
            f += .3
        elif vehicle.get("category") in ("suv", "pickup"):
            f += .15
    if vehicle.get("air_conditioning"):
        f += .1
    if criteria["driver"] == "indiferente" and vehicle.get("with_driver"):
        f += .1
    if criteria["automatic_only"] and vehicle.get("transmission") == "automatica":
        f += .1
    s["features"] = min(1.0, f)
    return s


def _reasons(vehicle, criteria, price, unknown):
    cat = CATEGORY_LABELS.get(vehicle.get("category"), vehicle.get("category"))
    reasons, warnings = [], []
    seats, p = vehicle.get("seats"), criteria["passengers"]
    reasons.append(f"{seats} lugares para {p} passageiro{'s' if p != 1 else ''}")
    fit = CATEGORY_FIT[criteria["purpose"]].get(vehicle.get("category"), .4)
    if fit >= .8:
        reasons.append(f"{cat}: indicado para {PURPOSES[criteria['purpose']]}")
    elif fit < .5:
        warnings.append(f"{cat} não é o tipo mais habitual para {PURPOSES[criteria['purpose']]}")
    if criteria["terrain"] != "asfalto":
        if vehicle.get("traction") == "4x4":
            reasons.append(f"Tração 4x4, preparada para {TERRAINS[criteria['terrain']]}")
        else:
            warnings.append("Sem tração 4x4: confirme com o Dono se o percurso é adequado")
    if criteria["luggage"] > 0:
        if vehicle.get("luggage_capacity") is not None:
            reasons.append(f"Bagagem: até {vehicle['luggage_capacity']} malas grandes (indicado pelo Dono)")
        else:
            warnings.append("O Dono não indicou o espaço de bagagem — confirme antes de reservar")
    if criteria["cargo_kg"] > 0:
        if vehicle.get("cargo_capacity_kg") is not None:
            reasons.append(f"Carga útil: {vehicle['cargo_capacity_kg']:,} kg (indicado pelo Dono)".replace(",", " "))
        else:
            warnings.append("O Dono não indicou a carga útil — confirme antes de reservar")
    fee = float(vehicle.get("driver_fee_per_day") or 0)
    if price["includes_driver"]:
        reasons.append(f"Inclui motorista (+{_money(fee)}/dia)")
    elif vehicle.get("with_driver") and fee:
        reasons.append(f"Motorista disponível se quiser (+{_money(fee)}/dia)")
    else:
        reasons.append("Sem motorista — conduz o cliente")
    reasons.append(f"Livre de {_fmt_date(criteria['start_date'])} a {_fmt_date(criteria['end_date'])}")
    total_txt = f"{_money(price['total'])} por {price['days']} dia{'s' if price['days'] != 1 else ''}"
    if criteria["budget"]:
        if price["total"] <= criteria["budget"]:
            reasons.append(f"{total_txt} — dentro do orçamento")
        else:
            warnings.append(f"{total_txt} — {_money(price['total'] - criteria['budget'])} acima do orçamento")
    else:
        reasons.append(total_txt)
    city, prov = vehicle.get("location"), vehicle.get("provincia")
    loc = f"{city}, {prov}" if city and prov and city != prov else (prov or city)
    if loc:
        reasons.append(f"Levantamento em {loc}")
    n = int(vehicle.get("review_count") or 0)
    if n:
        reasons.append(f"★ {float(vehicle.get('avg_rating') or 0):.1f} em {n} avaliaç{'ões' if n != 1 else 'ão'} de clientes")
    if vehicle.get("transmission") == "automatica":
        reasons.append("Caixa automática")
    return reasons, warnings


def recommend(criteria, vehicles, busy_ids, deposit_days=2, weights=None, limit=12, possible_limit=6):
    """Classifica os veículos (já filtrados para anúncios públicos) para os critérios dados."""
    weights = weights or load_weights()
    wsum = sum(weights.values()) or 1
    busy_ids = set(busy_ids or ())
    priced = [(v, price_for(v, criteria, deposit_days)) for v in vehicles]
    evaluated, excluded, single_fail = [], {}, {}
    for v, price in priced:
        fails, unknown = _check(v, criteria, busy_ids, price)
        if fails:
            for f in fails:
                excluded[f] = excluded.get(f, 0) + 1
            if len(fails) == 1:
                single_fail[fails[0]] = single_fail.get(fails[0], 0) + 1
            continue
        evaluated.append((v, price, unknown))
    totals = [p["total"] for _, p, _ in evaluated] or [0]
    span = (min(totals), max(totals))
    recommended, possible = [], []
    for v, price, unknown in evaluated:
        s = _scores(v, criteria, price, span)
        score = round(sum(weights[k] * s[k] for k in weights) / wsum * 100)
        reasons, warnings = _reasons(v, criteria, price, unknown)
        item = {"vehicle": v, "score": max(1, min(100, score)), "reasons": reasons, "warnings": warnings,
                "pricing": price, "components": {k: round(val, 2) for k, val in s.items()}}
        (possible if unknown else recommended).append(item)
    order = lambda it: (-it["score"], it["pricing"]["total"])
    recommended.sort(key=order)
    possible.sort(key=order)
    return {
        "days": criteria["days"],
        "recommended": recommended[:limit],
        "possible": possible[:possible_limit],
        "excluded": {k: {"count": n, "label": EXCLUSION_LABELS[k]} for k, n in sorted(excluded.items(), key=lambda x: -x[1])},
        "suggestions": _suggestions(criteria, single_fail, recommended, possible),
        "total_candidates": len(vehicles),
    }


def _suggestions(criteria, single_fail, recommended, possible):
    """Sugestões honestas para quando há poucos ou nenhuns resultados: só contam veículos que
    falham UM único requisito, para dizer exatamente o que mudar."""
    tips = []
    texts = {
        "datas": "estão ocupados nessas datas — experimente outras datas",
        "provincia": "estão noutra província — retire o filtro de província para os ver",
        "orcamento": "ultrapassam o orçamento máximo — desmarque 'limite máximo' para os ver",
        "motorista": "não oferecem motorista — escolha 'Tanto faz'",
        "transmissao": "são de caixa manual — desmarque 'Só automático' ou peça motorista",
        "terreno": "não têm tração 4x4 — escolha 'Terra batida' se o percurso o permitir",
        "bagagem": "têm bagageira pequena para as malas indicadas",
        "carga": "não chegam à carga indicada",
        "capacidade": f"têm menos de {criteria['passengers']} lugares — considere dividir o grupo em 2 veículos",
    }
    for reason, n in sorted(single_fail.items(), key=lambda x: -x[1]):
        tips.append(f"{n} veículo{'s' if n != 1 else ''} {texts[reason]}.")
    if not recommended and not possible and not tips:
        tips.append("Ainda não há veículos publicados que cumpram estes requisitos. Tente alterar os critérios.")
    return tips[:4]
