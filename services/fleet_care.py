"""
RideMatch — cuidado da frota (Fase D), Python puro, sem base de dados.

* Planos de manutenção: "a cada X km ou Y meses, o que chegar primeiro". A próxima data/quilometragem é
  calculada a partir da última vez que foi feita (registada na manutenção ou indicada ao criar o plano).
* Danos: zona do carro, gravidade e estado da reparação.
"""
import calendar
import datetime

MAINT_TYPES = {"troca_oleo": "Troca de óleo", "pneus": "Pneus", "revisao": "Revisão geral", "seguro": "Seguro",
               "inspecao": "Inspeção", "travoes": "Travões", "bateria": "Bateria", "outro": "Outro"}

# sugestões prontas (o Dono pode mudar os números)
PLAN_TEMPLATES = [
    {"type": "troca_oleo", "every_km": 10000, "every_months": 6},
    {"type": "revisao", "every_km": 20000, "every_months": 12},
    {"type": "pneus", "every_km": 40000, "every_months": None},
    {"type": "travoes", "every_km": 30000, "every_months": None},
    {"type": "seguro", "every_km": None, "every_months": 12},
    {"type": "inspecao", "every_km": None, "every_months": 12},
]

SOON_DAYS = 30      # "está a chegar" quando faltam 30 dias…
SOON_KM = 1000      # …ou 1000 km

PLAN_STATUS_LABELS = {"atrasada": "Em atraso", "proxima": "Está a chegar", "em_dia": "Em dia",
                      "sem_registo": "Falta a última vez"}

DAMAGE_PARTS = {"frente": "Frente", "traseira": "Traseira", "lado_esq": "Lado esquerdo", "lado_dir": "Lado direito",
                "tejadilho": "Tejadilho", "vidros": "Vidros / espelhos", "interior": "Interior",
                "pneus_jantes": "Pneus / jantes", "mecanica": "Mecânica", "outro": "Outro"}
DAMAGE_SEVERITY = {"ligeiro": "Ligeiro", "medio": "Médio", "grave": "Grave"}
DAMAGE_STATUS = {"registado": "Por reparar", "em_reparacao": "Em reparação", "reparado": "Reparado",
                 "sem_reparacao": "Não será reparado"}
OPEN_DAMAGE = ("registado", "em_reparacao")

INACTIVE_REASONS = {"vendido": "Vendido", "avariado": "Avariado / parado", "sem_documentos": "Documentos em falta",
                    "fora_de_servico": "Fora de serviço", "outro": "Outro"}


class FleetCareError(ValueError):
    def __init__(self, msg, field=None):
        super().__init__(msg)
        self.field = field


def _d(x):
    if x is None or x == "":
        return None
    return x if isinstance(x, datetime.date) else datetime.date.fromisoformat(str(x)[:10])


def add_months(day, months):
    day = _d(day)
    m = day.month - 1 + int(months)
    y, m = day.year + m // 12, m % 12 + 1
    return datetime.date(y, m, min(day.day, calendar.monthrange(y, m)[1]))


def _int_or_none(v, field, label, lo, hi):
    if v is None or str(v).strip() == "":
        return None
    try:
        n = int(float(str(v).replace(" ", "").replace(",", ".")))
    except ValueError:
        raise FleetCareError(f"Indique {label} em números.", field)
    if n < lo or n > hi:
        raise FleetCareError(f"{label[0].upper() + label[1:]} tem de estar entre {lo:,} e {hi:,}.".replace(",", " "), field)
    return n


def clean_plan(data, today=None):
    """Valida um plano: tipo + pelo menos um intervalo (km ou meses). A última vez é opcional."""
    today = _d(today or datetime.date.today())
    t = data.get("type")
    if t not in MAINT_TYPES:
        raise FleetCareError("Escolha o tipo de manutenção.", "type")
    every_km = _int_or_none(data.get("every_km"), "every_km", "o intervalo em km", 500, 200000)
    every_months = _int_or_none(data.get("every_months"), "every_months", "o intervalo em meses", 1, 60)
    if not every_km and not every_months:
        raise FleetCareError("Indique de quantos em quantos km ou meses.", "every_km")
    last_at = None
    if data.get("last_done_at"):
        try:
            last_at = _d(data["last_done_at"])
        except ValueError:
            raise FleetCareError("Data inválida.", "last_done_at")
        if last_at > today:
            raise FleetCareError("A última vez não pode ser no futuro.", "last_done_at")
    last_km = _int_or_none(data.get("last_done_km"), "last_done_km", "a quilometragem", 0, 3000000)
    return {"type": t, "every_km": every_km, "every_months": every_months,
            "last_done_at": last_at.isoformat() if last_at else None, "last_done_km": last_km}


def plan_due(plan, odometer_km=None, today=None):
    """Próxima manutenção de um plano: data, km e estado (atrasada / proxima / em_dia / sem_registo)."""
    today = _d(today or datetime.date.today())
    last_at, last_km = _d(plan.get("last_done_at")), plan.get("last_done_km")
    next_date = add_months(last_at, plan["every_months"]) if plan.get("every_months") and last_at else None
    next_km = (int(last_km) + int(plan["every_km"])) if plan.get("every_km") and last_km is not None else None
    days_left = (next_date - today).days if next_date else None
    km_left = (next_km - int(odometer_km)) if next_km is not None and odometer_km is not None else None
    if next_date is None and next_km is None:
        status = "sem_registo"
    elif (days_left is not None and days_left < 0) or (km_left is not None and km_left <= 0):
        status = "atrasada"
    elif (days_left is not None and days_left <= SOON_DAYS) or (km_left is not None and km_left <= SOON_KM):
        status = "proxima"
    else:
        status = "em_dia"
    return {"next_date": next_date.isoformat() if next_date else None, "next_km": next_km,
            "days_left": days_left, "km_left": km_left, "status": status, "status_label": PLAN_STATUS_LABELS[status]}


def plan_rule_label(plan):
    parts = []
    if plan.get("every_km"):
        parts.append(f"{int(plan['every_km']):,} km".replace(",", " "))
    if plan.get("every_months"):
        n = int(plan["every_months"])
        parts.append(f"{n} {'mês' if n == 1 else 'meses'}")
    return "A cada " + " ou ".join(parts) + (" (o que chegar primeiro)" if len(parts) == 2 else "")


def clean_damage(data):
    desc = " ".join(str(data.get("description") or "").split())[:300]
    if len(desc) < 3:
        raise FleetCareError("Descreva o dano (ex: risco na porta da frente).", "description")
    part = data.get("part") if data.get("part") in DAMAGE_PARTS else "outro"
    sev = data.get("severity") if data.get("severity") in DAMAGE_SEVERITY else "ligeiro"
    return {"description": desc, "part": part, "severity": sev}
