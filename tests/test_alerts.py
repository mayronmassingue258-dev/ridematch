"""Testes dos conflitos do calendário e dos alertas de gestão — sem base de dados."""
import datetime

from services.alerts import build_alerts
from services.fleet import find_conflicts, occupied_on

TODAY = datetime.date(2026, 11, 19)
B = lambda id, s, e, status="confirmada": {"id": id, "start_date": s, "end_date": e, "status": status}


def test_reservas_sobrepostas_e_em_bloqueio():
    bookings = [B(1, "2026-11-20", "2026-11-23"), B(2, "2026-11-22", "2026-11-25", "pendente"), B(3, "2026-11-25", "2026-11-28")]
    blocks = [{"id": 9, "start_date": "2026-11-26", "end_date": "2026-11-27", "reason": "manutencao"}]
    c = find_conflicts(bookings, blocks, "disponivel", TODAY)
    assert {"type": "reservas_sobrepostas", "booking_ids": [1, 2], "start": "2026-11-22", "end": "2026-11-23"} in c
    assert any(x["type"] == "reserva_em_bloqueio" and x["booking_ids"] == [3] for x in c)
    assert not any(x["booking_ids"] == [2, 3] for x in c)          # devolver e levantar no mesmo dia não é conflito


def test_reserva_confirmada_com_veiculo_em_manutencao():
    c = find_conflicts([B(1, "2026-11-21", "2026-11-23")], [], "manutencao", TODAY)
    assert c and c[0]["type"] == "manutencao_com_reserva"
    assert find_conflicts([B(1, "2026-11-21", "2026-11-23", "cancelada")], [], "manutencao", TODAY) == []


def test_dia_da_devolucao_fica_livre():
    assert occupied_on(B(1, "2026-11-20", "2026-11-22"), "2026-11-21") and not occupied_on(B(1, "2026-11-20", "2026-11-22"), "2026-11-22")


def test_alertas_com_numeros_reais():
    facts = {
        "requests": [{"id": 5, "vehicle": "Corolla", "customer": "Ana", "created_at": "", "hours_waiting": 20, "deadline_hours": 24},
                     {"id": 6, "vehicle": "Hilux", "customer": "Rui", "created_at": "", "hours_waiting": 2, "deadline_hours": 24}],
        "vehicles": [{"id": 1, "name": "Toyota Corolla", "plate": "AAB-101-MP", "published": True, "created_or_published_at": "2026-09-01",
                      "last_rental_end": "2026-10-20", "next_booking_start": None},
                     {"id": 2, "name": "Hilux", "plate": "AAB-202-MP", "published": True, "created_or_published_at": "2026-11-10",
                      "last_rental_end": None, "next_booking_start": None},
                     {"id": 3, "name": "Hiace", "plate": "AAB-707-MP", "published": True, "created_or_published_at": "2026-08-01",
                      "last_rental_end": "2026-09-01", "next_booking_start": "2026-11-25"}],
        "occupancy": {"current": 24.0, "previous": 55.0},
        "cancellations": {"owner_current": 2, "client_current": 1, "client_previous": 0},
        "negative_reviews": [{"id": 7, "vehicle": "Corolla", "rating": 1, "comment": "Carro sujo", "created_at": "2026-11-15"}],
        "documents": [{"vehicle": "Corolla", "plate": "AAB-101-MP", "type_label": "Seguro do veículo", "expires_at": "2026-11-24"}],
        "maintenance": [{"vehicle": "Hilux", "plate": "AAB-202-MP", "type_label": "Troca de óleo", "next_due_at": "2026-11-10"}],
    }
    a = build_alerts(facts, TODAY)
    types = [x["type"] for x in a]
    assert types.count("pedido_pendente") == 1 and "há 20 h" in a[types.index("pedido_pendente")]["message"]
    idle = [x for x in a if x["type"] == "veiculo_parado"]
    assert len(idle) == 1 and "há 30 dias" in idle[0]["message"]        # Hilux recente e Hiace com reserva futura não entram
    assert any(x["type"] == "queda_ocupacao" and "24%" in x["message"] and "55%" in x["message"] for x in a)
    assert "cancelamentos_dono" in types and "cancelamentos_clientes" not in types
    assert "avaliacao_negativa" in types and "documento_expira" in types
    assert any(x["type"] == "manutencao" and "9 dias de atraso" in x["message"] for x in a)
    assert [x["severity"] for x in a] == sorted([x["severity"] for x in a], key={"alta": 0, "media": 1, "info": 2}.get)


def test_sem_dados_nao_ha_alertas():
    assert build_alerts({"occupancy": {"current": None, "previous": None}}, TODAY) == []
