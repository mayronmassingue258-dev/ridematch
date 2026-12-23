"""Experiência avançada: ajuda na publicação, documento da reserva em PDF, histórico de inspeções por veículo e
importação de veículos por CSV. Os testes de API precisam de TEST_DATABASE_URL."""
import io

import pytest

from services import listing_help as lh


# ---------- regras da ajuda na publicação ----------
def test_categoria_sugerida_so_quando_os_dados_indicam():
    assert lh.suggest_category({"seats": "14", "category": "suv"})[0] == "minibus"
    assert lh.suggest_category({"seats": 30, "category": "minibus"})[0] == "autocarro"
    assert lh.suggest_category({"traction": "4x4", "category": "sedan"})[0] == "suv"
    assert lh.suggest_category({"seats": 5, "category": "sedan", "traction": "2wd"}) == (None, None)


def test_dicas_do_que_falta():
    tips = " ".join(lh.completeness({"category": "pickup", "description": "Carro bom e limpo."}, photo_count=1))
    assert "descrição é curta" in tips and "malas" in tips and "carga útil" in tips and "1 foto" in tips


def test_descricao_base_so_com_os_dados_preenchidos():
    t = lh.template_description({"marca": "Toyota", "name": "Hilux", "year": 2020, "seats": 5, "transmission": "manual",
                                 "fuel_type": "diesel", "traction": "4x4", "cargo_capacity_kg": 1000, "location": "Matola"})
    assert t.startswith("Toyota Hilux de 2020 — 5 lugares, caixa manual, diesel, tração 4x4.")
    assert "carga útil de 1000 kg" in t and "Matola" in t and "GPS" not in t and len(t) <= 1000
    assert lh.clean_ai_description('"Ótimo carro para a família, limpo e revisto."') == "Ótimo carro para a família, limpo e revisto."
    assert lh.clean_ai_description("ok") is None


# ---------- API ----------
def _png():
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (640, 480), (40, 90, 200)).save(buf, "PNG")
    return buf.getvalue() + b"\0" * 12000      # acima do tamanho mínimo das fotos


@pytest.fixture(scope="module")
def ctx(client):
    from conftest import login
    c = client
    owner = login(c, "operador@ridematch.co.mz", "operador123", "operador")
    vehicles = {v["plate"]: v for v in c.get("/api/vehicles", headers=owner).get_json()}
    return {"c": c, "owner": owner, "v": vehicles,
            "cli": login(c, "cliente@ridematch.co.mz", "cliente123", "cliente"),
            "admin": login(c, "admin@ridematch.co.mz", "admin123", "admin")}


FORM = {"marca": "Toyota", "name": "Hiace", "year": 2018, "category": "suv", "seats": 14, "transmission": "manual",
        "fuel_type": "diesel", "traction": "2wd", "location": "Maputo", "description": "Carro bom."}


def test_ajuda_na_publicacao_sem_ia(ctx, monkeypatch):
    monkeypatch.setattr(ctx["c"].app_module, "AI_ENABLED", False)
    r = ctx["c"].post("/api/owner/ai/listing-help", headers=ctx["owner"], json=FORM)
    d = r.get_json()
    assert r.status_code == 200 and d["source"] == "modelo" and d["description"].startswith("Toyota Hiace de 2018")
    assert d["category_suggestion"]["category"] == "minibus" and d["tips"]
    assert ctx["c"].post("/api/owner/ai/listing-help", headers=ctx["cli"], json=FORM).status_code == 403
    assert ctx["c"].post("/api/owner/ai/listing-help", headers=ctx["owner"], json={"marca": "Toyota"}).status_code == 400


def test_ajuda_na_publicacao_com_ia(ctx, monkeypatch):
    app_module, seen = ctx["c"].app_module, []

    def fake(system, user, **kw):
        seen.append(user)
        return {"text": "Toyota Hiace de 2018 com 14 lugares, ideal para grupos e viagens em família pela cidade.",
                "input_tokens": 200, "output_tokens": 30, "provider": "gemini", "model": "gemini-2.5-flash"}
    monkeypatch.setattr(app_module, "AI_ENABLED", True)
    monkeypatch.setattr(app_module.ai_provider, "generate", fake)
    d = ctx["c"].post("/api/owner/ai/listing-help", headers=ctx["owner"], json=FORM).get_json()
    assert d["source"] == "ia" and "14 lugares" in d["description"] and "<dados_do_veiculo>" in seen[0]
    db = app_module._raw_connect()
    assert db.execute("SELECT feature FROM ai_usage ORDER BY id DESC LIMIT 1").fetchone()["feature"] == "anuncio"
    db.executescript("DELETE FROM ai_usage")
    db.close()


def test_documento_da_reserva_pdf_e_historico_de_inspecoes(ctx):
    c, vid = ctx["c"], ctx["v"]["AAB-303-MP"]["id"]
    from conftest import d
    bid = c.post("/api/bookings", headers=ctx["cli"], json={"vehicle_id": vid, "start_date": d(400), "end_date": d(402),
                 "with_driver": 0, "driver_license_number": "CD123456", "accept_contract": True}).get_json()["id"]
    c.post("/api/payments", headers=ctx["cli"], json={"booking_id": bid, "method": "mpesa"})
    r = c.post(f"/api/bookings/{bid}/inspection", headers=ctx["owner"], content_type="multipart/form-data",
               data={"type": "entrega", "odometer": "41000", "fuel_level": "cheio", "damages": "Risco na porta traseira",
                     "accessories": ["macaco"], "photos": [(io.BytesIO(_png()), "frente.png")]})
    assert r.status_code == 201 and len(r.get_json()["photos"]) == 1
    c.post(f"/api/bookings/{bid}/inspection", headers=ctx["owner"], content_type="multipart/form-data",
           data={"type": "devolucao", "odometer": "41350", "fuel_level": "1/2", "accessories": []})
    for who in ("cli", "owner", "admin"):
        pdf = c.get(f"/api/bookings/{bid}/document.pdf", headers=ctx[who])
        assert pdf.status_code == 200 and pdf.data[:5] == b"%PDF-", who
    assert len(pdf.data) > 20000                                        # inclui a foto
    other = c.post("/api/auth/register", json={
        "name": "Outro Cliente", "email": "outro.cliente.f4@exemplo.co.mz", "password": "segredo123", "role": "cliente",
        "phone": "+258 84 555 0091", "license_number": "CD765491"}).get_json()
    assert c.get(f"/api/bookings/{bid}/document.pdf",
                 headers={"Authorization": "Bearer " + other["token"]}).status_code in (403, 404)
    h = c.get(f"/api/vehicles/{vid}/inspections", headers=ctx["owner"]).get_json()
    mine = [x for x in h["inspections"] if x["booking_id"] == bid]
    assert {x["type"] for x in mine} == {"entrega", "devolucao"} and h["with_damage"] >= 1
    assert c.get(f"/api/vehicles/{vid}/inspections", headers=ctx["cli"]).status_code == 403


CSV = ("marca;modelo;matricula;categoria;cor;tracao;transmissao;combustivel;cilindrada;lugares;portas;ano;preco_dia;"
       "provincia;local;malas;carga_kg;com_motorista;preco_motorista_dia;descricao\n"
       "Toyota;Corolla;AFD-111-MP;Sedan;Branco;2WD;Automática;Gasolina;1.8;5;4;2019;3 500;Maputo Cidade;Polana, Maputo;2;;não;;"
       "Corolla automático, limpo e revisto. Não é permitido fumar.\n"
       "Nissan;Navara;AFD-222-MP;Avião;Preto;4x4;Manual;Diesel;2.5;5;4;2018;6000;Maputo Cidade;Matola;;1000;sim;800;"
       "Pick-up robusta para obras e viagens longas.\n"
       "Toyota;Vitz;AAB-101-MP;Hatchback;Prata;2WD;Manual;Gasolina;1.0;5;4;2015;2000;Maputo Cidade;Baixa, Maputo;1;;não;;"
       "Económico e fácil de estacionar na cidade.\n")


def test_importacao_csv_valida_antes_de_criar(ctx):
    c = ctx["c"]
    tpl = c.get("/api/vehicles/import-template.csv", headers=ctx["owner"])
    assert tpl.status_code == 200 and "matricula" in tpl.get_data(as_text=True)
    up = lambda confirm: c.post("/api/vehicles/import", headers=ctx["owner"], content_type="multipart/form-data",
                                data={"confirm": confirm, "file": (io.BytesIO(CSV.encode("utf-8")), "frota.csv")})
    r = up("0").get_json()
    assert r["valid"] == 1 and r["invalid"] == 2 and r["created"] == 0
    bad = {x["line"]: x for x in r["rows"] if not x["ok"]}
    assert bad[3]["column"] == "categoria" and "Já existe" in bad[4]["error"]
    plates = lambda: {v["plate"] for v in c.get("/api/vehicles", headers=ctx["owner"]).get_json()}
    assert "AFD-111-MP" not in plates()
    r = up("1").get_json()
    assert r["created"] == 1 and "AFD-111-MP" in plates()
    v = next(v for v in c.get("/api/vehicles", headers=ctx["owner"]).get_json() if v["plate"] == "AFD-111-MP")
    assert v["approval_status"] == "pending" and v["price_per_day"] == 3500 and v["transmission"] == "automatica"
    assert c.post("/api/vehicles/import", headers=ctx["cli"], content_type="multipart/form-data",
                  data={"file": (io.BytesIO(CSV.encode()), "f.csv")}).status_code == 403


def test_fotos_reduzidas_ao_enviar(ctx):
    """Foto de telemóvel grande → guardada até 1600 px + miniatura 640 px para os cartões; repetida é recusada."""
    from PIL import Image
    c = ctx["c"]
    vid = ctx["v"]["AAB-303-MP"]["id"]
    buf = io.BytesIO()
    im = Image.effect_noise((4000, 3000), 60).convert("RGB")
    im.save(buf, "JPEG", quality=95)
    big = buf.getvalue()
    assert len(big) > 1_000_000
    r = c.post(f"/api/vehicles/{vid}/photos", headers=ctx["owner"], content_type="multipart/form-data",
               data={"photos": [(io.BytesIO(big), "telemovel.jpg")]})
    assert r.status_code == 201, r.get_json()
    url = r.get_json()["saved"][0]["url"]
    folder = c.app_module.VEHICLE_PHOTOS_FOLDER
    import os
    full = Image.open(os.path.join(folder, os.path.basename(url)))
    thumb = Image.open(os.path.join(folder, os.path.basename(url).replace(".jpg", "_t.jpg")))
    assert max(full.size) == 1600 and max(thumb.size) == 640
    assert os.path.getsize(os.path.join(folder, os.path.basename(url))) < len(big) / 2
    card = next(v for v in c.get("/api/vehicles", headers=ctx["owner"]).get_json() if v["id"] == vid)
    assert any(u.endswith("_t.jpg") for u in card["photo_list"].split("|"))
    dup = c.post(f"/api/vehicles/{vid}/photos", headers=ctx["owner"], content_type="multipart/form-data",
                 data={"photos": [(io.BytesIO(big), "outra.jpg")]})
    assert dup.status_code == 400 and "repetida" in dup.get_json()["error"]
    pid = r.get_json()["saved"][0]["id"]
    assert c.delete(f"/api/vehicles/{vid}/photos/{pid}", headers=ctx["owner"]).status_code == 200
    assert not os.path.exists(os.path.join(folder, os.path.basename(url).replace(".jpg", "_t.jpg")))
