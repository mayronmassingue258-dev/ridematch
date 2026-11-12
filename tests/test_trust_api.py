"""Integração — Fase 3 (Trust): documentos do veículo e selos, reputação com dados reais, respostas e
contestações, avaliação do cliente, inspeções com acessórios/confirmação e contrato digital.
Precisa de TEST_DATABASE_URL."""
import io

import pytest

from conftest import d, login

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 12000


def book(c, h, vid, s, e, **kw):
    body = {"vehicle_id": vid, "start_date": s, "end_date": e, "with_driver": 0, "driver_license_number": "CD123456",
            "accept_contract": True, **kw}
    return c.post("/api/bookings", headers=h, json=body)


def finished_booking(ctx, vid, s, e):
    """Reserva paga, iniciada e concluída — como acontece na vida real."""
    c = ctx["c"]
    bid = book(c, ctx["cli"], vid, s, e).get_json()["id"]
    assert c.post("/api/payments", headers=ctx["cli"], json={"booking_id": bid, "method": "mpesa"}).status_code == 201
    assert c.put(f"/api/bookings/{bid}/status", headers=ctx["owner"], json={"status": "em_curso"}).status_code == 200
    assert c.put(f"/api/bookings/{bid}/status", headers=ctx["owner"], json={"status": "concluida"}).status_code == 200
    return bid


def upload(c, h, vid, doc_type, expires=None, **extra):
    data = {"document_type": doc_type, "file": (io.BytesIO(PNG), "doc.png"), **extra}
    if expires:
        data["expires_at"] = expires
    return c.post(f"/api/vehicles/{vid}/documents", headers=h, data=data, content_type="multipart/form-data")


@pytest.fixture(scope="module")
def ctx(client):
    c = client
    owner = login(c, "operador@ridematch.co.mz", "operador123", "operador")
    cli = login(c, "cliente@ridematch.co.mz", "cliente123", "cliente")
    admin = login(c, "admin@ridematch.co.mz", "admin123", "admin")
    r = c.post("/api/auth/register", json={
        "name": "Rosa Mabunda", "email": "rosa.mabunda@exemplo.co.mz", "password": "segredo123", "role": "operador",
        "phone": "+258 84 555 0002", "city": "Nampula", "province": "Nampula", "owner_type": "individual",
        "bi_number": "110100765433C", "license_number": "CD765433"})
    assert r.status_code == 201, r.get_json()
    other = {"Authorization": "Bearer " + r.get_json()["token"]}
    vehicles = {v["plate"]: v for v in c.get("/api/vehicles", headers=owner).get_json()}
    for v in vehicles.values():   # outros módulos mudam o modo de reserva; aqui todos são imediatos
        c.put(f"/api/vehicles/{v['id']}", headers=owner, json={"reservation_mode": "instant"})
    return {"c": c, "owner": owner, "cli": cli, "admin": admin, "other": other, "other_id": r.get_json()["user"]["id"],
            "v": vehicles}


def test_reserva_exige_aceitar_contrato_e_guarda_a_versao(ctx):
    c, vid = ctx["c"], ctx["v"]["AAB-101-MP"]["id"]
    r = c.post("/api/bookings", headers=ctx["cli"], json={"vehicle_id": vid, "start_date": d(100), "end_date": d(102),
                                                         "with_driver": 0, "driver_license_number": "CD123456"})
    assert r.status_code == 400 and r.get_json()["field"] == "accept_contract"
    bid = book(c, ctx["cli"], vid, d(100), d(102)).get_json()["id"]
    k = c.get(f"/api/bookings/{bid}/contract", headers=ctx["cli"]).get_json()
    assert k["accepted_at"] and k["version"] == 1 and "AAB-101-MP" in k["text"] and "Amélia" in k["text"]
    assert "{{" not in k["text"] and "legislação moçambicana" in k["legal_note"]
    assert c.get(f"/api/bookings/{bid}/contract", headers=ctx["other"]).status_code == 403
    # o Admin publica uma versão nova; a reserva antiga continua na versão que o cliente aceitou
    tpl = c.get("/api/contract-template").get_json()
    bad = c.post("/api/admin/contract-templates", headers=ctx["admin"], json={"title": "Contrato v2",
                                                                              "body": tpl["body"] + " {{campo_falso}}"})
    assert bad.status_code == 400 and "campo_falso" in bad.get_json()["error"]
    ok = c.post("/api/admin/contract-templates", headers=ctx["admin"], json={"title": "Contrato v2",
                                                                             "body": tpl["body"] + "\n11. FORO\nMaputo."})
    assert ok.status_code == 201 and ok.get_json()["version"] == 2
    assert c.get(f"/api/bookings/{bid}/contract", headers=ctx["cli"]).get_json()["version"] == 1
    bid2 = book(c, ctx["cli"], vid, d(110), d(111)).get_json()["id"]
    assert "11. FORO" in c.get(f"/api/bookings/{bid2}/contract", headers=ctx["owner"]).get_json()["text"]


def test_documentos_do_veiculo_e_selos(ctx):
    c, vid = ctx["c"], ctx["v"]["AAB-202-MP"]["id"]
    assert upload(c, ctx["other"], vid, "livrete").status_code == 403
    r = upload(c, ctx["owner"], vid, "seguro")
    assert r.status_code == 400 and r.get_json()["field"] == "expires_at"
    assert upload(c, ctx["owner"], vid, "seguro", d(-1)).get_json()["field"] == "expires_at"
    liv = upload(c, ctx["owner"], vid, "livrete", document_number="LV-1234").get_json()["id"]
    seg = upload(c, ctx["owner"], vid, "seguro", d(200)).get_json()["id"]
    pub = c.get(f"/api/vehicles/{vid}").get_json()
    assert pub["trust"]["documents_verified"] is False and "LV-1234" not in str(pub)
    queue = c.get("/api/admin/documents", headers=ctx["admin"]).get_json()
    assert {liv, seg} <= {x["id"] for x in queue}
    r = c.put(f"/api/admin/documents/{seg}", headers=ctx["admin"], json={"status": "rejected"})
    assert r.status_code == 400 and r.get_json()["field"] == "reason"
    assert c.put(f"/api/admin/documents/{liv}", headers=ctx["admin"], json={"status": "verified"}).status_code == 200
    assert c.put(f"/api/admin/documents/{seg}", headers=ctx["admin"],
                 json={"status": "rejected", "reason": "Apólice ilegível"}).status_code == 200
    docs = c.get(f"/api/vehicles/{vid}/documents", headers=ctx["owner"]).get_json()
    assert next(x for x in docs["documents"] if x["id"] == seg)["rejection_reason"] == "Apólice ilegível"
    # contestação do documento rejeitado
    short = c.post("/api/appeals", headers=ctx["owner"], json={"kind": "documento", "target_id": seg, "reason": "não"})
    assert short.status_code == 400 and short.get_json()["field"] == "reason"
    assert c.post("/api/appeals", headers=ctx["other"], json={"kind": "documento", "target_id": seg,
                                                              "reason": "A apólice está perfeitamente legível."}).status_code == 403
    ap = c.post("/api/appeals", headers=ctx["owner"], json={"kind": "documento", "target_id": seg,
                                                            "reason": "Enviei a apólice original, está legível na página 2."})
    assert ap.status_code == 201
    assert c.post("/api/appeals", headers=ctx["owner"], json={"kind": "documento", "target_id": seg,
                                                              "reason": "Enviei a apólice original outra vez."}).status_code == 409
    adm = c.get("/api/appeals", headers=ctx["admin"]).get_json()
    assert any(a["id"] == ap.get_json()["id"] and "Apólice ilegível" in a["context"] for a in adm)
    assert c.put(f"/api/admin/appeals/{ap.get_json()['id']}", headers=ctx["admin"],
                 json={"status": "aceite", "response": "Revisto: a página 2 está legível."}).status_code == 200
    assert c.put(f"/api/admin/documents/{seg}", headers=ctx["admin"], json={"status": "verified"}).status_code == 200
    t = c.get(f"/api/vehicles/{vid}").get_json()["trust"]
    assert t["documents_verified"] and t["plate_confirmed"] and t["insurance_valid"] and t["owner_verified"]
    # validade que passa: o selo desaparece e o Dono é avisado
    db = c.app_module._raw_connect()
    db.execute("UPDATE documents SET expires_at=? WHERE id=?", (d(-2), seg))
    db.commit()
    db.close()
    t = c.get(f"/api/vehicles/{vid}").get_json()["trust"]
    assert t["insurance_valid"] is False and t["documents_verified"] is False and t["expired_documents"]
    db = c.app_module._raw_connect()
    c.app_module.check_document_expiry(db, force=True)
    db.close()
    notes = c.get("/api/notifications", headers=ctx["owner"]).get_json()["items"]
    assert any(n["title"] == "Documento expirado" for n in notes)


def test_avaliacoes_publicas_resposta_e_contestacao(ctx):
    c, vid = ctx["c"], ctx["v"]["AAB-303-MP"]["id"]
    bid = finished_booking(ctx, vid, d(120), d(122))
    assert c.post("/api/reviews", headers=ctx["cli"], json={"booking_id": bid, "rating": 1,
                                                           "comment": "Carro sujo e atrasado"}).status_code == 201
    pub = c.get(f"/api/vehicles/{vid}/reviews").get_json()
    rev = next(r for r in pub if r["comment"] == "Carro sujo e atrasado")
    assert rev["customer_name"] == "Amélia C." and rev["verified_booking"] is True
    assert c.post(f"/api/reviews/{rev['id']}/reply", headers=ctx["other"], json={"reply": "Não é meu"}).status_code == 403
    assert c.post(f"/api/reviews/{rev['id']}/reply", headers=ctx["owner"],
                  json={"reply": "Lamentamos, já falámos com o motorista."}).status_code == 200
    assert c.post(f"/api/reviews/{rev['id']}/reply", headers=ctx["owner"], json={"reply": "Outra vez"}).status_code == 409
    assert c.get(f"/api/vehicles/{vid}/reviews").get_json()[0]["owner_reply"].startswith("Lamentamos")
    before = c.get(f"/api/vehicles/{vid}").get_json()["review_count"]
    ap = c.post("/api/appeals", headers=ctx["owner"], json={"kind": "avaliacao", "target_id": rev["id"],
                                                            "reason": "A inspeção de entrega mostra o carro limpo."}).get_json()
    assert c.put(f"/api/admin/appeals/{ap['id']}", headers=ctx["admin"],
                 json={"status": "aceite", "response": "As fotos confirmam o veículo limpo."}).status_code == 200
    assert rev["id"] not in [r["id"] for r in c.get(f"/api/vehicles/{vid}/reviews").get_json()]
    assert c.get(f"/api/vehicles/{vid}").get_json()["review_count"] == before - 1
    mine = c.get("/api/appeals", headers=ctx["owner"]).get_json()
    assert any(a["id"] == ap["id"] and a["status"] == "aceite" for a in mine)


def test_dono_avalia_cliente_e_cliente_contesta(ctx):
    c, vid = ctx["c"], ctx["v"]["AAB-404-MP"]["id"]
    bid = finished_booking(ctx, vid, d(130), d(131))
    r = c.post(f"/api/bookings/{bid}/customer-review", headers=ctx["owner"], json={"rating": 2})
    assert r.status_code == 400 and r.get_json()["field"] == "comment"
    assert c.post(f"/api/bookings/{bid}/customer-review", headers=ctx["other"],
                  json={"rating": 5}).status_code == 403
    assert c.post(f"/api/bookings/{bid}/customer-review", headers=ctx["owner"],
                  json={"rating": 2, "comment": "Devolveu com o depósito vazio"}).status_code == 201
    me = c.get("/api/me/reputation", headers=ctx["cli"]).get_json()
    cid = c.get("/api/auth/me", headers=ctx["cli"]).get_json()["id"]
    assert me["rating_count"] >= 1 and me["completed_bookings"] >= 1
    rep = c.get(f"/api/customers/{cid}/reputation", headers=ctx["owner"]).get_json()
    assert rep["rating"] == me["rating"]
    assert c.get(f"/api/customers/{cid}/reputation", headers=ctx["other"]).status_code == 403   # nunca reservou com ele
    rid = me["reviews"][0]["id"]
    ap = c.post("/api/appeals", headers=ctx["cli"], json={"kind": "avaliacao_cliente", "target_id": rid,
                                                          "reason": "A inspeção de devolução diz depósito cheio."})
    assert ap.status_code == 201
    assert c.put(f"/api/admin/appeals/{ap.get_json()['id']}", headers=ctx["admin"],
                 json={"status": "recusada", "response": "A fatura de combustível confirma o depósito vazio."}).status_code == 200
    assert c.get("/api/me/reputation", headers=ctx["cli"]).get_json()["rating_count"] == me["rating_count"]


def test_inspecoes_com_acessorios_confirmacao_e_resumo(ctx):
    c, vid = ctx["c"], ctx["v"]["AAB-505-MP"]["id"]
    bid = book(c, ctx["cli"], vid, d(140), d(142)).get_json()["id"]
    c.post("/api/payments", headers=ctx["cli"], json={"booking_id": bid, "method": "mpesa"})
    form = {"type": "entrega", "odometer": "60000", "fuel_level": "cheio", "damages": "Risco no para-choques",
            "accessories": ["pneu_sobressalente", "macaco", "triangulo", "inventado"]}
    assert c.post(f"/api/bookings/{bid}/inspection", headers=ctx["owner"], data=form,
                  content_type="multipart/form-data").status_code == 201
    assert c.post(f"/api/bookings/{bid}/inspection", headers=ctx["owner"], data=form,
                  content_type="multipart/form-data").status_code == 409            # uma inspeção de entrega por reserva
    assert c.post(f"/api/bookings/{bid}/inspection", headers=ctx["owner"], content_type="multipart/form-data",
                  data={"type": "devolucao", "odometer": "60450", "fuel_level": "1/2",
                        "accessories": ["pneu_sobressalente", "macaco"]}).status_code == 201
    insp = c.get(f"/api/bookings/{bid}/inspections", headers=ctx["cli"]).get_json()
    assert insp[0]["accessories"] == ["macaco", "pneu_sobressalente", "triangulo"]
    r = c.put(f"/api/inspections/{insp[1]['id']}/response", headers=ctx["cli"], json={"response": "contestada"})
    assert r.status_code == 400 and r.get_json()["field"] == "note"
    assert c.put(f"/api/inspections/{insp[0]['id']}/response", headers=ctx["cli"],
                 json={"response": "confirmada"}).status_code == 200
    assert c.put(f"/api/inspections/{insp[1]['id']}/response", headers=ctx["cli"],
                 json={"response": "contestada", "note": "Entreguei o triângulo na mão do motorista."}).status_code == 200
    assert c.put(f"/api/inspections/{insp[1]['id']}/response", headers=ctx["cli"],
                 json={"response": "confirmada"}).status_code == 409
    assert c.put(f"/api/inspections/{insp[1]['id']}/response", headers=ctx["owner"],
                 json={"response": "confirmada"}).status_code == 403
    op = c.get(f"/api/bookings/{bid}/contract", headers=ctx["owner"]).get_json()["operation"]
    assert op["km_driven"] == 450 and op["missing_accessories"] == ["Triângulo de sinalização"] and op["fuel_change"] == -2
    assert op["return"]["customer_response"] == "contestada"
    assert any(n["title"] == "Inspeção contestada" for n in c.get("/api/notifications", headers=ctx["owner"]).get_json()["items"])


def test_caucao_retida_contestada_e_devolvida(ctx):
    c, vid = ctx["c"], ctx["v"]["AAB-606-MP"]["id"]
    bid = finished_booking(ctx, vid, d(150), d(151))
    assert c.post("/api/appeals", headers=ctx["cli"], json={"kind": "caucao", "target_id": bid,
                                                            "reason": "A caução ainda não foi retida, mas contesto."}).status_code == 403
    assert c.put(f"/api/bookings/{bid}/deposit", headers=ctx["owner"],
                 json={"status": "retida", "notes": "Jante riscada"}).status_code == 200
    ap = c.post("/api/appeals", headers=ctx["cli"], json={"kind": "caucao", "target_id": bid,
                                                          "reason": "A jante já estava riscada na inspeção de entrega."})
    assert ap.status_code == 201
    assert c.put(f"/api/admin/appeals/{ap.get_json()['id']}", headers=ctx["admin"],
                 json={"status": "aceite", "response": "O risco consta da inspeção de entrega."}).status_code == 200
    assert c.put(f"/api/admin/appeals/{ap.get_json()['id']}", headers=ctx["admin"],
                 json={"status": "recusada", "response": "Mudei de ideias sobre isto."}).status_code == 409
    rec = c.get(f"/api/bookings/{bid}/receipt", headers=ctx["cli"]).get_json()["booking"]
    assert rec["deposit_status"] == "devolvida" and "Contestação aceite" in rec["deposit_notes"]


def test_reputacao_do_dono_com_dados_reais(ctx):
    c, vid = ctx["c"], ctx["v"]["AAB-101-MP"]["id"]
    bid = book(c, ctx["cli"], vid, d(160), d(161)).get_json()["id"]
    c.post("/api/payments", headers=ctx["cli"], json={"booking_id": bid, "method": "mpesa"})
    assert c.put(f"/api/bookings/{bid}/status", headers=ctx["owner"],
                 json={"status": "cancelada", "reason": "Avaria"}).status_code == 200
    rep = c.get(f"/api/vehicles/{vid}").get_json()["owner_reputation"]
    assert rep["owner_cancellations"] >= 1 and rep["completed_bookings"] >= 3
    assert rep["owner_cancellation_rate"] is not None and 0 < rep["owner_cancellation_rate"] < 100
    new_owner = c.get("/api/owner/profile", headers=ctx["other"]).get_json()["reputation"]
    assert new_owner["is_new"] and new_owner["owner_cancellation_rate"] is None and new_owner["rating"] is None


def test_contestar_verificacao_da_conta(ctx):
    c = ctx["c"]
    oid = ctx["other_id"]
    assert c.post("/api/appeals", headers=ctx["other"], json={"kind": "verificacao", "target_id": oid,
                                                              "reason": "A minha conta nem foi rejeitada ainda."}).status_code == 403
    assert c.put(f"/api/admin/owners/{oid}/verification", headers=ctx["admin"],
                 json={"status": "rejected", "reason": "BI ilegível"}).status_code == 200
    prof = c.get("/api/owner/profile", headers=ctx["other"]).get_json()["verification"]
    assert prof["label"] == "Rejeitado" and prof["reason"] == "BI ilegível"
    assert c.post("/api/appeals", headers=ctx["owner"], json={"kind": "verificacao", "target_id": oid,
                                                              "reason": "Contesto a conta de outra pessoa."}).status_code == 403
    ap = c.post("/api/appeals", headers=ctx["other"], json={"kind": "verificacao", "target_id": oid,
                                                            "reason": "Enviei uma nova foto do BI, agora legível."})
    assert ap.status_code == 201
    assert c.put(f"/api/admin/appeals/{ap.get_json()['id']}", headers=ctx["admin"],
                 json={"status": "aceite", "response": "Vamos rever o novo BI."}).status_code == 200
    prof = c.get("/api/owner/profile", headers=ctx["other"]).get_json()["verification"]
    assert prof["status"] == "under_review" and prof["appeal"]["status"] == "aceite"
