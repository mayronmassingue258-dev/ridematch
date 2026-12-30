"""
RideMatch — faturas (sem gateway de pagamentos).

Dois emissores:
  - o DONO (particular ou empresa) fatura ao cliente o aluguer; a fatura leva os dados de pagamento do Dono
    (M-Pesa, e-Mola, conta bancária) e o cliente paga diretamente ao Dono;
  - a RIDEMATCH (emissor 0) fatura às empresas a mensalidade do plano e passa recibos dos carregamentos de saldo;
    as empresas pagam nas contas da RideMatch e um Admin confirma o pagamento.

Regras de segurança/contabilidade:
  - a fatura é uma FOTOGRAFIA no momento da emissão (emissor, cliente, linhas, dados de pagamento): mudar o perfil
    depois não altera faturas antigas;
  - números seguidos por emissor, série e ano (ex: FT 2026/0007), atribuídos com um bloqueio no servidor;
  - uma fatura emitida não se edita: anula-se (com motivo) e emite-se outra. Uma fatura paga não se anula.
"""
import datetime
import re

VAT_MODES = {"sem": "Sem IVA", "incluido": "IVA incluído nos preços", "acrescer": "IVA a acrescer aos preços"}
DEFAULT_VAT_RATE = 16.0          # taxa normal do IVA em Moçambique; o Dono pode mudar
PAY_METHODS = {"mpesa": "M-Pesa", "emola": "e-Mola", "transferencia": "Transferência bancária",
               "numerario": "Numerário", "cartao": "Cartão (POS)"}
STATUS_LABELS = {"emitida": "Por pagar", "pagamento_declarado": "Pagamento por confirmar", "paga": "Paga",
                 "anulada": "Anulada"}
KIND_LABELS = {"aluguer": "Aluguer", "mensalidade": "Mensalidade do plano", "carregamento": "Carregamento de saldo"}
SERIES_TITLES = {"FT": "Fatura", "RC": "Recibo"}
PAYMENT_FIELDS = ("mpesa_number", "mpesa_name", "emola_number", "emola_name", "bank_name", "bank_account", "bank_nib",
                  "bank_holder")
MAX_LINES = 30
RIDEMATCH_ISSUER = 0


class InvoiceError(ValueError):
    def __init__(self, message, field=None):
        super().__init__(message)
        self.field = field


def _txt(v, n):
    return re.sub(r"\s+", " ", str(v or "")).strip()[:n]


def clean_payment(data):
    data = data if isinstance(data, dict) else {}
    out = {k: _txt(data.get(k), 80) for k in PAYMENT_FIELDS}
    for k in ("mpesa_number", "emola_number"):
        if out[k] and not re.fullmatch(r"\+?[\d ]{8,16}", out[k]):
            raise InvoiceError("Número de telefone inválido (ex: 84 123 4567).", k)
    if out["bank_nib"] and not re.fullmatch(r"[\dA-Za-z ]{10,34}", out["bank_nib"]):
        raise InvoiceError("NIB/IBAN inválido.", "bank_nib")
    return out


def has_payment(p):
    p = p or {}
    return bool(p.get("mpesa_number") or p.get("emola_number") or p.get("bank_account") or p.get("bank_nib"))


def clean_profile(data, current=None):
    """Perfil de faturação do Dono: dados de pagamento, IVA, prazo de pagamento e uma nota no rodapé."""
    data = data if isinstance(data, dict) else {}
    cur = dict(default_profile(), **(current or {}))
    out = dict(cur)
    if "payment" in data:
        out["payment"] = clean_payment(data["payment"])
    if "vat_mode" in data:
        if data["vat_mode"] not in VAT_MODES:
            raise InvoiceError("Escolha como trata o IVA.", "vat_mode")
        out["vat_mode"] = data["vat_mode"]
    if "vat_rate" in data:
        try:
            rate = round(float(data["vat_rate"]), 2)
        except (TypeError, ValueError):
            raise InvoiceError("Taxa de IVA inválida.", "vat_rate")
        if not 0 <= rate <= 30:
            raise InvoiceError("A taxa de IVA deve estar entre 0 e 30%.", "vat_rate")
        out["vat_rate"] = rate
    if "due_days" in data:
        try:
            days = int(data["due_days"])
        except (TypeError, ValueError):
            raise InvoiceError("Prazo inválido.", "due_days")
        if not 0 <= days <= 90:
            raise InvoiceError("O prazo de pagamento deve estar entre 0 e 90 dias.", "due_days")
        out["due_days"] = days
    if "note" in data:
        out["note"] = str(data.get("note") or "").strip()[:300]
    if "address" in data:
        out["address"] = _txt(data.get("address"), 160)
    return out


def default_profile():
    return {"payment": {k: "" for k in PAYMENT_FIELDS}, "vat_mode": "sem", "vat_rate": DEFAULT_VAT_RATE,
            "due_days": 0, "note": "", "address": ""}


def clean_lines(lines):
    if not isinstance(lines, list) or not lines:
        raise InvoiceError("A fatura precisa de pelo menos uma linha.", "lines")
    if len(lines) > MAX_LINES:
        raise InvoiceError(f"No máximo {MAX_LINES} linhas por fatura.", "lines")
    out = []
    for i, ln in enumerate(lines, 1):
        ln = ln if isinstance(ln, dict) else {}
        desc = _txt(ln.get("description"), 160)
        if len(desc) < 2:
            raise InvoiceError(f"Escreva a descrição da linha {i}.", "lines")
        try:
            qty = round(float(ln.get("qty") if ln.get("qty") not in (None, "") else 1), 2)
            unit = round(float(ln.get("unit_price") or 0), 2)
        except (TypeError, ValueError):
            raise InvoiceError(f"Quantidade ou preço inválido na linha {i}.", "lines")
        if not 0 < qty <= 10000:
            raise InvoiceError(f"A quantidade da linha {i} deve ser maior que zero.", "lines")
        if not -10_000_000 <= unit <= 10_000_000:
            raise InvoiceError(f"Preço fora do limite na linha {i}.", "lines")
        out.append({"description": desc, "qty": qty, "unit_price": unit, "amount": round(qty * unit, 2)})
    return out


def totals(lines, vat_mode, vat_rate):
    """subtotal (sem IVA), IVA e total. 'incluido': o IVA já está dentro dos preços; 'acrescer': soma-se."""
    gross = round(sum(float(ln["amount"]) for ln in lines), 2)
    rate = float(vat_rate or 0) if vat_mode in ("incluido", "acrescer") else 0.0
    if rate <= 0:
        return {"subtotal": gross, "vat_rate": 0.0, "vat_amount": 0.0, "total": gross}
    if vat_mode == "incluido":
        vat = round(gross - gross / (1 + rate / 100), 2)
        return {"subtotal": round(gross - vat, 2), "vat_rate": rate, "vat_amount": vat, "total": gross}
    vat = round(gross * rate / 100, 2)
    return {"subtotal": gross, "vat_rate": rate, "vat_amount": vat, "total": round(gross + vat, 2)}


def booking_lines(b, vehicle_label, extras_lines=None, rental_extras=None):
    """Linhas sugeridas para a fatura de uma reserva. A caução NÃO entra (não é receita: devolve-se ou retém-se
    para cobrir extras, que já vêm como linhas próprias)."""
    start = datetime.date.fromisoformat(str(b["start_date"])[:10])
    end = datetime.date.fromisoformat(str(b["end_date"])[:10])
    days = max(1, (end - start).days)
    rental = round(float(b["total_price"] or 0), 2)
    season = (b.get("season_note") if hasattr(b, "get") else None)
    lines = [{"description": f"Aluguer {vehicle_label} · {start.strftime('%d/%m/%Y')} a {end.strftime('%d/%m/%Y')}"
                             + (f" · {_txt(season, 80)}" if season else ""),
              "qty": days, "unit_price": round(rental / days, 2)}]
    # arredondamento: o total da linha tem de dar exatamente o valor do aluguer
    if round(days * lines[0]["unit_price"], 2) != rental:
        lines[0] = {"description": lines[0]["description"] + f" ({days} dias)", "qty": 1, "unit_price": rental}
    if float(b["discount_amount"] or 0) > 0:
        lines.append({"description": "Desconto" + (f" (cupão {b['coupon_code']})" if b["coupon_code"] else ""),
                      "qty": 1, "unit_price": -round(float(b["discount_amount"]), 2)})
    if float(b["driver_fee_amount"] or 0) > 0:
        lines.append({"description": "Serviço de motorista", "qty": 1, "unit_price": round(float(b["driver_fee_amount"]), 2)})
    for x in rental_extras or []:
        amount = round(float(x.get("amount") or 0), 2)
        if amount:
            per = f"{x.get('qty') or 1} × {days} dia{'s' if days != 1 else ''}" if x.get("charge") == "dia" else f"{x.get('qty') or 1} un."
            lines.append({"description": f"{'Seguro' if x.get('kind') == 'seguro' else 'Extra'}: {_txt(x.get('name'), 80)} ({per})",
                          "qty": 1, "unit_price": amount})
    if float(b["delivery_fee"] or 0) > 0:
        lines.append({"description": "Entrega do veículo", "qty": 1, "unit_price": round(float(b["delivery_fee"]), 2)})
    for x in extras_lines or []:
        try:
            amount = round(float(x.get("amount") or 0), 2)
        except (TypeError, ValueError):
            continue
        if amount:
            label = _txt(x.get("label"), 100) + (f" — {_txt(x.get('detail'), 50)}" if x.get("detail") else "")
            lines.append({"description": label or "Extra", "qty": 1, "unit_price": amount})
    return lines


def number(series, year, seq):
    return f"{series} {year}/{seq:04d}"


def due_date(issue, days):
    return (issue + datetime.timedelta(days=int(days or 0))).isoformat()


def period_label(period):
    months = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro",
              "novembro", "dezembro"]
    y, m = period.split("-")
    return f"{months[int(m) - 1]} de {y}"


def clean_period(value):
    s = str(value or "")
    if not re.fullmatch(r"20\d\d-(0[1-9]|1[0-2])", s):
        raise InvoiceError("Mês inválido (AAAA-MM).", "period")
    return s
