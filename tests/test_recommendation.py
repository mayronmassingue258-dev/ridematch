"""Testes do motor SmartMatch (Python puro, sem base de dados): pytest tests/test_recommendation.py"""
import datetime

import pytest

from services.recommendation import CriteriaError, parse_criteria, recommend, load_weights

PROVINCIAS = ["Maputo Cidade", "Maputo Província", "Gaza", "Inhambane", "Sofala"]
HOJE = datetime.date(2026, 11, 5)


def crit(**kw):
    base = {"purpose": "grupo", "passengers": 8, "start_date": "2026-11-20", "end_date": "2026-11-22"}
    base.update(kw)
    return parse_criteria(base, PROVINCIAS, today=HOJE)


def veh(id, **kw):
    v = {"id": id, "name": f"V{id}", "marca": "Toyota", "category": "sedan", "seats": 5, "price_per_day": 3000,
         "with_driver": 0, "driver_fee_per_day": None, "traction": "2wd", "transmission": "manual",
         "provincia": "Maputo Cidade", "location": "Maputo", "air_conditioning": 1,
         "luggage_capacity": None, "cargo_capacity_kg": None, "avg_rating": None, "review_count": 0}
    v.update(kw)
    return v


HIACE = veh(1, name="Hiace", category="minibus", seats=15, price_per_day=6000, with_driver=1, driver_fee_per_day=1500,
            luggage_capacity=12)
COROLLA = veh(2, name="Corolla", seats=5, price_per_day=3500)
COASTER = veh(3, name="Coaster", category="autocarro", seats=30, price_per_day=12000, with_driver=1, driver_fee_per_day=2000,
              luggage_capacity=25)
HILUX = veh(4, name="Hilux", category="pickup", seats=5, traction="4x4", price_per_day=6500, cargo_capacity_kg=1000)
CAMIAO = veh(5, name="Canter", category="camiao", seats=3, price_per_day=9000)  # carga não indicada
MINIVAN_SEM_MALAS = veh(6, name="Noah", category="minivan", seats=8, price_per_day=5000, with_driver=1,
                        driver_fee_per_day=1200)  # bagagem não indicada


def ids(items):
    return [it["vehicle"]["id"] for it in items]


# ------------------------------------------------------------------ validação dos critérios
def test_criterios_validos_normalizados():
    c = crit(province="gaza", luggage="3", budget="20000", budget_strict=True)
    assert c["days"] == 2 and c["province"] == "Gaza" and c["luggage"] == 3 and c["budget_strict"] is True


@pytest.mark.parametrize("override,field", [
    ({"purpose": "voar"}, "purpose"),
    ({"passengers": 0}, "passengers"),
    ({"passengers": "muitos"}, "passengers"),
    ({"start_date": "2026-11-01"}, "start_date"),      # no passado
    ({"end_date": "2026-11-19"}, "end_date"),          # fim antes do início
    ({"province": "Lisboa"}, "province"),
    ({"driver": "talvez"}, "driver"),
    ({"budget": "abc"}, "budget"),
])
def test_criterios_invalidos(override, field):
    with pytest.raises(CriteriaError) as e:
        crit(**override)
    assert e.value.field == field


def test_limite_de_orcamento_sem_valor_e_ignorado():
    assert crit(budget_strict=True)["budget_strict"] is False


# ------------------------------------------------------------------ regras obrigatórias
def test_oito_funcionarios_com_bagagem_e_motorista():
    """O exemplo do pedido: 8 funcionários, bagagem e motorista."""
    c = crit(passengers=8, luggage=8, driver="com")
    r = recommend(c, [HIACE, COROLLA, COASTER, MINIVAN_SEM_MALAS], busy_ids=set())
    assert ids(r["recommended"]) == [1, 3]                     # Hiace (melhor ajuste) antes do Coaster
    assert 2 not in ids(r["recommended"] + r["possible"])      # 5 lugares nunca aparece
    assert ids(r["possible"]) == [6]                           # bagagem não indicada → só "possível"
    assert r["excluded"]["capacidade"]["count"] == 1
    hiace = r["recommended"][0]
    assert hiace["pricing"]["includes_driver"] and hiace["pricing"]["total"] == 2 * 6000 + 2 * 1500
    assert any("15 lugares para 8 passageiros" in x for x in hiace["reasons"])
    assert any("12 malas" in x for x in hiace["reasons"])


def test_capacidade_nunca_e_ultrapassada_pela_pontuacao():
    barato_pequeno = veh(9, seats=7, price_per_day=100, avg_rating=5, review_count=50, category="minivan")
    r = recommend(crit(passengers=8), [barato_pequeno], busy_ids=set())
    assert r["recommended"] == [] and r["possible"] == []


def test_ocupado_nas_datas_e_excluido():
    r = recommend(crit(), [HIACE], busy_ids={1})
    assert r["recommended"] == [] and r["excluded"]["datas"]["count"] == 1
    assert any("outras datas" in s for s in r["suggestions"])


def test_preferencia_de_motorista_obrigatoria():
    r = recommend(crit(passengers=3, purpose="cidade", driver="com"), [COROLLA, HIACE], busy_ids=set())
    assert ids(r["recommended"]) == [1]


def test_sem_motorista_nao_cobra_motorista():
    r = recommend(crit(passengers=3, purpose="cidade", driver="sem"), [HIACE], busy_ids=set())
    assert r["recommended"][0]["pricing"]["driver"] == 0


def test_so_automatico_quando_o_cliente_conduz():
    auto = veh(10, transmission="automatica")
    r = recommend(crit(passengers=2, purpose="cidade", driver="sem", automatic_only=True), [COROLLA, auto], busy_ids=set())
    assert ids(r["recommended"]) == [10] and r["excluded"]["transmissao"]["count"] == 1


def test_todo_terreno_exige_4x4():
    r = recommend(crit(passengers=2, purpose="obra", terrain="todo_terreno"), [COROLLA, HILUX], busy_ids=set())
    assert ids(r["recommended"]) == [4]


def test_carga_conhecida_desconhecida_e_impossivel():
    r = recommend(crit(passengers=1, purpose="carga", cargo_kg=800), [HILUX, CAMIAO, COROLLA], busy_ids=set())
    assert ids(r["recommended"]) == [4]          # Hilux: 1000 kg indicados
    assert ids(r["possible"]) == [5]             # camião sem carga indicada → confirmar com o Dono
    assert r["excluded"]["carga"]["count"] == 1  # um sedan nunca é "possível" para carga
    r2 = recommend(crit(passengers=1, purpose="carga", cargo_kg=1500), [HILUX], busy_ids=set())
    assert r2["recommended"] == []


def test_provincia_filtra_e_sugere():
    longe = veh(11, category="minibus", seats=15, provincia="Sofala", luggage_capacity=10)
    r = recommend(crit(province="Maputo Cidade"), [longe], busy_ids=set())
    assert r["recommended"] == [] and any("noutra província" in s for s in r["suggestions"])


def test_orcamento_maximo_e_flexivel():
    c_max = crit(passengers=3, purpose="cidade", budget=5000, budget_strict=True)
    assert recommend(c_max, [COROLLA], busy_ids=set())["recommended"] == []          # 7000 > 5000
    c_flex = crit(passengers=3, purpose="cidade", budget=5000)
    r = recommend(c_flex, [COROLLA], busy_ids=set())
    assert ids(r["recommended"]) == [2] and any("acima do orçamento" in w for w in r["recommended"][0]["warnings"])


def test_sem_resultados_tem_mensagem():
    r = recommend(crit(), [], busy_ids=set())
    assert r["recommended"] == [] and r["suggestions"]


def test_avaliacoes_reais_desempatam():
    a = veh(20, avg_rating=4.9, review_count=20)
    b = veh(21)
    r = recommend(crit(passengers=3, purpose="cidade"), [b, a], busy_ids=set())
    assert ids(r["recommended"])[0] == 20


def test_justificacoes_sao_so_dados_reais():
    r = recommend(crit(passengers=3, purpose="cidade"), [COROLLA], busy_ids=set())
    txt = " ".join(r["recommended"][0]["reasons"])
    assert "★" not in txt                    # sem avaliações → não inventa estrelas
    assert "malas" not in txt                # bagagem não pedida nem indicada


def test_pesos_configuraveis():
    assert load_weights('{"budget": 50, "xpto": 9}')["budget"] == 50
    assert load_weights("isto não é json") == load_weights("{}")
