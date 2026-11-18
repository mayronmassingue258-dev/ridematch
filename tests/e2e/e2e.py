import os
"""Teste ponta-a-ponta da API RideMatch (corre contra um servidor local em dev)."""
import json, sys, urllib.request, urllib.error, datetime, uuid, re

BASE = os.environ.get("E2E_BASE", "http://localhost:5055")
ADMIN_ENTRY = None
fails = 0


def call(method, path, body=None, token=None, admin=False, expect=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    if admin:
        headers["X-Admin-Entry"] = ADMIN_ENTRY
    if method == "POST" and path == "/api/bookings" and isinstance(body, dict):
        body = {"accept_contract": True, **body}   # Fase 3: contrato aceite
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req) as r:
            code, out = r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        code = e.code
        raw = e.read()
        try:
            out = json.loads(raw)
        except Exception:
            out = {"raw": raw[:200]}
    if expect is not None:
        ok = code == expect if isinstance(expect, int) else code in expect
        check(ok, f"{method} {path} -> {code} (esperado {expect}) {out if not ok else ''}")
    return code, out


import zlib, struct, os as _os


def png(seed, w=120, h=120):
    raw = b"".join(b"\x00" + _os.urandom(w * 3) for _ in range(h))
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


def upload(path, field, files, token, extra=None):
    boundary = "----rm" + uuid.uuid4().hex
    body = b""
    for k, v in (extra or {}).items():
        body += f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode()
    for name, content in files:
        body += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{field}\"; filename=\"{name}\"\r\n"
                 f"Content-Type: application/octet-stream\r\n\r\n").encode() + content + b"\r\n"
    body += f"--{boundary}--\r\n".encode()
    req = urllib.request.Request(BASE + path, data=body, method="POST",
                                 headers={"Authorization": "Bearer " + token, "Content-Type": "multipart/form-data; boundary=" + boundary})
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def check(cond, msg):
    global fails
    print(("OK   " if cond else "FAIL ") + msg)
    if not cond:
        fails += 1


html = urllib.request.urlopen(BASE + "/admin").read().decode()
ADMIN_ENTRY = re.search(r'__ADMIN_ENTRY="([^"]+)"', html).group(1)

today = datetime.date.today()
d = lambda n: (today + datetime.timedelta(days=n)).isoformat()

# --- logins
_, r = call("POST", "/api/auth/login", {"email": "admin@ridematch.co.mz", "password": "admin123", "role": "admin"}, admin=True, expect=200)
admin = r["token"]
call("POST", "/api/auth/login", {"email": "admin@ridematch.co.mz", "password": "admin123"}, expect=401)  # admin fora do endereço secreto
_, r = call("POST", "/api/auth/login", {"email": "operador@ridematch.co.mz", "password": "operador123", "role": "operador"}, expect=200)
owner1 = r["token"]
_, r = call("POST", "/api/auth/login", {"email": "cliente@ridematch.co.mz", "password": "cliente123", "role": "cliente"}, expect=200)
cli1 = r["token"]

# --- registos novos
suf = uuid.uuid4().hex[:6]
OWNER = {"name": "joão de sousa", "email": f"dono2{suf}@x.co.mz", "password": "segredo123", "role": "operador",
         "phone": "+258 84 123 4567", "city": "Matola", "province": "Maputo Província",
         "owner_type": "individual", "bi_number": "110100123456b", "license_number": "CD 123456"}
# --- validação rigorosa no registo
for bad, field in [({"name": "X"}, "name"), ({"name": "asd 123"}, "name"), ({"email": "naoemail"}, "email"),
                   ({"password": "abc"}, "password"), ({"password": "abcdefgh"}, "password"),
                   ({"phone": "+258 12 345"}, "phone"), ({"phone": "+258 91 234 5678"}, "phone"),
                   ({"bi_number": "123456789012"}, "bi_number"), ({"bi_number": "abc"}, "bi_number"),
                   ({"license_number": "xx"}, "owner_license"), ({"province": "Lisboa"}, "province"),
                   ({"city": "1"}, "city"), ({"nuit": "1234"}, "nuit")]:
    code, out = call("POST", "/api/auth/register", {**OWNER, **bad})
    check(code == 400 and out.get("field") == field, f"registo recusa {bad} -> {code} {out}")
_, r = call("POST", "/api/auth/register", OWNER, expect=201)
owner2 = r["token"]; owner2_id = r["user"]["id"]
check(r["user"]["name"] == "João de Sousa" and r["user"]["bi_number"] == "110100123456B" and r["user"]["phone"] == "+258 84 123 4567",
      f"dados normalizados ({r['user']['name']}, {r['user']['bi_number']}, {r['user']['phone']})")
_, r = call("POST", "/api/auth/register", {"name": "Cliente <img src=x onerror=alert(1)>", "email": f"cli2{suf}@x.co.mz", "password": "segredo123", "phone": "+258 85 000 1111"})
check(_ == 400, "nome com HTML recusado")
_, r = call("POST", "/api/auth/register", {"name": "Marta Cossa", "email": f"cli2{suf}@x.co.mz", "password": "segredo123", "phone": "+258 85 000 1111"}, expect=201)
cli2 = r["token"]
call("POST", "/api/auth/register", {"name": "Ana Admin", "email": f"adm{suf}@x.co", "password": "segredo123", "phone": "+258 84 111 2222", "role": "admin", "invite_code": "RIDE-ADMIN-2026"}, expect=403)

# --- veículos: visibilidade
_, pub = call("GET", "/api/vehicles?public_only=1", expect=200)
check(len(pub) >= 6, f"lista pública tem veículos ({len(pub)})")
_, o2v = call("GET", "/api/vehicles", token=owner2, expect=200)
check(len(o2v) == 0, "Dono novo NÃO vê veículos de outro Dono no painel")
import random as _r
plate = f"{''.join(_r.choice('ABCDEFGHJKLMNPRSTUVWXYZ') for _ in range(3))} {_r.randint(100,999)} mp"
VEH = {"name": "Fiesta", "category": "hatchback", "plate": plate, "price_per_day": 2000, "year": 2019,
       "location": "Sommerschield", "provincia": "Maputo Cidade", "marca": "ford", "cilindrada": "1,4", "color": "Azul",
       "transmission": "manual", "fuel_type": "gasolina", "seats": 5, "traction": "2wd",
       "description": "Carro económico em bom estado, ar condicionado a funcionar, ideal para a cidade."}
for bad, field in [({"name": "aaaa"}, "name"), ({"plate": "123"}, "plate"), ({"cilindrada": "muito"}, "cilindrada"),
                   ({"price_per_day": 5}, "price_per_day"), ({"year": 1900}, "year"), ({"provincia": "Maputo"}, "provincia"),
                   ({"description": "bom"}, "description"), ({"seats": 0}, "seats"), ({"color": "Furta-cor"}, "color"),
                   ({"location": ""}, "location")]:
    code, out = call("POST", "/api/vehicles", {**VEH, **bad}, token=owner2)
    check(code == 400 and out.get("field") == field, f"veículo recusa {bad} -> {code} {out}")
_, r = call("POST", "/api/vehicles", VEH, token=owner2, expect=201)
newv = r["id"]
check(r["plate"] == plate.upper().replace(" ", "-") and r["cilindrada"] == "1.4L" and r["marca"] == "Ford", f"normalizado {r['plate']} {r['cilindrada']} {r['marca']}")
check(r["approval_status"] == "pending" and "fotos" in (r["approval_reason"] or ""), f"pendente à espera de fotos: {r['approval_reason']}")
call("POST", "/api/vehicles", VEH, token=owner2, expect=400)  # matrícula repetida
# fotos: lixo, pequenas e repetidas são recusadas
code, out = upload(f"/api/vehicles/{newv}/photos", "photos", [("x.jpg", b"isto nao e imagem" * 2000)], owner2)
check(code == 400, "ficheiro falso com extensão .jpg recusado")
p1 = png(1)
code, out = upload(f"/api/vehicles/{newv}/photos", "photos", [("a.png", p1), ("b.png", p1), ("c.png", png(2))], owner2)
check(code == 201 and len(out["saved"]) == 2 and len(out["refused"]) == 1, f"foto repetida recusada {out.get('refused')}")
code, out = upload(f"/api/vehicles/{newv}/photos", "photos", [("d.png", png(3))], owner2)
check(out["approval_status"] == "pending" and any("BI" in i for i in out["issues"]), f"falta o BI: {out['issues']}")
code, out = upload("/api/owner/documents", "file", [("bi.png", png(9))], owner2, {"document_type": "bi"})
check(code == 201, "BI enviado")
_, vv = call("GET", f"/api/vehicles/{newv}", token=owner2)
check(vv["approval_status"] == "approved", f"aprovado automaticamente depois do BI ({vv['approval_status']} {vv['approval_reason']})")
_, pubx = call("GET", "/api/vehicles?public_only=1")
check(any(v["id"] == newv for v in pubx), "veículo auto-aprovado aparece na pesquisa")
# preço anormal -> revisão manual
call("PUT", f"/api/vehicles/{newv}", {"price_per_day": 90000}, token=owner2, expect=200)
_, vv = call("GET", f"/api/vehicles/{newv}", token=owner2)
check(vv["approval_status"] == "pending" and "revisão" in vv["approval_reason"], f"preço anormal vai a revisão: {vv['approval_reason']}")
call("PUT", f"/api/vehicles/{newv}", {"price_per_day": 2200}, token=owner2, expect=200)
_, vv = call("GET", f"/api/vehicles/{newv}", token=owner2)
check(vv["approval_status"] == "approved", "corrigido o preço volta a ser publicado")
call("PUT", f"/api/admin/vehicles/{newv}/approval", {"status": "rejected", "reason": "Fotos não correspondem"}, token=admin, expect=200)
call("PUT", f"/api/vehicles/{newv}", {"description": "Carro económico, fotos novas e reais, ar condicionado a funcionar."}, token=owner2, expect=200)
_, vv = call("GET", f"/api/vehicles/{newv}", token=owner2)
check(vv["approval_status"] == "pending", "rejeitado pelo Admin nunca é reaprovado sozinho")
call("PUT", f"/api/admin/vehicles/{newv}/approval", {"status": "pending"}, token=admin)  # deixa pendente (fora da pesquisa)
_, pub2 = call("GET", "/api/vehicles", expect=200)
check(all(v["id"] != newv for v in pub2), "veículo por aprovar não aparece ao público")
call("GET", f"/api/vehicles/{newv}", expect=404)
# cliente sem telefone (ex: conta Google) não pode reservar

call("GET", f"/api/vehicles/{newv}", token=owner2, expect=200)
call("PUT", f"/api/vehicles/{pub[0]['id']}", {"price_per_day": 1}, token=owner2, expect=403)
_, adminv = call("GET", "/api/vehicles", token=admin, expect=200)
check(any(v["id"] == newv for v in adminv), "Admin vê veículo pendente")
call("GET", "/api/vehicles?max_price=abc", expect=400)

# --- reserva
veh = next(v for v in pub if not v["with_driver"])
vdriver = next(v for v in pub if v["with_driver"])
call("POST", "/api/bookings", {"vehicle_id": veh["id"], "start_date": d(-3), "end_date": d(2), "with_driver": 0, "driver_license_number": "MZ-CD-19283"}, token=cli1, expect=400)
call("POST", "/api/bookings", {"vehicle_id": veh["id"], "start_date": d(5), "end_date": d(3), "with_driver": 0}, token=cli1, expect=400)
call("POST", "/api/bookings", {"vehicle_id": veh["id"], "start_date": "xx", "end_date": d(3)}, token=cli1, expect=400)
call("POST", "/api/bookings", {"vehicle_id": newv, "start_date": d(1), "end_date": d(3), "with_driver": 0}, token=cli1, expect=404)
_, b1 = call("POST", "/api/bookings", {"vehicle_id": veh["id"], "start_date": d(1), "end_date": d(4), "with_driver": 0}, token=cli1, expect=201)
check(b1["grand_total"] == 3 * veh["price_per_day"] + 2 * veh["price_per_day"], "total = 3 dias + caução")
call("POST", "/api/bookings", {"vehicle_id": veh["id"], "start_date": d(2), "end_date": d(6), "with_driver": 0, "driver_license_number": "CD999999"}, token=cli2, expect=409)
_, b2 = call("POST", "/api/bookings", {"vehicle_id": veh["id"], "start_date": d(4), "end_date": d(6), "with_driver": 0, "driver_license_number": "CD999999"}, token=cli2, expect=201)
_, pubnow = call("GET", "/api/vehicles?public_only=1", expect=200)
check(any(v["id"] == veh["id"] for v in pubnow), "veículo com reserva futura continua visível na pesquisa")
_, avail = call("GET", f"/api/vehicles?public_only=1&start_date={d(2)}&end_date={d(3)}", expect=200)
check(all(v["id"] != veh["id"] for v in avail), "pesquisa por datas exclui veículo ocupado")

# com motorista: valor do motorista incluído no pagamento
_, b3 = call("POST", "/api/bookings", {"vehicle_id": vdriver["id"], "start_date": d(10), "end_date": d(12), "with_driver": 1}, token=cli1, expect=201)
check(b3["driver_fee_amount"] == 2 * vdriver["driver_fee_per_day"], "taxa de motorista calculada")

# --- pagamentos
call("POST", "/api/payments", {"booking_id": b1["id"], "method": "mpesa"}, token=cli2, expect=404)
_, p3 = call("POST", "/api/payments", {"booking_id": b3["id"], "method": "mpesa"}, token=cli1, expect=201)
check(abs(p3["amount"] - b3["grand_total"]) < 0.01, f"pagamento inclui motorista ({p3['amount']} == {b3['grand_total']})")
_, p1 = call("POST", "/api/payments", {"booking_id": b1["id"], "method": "emola"}, token=cli1, expect=201)
call("POST", "/api/payments", {"booking_id": b1["id"], "method": "emola"}, token=cli1, expect=409)
_, bal = call("GET", "/api/owner/balance", token=owner1, expect=200)
check(bal["balance"] > 0, f"Dono recebeu saldo ({bal['balance']})")

# --- autorização entre Donos
call("GET", f"/api/bookings/{b1['id']}/receipt", token=owner2, expect=403)
call("PUT", f"/api/bookings/{b1['id']}/cancel", {}, token=owner2, expect=403)
call("GET", f"/api/bookings/{b1['id']}/inspections", token=owner2, expect=403)
_, pays = call("GET", "/api/payments", token=owner2, expect=200)
check(len(pays) == 0, "Dono 2 não vê pagamentos do Dono 1")
_, fines = call("GET", "/api/fines", token=owner2, expect=200)
check(len(fines) == 0, "Dono 2 não vê multas de outros")
call("PUT", f"/api/bookings/{b2['id']}/status", {"status": "confirmada"}, token=owner1, expect=409)  # não pode confirmar sem pagamento

# --- ciclo de viagem
call("PUT", f"/api/bookings/{b1['id']}/status", {"status": "em_curso"}, token=owner1, expect=200)
call("PUT", f"/api/bookings/{b1['id']}/cancel", {}, token=cli1, expect=409)  # viagem já começou
call("PUT", f"/api/bookings/{b1['id']}/status", {"status": "concluida"}, token=owner1, expect=200)
call("POST", "/api/reviews", {"booking_id": b1["id"], "rating": 5, "comment": "Top"}, token=cli1, expect=201)
_, vd = call("GET", f"/api/vehicles/{veh['id']}", expect=200)
check(isinstance(vd["avg_rating"], (int, float)), f"avg_rating é número ({vd['avg_rating']!r})")

# --- multa ligada a reserva
call("POST", "/api/fines", {"booking_id": b1["id"], "reason": "Excesso de velocidade", "amount": 1500}, token=owner2, expect=403)
call("POST", "/api/fines", {"booking_id": b1["id"], "reason": "x", "amount": 1500}, token=owner1, expect=400)
_, f = call("POST", "/api/fines", {"booking_id": b1["id"], "reason": "Excesso de velocidade <b>", "amount": 1500}, token=owner1, expect=201)
call("PUT", f"/api/fines/{f['id']}/status", {"status": "paga"}, token=cli1, expect=403)
call("POST", "/api/payments", {"fine_id": f["id"], "method": "mpesa"}, token=cli1, expect=201)

# --- cancelamento de reserva paga -> ledger anulado
before = call("GET", "/api/owner/balance", token=owner1)[1]["balance"]
_, c = call("PUT", f"/api/bookings/{b3['id']}/cancel", {"reason": "mudança"}, token=cli1, expect=200)
check(c["refund_due"] > 0, "cancelamento pago indica reembolso")
after = call("GET", "/api/owner/balance", token=owner1)[1]["balance"]
check(after < before, f"saldo do Dono anulado ({before} -> {after})")

# --- outros
call("POST", "/api/payouts/request", {"amount": "abc", "method": "mpesa"}, token=owner1, expect=400)
call("POST", "/api/payouts/request", {"amount": 10, "method": "mpesa"}, token=owner1, expect=400)
call("POST", "/api/payouts/request", {"amount": 100, "method": "mpesa"}, token=owner1, expect=201)
call("POST", "/api/bookings", {"vehicle_id": veh["id"], "start_date": d(30), "end_date": d(31), "with_driver": 0, "delivery_requested": True, "delivery_address": "aqui"}, token=cli1, expect=400)
call("POST", "/api/coupons", {"code": "a b", "discount_type": "percentagem", "discount_value": 10}, token=admin, expect=400)
call("POST", "/api/coupons", {"code": "BEMVINDO10", "discount_type": "percentagem", "discount_value": 95}, token=admin, expect=400)

# --- login com Google (servidor Google falso em :5098)
code, g1 = call("POST", "/api/auth/google", {"credential": "bad"}, expect=401)
_, g1 = call("POST", "/api/auth/google", {"credential": f"ok|novo{suf}@gmail.com|sub{suf}|Paulo Mondlane", "role": "cliente"}, expect=200)
check(g1["created"] and g1["needs_profile"], "Google cria cliente e pede perfil")
gtok = g1["token"]
code, out = call("POST", "/api/bookings", {"vehicle_id": veh["id"], "start_date": d(50), "end_date": d(51), "with_driver": 0, "driver_license_number": "CD999999"}, token=gtok)
check(code == 400 and out.get("field") == "phone", "sem telefone não reserva")
call("PUT", "/api/me", {"name": "Paulo Mondlane", "phone": "+258 87 222 3333"}, token=gtok, expect=200)
call("POST", "/api/bookings", {"vehicle_id": veh["id"], "start_date": d(50), "end_date": d(51), "with_driver": 0, "driver_license_number": "CD999999"}, token=gtok, expect=201)
_, g2 = call("POST", "/api/auth/google", {"credential": f"ok|novo{suf}@gmail.com|sub{suf}|Paulo Mondlane"}, expect=200)
check(not g2["created"] and g2["user"]["role"] == "cliente", "segundo login Google entra na mesma conta")
call("POST", "/api/auth/google", {"credential": "ok|admin@ridematch.co.mz|subadm|Admin"}, expect=403)
_, g3 = call("POST", "/api/auth/google", {"credential": f"ok|dono{suf}@gmail.com|subd{suf}|Rui Dono", "role": "operador"}, expect=200)
check(g3["user"]["role"] == "operador" and g3["user"]["verification_status"] == "pending", "Dono via Google fica pendente")
call("POST", "/api/vehicles", {**VEH, "plate": "ZZZ-999-MC"}, token=g3["token"], expect=403)
call("PUT", "/api/admin/users/1/status", {"status": "suspenso"}, token=admin, expect=400)
call("GET", "/api/calendar?month=2026-13", token=owner1, expect=200)
call("GET", "/api/nao-existe", expect=404)
call("POST", "/api/webhooks/paysuite", {"event": "payment.success", "data": {"id": "x"}}, expect=401)
_, n = call("GET", "/api/notifications", token=admin, expect=200)
check(all(re.match(r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d$", x["created_at"]) for x in n["items"]), "datas no formato uniforme")
_, st = call("GET", "/api/admin/stats", token=admin, expect=200)
_, st = call("GET", "/api/admin/stats", token=owner1, expect=200)
for path in ["/api/bookings", "/api/messages/conversations", "/api/maintenance/upcoming", "/api/coupons", "/api/reviews", "/api/ledger", "/api/payouts"]:
    call("GET", path, token=owner1, expect=200)
for path in ["/api/admin/owners", "/api/admin/users", "/api/emails", "/api/security/logs", "/api/admin/document-rules", "/api/payouts", "/api/payments"]:
    call("GET", path, token=admin, expect=200)

# --- privacidade: posição GPS nunca sai na API pública
_, pubgps = call("GET", "/api/vehicles?public_only=1", expect=200)
check(all("lat" not in v and "lng" not in v for v in pubgps), "lista pública sem coordenadas GPS")
_, anon1 = call("GET", f"/api/vehicles/{pubgps[0]['id']}", expect=200)
check("lat" not in anon1 and "last_location_update" not in anon1, "ficha pública sem coordenadas GPS")
_, cli_list = call("GET", "/api/vehicles", token=cli1, expect=200)
check(all("lat" not in v for v in cli_list), "cliente autenticado também não vê coordenadas na lista")
_, own_list = call("GET", "/api/vehicles", token=owner1, expect=200)
check(any("lat" in v for v in own_list), "Dono continua a ver as coordenadas da sua frota")

if __name__ == "__main__":
    print("\nFALHAS:", fails)
    sys.exit(1 if fails else 0)
