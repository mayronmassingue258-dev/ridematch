"""
RideMatch — saldo pré-pago dos Donos (comissão sem gateway de pagamentos).

Como funciona:
  1. O Dono transfere (M-Pesa, e-Mola ou banco) para as contas da RideMatch e regista o carregamento com a referência.
  2. Um Admin confere o extrato e confirma → o valor entra no saldo. Nada entra sem essa confirmação.
  3. Quando uma reserva que veio da RideMatch é CONCLUÍDA, a comissão sai do saldo automaticamente (uma só vez).
  4. Saldo baixo → aviso; saldo esgotado → os carros deixam de receber pedidos NOVOS pela RideMatch até carregar.
     Reservas já confirmadas e a gestão da frota (balcão, telefone, WhatsApp) continuam a funcionar.

Segurança: o saldo nunca é um número editável — é sempre a soma de um livro de movimentos que só cresce
(credit_ledger). Cada reserva só pode gerar uma comissão (índice único). Tudo isto só atua com a faturação ATIVA.
"""
TOPUP_METHODS = {"mpesa": "M-Pesa", "emola": "e-Mola", "transferencia": "Transferência bancária"}
MIN_TOPUP, MAX_TOPUP = 100, 500_000
ATTRIBUTION_DAYS = 365        # cliente trazido pela RideMatch: reservas diretas no ano seguinte também contam
DEFAULT_LOW_BALANCE = 500     # MT: abaixo disto o Dono recebe um aviso
KIND_LABELS = {"carregamento": "Carregamento", "comissao": "Comissão", "bonus": "Bónus", "ajuste": "Ajuste",
               "estorno": "Estorno"}


def commission_base(booking):
    """Valor sobre o qual incide a comissão: aluguer (com desconto) + motorista. A caução e a entrega não contam."""
    return round(float(booking.get("total_price") or 0) - float(booking.get("discount_amount") or 0)
                 + float(booking.get("driver_fee_amount") or 0) + float(booking.get("extras_amount") or 0), 2)


def commission_amount(booking, rate):
    return round(commission_base(booking) * float(rate or 0) / 100, 2)


def attribution(booking, earlier_online):
    """Porque é que esta reserva paga comissão: 'online' (veio da RideMatch), 'cliente_ridematch' (reserva direta de um
    cliente que a RideMatch trouxe no último ano) ou None (cliente próprio do Dono — não paga)."""
    if (booking.get("source") or "online") == "online":
        return "online"
    return "cliente_ridematch" if earlier_online else None


def balance_state(balance, low=DEFAULT_LOW_BALANCE):
    if balance <= 0:
        return "esgotado"
    return "baixo" if balance < low else "ok"
