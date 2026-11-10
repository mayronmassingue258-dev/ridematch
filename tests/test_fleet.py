"""Testes dos indicadores de frota (utilização e rentabilidade) — sem base de dados."""
from services.fleet import totals, vehicle_stats

B = lambda id, s, e, status="concluida", price=6000, disc=0, drv=0: {
    "id": id, "start_date": s, "end_date": e, "status": status, "total_price": price,
    "discount_amount": disc, "driver_fee_amount": drv}


def test_utilizacao_do_exemplo_60_por_cento():
    """30 dias disponíveis, 18 alugados = 60%."""
    st = vehicle_stats("2026-11-01", "2026-11-30", [B(1, "2026-11-01", "2026-11-19")], [], [], [], {})
    assert st["available_days"] == 30 and st["rented_days"] == 18 and st["utilization"] == 60.0


def test_bloqueios_reduzem_dias_disponiveis_e_contam_manutencao():
    blocks = [{"start_date": "2026-11-10", "end_date": "2026-11-14", "reason": "manutencao"},   # 5 dias
              {"start_date": "2026-11-20", "end_date": "2026-11-20", "reason": "uso_pessoal"}]  # 1 dia
    st = vehicle_stats("2026-11-01", "2026-11-30", [B(1, "2026-11-01", "2026-11-04")], blocks, [], [], {})
    assert st["blocked_days"] == 6 and st["maintenance_days"] == 5 and st["available_days"] == 24
    assert st["rented_days"] == 3 and st["utilization"] == 12.5


def test_reservas_canceladas_e_pendentes_nao_contam():
    st = vehicle_stats("2026-11-01", "2026-11-30", [B(1, "2026-11-02", "2026-11-05", "cancelada"),
                                                    B(2, "2026-11-06", "2026-11-08", "pendente")], [], [], [], {})
    assert st["rented_days"] == 0 and st["bookings"] == 0 and st["gross"] == 0


def test_reserva_que_atravessa_o_periodo_conta_so_os_dias_dentro():
    st = vehicle_stats("2026-11-01", "2026-11-30", [B(1, "2026-10-28", "2026-11-03")], [], [], [], {})
    assert st["rented_days"] == 2           # 1 e 2 de novembro
    assert st["bookings"] == 0              # a receita conta no mês em que a reserva começou


def test_rentabilidade_usa_livro_razao_e_despesas():
    ledger = {1: {"fee": 1440.0, "net": 10560.0}}           # 12% de 12 000
    st = vehicle_stats("2026-11-01", "2026-11-30", [B(1, "2026-11-05", "2026-11-07", price=12000)], [],
                       [{"amount": 2500, "expense_date": "2026-11-10"}, {"amount": 999, "expense_date": "2026-12-01"}],
                       [{"cost": 1500, "done_at": "2026-11-15"}, {"cost": None, "done_at": "2026-11-16"}], ledger)
    assert st["gross"] == 12000 and st["commission"] == 1440 and st["net"] == 10560
    assert st["expenses"] == 2500 and st["maintenance_costs"] == 1500 and st["costs"] == 4000
    assert st["result"] == 6560 and st["bookings_without_payment"] == 0


def test_reserva_sem_pagamento_registado_e_assinalada():
    st = vehicle_stats("2026-11-01", "2026-11-30", [B(7, "2026-11-05", "2026-11-07")], [], [], [], {})
    assert st["net"] == 0 and st["bookings_without_payment"] == 1


def test_motorista_e_desconto_na_receita_bruta():
    st = vehicle_stats("2026-11-01", "2026-11-30", [B(1, "2026-11-05", "2026-11-07", price=10000, disc=1000, drv=3000)],
                       [], [], [], {})
    assert st["gross"] == 12000


def test_sem_dias_disponiveis_nao_divide_por_zero():
    st = vehicle_stats("2026-11-01", "2026-11-02", [], [{"start_date": "2026-11-01", "end_date": "2026-11-02",
                                                          "reason": "outro"}], [], [], {})
    assert st["available_days"] == 0 and st["utilization"] is None


def test_totais_da_frota():
    a = vehicle_stats("2026-11-01", "2026-11-30", [B(1, "2026-11-01", "2026-11-16")], [], [], [], {1: {"fee": 0, "net": 100}})
    b = vehicle_stats("2026-11-01", "2026-11-30", [], [], [{"amount": 40, "expense_date": "2026-11-02"}], [], {})
    t = totals([a, b])
    assert t["available_days"] == 60 and t["rented_days"] == 15 and t["utilization"] == 25.0 and t["result"] == 60
