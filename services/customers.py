"""
RideMatch — clientes de cada frota (Fase E), Python puro, sem base de dados.

* Notas e marcas (frequente / lista negra) são PRIVADAS de cada frota: nunca aparecem ao cliente nem a outras frotas.
* Lista negra: o cliente deixa de conseguir pedir carros desta frota (mensagem neutra, sem dizer porquê) e a equipa é
  avisada se tentar fazer-lhe uma reserva ao balcão. Exige um motivo, para a decisão ficar registada.
* Empresas clientes (B2B): dados de faturação, prazo de pagamento e desconto combinado; os funcionários (condutores)
  ficam ligados à empresa e as faturas das suas reservas saem em nome dela.
"""
import re

PAY_TERMS = (0, 7, 15, 30, 45, 60, 90)


class CustomerError(ValueError):
    def __init__(self, msg, field=None):
        super().__init__(msg)
        self.field = field


def _clean(v, n):
    return " ".join(str(v or "").split())[:n]


def clean_note(body):
    body = str(body or "").strip()[:1000]
    if len(body) < 2:
        raise CustomerError("Escreva a nota.", "body")
    return body


def clean_blacklist_reason(reason):
    reason = _clean(reason, 300)
    if len(reason) < 5:
        raise CustomerError("Indique o motivo (ex: não devolveu o carro a tempo, danos não pagos).", "blacklist_reason")
    return reason


def clean_business_client(data):
    name = _clean(data.get("name"), 120)
    if len(name) < 2 or not re.search(r"[A-Za-zÀ-ÿ]", name):
        raise CustomerError("Indique o nome da empresa.", "name")
    nuit = re.sub(r"\D", "", str(data.get("nuit") or ""))
    if nuit and len(nuit) != 9:
        raise CustomerError("O NUIT tem 9 dígitos.", "nuit")
    email = _clean(data.get("email"), 120).lower()
    if email and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-z]{2,}", email):
        raise CustomerError("Email inválido.", "email")
    phone = _clean(data.get("phone"), 30)
    if phone and len(re.sub(r"\D", "", phone)) < 7:
        raise CustomerError("Telefone inválido.", "phone")
    try:
        terms = int(data.get("payment_terms_days") or 0)
    except (TypeError, ValueError):
        raise CustomerError("Escolha o prazo de pagamento.", "payment_terms_days")
    if terms not in PAY_TERMS:
        raise CustomerError("Escolha o prazo de pagamento.", "payment_terms_days")
    try:
        disc = round(float(str(data.get("discount_pct") or 0).replace(",", ".")), 1)
    except ValueError:
        raise CustomerError("Indique o desconto em %.", "discount_pct")
    if disc < 0 or disc > 50:
        raise CustomerError("O desconto tem de estar entre 0% e 50%.", "discount_pct")
    return {"name": name, "nuit": nuit or None, "address": _clean(data.get("address"), 160) or None,
            "contact_name": _clean(data.get("contact_name"), 80) or None, "phone": phone or None, "email": email or None,
            "payment_terms_days": terms, "discount_pct": disc, "notes": _clean(data.get("notes"), 300) or None}


def discounted(price, pct):
    return round(float(price) * (1 - float(pct or 0) / 100), 2)


def terms_label(days):
    return "Pronto pagamento" if not days else f"{int(days)} dias"
