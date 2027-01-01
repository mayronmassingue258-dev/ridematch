"""
RideMatch — Backend (Flask + PostgreSQL)
Plataforma de aluguer de carros em Moçambique.

Como correr (ver README.md / DATABASE.md):
    cp .env.example .env        # RIDEMATCH_ENV=development + DATABASE_URL
    pip install -r requirements.txt
    python3 app.py
Depois abrir: http://localhost:5000

Contas de demonstração (SÓ em desenvolvimento, ver seed_data()):
    admin@ridematch.co.mz     / admin123      (Admin — entrar por http://localhost:5000/admin)
    operador@ridematch.co.mz  / operador123   (Dono)
    cliente@ridematch.co.mz   / cliente123    (Cliente)
"""
import sqlite3
import jwt
import datetime
import calendar as calendar_module
import functools
import os
import uuid
import json
import smtplib
from email.mime.text import MIMEText
import urllib.request
import urllib.error
import urllib.parse
import hmac
import hashlib
# O "dia de hoje" é o de Moçambique (UTC+2, sem horário de verão), em qualquer servidor (Render, Vercel…
# correm em UTC). Sem isto, entre a meia-noite e as 2h de Maputo o sistema ainda achava que era "ontem"
# (levantamentos do dia, prazos, "Não compareceu"). As horas guardadas continuam em UTC (utcnow/NOW() UTC).
os.environ["TZ"] = os.environ.get("RIDEMATCH_TZ", "CAT-2")
if hasattr(__import__("time"), "tzset"):
    __import__("time").tzset()
import io
import re
import difflib
import time
import base64
import secrets
import decimal
import threading
import collections
import logging

from flask import Flask, request, jsonify, g, send_from_directory
from flask.json.provider import DefaultJSONProvider
from werkzeug.security import generate_password_hash, check_password_hash

from werkzeug.exceptions import HTTPException
from werkzeug.middleware.proxy_fix import ProxyFix

from services.recommendation import (CriteriaError, parse_criteria, recommend as smartmatch_recommend,
                                     load_weights as smartmatch_weights)
from services.fleet import vehicle_stats as fleet_vehicle_stats, totals as fleet_totals, find_conflicts as fleet_find_conflicts, days_in_range as fleet_days_in_range
from services.alerts import build_alerts, IDLE_DAYS as ALERT_IDLE_DAYS
from services import reports_pdf
from services import plans as plan_svc
from services import ai_provider
from services import assistant as ai_assistant
from services import listing_help
from services import operations as ops
from services import checkin as ck
from services import credits as cr
from services import invoices as inv_svc
from services import fleet_care as care_svc
from services import customers as care_cust
from services import tariffs
from services import finance as fin
from services import company_settings as cset
from services.nl_parser import FIELD_LABELS as NL_FIELD_LABELS, interpret as nl_interpret
from services.gps import (clean_position as gps_clean_position, geofence_transitions as gps_geofence_transitions,
                          parse_osmand as gps_parse_osmand,
                          parse_traccar_payload as gps_parse_traccar, should_store as gps_should_store,
                          track_summary as gps_track_summary, valid_coords as gps_valid_coords)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "ridematch.db")  # só usado com ALLOW_SQLITE=1 (testes rápidos)


def _load_dotenv(path):
    """Lê um ficheiro .env simples (CHAVE=valor) para o ambiente, sem dependências extra.
    Variáveis já definidas no ambiente (ex: no servidor) têm sempre prioridade."""
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            value = value.strip()
            if value[:1] in ('"', "'") and value[1:].find(value[0]) != -1:
                value = value[1:1 + value[1:].find(value[0])]       # valor entre aspas
            else:
                value = re.split(r"\s+#", value, maxsplit=1)[0].strip()  # remove "# comentário" no fim
            os.environ.setdefault(key.strip(), value)


_load_dotenv(os.path.join(BASE_DIR, ".env"))

# PostgreSQL é a base de dados da RideMatch. Sem DATABASE_URL a app NÃO arranca (antes caía
# em silêncio para SQLite, o que escondia erros de configuração e dava comportamentos
# diferentes entre o computador e o servidor). SQLite só com ALLOW_SQLITE=1.
if not os.environ.get("DATABASE_URL") and os.environ.get("ALLOW_SQLITE") != "1":
    raise RuntimeError(
        "Falta DATABASE_URL (endereço do PostgreSQL), ex: "
        "postgresql://utilizador:senha@localhost:5432/ridematch\n"
        "Copie .env.example para .env e preencha, ou veja DEPLOY.md / DATABASE.md.")

# Modo produção: por defeito ATIVO sempre que há DATABASE_URL (seguro por omissão: exige
# segredos fortes e não cria contas de demonstração). Para trabalhar no seu computador,
# defina RIDEMATCH_ENV=development (o .env.example já traz isto).
_env_mode = os.environ.get("RIDEMATCH_ENV", "").lower()
if _env_mode == "development":
    IS_PRODUCTION = False
else:
    IS_PRODUCTION = bool(os.environ.get("DATABASE_URL")) or _env_mode == "production"
_DEV_SECRET_KEY = "moz-rental-dev-secret-troque-em-producao"
_DEV_ADMIN_CODE = "RIDE-ADMIN-2026"
SECRET_KEY = os.environ.get("SECRET_KEY", _DEV_SECRET_KEY)
ADMIN_INVITE_CODE = os.environ.get("ADMIN_INVITE_CODE", _DEV_ADMIN_CODE)
if IS_PRODUCTION:
    # Nunca arrancar em produção com segredos de desenvolvimento: com a chave pública
    # qualquer pessoa conseguiria forjar um token de Admin.
    if SECRET_KEY == _DEV_SECRET_KEY or len(SECRET_KEY) < 32:
        raise RuntimeError("Produção: defina SECRET_KEY (aleatória, 32+ caracteres). "
                           "Gere uma com: python3 -c \"import secrets; print(secrets.token_urlsafe(48))\"")
    if ADMIN_INVITE_CODE == _DEV_ADMIN_CODE or len(ADMIN_INVITE_CODE) < 12:
        raise RuntimeError("Produção: defina ADMIN_INVITE_CODE (12+ caracteres, secreto) — é o código "
                           "necessário para criar a primeira conta de Admin.")
# Endereço secreto do painel de Admin (ex: ADMIN_PATH=gestao-x7k2p9q4 -> https://site/gestao-x7k2p9q4).
# A página pública de login NÃO mostra o Admin; só quem conhece este endereço o vê. Em produção é
# obrigatório definir um valor longo e aleatório (o servidor recusa "admin", "painel", etc.).
ADMIN_PATH = os.environ.get("ADMIN_PATH", "" if IS_PRODUCTION else "admin").strip("/ ")
if IS_PRODUCTION:
    if not re.fullmatch(r"[A-Za-z0-9_-]{10,}", ADMIN_PATH) or ADMIN_PATH.lower() in ("admin", "painel", "dashboard", "gestao", "login"):
        raise RuntimeError("Produção: defina ADMIN_PATH (10+ letras/números/-/_, aleatório, ex: gestao-x7k2p9q4) — "
                           "é o endereço secreto do painel de Admin. Não use palavras previsíveis como 'admin'.")
# Token que só a página de Admin recebe; o servidor exige-o para entrar/registar como Admin.
ADMIN_ENTRY_TOKEN = hmac.new(SECRET_KEY.encode(), b"ridematch-admin-entry", hashlib.sha256).hexdigest()[:40]


def _is_admin_entry():
    return hmac.compare_digest(request.headers.get("X-Admin-Entry", ""), ADMIN_ENTRY_TOKEN)

# Dados de demonstração (contas com senhas conhecidas): só em desenvolvimento por defeito.
SEED_DEMO_DATA = os.environ.get("SEED_DEMO_DATA", "0" if IS_PRODUCTION else "1") == "1"
LOGIN_MAX_ATTEMPTS = 5
LOGIN_LOCKOUT_MINUTES = 15
# Usado para construir o link de recuperação de senha enviado por email — define
# PUBLIC_BASE_URL no ambiente de produção (ex: https://ridematch.co.mz); por omissão
# assume localhost para desenvolvimento.
PUBLIC_BASE_URL = os.environ.get("PUBLIC_BASE_URL", "http://localhost:5000")
TOKEN_EXP_HOURS = 8
DEPOSIT_DAYS = 2  # caução = preço/dia x DEPOSIT_DAYS
DELIVERY_FEE = 500  # taxa fixa (MT) para entrega do veículo ao cliente

# --- Marketplace: comissão da plataforma sobre o valor do aluguer ---
# Cada Dono pode ter uma taxa própria (users.commission_rate); sem isso, usa-se esta.
DEFAULT_COMMISSION_RATE = float(os.environ.get("DEFAULT_COMMISSION_RATE", "12"))
MIN_COMMISSION_RATE = 8
MAX_COMMISSION_RATE = 15

# --- Base de dados: PostgreSQL (SQLite apenas como recurso de teste, com ALLOW_SQLITE=1) ---
# DATABASE_URL: endereço do PostgreSQL (o Render define-o automaticamente ao ligar a base).
DATABASE_URL = os.environ.get("DATABASE_URL")
IS_POSTGRES = bool(DATABASE_URL)

if IS_POSTGRES:
    import psycopg2
    import psycopg2.extras
    if DATABASE_URL.startswith("postgres://"):
        # o Render (e outros) por vezes dão o URL com o esquema antigo "postgres://";
        # o psycopg2 aceita ambos, mas normalizamos por clareza.
        DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql://", 1)
    DB_INTEGRITY_ERROR = psycopg2.IntegrityError
else:
    DB_INTEGRITY_ERROR = sqlite3.IntegrityError

# --- Email (SMTP opcional via variáveis de ambiente; sem configuração, fica em modo simulado) ---
SMTP_HOST = os.environ.get("SMTP_HOST")
SMTP_PORT = int(os.environ.get("SMTP_PORT", "587"))
SMTP_USER = os.environ.get("SMTP_USER")
SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD")
SMTP_FROM = os.environ.get("SMTP_FROM", SMTP_USER or "no-reply@ridematch.co.mz")
EMAIL_ENABLED = bool(SMTP_HOST and SMTP_USER and SMTP_PASSWORD)

# --- PaySuite (M-Pesa / e-Mola / Visa e Mastercard reais) ---
# Sem estas variáveis definidas, a plataforma usa o fluxo simulado (nenhum dinheiro real move-se).
# IMPORTANTE: a PaySuite não tem sandbox — assim que a conta está ativa, TODAS as transações são reais.
PAYSUITE_TOKEN = os.environ.get("PAYSUITE_TOKEN")
PAYSUITE_WEBHOOK_SECRET = os.environ.get("PAYSUITE_WEBHOOK_SECRET")
PAYSUITE_API_URL = os.environ.get("PAYSUITE_API_URL", "https://paysuite.tech/api/v1/payments")
PUBLIC_BASE_URL = PUBLIC_BASE_URL.rstrip("/")
PAYSUITE_ENABLED = bool(PAYSUITE_TOKEN)
# Login com Google: Client ID "Web" criado em console.cloud.google.com (APIs e serviços → Credenciais).
GOOGLE_CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID", "").strip() or None
GOOGLE_TOKENINFO_URL = os.environ.get("GOOGLE_TOKENINFO_URL", "https://oauth2.googleapis.com/tokeninfo")  # só muda em testes
if IS_PRODUCTION and PAYSUITE_ENABLED and not PAYSUITE_WEBHOOK_SECRET:
    # sem segredo, qualquer pessoa poderia chamar o webhook e marcar pagamentos como pagos
    raise RuntimeError("Produção: PAYSUITE_TOKEN definido mas falta PAYSUITE_WEBHOOK_SECRET.")
# Modo de pagamento:
#  - "paysuite": pagamentos reais (M-Pesa/e-Mola/cartão) com confirmação automática por webhook;
#  - "manual":   o cliente paga por M-Pesa/e-Mola para o número da empresa e indica o código da
#                transação; o Admin confirma no painel (permite lançar antes de ter a PaySuite);
#  - "simulado": confirma na hora sem dinheiro real — SÓ para desenvolvimento/testes.
# Em produção sem PaySuite usa-se "manual" (nunca "simulado", que daria reservas grátis).
_requested_payment_mode = os.environ.get("PAYMENT_MODE", "").lower()
if PAYSUITE_ENABLED:
    PAYMENT_MODE = "paysuite"
elif IS_PRODUCTION and os.environ.get("ALLOW_SIMULATED_PAYMENTS") != "1":
    PAYMENT_MODE = "manual"
else:
    PAYMENT_MODE = _requested_payment_mode if _requested_payment_mode in ("simulado", "manual") else "simulado"
MANUAL_PAYMENT_INSTRUCTIONS = os.environ.get(
    "MANUAL_PAYMENT_INSTRUCTIONS",
    "Envie o valor por M-Pesa ou e-Mola para o número indicado pela RideMatch e escreva abaixo o código da transação.")
# Faturação global da RideMatch (cobranças, comissões e pagamentos pela plataforma).
# Fase atual (validação): DESLIGADA. O estado vive na base de dados (app_meta) e só um Admin o muda;
# passar a "ativa" exige também BILLING_ACTIVATION_ALLOWED=1 no servidor (autorização explícita) —
# configurar a PaySuite ou um modo de pagamento NUNCA ativa cobranças sozinho.
BILLING_STATUSES = {"nao_ativada": "Não ativada", "preparada": "Preparada", "ativa": "Ativa", "suspensa": "Suspensa"}
BILLING_ACTIVATION_ALLOWED = os.environ.get("BILLING_ACTIVATION_ALLOWED") == "1"
BILLING_ACTIVATION_PHRASE = "ATIVAR COBRANÇAS"


def billing_status():
    """Estado global da faturação (cache por pedido). Sem registo → "nao_ativada"."""
    try:
        if "_billing_status" in g:
            return g._billing_status
    except RuntimeError:       # fora de um pedido
        pass
    status = "nao_ativada"
    try:
        row = get_db().execute("SELECT value FROM app_meta WHERE key='billing_status'").fetchone()
        if row and row["value"] in BILLING_STATUSES:
            status = row["value"]
    except Exception:  # noqa: BLE001 — base sem app_meta (SQLite local)
        status = "nao_ativada"
    try:
        g._billing_status = status
    except RuntimeError:
        pass
    return status


def billing_active():
    return billing_status() == "ativa"


def meta_get(key, default=None):
    try:
        row = get_db().execute("SELECT value FROM app_meta WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default
    except Exception:  # noqa: BLE001 — base sem app_meta (SQLite local)
        return default


def meta_set(key, value):
    # app_meta não tem coluna id: "RETURNING key AS id" evita o "RETURNING id" automático do adaptador
    get_db().execute("INSERT INTO app_meta (key, value) VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value "
                     "RETURNING key AS id", (key, value))


# --- Planos (services/plans.py). Na fase de validação nada é cobrado nem bloqueado: o controlo por plano só
# atua com a faturação "ativa" E a aplicação dos planos ligada pelo Admin ("plan_enforcement" em app_meta).
def plans_enforced():
    try:
        if "_plans_enforced" in g:
            return g._plans_enforced
    except RuntimeError:
        pass
    on = plan_svc.enforcement_on(billing_active(), meta_get("plan_enforcement", "desligada"))
    try:
        g._plans_enforced = on
    except RuntimeError:
        pass
    return on


def plan_dict(row):
    d = row_to_dict(row)
    try:
        d["features"] = plan_svc.clean_features(json.loads(d.get("features") or "[]"))
    except ValueError:
        d["features"] = []
    d["active"] = bool(d.get("active"))
    d.pop("monthly_price", None)      # coluna antiga (preço único): substituída pelos escalões price_tiers
    d["billing_model"] = d.get("billing_model") or "percentagem"
    d["audience"] = d.get("audience") or "todos"
    try:
        d["price_tiers"] = json.loads(d["price_tiers"]) if d.get("price_tiers") else None
    except ValueError:
        d["price_tiers"] = None
    if d["billing_model"] != "mensalidade":
        d["price_tiers"] = None
    d["billing_model_label"] = plan_svc.BILLING_MODELS.get(d["billing_model"], d["billing_model"])
    d["audience_label"] = plan_svc.AUDIENCES.get(d["audience"], d["audience"])
    return d


def get_plan(db, code, owner_type=None):
    fallback = plan_svc.default_plan_for(owner_type)
    row = db.execute("SELECT * FROM plans WHERE code=?", (code or fallback,)).fetchone()
    if row is None:
        row = db.execute("SELECT * FROM plans WHERE code=?", (plan_svc.DEFAULT_PLAN,)).fetchone()
    return plan_dict(row) if row else None


def owner_plan_code(owner):
    """Plano efetivo: o escolhido, ou o por defeito do tipo de conta (empresa → Empresa; particular → Básico)."""
    return owner["plan_code"] or plan_svc.default_plan_for(owner["owner_type"])


def owner_plan(db, owner_id):
    u = db.execute("SELECT plan_code, owner_type, founding_partner, founding_partner_since, plan_started_at, commission_rate "
                   "FROM users WHERE id=?", (owner_id,)).fetchone()
    plan = get_plan(db, u["plan_code"] if u else None, u["owner_type"] if u else None)
    return u, plan


def particular_max_vehicles():
    try:
        return int(meta_get("particular_max_vehicles", plan_svc.DEFAULT_PARTICULAR_MAX_VEHICLES))
    except (TypeError, ValueError):
        return plan_svc.DEFAULT_PARTICULAR_MAX_VEHICLES


def plan_monthly_for(plan, fleet_size):
    """Mensalidade futura de um plano para uma frota (None se o plano for só percentagem ou o valor estiver por definir)."""
    tiers = plan.get("price_tiers") if plan else None
    if not tiers:
        return None, None
    t = plan_svc.tier_for(tiers, fleet_size)
    return (t["price"] if t else None), plan_svc.tier_label(tiers, t)


def owner_commission_rate(db, owner_id):
    u, plan = owner_plan(db, owner_id)
    return plan_svc.effective_commission(u["commission_rate"] if u else None, plan and plan.get("commission_rate"),
                                         DEFAULT_COMMISSION_RATE)


def plan_allows(feature, owner_id=None):
    if not plans_enforced():
        return True
    user = g.get("current_user")
    if user is not None and user["role"] == "admin":
        return True
    owner_id = owner_id or fleet_owner_id()
    if not owner_id:
        return True
    _, plan = owner_plan(get_db(), owner_id)
    return plan_svc.allows(plan["features"] if plan else [], feature, True)


def require_plan_feature(feature):
    """Usar por baixo de @require_roles. Só bloqueia quando os planos estão a ser aplicados (fase futura)."""
    def decorator(fn):
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            if not plan_allows(feature):
                return jsonify({"error": f"\"{plan_svc.FEATURES[feature]}\" não está incluído no seu plano.",
                                "plan_feature": feature, "upgrade_required": True}), 403
            return fn(*args, **kwargs)
        return wrapper
    return decorator


def ai_usage_status(db, owner_id):
    """Limites de IA do plano do Dono e o que já usou hoje / este mês (base para a RideMatch AI)."""
    _, plan = owner_plan(db, owner_id)
    today = datetime.date.today()
    used_today = db.execute("SELECT COUNT(*) c FROM ai_usage WHERE owner_id=? AND created_at >= ?",
                            (owner_id, today.isoformat())).fetchone()["c"]
    used_month = db.execute("SELECT COUNT(*) c FROM ai_usage WHERE owner_id=? AND created_at >= ?",
                            (owner_id, today.replace(day=1).isoformat())).fetchone()["c"]
    return plan_svc.ai_quota(plan and plan.get("ai_daily_limit"), plan and plan.get("ai_monthly_limit"),
                             used_today, used_month)


def record_ai_usage(db, owner_id, user_id, feature, provider=None, model=None, input_tokens=None, output_tokens=None,
                    status="ok", error=None):
    db.execute("INSERT INTO ai_usage (owner_id,user_id,feature,provider,model,input_tokens,output_tokens,status,error) "
               "VALUES (?,?,?,?,?,?,?,?,?)", (owner_id, user_id, feature, provider, model, input_tokens, output_tokens, status,
                                             (str(error)[:300] if error else None)))
    db.commit()


# Reservas por pagar bloqueiam as datas do veículo; ao fim deste tempo sem pagamento são canceladas.
PENDING_BOOKING_HOURS = float(os.environ.get("PENDING_BOOKING_HOURS", "24"))
# Veículos em "aprovo cada pedido": tempo que o Dono tem para aceitar/recusar antes de o pedido caducar.
OWNER_RESPONSE_HOURS = float(os.environ.get("OWNER_RESPONSE_HOURS", "24"))
MAX_UPLOAD_MB = int(os.environ.get("MAX_UPLOAD_MB", "16"))
ALLOWED_PHOTO_EXTENSIONS = {"jpg", "jpeg", "png", "webp"}
# DATA_DIR (opcional): pasta persistente (ex: disco montado no servidor) onde ficam as fotos
# e os documentos. Sem ela, usa pastas dentro do projecto (apagadas em hospedagens com disco
# temporário a cada deploy — por isso em produção deve apontar para um disco persistente).
DATA_DIR = os.environ.get("DATA_DIR")
# Vercel (e outros alojamentos "serverless"): o disco é só de leitura, exceto /tmp, que se perde a cada
# arranque. Aí os ficheiros enviados (fotos, documentos, assinaturas) ficam guardados na base de dados
# (tabela stored_files) e /tmp serve só de cópia rápida. FILE_STORE=db força este modo noutro sítio.
ON_VERCEL = bool(os.environ.get("VERCEL"))
if ON_VERCEL and not DATA_DIR:
    DATA_DIR = "/tmp/ridematch"
FILE_STORE = os.environ.get("FILE_STORE", "db" if ON_VERCEL else "disk").lower()
if DATA_DIR:
    UPLOAD_FOLDER = os.path.join(DATA_DIR, "uploads", "inspections")
    VEHICLE_PHOTOS_FOLDER = os.path.join(DATA_DIR, "uploads", "vehicles")
else:
    UPLOAD_FOLDER = os.path.join(BASE_DIR, "static", "uploads", "inspections")
    VEHICLE_PHOTOS_FOLDER = os.path.join(BASE_DIR, "static", "uploads", "vehicles")
# Documentos de identificação (BI, carta de condução, etc.) NUNCA ficam em static/ — essa
# pasta é toda pública (static_url_path=""); documentos ficam fora, só acessíveis por uma
# rota autenticada que confirma que quem pede é o próprio dono ou um Admin.
DOCUMENTS_FOLDER = os.path.join(DATA_DIR or BASE_DIR, "private_uploads" if not DATA_DIR else "private", "documents")
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
os.makedirs(VEHICLE_PHOTOS_FOLDER, exist_ok=True)
os.makedirs(DOCUMENTS_FOLDER, exist_ok=True)

class _JSONProvider(DefaultJSONProvider):
    """O PostgreSQL devolve AVG()/ROUND() como Decimal — o Flask converte-o em texto ("4.5"), o que
    partia o frontend (v.avg_rating.toFixed). Aqui passa sempre a número."""
    @staticmethod
    def default(o):
        if isinstance(o, decimal.Decimal):
            return float(o)
        return DefaultJSONProvider.default(o)


app = Flask(__name__, static_folder="static", static_url_path="")
app.json_provider_class = _JSONProvider
app.json = _JSONProvider(app)
app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_MB * 1024 * 1024
# Atrás do proxy do Render/Nginx o IP real do cliente vem em X-Forwarded-For. Sem isto TODOS os
# utilizadores pareciam ter o mesmo IP (o do proxy) e o limite de pedidos bloqueava o site inteiro.
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=int(os.environ.get("TRUSTED_PROXIES", "1")), x_proto=1, x_host=1)
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("ridematch")

if DATA_DIR:
    @app.get("/uploads/<path:filename>")
    def serve_uploads(filename):
        """Fotos de veículos/inspeções guardadas no disco persistente (DATA_DIR) ou na base de dados."""
        folder = os.path.join(DATA_DIR, "uploads")
        path = os.path.normpath(os.path.join(folder, filename))
        if not path.startswith(folder + os.sep) or not ensure_local_file(path):
            return jsonify({"error": "Ficheiro não encontrado."}), 404
        resp = send_from_directory(folder, filename)
        resp.headers["Cache-Control"] = "public, max-age=604800, immutable"   # nomes aleatórios: nunca mudam
        return resp


# ---------------------------------------------------------------------------
# Ficheiros enviados: disco e, em FILE_STORE=db, também a base de dados (sobrevive a reinícios)
# ---------------------------------------------------------------------------
_FILES_ROOT = DATA_DIR or BASE_DIR


def _file_key(path):
    return os.path.relpath(os.path.abspath(path), os.path.abspath(_FILES_ROOT)).replace(os.sep, "/")


def store_file(path, content):
    """Grava um ficheiro enviado. Em FILE_STORE=db guarda-o também na base de dados."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as out:
        out.write(content)
    if FILE_STORE == "db":
        import base64
        db = get_db()
        db.execute("DELETE FROM stored_files WHERE path=?", (_file_key(path),))
        db.execute("INSERT INTO stored_files (path, data, size) VALUES (?,?,?)",
                   (_file_key(path), base64.b64encode(content).decode(), len(content)))
        db.commit()


def ensure_local_file(path):
    """True se o ficheiro existe no disco; em FILE_STORE=db vai buscá-lo à base de dados se faltar."""
    if os.path.isfile(path):
        return True
    if FILE_STORE != "db":
        return False
    import base64
    r = get_db().execute("SELECT data FROM stored_files WHERE path=?", (_file_key(path),)).fetchone()
    if not r:
        return False
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as out:
            out.write(base64.b64decode(r["data"]))
    except (OSError, ValueError):
        return False
    return True


def remove_stored_file(path):
    try:
        os.remove(path)
    except OSError:
        pass
    if FILE_STORE == "db":
        db = get_db()
        db.execute("DELETE FROM stored_files WHERE path=?", (_file_key(path),))
        db.commit()


# ---------------------------------------------------------------------------
# Rate limiting geral da API (Fase J)
# ---------------------------------------------------------------------------
# Proteção genérica contra abuso/varrimento automatizado em qualquer rota /api/*,
# além do bloqueio específico já existente no login. Em memória (por processo) — para
# várias instâncias em produção, substituir por Redis ou equivalente partilhado.
_RATE_LIMIT_WINDOW_SECONDS = 60
# Generoso de propósito: as operadoras móveis (Vodacom, Movitel, Tmcel) põem muitos clientes atrás do
# mesmo IP público. O login e a recuperação de senha têm proteção própria, por email.
_RATE_LIMIT_MAX_REQUESTS = int(os.environ.get("RATE_LIMIT_PER_MINUTE", "600"))
_rate_limit_buckets = {}
_rate_limit_lock = threading.Lock()  # gunicorn corre com várias threads por processo


@app.before_request
def _enforce_rate_limit():
    if not request.path.startswith("/api/") or request.path in ("/api/webhooks/paysuite", "/api/integrations/traccar/positions"):
        return None
    ip = request.remote_addr or "desconhecido"
    now = time.time()
    cutoff = now - _RATE_LIMIT_WINDOW_SECONDS
    with _rate_limit_lock:
        bucket = _rate_limit_buckets.setdefault(ip, [])
        while bucket and bucket[0] < cutoff:
            bucket.pop(0)
        if len(bucket) >= _RATE_LIMIT_MAX_REQUESTS:
            return jsonify({"error": "Demasiados pedidos. Aguarde um momento e tente novamente."}), 429
        bucket.append(now)
        # limpeza periódica para não crescer indefinidamente em memória
        if len(_rate_limit_buckets) > 5000:
            for k in list(_rate_limit_buckets.keys()):
                if not _rate_limit_buckets[k] or _rate_limit_buckets[k][-1] < cutoff:
                    del _rate_limit_buckets[k]
    return None


@app.errorhandler(Exception)
def _handle_error(e):
    """Erros da API devolvem sempre JSON (o frontend mostra a mensagem) em vez de uma página
    HTML de erro; dados mal formatados (datas, números) dão 400 em vez de 500."""
    db = g.get("db")
    if db is not None:
        try:
            db.rollback()
        except Exception:  # noqa: BLE001
            pass
    if isinstance(e, HTTPException):
        if not request.path.startswith("/api/"):
            return e
        msg = {404: "Não encontrado.", 405: "Método não permitido.",
               413: f"Ficheiro demasiado grande (máximo {MAX_UPLOAD_MB} MB)."}.get(e.code, e.description)
        return jsonify({"error": msg}), e.code
    if isinstance(e, (ValueError, TypeError, KeyError, AttributeError)) and request.path.startswith("/api/"):
        log.warning("Pedido inválido em %s: %r", request.path, e)
        return jsonify({"error": "Dados inválidos. Verifique os campos e tente novamente."}), 400
    log.exception("Erro inesperado em %s", request.path)
    return jsonify({"error": "Erro interno. Tente novamente dentro de momentos."}), 500


# ---------------------------------------------------------------------------
# Base de dados
# ---------------------------------------------------------------------------

def _raw_connect():
    """Cria uma ligação nova à base de dados — SQLite ou PostgreSQL, consoante o ambiente."""
    if IS_POSTGRES:
        return PGConnection(_pg_connect())
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


# Reutilização de ligações (pool): abrir uma ligação nova ao Postgres (sobretudo a um servidor
# longe, como o Supabase na Europa) custa várias idas e voltas pela rede — ~1 a 2 segundos vistos
# de Moçambique. Antes isto acontecia em CADA pedido; agora as ligações são guardadas e reutilizadas.
DB_POOL_SIZE = int(os.environ.get("DB_POOL_SIZE", "8"))
_pool_lock = threading.Lock()
_pool = []            # ligações livres: (psycopg2 connection, momento em que foi devolvida)
_pool_pid = None      # o gunicorn cria processos novos; cada processo tem a sua pool


def _pg_connect():
    return psycopg2.connect(DATABASE_URL, connect_timeout=10, keepalives=1, keepalives_idle=30,
                            keepalives_interval=10, keepalives_count=3, application_name="ridematch")


def _acquire_pg():
    global _pool_pid
    while True:
        with _pool_lock:
            if _pool_pid != os.getpid():
                _pool.clear()
                _pool_pid = os.getpid()
            item = _pool.pop() if _pool else None
        if item is None:
            return _pg_connect()
        conn, released_at = item
        if conn.closed:
            continue
        if time.time() - released_at > 60:
            # ligação parada há algum tempo: o servidor/pooler pode tê-la fechado — confirmar
            try:
                cur = conn.cursor()
                cur.execute("SELECT 1")
                cur.fetchone()
            except Exception:  # noqa: BLE001
                try:
                    conn.close()
                except Exception:  # noqa: BLE001
                    pass
                continue
        return conn


def _release_pg(conn, broken=False):
    try:
        if not broken and not conn.closed:
            if conn.get_transaction_status() != psycopg2.extensions.TRANSACTION_STATUS_IDLE:
                conn.cursor().execute("ROLLBACK")  # escrita que ficou por confirmar (erro a meio)
            with _pool_lock:
                if _pool_pid == os.getpid() and len(_pool) < DB_POOL_SIZE:
                    _pool.append((conn, time.time()))
                    return
        conn.close()
    except Exception:  # noqa: BLE001
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass


def get_db():
    if "db" not in g:
        g.db = PGConnection(_acquire_pg()) if IS_POSTGRES else _raw_connect()
    return g.db


@app.teardown_appcontext
def close_db(exception=None):
    db = g.pop("db", None)
    if db is None:
        return
    if IS_POSTGRES:
        _release_pg(db.conn, broken=exception is not None and isinstance(exception, psycopg2.OperationalError))
    else:
        db.close()


class _PGCursor:
    """Faz um cursor do psycopg2 comportar-se como um cursor do sqlite3 (fetchone/fetchall/lastrowid)."""
    def __init__(self, cur, is_insert):
        self._cur = cur
        self._lastrowid = None
        if is_insert:
            try:
                row = cur.fetchone()
                self._lastrowid = row["id"] if row else None
            except psycopg2.ProgrammingError:
                self._lastrowid = None

    def fetchone(self):
        return self._cur.fetchone()

    def fetchall(self):
        return self._cur.fetchall()

    @property
    def rowcount(self):
        return self._cur.rowcount

    @property
    def lastrowid(self):
        return self._lastrowid


_WRITE_SQL = re.compile(r"^\s*(INSERT|UPDATE|DELETE|ALTER|CREATE|DROP)\b", re.IGNORECASE)


class PGConnection:
    """Envolve uma ligação psycopg2 para se comportar como a ligação sqlite3 usada no resto do
    código: mesmos métodos (execute/executescript/commit/close), placeholders "?" traduzidos
    para "%s", e "RETURNING id" adicionado automaticamente aos INSERTs para imitar .lastrowid.

    Desempenho: as leituras correm sem transação (1 ida e volta à base de dados em vez de 3:
    BEGIN + SELECT + ROLLBACK). A transação só abre na 1.ª escrita — com o "BEGIN" enviado na
    mesma mensagem — e fecha no commit(), por isso as escritas continuam atómicas."""
    def __init__(self, conn):
        self.conn = conn
        if not conn.autocommit:
            conn.autocommit = True
        self.in_tx = conn.get_transaction_status() != psycopg2.extensions.TRANSACTION_STATUS_IDLE

    def execute(self, sql, params=()):
        # "?" -> "%s" e funções de data do SQLite -> equivalente PostgreSQL
        sql2 = sql.replace("%", "%%").replace("?", "%s").replace("datetime('now')", PG_NOW_TEXT)
        is_insert = sql.strip().upper().startswith("INSERT")
        if is_insert and "RETURNING" not in sql2.upper():
            sql2 = sql2.rstrip().rstrip(";") + " RETURNING id"
        if not self.in_tx and _WRITE_SQL.match(sql):
            sql2 = "BEGIN; " + sql2
            self.in_tx = True
        cur = self.conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        cur.execute(sql2, params)
        return _PGCursor(cur, is_insert)

    def lock(self, namespace, key):
        """Bloqueio exclusivo até ao fim da transação (commit/rollback), partilhado por TODOS os processos do
        servidor — ex: um veículo de cada vez a verificar e gravar datas, para duas pessoas não ficarem com o
        mesmo carro nas mesmas datas."""
        sql = "SELECT pg_advisory_xact_lock(%s, %s)"
        if not self.in_tx:
            sql = "BEGIN; " + sql
            self.in_tx = True
        self.conn.cursor().execute(sql, (int(namespace), int(key)))

    def executescript(self, script):
        if self.in_tx:
            self.commit()
        cur = self.conn.cursor()
        cur.execute(script)

    def _end(self, word):
        if self.in_tx or self.conn.get_transaction_status() != psycopg2.extensions.TRANSACTION_STATUS_IDLE:
            self.conn.cursor().execute(word)
        self.in_tx = False

    def commit(self):
        self._end("COMMIT")

    def rollback(self):
        self._end("ROLLBACK")

    def close(self):
        self.conn.close()


SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    email TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('cliente','operador','admin')),
    phone TEXT,
    license_number TEXT,
    city TEXT,
    status TEXT NOT NULL DEFAULT 'ativo' CHECK(status IN ('ativo','suspenso')),
    commission_rate REAL,
    owner_type TEXT CHECK(owner_type IN ('individual','company')),
    verification_status TEXT NOT NULL DEFAULT 'pending' CHECK(verification_status IN ('pending','under_review','verified','rejected','suspended')),
    nuit TEXT,
    bi_number TEXT,
    province TEXT,
    address TEXT,
    reset_token TEXT,
    reset_token_expires TEXT,
    google_sub TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS vehicles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER REFERENCES users(id),
    name TEXT NOT NULL,
    category TEXT NOT NULL CHECK(category IN ('hatchback','sedan','suv','pickup','carrinha','minivan','minibus','autocarro','camiao','coupe','cabrio','outro')),
    tier TEXT NOT NULL DEFAULT 'economico' CHECK(tier IN ('economico','conforto','luxo')),
    marca TEXT,
    cilindrada TEXT,
    provincia TEXT,
    plate TEXT UNIQUE NOT NULL,
    price_per_day REAL NOT NULL,
    location TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'disponivel' CHECK(status IN ('disponivel','alugado','manutencao','inativo')),
    lat REAL,
    lng REAL,
    last_location_update TEXT,
    seats INTEGER,
    doors INTEGER,
    transmission TEXT CHECK(transmission IN ('manual','automatica')),
    fuel_type TEXT CHECK(fuel_type IN ('gasolina','diesel','eletrico','hibrido')),
    air_conditioning INTEGER NOT NULL DEFAULT 1,
    year INTEGER,
    description TEXT,
    color TEXT,
    body_type TEXT,
    with_driver INTEGER NOT NULL DEFAULT 0,
    driver_fee_per_day REAL,
    traction TEXT CHECK(traction IN ('4x4','2wd','sem_tracao')),
    price_per_week REAL,
    price_per_month REAL,
    km_limit INTEGER,
    fuel_policy TEXT,
    luggage_capacity INTEGER,
    cargo_capacity_kg INTEGER,
    reservation_mode TEXT NOT NULL DEFAULT 'instant' CHECK(reservation_mode IN ('instant','request')),
    odometer_km INTEGER,
    approval_status TEXT NOT NULL DEFAULT 'pending' CHECK(approval_status IN ('pending','approved','rejected')),
    approval_reason TEXT,
    approved_by INTEGER REFERENCES users(id),
    approved_at TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS vehicle_photos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    vehicle_id INTEGER NOT NULL REFERENCES vehicles(id),
    url TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS bookings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id),
    vehicle_id INTEGER NOT NULL REFERENCES vehicles(id),
    start_date TEXT NOT NULL,
    end_date TEXT NOT NULL,
    total_price REAL NOT NULL,
    status TEXT NOT NULL DEFAULT 'pendente' CHECK(status IN ('pendente','confirmada','em_curso','concluida','cancelada')),
    pickup_location TEXT,
    dropoff_location TEXT,
    delivery_requested INTEGER NOT NULL DEFAULT 0,
    delivery_address TEXT,
    delivery_fee REAL NOT NULL DEFAULT 0,
    coupon_code TEXT,
    discount_amount REAL NOT NULL DEFAULT 0,
    deposit_amount REAL NOT NULL DEFAULT 0,
    deposit_status TEXT NOT NULL DEFAULT 'pendente' CHECK(deposit_status IN ('pendente','devolvida','retida')),
    deposit_notes TEXT,
    cancel_reason TEXT,
    with_driver INTEGER NOT NULL DEFAULT 1,
    driver_license_number TEXT,
    driver_fee_amount REAL NOT NULL DEFAULT 0,
    trip_started_at TEXT,
    trip_started_lat REAL,
    trip_started_lng REAL,
    trip_ended_at TEXT,
    trip_ended_lat REAL,
    trip_ended_lng REAL,
    owner_decision TEXT CHECK(owner_decision IN ('aguarda','aceite','recusado')),
    owner_decided_at TEXT,
    owner_decision_note TEXT,
    assigned_driver_id INTEGER REFERENCES users(id),
    cancelled_by TEXT,
    cancelled_from TEXT,
    contract_version INTEGER,
    contract_accepted_at TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS coupons (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT UNIQUE NOT NULL,
    discount_type TEXT NOT NULL CHECK(discount_type IN ('percentagem','fixo')),
    discount_value REAL NOT NULL,
    valid_until TEXT,
    max_uses INTEGER,
    used_count INTEGER NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS maintenance_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    vehicle_id INTEGER NOT NULL REFERENCES vehicles(id),
    type TEXT NOT NULL,
    description TEXT,
    done_at TEXT,
    next_due_at TEXT,
    cost REAL,
    created_by INTEGER REFERENCES users(id),
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    booking_id INTEGER NOT NULL REFERENCES bookings(id),
    sender_id INTEGER NOT NULL REFERENCES users(id),
    body TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS email_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    to_email TEXT NOT NULL,
    subject TEXT NOT NULL,
    body TEXT NOT NULL,
    status TEXT NOT NULL,
    error TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS fines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    booking_id INTEGER REFERENCES bookings(id),
    user_id INTEGER NOT NULL REFERENCES users(id),
    vehicle_id INTEGER NOT NULL REFERENCES vehicles(id),
    reason TEXT NOT NULL,
    amount REAL NOT NULL,
    status TEXT NOT NULL DEFAULT 'pendente' CHECK(status IN ('pendente','paga','contestada','anulada')),
    location TEXT,
    issued_by INTEGER REFERENCES users(id),
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS security_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    action TEXT NOT NULL,
    detail TEXT,
    ip TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS payments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id),
    booking_id INTEGER REFERENCES bookings(id),
    fine_id INTEGER REFERENCES fines(id),
    amount REAL NOT NULL,
    method TEXT NOT NULL CHECK(method IN ('mpesa','emola','cartao')),
    reference TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'concluido' CHECK(status IN ('pendente','concluido','falhado')),
    provider TEXT NOT NULL DEFAULT 'simulado' CHECK(provider IN ('simulado','paysuite','manual')),
    external_id TEXT,
    error TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id),
    title TEXT NOT NULL,
    message TEXT NOT NULL,
    type TEXT NOT NULL DEFAULT 'info' CHECK(type IN ('info','sucesso','alerta')),
    read INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS inspections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    booking_id INTEGER NOT NULL REFERENCES bookings(id),
    type TEXT NOT NULL CHECK(type IN ('entrega','devolucao')),
    odometer INTEGER,
    fuel_level TEXT,
    notes TEXT,
    photos TEXT,
    accessories TEXT,
    damages TEXT,
    customer_response TEXT,
    customer_note TEXT,
    customer_responded_at TEXT,
    created_by INTEGER REFERENCES users(id),
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS reviews (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    booking_id INTEGER NOT NULL UNIQUE REFERENCES bookings(id),
    user_id INTEGER NOT NULL REFERENCES users(id),
    vehicle_id INTEGER NOT NULL REFERENCES vehicles(id),
    rating INTEGER NOT NULL CHECK(rating BETWEEN 1 AND 5),
    comment TEXT,
    status TEXT NOT NULL DEFAULT 'publicada',
    owner_reply TEXT,
    owner_replied_at TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS ledger_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_type TEXT NOT NULL CHECK(account_type IN ('owner_payable','platform_fee')),
    owner_id INTEGER REFERENCES users(id),
    booking_id INTEGER REFERENCES bookings(id),
    payment_id INTEGER REFERENCES payments(id),
    payout_id INTEGER,
    direction TEXT NOT NULL CHECK(direction IN ('credit','debit')),
    amount REAL NOT NULL,
    notes TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS payouts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER NOT NULL REFERENCES users(id),
    amount REAL NOT NULL,
    method TEXT NOT NULL CHECK(method IN ('mpesa','emola','transferencia_bancaria')),
    status TEXT NOT NULL DEFAULT 'pendente' CHECK(status IN ('pendente','pago','rejeitado')),
    reference TEXT,
    notes TEXT,
    requested_at TEXT NOT NULL DEFAULT (datetime('now')),
    settled_at TEXT,
    settled_by INTEGER REFERENCES users(id)
);
"""

# Esquema equivalente para PostgreSQL — gerado a partir do SCHEMA acima, trocando apenas as
# duas construções que diferem entre os dois motores (todo o resto — TEXT, REAL, INTEGER,
# CHECK, REFERENCES, UNIQUE — é SQL padrão suportado igualmente por ambos).
# Datas guardadas sempre como texto UTC "AAAA-MM-DD HH:MM:SS" (igual ao SQLite e ao Python), para
# as comparações de texto e o frontend funcionarem. (NOW()::text dava "…05:34:23.41068+00".)
PG_NOW_TEXT = "to_char(NOW() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS')"
SCHEMA_POSTGRES = (
    SCHEMA
    .replace("INTEGER PRIMARY KEY AUTOINCREMENT", "SERIAL PRIMARY KEY")
    .replace("DEFAULT (datetime('now'))", f"DEFAULT ({PG_NOW_TEXT})")
)

# Tabelas acrescentadas depois do lançamento inicial — mantidas aqui como única fonte de
# verdade e derivadas para PostgreSQL da mesma forma que o SCHEMA principal, para que
# migrate_db() (SQLite) e migrate_db_postgres() (Supabase/Postgres) nunca se desalinhem.
EXTRA_TABLES_SQL = """
CREATE TABLE IF NOT EXISTS vehicle_photos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    vehicle_id INTEGER NOT NULL REFERENCES vehicles(id),
    url TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS coupons (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT UNIQUE NOT NULL,
    discount_type TEXT NOT NULL CHECK(discount_type IN ('percentagem','fixo')),
    discount_value REAL NOT NULL,
    valid_until TEXT,
    max_uses INTEGER,
    used_count INTEGER NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS maintenance_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    vehicle_id INTEGER NOT NULL REFERENCES vehicles(id),
    type TEXT NOT NULL,
    description TEXT,
    done_at TEXT,
    next_due_at TEXT,
    cost REAL,
    created_by INTEGER REFERENCES users(id),
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    booking_id INTEGER NOT NULL REFERENCES bookings(id),
    sender_id INTEGER NOT NULL REFERENCES users(id),
    body TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS email_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    to_email TEXT NOT NULL,
    subject TEXT NOT NULL,
    body TEXT NOT NULL,
    status TEXT NOT NULL,
    error TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS ledger_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_type TEXT NOT NULL CHECK(account_type IN ('owner_payable','platform_fee')),
    owner_id INTEGER REFERENCES users(id),
    booking_id INTEGER REFERENCES bookings(id),
    payment_id INTEGER REFERENCES payments(id),
    payout_id INTEGER,
    direction TEXT NOT NULL CHECK(direction IN ('credit','debit')),
    amount REAL NOT NULL,
    notes TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS payouts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER NOT NULL REFERENCES users(id),
    amount REAL NOT NULL,
    method TEXT NOT NULL CHECK(method IN ('mpesa','emola','transferencia_bancaria')),
    status TEXT NOT NULL DEFAULT 'pendente' CHECK(status IN ('pendente','pago','rejeitado')),
    reference TEXT,
    notes TEXT,
    requested_at TEXT NOT NULL DEFAULT (datetime('now')),
    settled_at TEXT,
    settled_by INTEGER REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS companies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER NOT NULL UNIQUE REFERENCES users(id),
    legal_name TEXT NOT NULL,
    trade_name TEXT,
    nuit TEXT,
    registration_number TEXT,
    representative_name TEXT,
    representative_contact TEXT,
    province TEXT,
    city TEXT,
    address TEXT,
    verification_status TEXT NOT NULL DEFAULT 'pending' CHECK(verification_status IN ('pending','under_review','verified','rejected','suspended')),
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER REFERENCES users(id),
    vehicle_id INTEGER REFERENCES vehicles(id),
    document_type TEXT NOT NULL,
    document_number TEXT,
    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','under_review','verified','rejected')),
    issued_at TEXT,
    expires_at TEXT,
    storage_reference TEXT,
    verified_at TEXT,
    verified_by INTEGER REFERENCES users(id),
    rejection_reason TEXT,
    expiry_notified TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS verification_audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER NOT NULL REFERENCES users(id),
    actor_id INTEGER REFERENCES users(id),
    action TEXT NOT NULL,
    previous_status TEXT,
    new_status TEXT,
    reason TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS vehicle_blocks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    vehicle_id INTEGER NOT NULL REFERENCES vehicles(id),
    start_date TEXT NOT NULL,
    end_date TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT 'outro' CHECK(reason IN ('uso_pessoal','manutencao','outro')),
    notes TEXT,
    created_by INTEGER REFERENCES users(id),
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS business_members (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER NOT NULL REFERENCES users(id),
    user_id INTEGER NOT NULL UNIQUE REFERENCES users(id),
    role TEXT NOT NULL CHECK(role IN ('admin_empresa','gestor_frota','operador_reservas','motorista','mecanico')),
    status TEXT NOT NULL DEFAULT 'ativo' CHECK(status IN ('ativo','suspenso')),
    invited_by INTEGER REFERENCES users(id),
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS vehicle_expenses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    vehicle_id INTEGER NOT NULL REFERENCES vehicles(id),
    owner_id INTEGER NOT NULL REFERENCES users(id),
    category TEXT NOT NULL CHECK(category IN ('combustivel','seguro','manutencao','pneus','taxas','limpeza','motorista','outro')),
    amount REAL NOT NULL CHECK(amount > 0),
    expense_date TEXT NOT NULL,
    notes TEXT,
    created_by INTEGER REFERENCES users(id),
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS appeals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id),
    kind TEXT NOT NULL CHECK(kind IN ('verificacao','documento','avaliacao','avaliacao_cliente','caucao')),
    target_id INTEGER NOT NULL,
    reason TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'aberta' CHECK(status IN ('aberta','aceite','recusada')),
    response TEXT,
    resolved_by INTEGER REFERENCES users(id),
    resolved_at TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS customer_reviews (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    booking_id INTEGER NOT NULL UNIQUE REFERENCES bookings(id),
    owner_id INTEGER NOT NULL REFERENCES users(id),
    customer_id INTEGER NOT NULL REFERENCES users(id),
    rating INTEGER NOT NULL CHECK(rating BETWEEN 1 AND 5),
    comment TEXT,
    status TEXT NOT NULL DEFAULT 'publicada' CHECK(status IN ('publicada','removida')),
    created_by INTEGER REFERENCES users(id),
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS contract_templates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    version INTEGER NOT NULL UNIQUE,
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    created_by INTEGER REFERENCES users(id),
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS gps_devices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER NOT NULL REFERENCES users(id),
    vehicle_id INTEGER REFERENCES vehicles(id),
    provider TEXT NOT NULL CHECK(provider IN ('traccar','telemovel')),
    identifier TEXT NOT NULL,
    name TEXT,
    status TEXT NOT NULL DEFAULT 'ativo' CHECK(status IN ('ativo','inativo')),
    last_seen_at TEXT,
    last_contact_at TEXT,
    last_contact_note TEXT,
    created_by INTEGER REFERENCES users(id),
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE(provider, identifier)
);

CREATE TABLE IF NOT EXISTS gps_positions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    vehicle_id INTEGER NOT NULL REFERENCES vehicles(id),
    device_id INTEGER REFERENCES gps_devices(id),
    source TEXT NOT NULL CHECK(source IN ('telemovel','traccar')),
    lat REAL NOT NULL,
    lng REAL NOT NULL,
    speed_kmh REAL,
    heading REAL,
    accuracy_m REAL,
    recorded_at TEXT NOT NULL,
    booking_id INTEGER REFERENCES bookings(id),
    reported_by INTEGER REFERENCES users(id),
    received_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS geofences (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER NOT NULL REFERENCES users(id),
    vehicle_id INTEGER REFERENCES vehicles(id),
    name TEXT NOT NULL,
    center_lat REAL NOT NULL,
    center_lng REAL NOT NULL,
    radius_m INTEGER NOT NULL,
    alert_on TEXT NOT NULL DEFAULT 'saida' CHECK(alert_on IN ('saida','entrada','ambos')),
    active INTEGER NOT NULL DEFAULT 1,
    created_by INTEGER REFERENCES users(id),
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS geofence_states (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    geofence_id INTEGER NOT NULL REFERENCES geofences(id),
    vehicle_id INTEGER NOT NULL REFERENCES vehicles(id),
    inside INTEGER NOT NULL,
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE(geofence_id, vehicle_id)
);

CREATE TABLE IF NOT EXISTS geofence_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    geofence_id INTEGER NOT NULL REFERENCES geofences(id),
    vehicle_id INTEGER NOT NULL REFERENCES vehicles(id),
    position_id INTEGER REFERENCES gps_positions(id) ON DELETE SET NULL,
    event TEXT NOT NULL CHECK(event IN ('entrada','saida')),
    booking_id INTEGER REFERENCES bookings(id),
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS smartmatch_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER REFERENCES users(id),
    source TEXT NOT NULL DEFAULT 'form',
    criteria TEXT NOT NULL,
    recommended_ids TEXT,
    possible_ids TEXT,
    recommended_count INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS document_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    document_type TEXT NOT NULL,
    country TEXT NOT NULL DEFAULT 'MZ',
    min_length INTEGER,
    max_length INTEGER,
    pattern TEXT,
    allowed_characters TEXT,
    requires_expiry INTEGER NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 1,
    UNIQUE(document_type, country)
);

CREATE TABLE IF NOT EXISTS plans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    description TEXT,
    monthly_price REAL,
    commission_rate REAL,
    features TEXT NOT NULL DEFAULT '[]',
    ai_daily_limit INTEGER,
    ai_monthly_limit INTEGER,
    vehicle_limit INTEGER,
    active INTEGER NOT NULL DEFAULT 1,
    sort_order INTEGER NOT NULL DEFAULT 0,
    billing_model TEXT NOT NULL DEFAULT 'percentagem',
    audience TEXT NOT NULL DEFAULT 'todos',
    price_tiers TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS damages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    vehicle_id INTEGER NOT NULL REFERENCES vehicles(id),
    booking_id INTEGER REFERENCES bookings(id),
    customer_id INTEGER REFERENCES users(id),
    description TEXT NOT NULL,
    amount REAL NOT NULL DEFAULT 0,
    photos TEXT,
    status TEXT NOT NULL DEFAULT 'registado',
    created_by INTEGER REFERENCES users(id),
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    part TEXT,
    severity TEXT,
    repair_cost REAL,
    repaired_at TEXT,
    notes TEXT,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS owner_settings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER NOT NULL UNIQUE REFERENCES users(id),
    rental_rules TEXT,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS credit_ledger (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER NOT NULL REFERENCES users(id),
    kind TEXT NOT NULL,
    amount REAL NOT NULL,
    booking_id INTEGER REFERENCES bookings(id),
    topup_id INTEGER,
    note TEXT,
    created_by INTEGER REFERENCES users(id),
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS credit_topups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER NOT NULL REFERENCES users(id),
    amount REAL NOT NULL,
    method TEXT NOT NULL,
    reference TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pendente',
    reviewed_by INTEGER REFERENCES users(id),
    reviewed_at TEXT,
    reject_reason TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS booking_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    booking_id INTEGER NOT NULL REFERENCES bookings(id),
    actor_id INTEGER REFERENCES users(id),
    kind TEXT NOT NULL,
    detail TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS plan_changes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER NOT NULL REFERENCES users(id),
    actor_id INTEGER REFERENCES users(id),
    previous_plan TEXT,
    new_plan TEXT NOT NULL,
    founding_partner INTEGER NOT NULL DEFAULT 0,
    note TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS ai_usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER REFERENCES users(id),
    user_id INTEGER REFERENCES users(id),
    feature TEXT NOT NULL,
    provider TEXT,
    model TEXT,
    input_tokens INTEGER,
    output_tokens INTEGER,
    status TEXT NOT NULL DEFAULT 'ok',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS maintenance_plans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    vehicle_id INTEGER NOT NULL REFERENCES vehicles(id),
    type TEXT NOT NULL,
    every_km INTEGER,
    every_months INTEGER,
    last_done_at TEXT,
    last_done_km INTEGER,
    active INTEGER NOT NULL DEFAULT 1,
    notified_for TEXT,
    created_by INTEGER REFERENCES users(id),
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS business_clients (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER NOT NULL REFERENCES users(id),
    name TEXT NOT NULL,
    nuit TEXT,
    address TEXT,
    contact_name TEXT,
    phone TEXT,
    email TEXT,
    payment_terms_days INTEGER NOT NULL DEFAULT 0,
    discount_pct REAL NOT NULL DEFAULT 0,
    notes TEXT,
    active INTEGER NOT NULL DEFAULT 1,
    created_by INTEGER REFERENCES users(id),
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS customer_profiles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER NOT NULL REFERENCES users(id),
    customer_id INTEGER NOT NULL REFERENCES users(id),
    vip INTEGER NOT NULL DEFAULT 0,
    blacklisted INTEGER NOT NULL DEFAULT 0,
    blacklist_reason TEXT,
    blacklisted_at TEXT,
    blacklisted_by INTEGER REFERENCES users(id),
    business_client_id INTEGER REFERENCES business_clients(id),
    updated_at TEXT,
    UNIQUE (owner_id, customer_id)
);

CREATE TABLE IF NOT EXISTS customer_notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER NOT NULL REFERENCES users(id),
    customer_id INTEGER NOT NULL REFERENCES users(id),
    body TEXT NOT NULL,
    created_by INTEGER REFERENCES users(id),
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS rate_seasons (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER NOT NULL REFERENCES users(id),
    vehicle_id INTEGER REFERENCES vehicles(id),
    name TEXT NOT NULL,
    start_date TEXT NOT NULL,
    end_date TEXT NOT NULL,
    pct REAL NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    created_by INTEGER REFERENCES users(id),
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS rental_extras (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER NOT NULL REFERENCES users(id),
    kind TEXT NOT NULL DEFAULT 'extra' CHECK(kind IN ('extra','seguro')),
    name TEXT NOT NULL,
    description TEXT,
    price REAL NOT NULL DEFAULT 0,
    charge TEXT NOT NULL DEFAULT 'dia' CHECK(charge IN ('dia','reserva')),
    excess_amount REAL,
    max_qty INTEGER NOT NULL DEFAULT 1,
    active INTEGER NOT NULL DEFAULT 1,
    created_by INTEGER REFERENCES users(id),
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS booking_extras (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    booking_id INTEGER NOT NULL REFERENCES bookings(id),
    extra_id INTEGER REFERENCES rental_extras(id),
    kind TEXT NOT NULL DEFAULT 'extra',
    name TEXT NOT NULL,
    price REAL NOT NULL DEFAULT 0,
    charge TEXT NOT NULL DEFAULT 'dia',
    qty INTEGER NOT NULL DEFAULT 1,
    amount REAL NOT NULL DEFAULT 0,
    excess_amount REAL
);

CREATE TABLE IF NOT EXISTS branches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER NOT NULL REFERENCES users(id),
    name TEXT NOT NULL,
    city TEXT NOT NULL,
    address TEXT,
    phone TEXT,
    active INTEGER NOT NULL DEFAULT 1,
    created_by INTEGER REFERENCES users(id),
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS message_templates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER NOT NULL REFERENCES users(id),
    key TEXT NOT NULL,
    body TEXT NOT NULL,
    updated_by INTEGER REFERENCES users(id),
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE(owner_id, key)
);

CREATE TABLE IF NOT EXISTS stored_files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    path TEXT NOT NULL UNIQUE,
    data TEXT NOT NULL,
    size INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS company_logos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER NOT NULL UNIQUE REFERENCES users(id),
    mime TEXT NOT NULL,
    data TEXT NOT NULL,
    updated_by INTEGER REFERENCES users(id),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS rental_policies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER NOT NULL UNIQUE REFERENCES users(id),
    min_age INTEGER,
    min_license_years INTEGER,
    cancel_free_hours INTEGER NOT NULL DEFAULT 0,
    cancel_fee_pct REAL NOT NULL DEFAULT 0,
    cancel_note TEXT,
    no_show_fee_pct REAL NOT NULL DEFAULT 0,
    updated_by INTEGER REFERENCES users(id),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS owner_billing (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER NOT NULL UNIQUE REFERENCES users(id),
    profile TEXT NOT NULL,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS invoices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    issuer_id INTEGER NOT NULL DEFAULT 0,
    series TEXT NOT NULL DEFAULT 'FT',
    year INTEGER NOT NULL,
    seq INTEGER NOT NULL,
    number TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'aluguer',
    booking_id INTEGER REFERENCES bookings(id),
    customer_id INTEGER REFERENCES users(id),
    customer_name TEXT NOT NULL,
    customer_nuit TEXT,
    customer_address TEXT,
    customer_contact TEXT,
    issuer_json TEXT NOT NULL,
    payment_json TEXT,
    lines_json TEXT NOT NULL,
    subtotal REAL NOT NULL,
    vat_mode TEXT NOT NULL DEFAULT 'sem',
    vat_rate REAL NOT NULL DEFAULT 0,
    vat_amount REAL NOT NULL DEFAULT 0,
    total REAL NOT NULL,
    issue_date TEXT NOT NULL,
    due_date TEXT,
    notes TEXT,
    period TEXT,
    topup_id INTEGER,
    status TEXT NOT NULL DEFAULT 'emitida',
    declared_at TEXT,
    declared_method TEXT,
    declared_reference TEXT,
    paid_at TEXT,
    paid_method TEXT,
    paid_reference TEXT,
    paid_by INTEGER REFERENCES users(id),
    cancelled_at TEXT,
    cancel_reason TEXT,
    created_by INTEGER REFERENCES users(id),
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
"""
EXTRA_TABLES_SQL_POSTGRES = (
    EXTRA_TABLES_SQL
    .replace("INTEGER PRIMARY KEY AUTOINCREMENT", "SERIAL PRIMARY KEY")
    .replace("DEFAULT (datetime('now'))", f"DEFAULT ({PG_NOW_TEXT})")
)


# Formatos dos documentos moçambicanos (o Admin pode ajustá-los em "Regras de documentos"):
#  - NUIT: 9 dígitos.
#  - BI (biométrico): 12 dígitos + 1 letra, ex: 110100123456B.
#  - Carta de condução: 6–15 letras/números (com pelo menos 4 dígitos).
#  - Matrícula: formato atual AAA-000-XX (ex: AAB-101-MP) ou antigo AA-00-00 / AAA-00-00.
DEFAULT_DOCUMENT_RULES = [
    ("nuit", "MZ", 9, 9, r"^\d{9}$", "0123456789", 0, 1),
    ("bi", "MZ", 13, 13, r"^\d{12}[A-Z]$", None, 1, 1),
    ("carta_conducao", "MZ", 6, 15, r"^(?=(?:[^0-9]*[0-9]){4})[A-Z0-9/-]{6,15}$", None, 1, 1),
    ("matricula", "MZ", 8, 10, r"^([A-Z]{3}-\d{3}-[A-Z]{2}|[A-Z]{1,3}-\d{2}-\d{2})$", None, 0, 1),
]


def migrate_db():
    """Adiciona colunas novas a bases de dados criadas por versões anteriores (SQLite)."""
    db = sqlite3.connect(DB_PATH)
    existing = {row[1] for row in db.execute("PRAGMA table_info(bookings)").fetchall()}
    migrations = {
        "deposit_amount": "ALTER TABLE bookings ADD COLUMN deposit_amount REAL NOT NULL DEFAULT 0",
        "deposit_status": "ALTER TABLE bookings ADD COLUMN deposit_status TEXT NOT NULL DEFAULT 'pendente'",
        "deposit_notes": "ALTER TABLE bookings ADD COLUMN deposit_notes TEXT",
        "cancel_reason": "ALTER TABLE bookings ADD COLUMN cancel_reason TEXT",
    }
    for col, stmt in migrations.items():
        if col not in existing:
            db.execute(stmt)

    existing_v = {row[1] for row in db.execute("PRAGMA table_info(vehicles)").fetchall()}
    vehicle_migrations = {
        "seats": "ALTER TABLE vehicles ADD COLUMN seats INTEGER",
        "doors": "ALTER TABLE vehicles ADD COLUMN doors INTEGER",
        "transmission": "ALTER TABLE vehicles ADD COLUMN transmission TEXT",
        "fuel_type": "ALTER TABLE vehicles ADD COLUMN fuel_type TEXT",
        "air_conditioning": "ALTER TABLE vehicles ADD COLUMN air_conditioning INTEGER NOT NULL DEFAULT 1",
        "year": "ALTER TABLE vehicles ADD COLUMN year INTEGER",
        "description": "ALTER TABLE vehicles ADD COLUMN description TEXT",
        "marca": "ALTER TABLE vehicles ADD COLUMN marca TEXT",
        "cilindrada": "ALTER TABLE vehicles ADD COLUMN cilindrada TEXT",
        "provincia": "ALTER TABLE vehicles ADD COLUMN provincia TEXT",
        "color": "ALTER TABLE vehicles ADD COLUMN color TEXT",
        "body_type": "ALTER TABLE vehicles ADD COLUMN body_type TEXT",
        "with_driver": "ALTER TABLE vehicles ADD COLUMN with_driver INTEGER NOT NULL DEFAULT 0",
        "price_per_week": "ALTER TABLE vehicles ADD COLUMN price_per_week REAL",
        "price_per_month": "ALTER TABLE vehicles ADD COLUMN price_per_month REAL",
        "km_limit": "ALTER TABLE vehicles ADD COLUMN km_limit INTEGER",
        "fuel_policy": "ALTER TABLE vehicles ADD COLUMN fuel_policy TEXT",
        "approval_status": "ALTER TABLE vehicles ADD COLUMN approval_status TEXT NOT NULL DEFAULT 'pending'",
        "approval_reason": "ALTER TABLE vehicles ADD COLUMN approval_reason TEXT",
        "approved_by": "ALTER TABLE vehicles ADD COLUMN approved_by INTEGER",
        "approved_at": "ALTER TABLE vehicles ADD COLUMN approved_at TEXT",
        "tier": "ALTER TABLE vehicles ADD COLUMN tier TEXT NOT NULL DEFAULT 'economico'",
        "driver_fee_per_day": "ALTER TABLE vehicles ADD COLUMN driver_fee_per_day REAL",
        "traction": "ALTER TABLE vehicles ADD COLUMN traction TEXT",
    }
    first_time_approval = "approval_status" not in existing_v
    for col, stmt in vehicle_migrations.items():
        if col not in existing_v:
            db.execute(stmt)
    if first_time_approval:
        # veículos que já existiam antes desta funcionalidade continuam visíveis (não faz
        # sentido esconder anúncios que já estavam publicados); só os NOVOS passam por revisão.
        db.execute("UPDATE vehicles SET approval_status='approved'")
    db.executescript(EXTRA_TABLES_SQL)

    # Reclassificação: "categoria" passou a ser só carroçaria (secção 8/10 do spec) —
    # "económico"/"luxo" eram na verdade um SEGMENTO DE PREÇO (tier), não uma carroçaria,
    # por isso não devem competir com SUV/Pickup/Camião. Veículos antigos com esses valores
    # de categoria são migrados: o valor antigo vira "tier", e a categoria passa a usar
    # body_type (se já preenchido) ou um valor por defeito — marcado nos logs para o Admin
    # rever manualmente, sem apagar nenhum dado.
    legacy = db.execute(
        "SELECT id, category, body_type FROM vehicles WHERE category NOT IN "
        "('hatchback','sedan','suv','pickup','carrinha','minivan','minibus','autocarro','camiao','coupe','cabrio','outro')"
    ).fetchall()
    for row in legacy:
        old_category = row[1]
        new_tier = old_category if old_category in ("economico", "conforto", "luxo") else "economico"
        new_category = row[2] if row[2] else ("suv" if old_category == "luxo" else "sedan")
        db.execute("UPDATE vehicles SET category=?, tier=? WHERE id=?", (new_category, new_tier, row[0]))
        db.execute(
            "INSERT INTO security_logs (user_id, action, detail) VALUES (NULL, 'migracao_categoria', ?)",
            (f"veiculo id={row[0]}: categoria '{old_category}'->'{new_category}' (carroçaria), "
             f"tier='{new_tier}' — REVER MANUALMENTE se a carroçaria não estiver correta",),
        )

    existing_b2 = {row[1] for row in db.execute("PRAGMA table_info(bookings)").fetchall()}
    booking_migrations = {
        "dropoff_location": "ALTER TABLE bookings ADD COLUMN dropoff_location TEXT",
        "delivery_requested": "ALTER TABLE bookings ADD COLUMN delivery_requested INTEGER NOT NULL DEFAULT 0",
        "delivery_address": "ALTER TABLE bookings ADD COLUMN delivery_address TEXT",
        "delivery_fee": "ALTER TABLE bookings ADD COLUMN delivery_fee REAL NOT NULL DEFAULT 0",
        "coupon_code": "ALTER TABLE bookings ADD COLUMN coupon_code TEXT",
        "discount_amount": "ALTER TABLE bookings ADD COLUMN discount_amount REAL NOT NULL DEFAULT 0",
        "with_driver": "ALTER TABLE bookings ADD COLUMN with_driver INTEGER NOT NULL DEFAULT 1",
        "driver_license_number": "ALTER TABLE bookings ADD COLUMN driver_license_number TEXT",
        "driver_fee_amount": "ALTER TABLE bookings ADD COLUMN driver_fee_amount REAL NOT NULL DEFAULT 0",
        "trip_started_at": "ALTER TABLE bookings ADD COLUMN trip_started_at TEXT",
        "trip_started_lat": "ALTER TABLE bookings ADD COLUMN trip_started_lat REAL",
        "trip_started_lng": "ALTER TABLE bookings ADD COLUMN trip_started_lng REAL",
        "trip_ended_at": "ALTER TABLE bookings ADD COLUMN trip_ended_at TEXT",
        "trip_ended_lat": "ALTER TABLE bookings ADD COLUMN trip_ended_lat REAL",
        "trip_ended_lng": "ALTER TABLE bookings ADD COLUMN trip_ended_lng REAL",
    }
    for col, stmt in booking_migrations.items():
        if col not in existing_b2:
            db.execute(stmt)

    existing_p = {row[1] for row in db.execute("PRAGMA table_info(payments)").fetchall()}
    payment_migrations = {
        "provider": "ALTER TABLE payments ADD COLUMN provider TEXT NOT NULL DEFAULT 'simulado'",
        "external_id": "ALTER TABLE payments ADD COLUMN external_id TEXT",
        "error": "ALTER TABLE payments ADD COLUMN error TEXT",
    }
    for col, stmt in payment_migrations.items():
        if col not in existing_p:
            db.execute(stmt)

    existing_u = {row[1] for row in db.execute("PRAGMA table_info(users)").fetchall()}
    if "commission_rate" not in existing_u:
        db.execute("ALTER TABLE users ADD COLUMN commission_rate REAL")
    user_migrations = {
        "owner_type": "ALTER TABLE users ADD COLUMN owner_type TEXT",
        "verification_status": "ALTER TABLE users ADD COLUMN verification_status TEXT NOT NULL DEFAULT 'pending'",
        "nuit": "ALTER TABLE users ADD COLUMN nuit TEXT",
        "bi_number": "ALTER TABLE users ADD COLUMN bi_number TEXT",
        "province": "ALTER TABLE users ADD COLUMN province TEXT",
        "address": "ALTER TABLE users ADD COLUMN address TEXT",
        "reset_token": "ALTER TABLE users ADD COLUMN reset_token TEXT",
        "reset_token_expires": "ALTER TABLE users ADD COLUMN reset_token_expires TEXT",
    }
    for col, stmt in user_migrations.items():
        if col not in existing_u:
            db.execute(stmt)
    # operadores existentes (marketplace já ativo antes desta migração) ficam classificados
    # como "individual" por defeito e já verificados — não vamos suspender quem já opera;
    # o Admin pode reclassificar como "company" e/ou rever o estado manualmente.
    db.execute(
        "UPDATE users SET owner_type='individual' WHERE role='operador' AND owner_type IS NULL"
    )

    existing_v2 = {row[1] for row in db.execute("PRAGMA table_info(vehicles)").fetchall()}
    if "owner_id" not in existing_v2:
        db.execute("ALTER TABLE vehicles ADD COLUMN owner_id INTEGER REFERENCES users(id)")
        # veículos já existentes (de antes do marketplace) ficam atribuídos ao primeiro
        # Operador/Dono existente, para não ficarem "órfãos" sem dono.
        first_owner = db.execute("SELECT id FROM users WHERE role='operador' ORDER BY id LIMIT 1").fetchone()
        if first_owner:
            db.execute("UPDATE vehicles SET owner_id=? WHERE owner_id IS NULL", (first_owner[0],))

    # operadores que já tinham veículos atribuídos antes desta migração ficam com
    # verification_status='verified' (não vamos suspender quem já opera na prática);
    # o Admin pode reavaliar manualmente.
    db.execute(
        "UPDATE users SET verification_status='verified' "
        "WHERE role='operador' AND verification_status='pending' "
        "AND id IN (SELECT DISTINCT owner_id FROM vehicles WHERE owner_id IS NOT NULL)"
    )

    # Regras de documentos (secção 7 do spec) — parametrização central, sem números
    # inventados: NUIT confirmado em 9 dígitos numéricos (Autoridade Tributária de
    # Moçambique). BI e carta de condução ficam sem "pattern" fixo até validação oficial
    # (REQUIRES OFFICIAL VALIDATION) — só limites de comprimento largos, não bloqueantes.
    existing_rules = {row[0] for row in db.execute("SELECT document_type FROM document_rules").fetchall()}
    for doc_type, country, min_len, max_len, pattern, chars, req_exp, active in DEFAULT_DOCUMENT_RULES:
        if doc_type not in existing_rules:
            db.execute(
                "INSERT INTO document_rules (document_type,country,min_length,max_length,pattern,"
                "allowed_characters,requires_expiry,active) VALUES (?,?,?,?,?,?,?,?)",
                (doc_type, country, min_len, max_len, pattern, chars, req_exp, active),
            )

    db.commit()
    db.close()


def migrate_db_postgres():
    """Equivalente a migrate_db(), mas para bases PostgreSQL/Supabase já existentes —
    o Postgres suporta "ADD COLUMN IF NOT EXISTS" nativamente, o que simplifica isto.
    Corre sempre que a app arranca; cada instrução é segura de repetir (idempotente)."""
    db = _raw_connect()
    column_migrations = [
        ("bookings", "business_client_id", "INTEGER"),     # Fase E: reserva de uma empresa cliente (B2B)
        # Fase H: filial do veículo e do funcionário
        ("vehicles", "branch_id", "INTEGER"),
        # Fase G: multas ligadas ao contrato (tipo, data da infração, prazo, pagamento, contestação e decisão)
        ("fines", "kind", "TEXT"), ("fines", "occurred_at", "TEXT"), ("fines", "reference", "TEXT"),
        ("fines", "due_date", "TEXT"), ("fines", "paid_at", "TEXT"), ("fines", "paid_method", "TEXT"),
        ("fines", "paid_by", "INTEGER"), ("fines", "contest_reason", "TEXT"), ("fines", "contested_at", "TEXT"),
        ("fines", "resolution_note", "TEXT"), ("fines", "resolved_at", "TEXT"), ("fines", "resolved_by", "INTEGER"),
        # Fase G: taxa de cancelamento/falta e valor em falta na devolução — recebido, perdoado ou por receber
        ("bookings", "fee_kind", "TEXT"), ("bookings", "fee_status", "TEXT"), ("bookings", "fee_settled_at", "TEXT"),
        ("bookings", "fee_method", "TEXT"), ("bookings", "balance_status", "TEXT"),
        ("bookings", "balance_settled_at", "TEXT"), ("bookings", "balance_method", "TEXT"),
        ("bookings", "extras_amount", "REAL NOT NULL DEFAULT 0"),   # Fase F: extras e seguro escolhidos
        ("bookings", "season_note", "TEXT"),               # Fase F: épocas aplicadas ao preço (ex: "Época alta +20% (3 dias)")
        ("bookings", "cancellation_fee", "REAL NOT NULL DEFAULT 0"),  # Fase F: taxa pela política de cancelamento
        ("users", "birth_date", "TEXT"),                   # Fase F: idade mínima exigida por algumas frotas
        ("users", "license_issued_at", "TEXT"),            # Fase F: anos de carta
        ("vehicles", "inactive_reason", "TEXT"),          # Fase D: porque está inativo (vendido, avariado…)
        ("vehicles", "inactive_note", "TEXT"),
        ("vehicles", "inactive_since", "TEXT"),
        ("maintenance_records", "odometer_km", "INTEGER"),  # km no dia da manutenção (planos por km)
        ("bookings", "deposit_amount", "REAL NOT NULL DEFAULT 0"),
        ("bookings", "deposit_status", "TEXT NOT NULL DEFAULT 'pendente'"),
        ("bookings", "deposit_notes", "TEXT"),
        ("bookings", "cancel_reason", "TEXT"),
        ("bookings", "dropoff_location", "TEXT"),
        ("bookings", "delivery_requested", "INTEGER NOT NULL DEFAULT 0"),
        ("bookings", "delivery_address", "TEXT"),
        ("bookings", "delivery_fee", "REAL NOT NULL DEFAULT 0"),
        ("bookings", "coupon_code", "TEXT"),
        ("bookings", "discount_amount", "REAL NOT NULL DEFAULT 0"),
        ("vehicles", "seats", "INTEGER"),
        ("vehicles", "doors", "INTEGER"),
        ("vehicles", "transmission", "TEXT"),
        ("vehicles", "fuel_type", "TEXT"),
        ("vehicles", "air_conditioning", "INTEGER NOT NULL DEFAULT 1"),
        ("vehicles", "year", "INTEGER"),
        ("vehicles", "description", "TEXT"),
        ("vehicles", "marca", "TEXT"),
        ("vehicles", "cilindrada", "TEXT"),
        ("vehicles", "provincia", "TEXT"),
        ("vehicles", "owner_id", "INTEGER REFERENCES users(id)"),
        ("vehicles", "color", "TEXT"),
        ("vehicles", "body_type", "TEXT"),
        ("vehicles", "with_driver", "INTEGER NOT NULL DEFAULT 0"),
        ("vehicles", "price_per_week", "REAL"),
        ("vehicles", "price_per_month", "REAL"),
        ("vehicles", "km_limit", "INTEGER"),
        ("vehicles", "fuel_policy", "TEXT"),
        ("vehicles", "approval_status", "TEXT NOT NULL DEFAULT 'pending'"),
        ("vehicles", "approval_reason", "TEXT"),
        ("vehicles", "approved_by", "INTEGER"),
        ("vehicles", "approved_at", "TEXT"),
        ("vehicles", "tier", "TEXT NOT NULL DEFAULT 'economico'"),
        ("payments", "provider", "TEXT NOT NULL DEFAULT 'simulado'"),
        ("bookings", "with_driver", "INTEGER NOT NULL DEFAULT 1"),
        ("bookings", "driver_license_number", "TEXT"),
        ("bookings", "driver_fee_amount", "REAL NOT NULL DEFAULT 0"),
        ("bookings", "trip_started_at", "TEXT"),
        ("bookings", "trip_started_lat", "REAL"),
        ("bookings", "trip_started_lng", "REAL"),
        ("bookings", "trip_ended_at", "TEXT"),
        ("bookings", "trip_ended_lat", "REAL"),
        ("bookings", "trip_ended_lng", "REAL"),
        ("vehicles", "driver_fee_per_day", "REAL"),
        ("vehicles", "traction", "TEXT"),
        ("vehicles", "luggage_capacity", "INTEGER"),      # nº de malas grandes (indicado pelo Dono)
        ("vehicles", "cargo_capacity_kg", "INTEGER"),     # carga útil em kg (indicada pelo Dono)
        ("vehicles", "reservation_mode", "TEXT NOT NULL DEFAULT 'instant'"),  # 'instant' ou 'request' (Dono aprova)
        ("vehicles", "odometer_km", "INTEGER"),           # última quilometragem registada (inspeções)
        ("bookings", "owner_decision", "TEXT"),           # pedidos: aguarda / aceite / recusado
        ("bookings", "owner_decided_at", "TEXT"),
        ("bookings", "owner_decision_note", "TEXT"),
        ("bookings", "assigned_driver_id", "INTEGER REFERENCES users(id)"),   # motorista da equipa atribuído
        # Fase 3 (Trust)
        ("bookings", "cancelled_by", "TEXT"),             # cliente / dono / admin / sistema
        ("bookings", "cancelled_from", "TEXT"),           # estado da reserva quando foi cancelada
        ("bookings", "contract_version", "INTEGER"),      # versão do contrato aceite pelo cliente
        ("bookings", "contract_accepted_at", "TEXT"),
        # Operação de Rent-a-Car: origem da venda, horas de levantamento/devolução, reservas criadas pela equipa
        ("bookings", "source", "TEXT"),                   # online / balcao / telefone / whatsapp / widget / broker / outro
        ("bookings", "pickup_time", "TEXT"),              # HH:MM
        ("bookings", "return_time", "TEXT"),
        ("bookings", "created_by", "INTEGER"),            # membro da equipa que criou a reserva manual
        ("bookings", "internal_notes", "TEXT"),
        ("bookings", "refund_amount", "REAL"),            # valor a devolver ao cancelar (combinado fora da plataforma)
        ("bookings", "no_show_at", "TEXT"),
        ("users", "created_by_owner", "INTEGER"),
        ("vehicle_photos", "thumb_url", "TEXT"),          # versão pequena para os cartões (poupa dados móveis)
        ("vehicle_photos", "sha256", "TEXT"),             # impressão digital da foto original (deteta repetidas)         # cliente registado pelo balcão de uma empresa
        # Entrega (check-out) e devolução (check-in) ao balcão
        ("bookings", "checkout_at", "TEXT"), ("bookings", "checkout_by", "INTEGER"),
        ("bookings", "id_document", "TEXT"), ("bookings", "license_expiry", "TEXT"),
        ("bookings", "signature_path", "TEXT"), ("bookings", "signed_by", "TEXT"), ("bookings", "signed_at", "TEXT"),
        ("bookings", "deposit_received", "REAL"), ("bookings", "deposit_method", "TEXT"), ("bookings", "deposit_reference", "TEXT"),
        ("bookings", "checkin_at", "TEXT"), ("bookings", "checkin_by", "INTEGER"), ("bookings", "extras_json", "TEXT"),
        ("bookings", "extras_total", "REAL"), ("bookings", "deposit_retained", "REAL"), ("bookings", "deposit_returned", "REAL"),
        ("bookings", "balance_due", "REAL"), ("bookings", "contract_closed_at", "TEXT"),
        ("bookings", "invoice_requested_at", "TEXT"), ("bookings", "invoice_name", "TEXT"),
        ("bookings", "invoice_nuit", "TEXT"), ("bookings", "invoice_address", "TEXT"),
        ("inspections", "accessories", "TEXT"),           # JSON: acessórios presentes
        ("inspections", "damages", "TEXT"),
        ("inspections", "customer_response", "TEXT"),     # confirmada / contestada
        ("inspections", "customer_note", "TEXT"),
        ("inspections", "customer_responded_at", "TEXT"),
        ("reviews", "status", "TEXT NOT NULL DEFAULT 'publicada'"),
        ("reviews", "owner_reply", "TEXT"),
        ("reviews", "owner_replied_at", "TEXT"),
        ("payments", "external_id", "TEXT"),
        ("payments", "error", "TEXT"),
        ("users", "commission_rate", "REAL"),
        ("users", "owner_type", "TEXT"),
        ("users", "verification_status", "TEXT NOT NULL DEFAULT 'pending'"),
        ("users", "nuit", "TEXT"),
        ("users", "bi_number", "TEXT"),
        ("users", "province", "TEXT"),
        ("users", "address", "TEXT"),
        ("users", "reset_token", "TEXT"),
        ("users", "reset_token_expires", "TEXT"),
        # Selo "verificado": só depois de um Admin confirmar a identidade/documentos (nunca automático)
        ("users", "identity_verified_at", "TEXT"),
        ("users", "identity_verified_by", "INTEGER"),
        # Planos (preparados; sem cobranças na fase de validação)
        ("users", "plan_code", "TEXT"),
        ("users", "plan_started_at", "TEXT"),
        ("users", "plan_renews_at", "TEXT"),
        ("users", "subscription_status", "TEXT NOT NULL DEFAULT 'sem_subscricao'"),
        ("users", "founding_partner", "INTEGER NOT NULL DEFAULT 0"),
        ("users", "founding_partner_since", "TEXT"),
    ]
    first_time_approval = db.execute(
        "SELECT 1 FROM information_schema.columns WHERE table_name='vehicles' AND column_name='approval_status'"
    ).fetchone() is None
    # tudo num só envio (cada instrução separada seria uma ida e volta à base de dados)
    db.executescript(";\n".join(f"ALTER TABLE {t} ADD COLUMN IF NOT EXISTS {c} {ct}" for t, c, ct in column_migrations))
    if first_time_approval:
        db.execute("UPDATE vehicles SET approval_status='approved'")

    db.execute(
        "UPDATE users SET owner_type='individual' WHERE role='operador' AND owner_type IS NULL"
    )
    db.execute(
        "UPDATE users SET verification_status='verified' "
        "WHERE role='operador' AND verification_status='pending' "
        "AND id IN (SELECT DISTINCT owner_id FROM vehicles WHERE owner_id IS NOT NULL)"
    )

    # "categoria" passou a ser só carroçaria (secção 8/10 do spec) — "económico"/"luxo" eram
    # na verdade um SEGMENTO DE PREÇO (tier), não uma carroçaria, por isso não competem com
    # SUV/Pickup/Camião. Reclassifica ANTES de apertar a constraint, para não partir dados
    # antigos: valor antigo vira "tier", categoria passa a usar body_type ou um valor por
    # defeito — fica registado em segurança para o Admin rever manualmente.
    legacy = db.execute(
        "SELECT id, category, body_type FROM vehicles WHERE category NOT IN "
        "('hatchback','sedan','suv','pickup','carrinha','minivan','minibus','autocarro','camiao','coupe','cabrio','outro')"
    ).fetchall()
    for row in legacy:
        old_category = row["category"]
        new_tier = old_category if old_category in ("economico", "conforto", "luxo") else "economico"
        new_category = row["body_type"] if row["body_type"] else ("suv" if old_category == "luxo" else "sedan")
        db.execute("UPDATE vehicles SET category=?, tier=? WHERE id=?", (new_category, new_tier, row["id"]))
        db.execute(
            "INSERT INTO security_logs (user_id, action, detail) VALUES (NULL, 'migracao_categoria', ?)",
            (f"veiculo id={row['id']}: categoria '{old_category}'->'{new_category}' (carroçaria), "
             f"tier='{new_tier}' — REVER MANUALMENTE se a carroçaria não estiver correta",),
        )

    # a restrição de categorias é recriada para refletir a carroçaria (não o segmento de preço)
    db.execute("ALTER TABLE vehicles DROP CONSTRAINT IF EXISTS vehicles_category_check")
    db.execute(
        "ALTER TABLE vehicles ADD CONSTRAINT vehicles_category_check "
        "CHECK (category IN ('hatchback','sedan','suv','pickup','carrinha','minivan','minibus','autocarro','camiao','coupe','cabrio','outro'))"
    )
    db.execute("ALTER TABLE vehicles DROP CONSTRAINT IF EXISTS vehicles_tier_check")
    db.execute(
        "ALTER TABLE vehicles ADD CONSTRAINT vehicles_tier_check "
        "CHECK (tier IN ('economico','conforto','luxo'))"
    )

    db.execute("ALTER TABLE payments DROP CONSTRAINT IF EXISTS payments_provider_check")
    db.execute("ALTER TABLE payments ADD CONSTRAINT payments_provider_check "
               "CHECK (provider IN ('simulado','paysuite','manual'))")

    db.executescript(EXTRA_TABLES_SQL_POSTGRES)
    # bases antigas: colunas de data com DEFAULT NOW()::text passam ao formato uniforme
    for row in db.execute(
        "SELECT table_name, column_name FROM information_schema.columns WHERE table_schema='public' "
        "AND data_type='text' AND column_default LIKE '%now()%' AND column_default NOT LIKE '%to_char%'"
    ).fetchall():
        db.execute(f'ALTER TABLE "{row["table_name"]}" ALTER COLUMN "{row["column_name"]}" SET DEFAULT ({PG_NOW_TEXT})')
    # índices para as consultas mais frequentes (idempotentes)
    db.executescript(";\n".join((
        "CREATE INDEX IF NOT EXISTS idx_bookings_vehicle ON bookings(vehicle_id, status)",
        "CREATE INDEX IF NOT EXISTS idx_bookings_user ON bookings(user_id)",
        "CREATE INDEX IF NOT EXISTS idx_vehicles_owner ON vehicles(owner_id)",
        "CREATE INDEX IF NOT EXISTS idx_notifications_user ON notifications(user_id, read)",
        "CREATE INDEX IF NOT EXISTS idx_security_logs_action ON security_logs(action, detail, created_at)",
        "CREATE INDEX IF NOT EXISTS idx_payments_external ON payments(external_id)",
        "CREATE INDEX IF NOT EXISTS idx_ledger_owner ON ledger_entries(owner_id, account_type)",
        "CREATE INDEX IF NOT EXISTS idx_messages_booking ON messages(booking_id)",
        "CREATE INDEX IF NOT EXISTS idx_vehicle_photos_vehicle ON vehicle_photos(vehicle_id)",
        "CREATE INDEX IF NOT EXISTS idx_vehicle_blocks_vehicle ON vehicle_blocks(vehicle_id, start_date, end_date)",
        "CREATE INDEX IF NOT EXISTS idx_vehicle_expenses_owner ON vehicle_expenses(owner_id, expense_date)",
        "CREATE INDEX IF NOT EXISTS idx_business_members_owner ON business_members(owner_id)",
        "CREATE INDEX IF NOT EXISTS idx_bookings_driver ON bookings(assigned_driver_id)",
        "ALTER TABLE documents ADD COLUMN IF NOT EXISTS rejection_reason TEXT",   # tabela criada acima (EXTRA)
        "ALTER TABLE documents ADD COLUMN IF NOT EXISTS expiry_notified TEXT",
        "CREATE INDEX IF NOT EXISTS idx_documents_vehicle ON documents(vehicle_id)",
        "ALTER TABLE gps_devices ADD COLUMN IF NOT EXISTS last_contact_at TEXT",   # tabela criada acima (EXTRA)
        "ALTER TABLE gps_devices ADD COLUMN IF NOT EXISTS last_contact_note TEXT",
        "CREATE INDEX IF NOT EXISTS idx_gps_positions_vehicle ON gps_positions(vehicle_id, recorded_at)",
        "CREATE INDEX IF NOT EXISTS idx_gps_positions_booking ON gps_positions(booking_id)",
        "CREATE INDEX IF NOT EXISTS idx_gps_devices_vehicle ON gps_devices(vehicle_id)",
        "CREATE INDEX IF NOT EXISTS idx_geofences_owner ON geofences(owner_id, active)",
        "CREATE INDEX IF NOT EXISTS idx_geofence_events_fence ON geofence_events(geofence_id)",
        "CREATE INDEX IF NOT EXISTS idx_documents_status ON documents(status)",
        "CREATE INDEX IF NOT EXISTS idx_appeals_status ON appeals(status, kind)",
        "CREATE INDEX IF NOT EXISTS idx_customer_reviews_customer ON customer_reviews(customer_id)",
        "ALTER TABLE rental_policies ADD COLUMN IF NOT EXISTS no_show_fee_pct REAL NOT NULL DEFAULT 0",   # Fase G
        "ALTER TABLE business_members ADD COLUMN IF NOT EXISTS branch_id INTEGER",   # Fase H: filial do funcionário
        "ALTER TABLE business_members DROP CONSTRAINT IF EXISTS business_members_role_check",   # Fase H: mecânico
        "ALTER TABLE business_members ADD CONSTRAINT business_members_role_check CHECK (role IN "
        "('admin_empresa','gestor_frota','operador_reservas','motorista','mecanico'))",
        "CREATE INDEX IF NOT EXISTS idx_branches_owner ON branches(owner_id)",
        "CREATE INDEX IF NOT EXISTS idx_security_logs_user ON security_logs(user_id, created_at)",
        "ALTER TABLE fines DROP CONSTRAINT IF EXISTS fines_status_check",
        "ALTER TABLE fines ADD CONSTRAINT fines_status_check CHECK (status IN ('pendente','paga','contestada','anulada'))",
        "CREATE INDEX IF NOT EXISTS idx_fines_vehicle ON fines(vehicle_id, status)",
        "ALTER TABLE bookings DROP CONSTRAINT IF EXISTS bookings_status_check",
        "ALTER TABLE bookings ADD CONSTRAINT bookings_status_check CHECK (status IN "
        "('pendente','confirmada','em_curso','concluida','cancelada','no_show'))",
        "CREATE INDEX IF NOT EXISTS idx_booking_events_booking ON booking_events(booking_id)",
        "CREATE INDEX IF NOT EXISTS idx_damages_vehicle ON damages(vehicle_id)",
        "CREATE INDEX IF NOT EXISTS idx_credit_ledger_owner ON credit_ledger(owner_id)",
        # cada reserva só pode gerar UMA comissão; cada referência de pagamento só pode ser usada uma vez
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_credit_commission_once ON credit_ledger(booking_id) WHERE kind='comissao'",
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_credit_topup_ref ON credit_topups(method, UPPER(reference)) WHERE status <> 'rejeitado'",
        "CREATE INDEX IF NOT EXISTS idx_damages_customer ON damages(customer_id)",
        # Fase D: estado "inativo", detalhes dos danos e planos de manutenção (um plano ativo por veículo e tipo)
        "ALTER TABLE vehicles DROP CONSTRAINT IF EXISTS vehicles_status_check",
        "ALTER TABLE vehicles ADD CONSTRAINT vehicles_status_check CHECK (status IN ('disponivel','alugado','manutencao','inativo'))",
        "ALTER TABLE damages ADD COLUMN IF NOT EXISTS part TEXT",
        "ALTER TABLE damages ADD COLUMN IF NOT EXISTS severity TEXT",
        "ALTER TABLE damages ADD COLUMN IF NOT EXISTS repair_cost REAL",
        "ALTER TABLE damages ADD COLUMN IF NOT EXISTS repaired_at TEXT",
        "ALTER TABLE damages ADD COLUMN IF NOT EXISTS notes TEXT",
        "ALTER TABLE damages ADD COLUMN IF NOT EXISTS updated_at TEXT",
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_maint_plans_once ON maintenance_plans(vehicle_id, type) WHERE active=1",
        "CREATE INDEX IF NOT EXISTS idx_customer_notes_owner ON customer_notes(owner_id, customer_id)",
        "CREATE INDEX IF NOT EXISTS idx_business_clients_owner ON business_clients(owner_id)",
        "CREATE INDEX IF NOT EXISTS idx_bookings_business ON bookings(business_client_id)",
        "CREATE INDEX IF NOT EXISTS idx_rate_seasons_owner ON rate_seasons(owner_id, start_date)",
        "CREATE INDEX IF NOT EXISTS idx_rental_extras_owner ON rental_extras(owner_id)",
        "CREATE INDEX IF NOT EXISTS idx_booking_extras_booking ON booking_extras(booking_id)",
        "CREATE INDEX IF NOT EXISTS idx_maint_records_vehicle ON maintenance_records(vehicle_id, type)",
        # faturas: números seguidos e únicos por emissor/série/ano; uma fatura válida por reserva, por mês de
        # mensalidade e por carregamento
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_invoices_number ON invoices(issuer_id, series, year, seq)",
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_invoices_booking_once ON invoices(booking_id) WHERE kind='aluguer' AND status <> 'anulada'",
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_invoices_period_once ON invoices(customer_id, period) WHERE kind='mensalidade' AND status <> 'anulada'",
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_invoices_topup_once ON invoices(topup_id) WHERE kind='carregamento'",
        "CREATE INDEX IF NOT EXISTS idx_invoices_customer ON invoices(customer_id)",
        "ALTER TABLE reviews DROP CONSTRAINT IF EXISTS reviews_status_check",
        "ALTER TABLE reviews ADD CONSTRAINT reviews_status_check CHECK (status IN ('publicada','removida'))",
        "ALTER TABLE vehicles DROP CONSTRAINT IF EXISTS vehicles_reservation_mode_check",
        "ALTER TABLE vehicles ADD CONSTRAINT vehicles_reservation_mode_check CHECK (reservation_mode IN ('instant','request'))",
        "ALTER TABLE bookings DROP CONSTRAINT IF EXISTS bookings_owner_decision_check",
        "ALTER TABLE bookings ADD CONSTRAINT bookings_owner_decision_check CHECK (owner_decision IS NULL OR owner_decision IN ('aguarda','aceite','recusado'))",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS google_sub TEXT",
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_users_google_sub ON users(google_sub) WHERE google_sub IS NOT NULL",
        "CREATE INDEX IF NOT EXISTS idx_ai_usage_owner ON ai_usage(owner_id, created_at)",
        "ALTER TABLE ai_usage ADD COLUMN IF NOT EXISTS error TEXT",               # tabela criada acima (EXTRA)
        "ALTER TABLE plans ADD COLUMN IF NOT EXISTS billing_model TEXT NOT NULL DEFAULT 'percentagem'",
        "ALTER TABLE plans ADD COLUMN IF NOT EXISTS audience TEXT NOT NULL DEFAULT 'todos'",
        "ALTER TABLE plans ADD COLUMN IF NOT EXISTS price_tiers TEXT",
        "CREATE INDEX IF NOT EXISTS idx_plan_changes_owner ON plan_changes(owner_id)",
    )))

    # Selo de identidade: só para quem já foi verificado por um Admin (decisão registada na auditoria ou
    # documento de identidade aprovado). A aprovação automática do registo NÃO conta.
    db.execute(
        "UPDATE users SET identity_verified_at = (SELECT MAX(a.created_at) FROM verification_audit_log a WHERE a.owner_id=users.id "
        "AND a.action='revisao_admin' AND a.new_status='verified') "
        "WHERE identity_verified_at IS NULL AND verification_status='verified' AND EXISTS (SELECT 1 FROM verification_audit_log a "
        "WHERE a.owner_id=users.id AND a.action='revisao_admin' AND a.new_status='verified')")
    db.execute(
        "UPDATE users SET identity_verified_at = (SELECT MAX(d.verified_at) FROM documents d WHERE d.owner_id=users.id "
        "AND d.vehicle_id IS NULL AND d.status='verified' AND d.document_type IN ('bi','registo_empresa','nuit_comprovativo')) "
        "WHERE identity_verified_at IS NULL AND verification_status='verified' AND EXISTS (SELECT 1 FROM documents d "
        "WHERE d.owner_id=users.id AND d.vehicle_id IS NULL AND d.status='verified' "
        "AND d.document_type IN ('bi','registo_empresa','nuit_comprovativo'))")

    first_owner = db.execute("SELECT id FROM users WHERE role='operador' ORDER BY id LIMIT 1").fetchone()
    if first_owner:
        db.execute("UPDATE vehicles SET owner_id=? WHERE owner_id IS NULL", (first_owner["id"],))

    existing_rules = {row["document_type"]: row for row in db.execute("SELECT * FROM document_rules").fetchall()}
    for doc_type, country, min_len, max_len, pattern, chars, req_exp, active in DEFAULT_DOCUMENT_RULES:
        if doc_type not in existing_rules:
            db.execute(
                "INSERT INTO document_rules (document_type,country,min_length,max_length,pattern,"
                "allowed_characters,requires_expiry,active) VALUES (?,?,?,?,?,?,?,?)",
                (doc_type, country, min_len, max_len, pattern, chars, req_exp, active),
            )
        elif existing_rules[doc_type]["pattern"] is None and pattern:
            # regras antigas sem formato (só comprimento) passam a ter o formato oficial;
            # regras que o Admin já ajustou (com pattern) não são tocadas.
            db.execute("UPDATE document_rules SET min_length=?, max_length=?, pattern=? WHERE id=?",
                       (min_len, max_len, pattern, existing_rules[doc_type]["id"]))

    existing_plans = {row["code"] for row in db.execute("SELECT code FROM plans").fetchall()}
    hybrid_done = db.execute("SELECT 1 FROM app_meta WHERE key='plans_hybrid_model'").fetchone()
    for (code, name, desc, rate, feats, ai_d, ai_m, vlimit, order, model_, audience, tiers) in plan_svc.DEFAULT_PLANS:
        tiers_json = json.dumps(tiers) if tiers else None
        if code not in existing_plans:
            db.execute("INSERT INTO plans (code,name,description,commission_rate,features,ai_daily_limit,ai_monthly_limit,"
                       "vehicle_limit,sort_order,billing_model,audience,price_tiers) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                       (code, name, desc, rate, json.dumps(feats), ai_d, ai_m, vlimit, order, model_, audience, tiers_json))
        elif not hybrid_done:
            # modelo híbrido (particulares: percentagem; empresas: mensalidade por frota + percentagem pequena).
            # Só muda textos que o Admin não alterou; a comissão só se ainda estiver vazia.
            db.execute("UPDATE plans SET billing_model=?, audience=?, price_tiers=COALESCE(price_tiers, ?), "
                       "commission_rate=COALESCE(commission_rate, ?) WHERE code=?", (model_, audience, tiers_json, rate, code))
            for old in plan_svc.OLD_DESCRIPTIONS.get(code, ()):
                db.execute("UPDATE plans SET description=? WHERE code=? AND description=?", (desc, code, old))
            if code in plan_svc.OLD_NAMES:
                db.execute("UPDATE plans SET name=? WHERE code=? AND name=?", (name, code, plan_svc.OLD_NAMES[code]))
    if not hybrid_done:
        db.execute("INSERT INTO app_meta (key, value) VALUES ('plans_hybrid_model', '1') RETURNING key AS id")

    db.commit()
    db.close()


def _schema_version():
    """Impressão digital do esquema + migrações: muda sozinha quando o código da base muda."""
    import inspect
    src = SCHEMA_POSTGRES + EXTRA_TABLES_SQL_POSTGRES + inspect.getsource(migrate_db_postgres) + repr(DEFAULT_DOCUMENT_RULES)
    return hashlib.sha256(src.encode("utf-8")).hexdigest()[:16]


def init_db():
    if IS_POSTGRES:
        version = _schema_version()
        db = _raw_connect()
        try:
            row = db.execute("SELECT value FROM app_meta WHERE key='schema_version'").fetchone()
            if row and row["value"] == version:
                db.close()
                return  # base já atualizada — arranque rápido (1 consulta em vez de ~100)
        except Exception:  # noqa: BLE001 — tabela app_meta ainda não existe
            db.rollback()
        db.executescript(SCHEMA_POSTGRES + ";\nCREATE TABLE IF NOT EXISTS app_meta (key TEXT PRIMARY KEY, value TEXT)")
        db.close()
        # ao contrário do SQLite, uma base PostgreSQL/Supabase já existente não ganha
        # colunas/tabelas novas só com "CREATE TABLE IF NOT EXISTS" — por isso corremos
        # a migração equivalente sempre que o esquema muda.
        migrate_db_postgres()
        db = _raw_connect()
        db.executescript(f"INSERT INTO app_meta (key, value) VALUES ('schema_version', '{version}') "
                         "ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value")
        db.close()
        return
    db = sqlite3.connect(DB_PATH)
    db.executescript(SCHEMA)
    db.commit()
    db.close()
    migrate_db()


def _demo_photo_svg(label, color):
    """Gera uma 'foto' de marcador de posição (SVG local, sem depender de internet) para
    os veículos de demonstração — marcada visivelmente como DEMO, nunca escondida como se
    fosse uma foto real."""
    bg = {"branco": "#e5e7eb", "preto": "#374151", "cinzento": "#9ca3af", "prata": "#d1d5db",
          "azul": "#93c5fd", "vermelho": "#fca5a5", "verde": "#86efac", "amarelo": "#fde68a",
          "castanho": "#c4a484", "bege": "#e8dcc8", "laranja": "#fdba74", "roxo": "#d8b4fe"}.get(
        (color or "").lower(), "#cbd5e1")
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="640" height="400">'
           f'<rect width="640" height="400" fill="{bg}"/>'
           f'<text x="320" y="190" font-family="sans-serif" font-size="28" font-weight="bold" '
           f'text-anchor="middle" fill="#1f2937">{label}</text>'
           f'<text x="320" y="230" font-family="sans-serif" font-size="15" '
           f'text-anchor="middle" fill="#4b5563">Foto de demonstração — sem foto real ainda</text>'
           f'</svg>')
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode("utf-8")).decode("ascii")


def seed_data():
    if not SEED_DEMO_DATA:
        return  # produção: sem contas/veículos de demonstração
    db = _raw_connect()
    cur = db.execute("SELECT COUNT(*) AS c FROM users")
    if cur.fetchone()["c"] > 0:
        db.close()
        return  # já semeado

    def add_user(name, email, pwd, role, phone=None, license_number=None, city=None,
                 owner_type=None, verification_status=None):
        cur = db.execute(
            "INSERT INTO users (name,email,password_hash,role,phone,license_number,city,owner_type,verification_status) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (name, email, generate_password_hash(pwd), role, phone, license_number, city,
             owner_type, verification_status or "pending"),
        )
        return cur.lastrowid

    add_user("Admin RideMatch", "admin@ridematch.co.mz", "admin123", "admin", "+258 84 000 0001", None, "Maputo")
    owner_id = add_user("Operador Central", "operador@ridematch.co.mz", "operador123", "operador",
                         "+258 84 000 0002", None, "Maputo", owner_type="individual", verification_status="verified")
    add_user("Amélia Cliente", "cliente@ridematch.co.mz", "cliente123", "cliente", "+258 84 000 0003", "MZ-CD-19283", "Maputo")
    # dados de demonstração: o Dono de exemplo aparece como já verificado por um Admin
    db.execute("UPDATE users SET identity_verified_at=? WHERE id=?",
               (datetime.datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"), owner_id))

    vehicles = [
        # name, cat, plate, price, loc, lat, lng, seats, doors, transmission, fuel_type, ac, year, description,
        # marca, provincia, color, cilindrada, body_type, with_driver, tier, traction, driver_fee_per_day
        ("Corolla", "sedan", "AAB-101-MP", 3500, "Maputo", -25.9692, 32.5732,
         5, 4, "manual", "gasolina", 1, 2022, "Sedan económico, ideal para o dia a dia na cidade. Baixo consumo e fácil de estacionar.",
         "Toyota", "Maputo Cidade", "Branco", "1.6L", "sedan", 0, "economico", "2wd", None),
        ("Hilux", "pickup", "AAB-202-MP", 6500, "Xai-Xai", -25.0519, 33.6442,
         5, 4, "manual", "diesel", 1, 2023, "Pickup robusta 4x4, preparada para estradas difíceis e transporte de carga.",
         "Toyota", "Gaza", "Prata", "2.4L", "pickup", 1, "conforto", "4x4", 1200),
        ("Tucson", "suv", "AAB-303-MP", 5500, "Inhambane", -23.8650, 35.3833,
         5, 5, "automatica", "gasolina", 1, 2023, "SUV espaçoso e confortável, ótimo para viagens em família pela costa.",
         "Hyundai", "Inhambane", "Cinzento", "2.0L", "suv", 0, "conforto", "4x4", None),
        ("Civic", "sedan", "AAB-404-MP", 3800, "Maputo", -25.9700, 32.5850,
         5, 4, "automatica", "gasolina", 1, 2021, "Sedan ágil com boa relação consumo/desempenho, transmissão automática.",
         "Honda", "Maputo Cidade", "Preto", "1.8L", "sedan", 0, "economico", "2wd", None),
        ("RAV4", "suv", "AAB-505-MP", 6000, "Beira", -19.8437, 34.8389,
         5, 5, "automatica", "hibrido", 1, 2024, "SUV híbrido, eficiente e silencioso, com bom espaço para bagagem.",
         "Toyota", "Sofala", "Azul", "2.5L", "suv", 0, "conforto", "4x4", None),
        ("Pajero", "suv", "AAB-606-MP", 7500, "Beira", -19.8300, 34.8500,
         7, 5, "automatica", "diesel", 1, 2022, "SUV de luxo com 7 lugares, tração 4x4 e acabamento premium.",
         "Mitsubishi", "Sofala", "Preto", "3.2L", "suv", 1, "luxo", "4x4", 1800),
        ("Hiace", "minibus", "AAB-707-MP", 6000, "Maputo", -25.9650, 32.5800,
         15, 4, "manual", "diesel", 1, 2021, "Minibus de 15 lugares, ideal para grupos, funcionários e excursões.",
         "Toyota", "Maputo Cidade", "Branco", "2.5L", "minibus", 1, "conforto", "2wd", 1500),
    ]
    for (name, cat, plate, price, loc, lat, lng, seats, doors, trans, fuel, ac, year, desc,
         marca, provincia, color, cilindrada, body_type, with_driver, tier, traction, driver_fee) in vehicles:
        now_str = datetime.datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
        cur = db.execute(
            """INSERT INTO vehicles (owner_id,name,category,plate,price_per_day,location,lat,lng,last_location_update,
                                      seats,doors,transmission,fuel_type,air_conditioning,year,description,
                                      marca,provincia,color,cilindrada,body_type,with_driver,tier,traction,driver_fee_per_day,
                                      approval_status,approved_by,approved_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (owner_id, name, cat, plate, price, loc, lat, lng, now_str, seats, doors, trans, fuel, ac, year, desc,
             marca, provincia, color, cilindrada, body_type, with_driver, tier, traction, driver_fee,
             "approved", owner_id, now_str),
        )
        # Foto de demonstração (marcada como tal, gerada localmente, sem depender de
        # internet): sem isto, nenhum destes veículos apareceria na pesquisa do cliente,
        # já que um veículo sem foto real fica invisível ao público (regra pedida
        # anteriormente). Um veículo criado por um Dono a sério continua a exigir upload
        # de uma foto verdadeira — isto é só para a base de demonstração arrancar visível.
        db.execute(
            "INSERT INTO vehicle_photos (vehicle_id, url) VALUES (?,?)",
            (cur.lastrowid, _demo_photo_svg(f"{marca} {name}", color)),
        )

    # bagagem/carga indicadas pelo "Dono" de demonstração (para experimentar o SmartMatch)
    for plate, bags, cargo in (("AAB-101-MP", 2, None), ("AAB-202-MP", 3, 1000), ("AAB-303-MP", 3, None),
                               ("AAB-404-MP", 2, None), ("AAB-505-MP", 3, None), ("AAB-606-MP", 4, None),
                               ("AAB-707-MP", 12, None)):
        db.execute("UPDATE vehicles SET luggage_capacity=?, cargo_capacity_kg=? WHERE plate=?", (bags, cargo, plate))
    db.commit()

    # reserva de exemplo
    cliente = db.execute("SELECT id FROM users WHERE email='cliente@ridematch.co.mz'").fetchone()
    hilux = db.execute("SELECT id FROM vehicles WHERE plate='AAB-202-MP'").fetchone()
    db.execute(
        """INSERT INTO bookings (user_id,vehicle_id,start_date,end_date,total_price,status,pickup_location)
           VALUES (?,?,?,?,?,?,?)""",
        (cliente["id"], hilux["id"], "2026-06-15", "2026-06-20", 32500, "confirmada", "Xai-Xai"),
    )
    db.execute(
        "UPDATE vehicles SET status='alugado' WHERE id=?", (hilux["id"],)
    )
    db.commit()
    db.close()


# ---------------------------------------------------------------------------
# Auth helpers
# ---------------------------------------------------------------------------

def log_action(user_id, action, detail=""):
    db = get_db()
    db.execute(
        "INSERT INTO security_logs (user_id, action, detail, ip) VALUES (?,?,?,?)",
        (user_id, action, detail, request.remote_addr),
    )
    db.commit()


def notify(user_id, title, message, ntype="info"):
    db = get_db()
    db.execute(
        "INSERT INTO notifications (user_id, title, message, type) VALUES (?,?,?,?)",
        (user_id, title, message, ntype),
    )
    db.commit()


def notify_role(role, title, message, ntype="info"):
    db = get_db()
    users = db.execute("SELECT id FROM users WHERE role=?", (role,)).fetchall()
    for u in users:
        notify(u["id"], title, message, ntype)


def send_email(to_email, subject, body):
    """Envia um email real se houver SMTP configurado (variáveis de ambiente);
    caso contrário, regista a mensagem (modo simulado) para fins de demonstração."""
    status, error = "simulado", None
    if EMAIL_ENABLED:
        try:
            msg = MIMEText(body)
            msg["Subject"] = subject
            msg["From"] = SMTP_FROM
            msg["To"] = to_email
            with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=10) as server:
                server.starttls()
                server.login(SMTP_USER, SMTP_PASSWORD)
                server.sendmail(SMTP_FROM, [to_email], msg.as_string())
            status = "enviado"
        except Exception as e:  # noqa: BLE001 — queremos capturar qualquer falha de envio
            status, error = "falhado", str(e)
    else:
        print(f"[EMAIL SIMULADO] Para: {to_email} | Assunto: {subject}\n{body}\n", flush=True)
    db = get_db()
    db.execute(
        "INSERT INTO email_log (to_email, subject, body, status, error) VALUES (?,?,?,?,?)",
        (to_email, subject, body, status, error),
    )
    db.commit()
    return status


def make_payment_reference(method):
    """Referência única (só letras/números — alguns gateways não aceitam hífens)."""
    prefix = {"mpesa": "MP", "emola": "EM", "cartao": "CC"}.get(method, "PG")
    return f"RM{prefix}{uuid.uuid4().hex[:10].upper()}"


def paysuite_create_payment(amount, reference, description, method=None):
    """Cria um pedido de pagamento real na PaySuite e devolve (checkout_url, external_id, erro).
    O cliente escolhe M-Pesa/e-Mola/cartão na página de checkout da PaySuite."""
    body = json.dumps({
        "amount": f"{float(amount):.2f}",
        "reference": reference,
        "description": description[:120],
        "return_url": f"{PUBLIC_BASE_URL}/?pagamento={reference}",
        "callback_url": f"{PUBLIC_BASE_URL}/api/webhooks/paysuite",
    }).encode("utf-8")
    req = urllib.request.Request(
        PAYSUITE_API_URL, data=body, method="POST",
        headers={"Authorization": f"Bearer {PAYSUITE_TOKEN}", "Content-Type": "application/json",
                 "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return data.get("checkout_url") or data.get("data", {}).get("checkout_url"), \
                   data.get("id") or data.get("data", {}).get("id"), None
    except urllib.error.HTTPError as e:
        return None, None, f"PaySuite HTTP {e.code}: {e.read().decode('utf-8', 'ignore')[:300]}"
    except Exception as e:  # noqa: BLE001
        return None, None, str(e)


def verify_paysuite_signature(raw_body, signature_header):
    if not PAYSUITE_WEBHOOK_SECRET or not signature_header:
        return False
    expected = hmac.new(PAYSUITE_WEBHOOK_SECRET.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature_header)


def make_token(user):
    payload = {
        "sub": str(user["id"]),
        "role": user["role"],
        "name": user["name"],
        "exp": datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=TOKEN_EXP_HOURS),
    }
    return jwt.encode(payload, SECRET_KEY, algorithm="HS256")


def current_user():
    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Bearer "):
        return None
    token = auth.split(" ", 1)[1]
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=["HS256"])
        uid = int(payload["sub"])
    except (jwt.PyJWTError, KeyError, ValueError):
        return None
    db = get_db()
    return db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()


def require_roles(*roles):
    def decorator(fn):
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            user = current_user()
            if user is None:
                return jsonify({"error": "Não autenticado."}), 401
            if roles and user["role"] not in roles:
                log_action(user["id"], "acesso_negado", f"tentou aceder a {request.path}")
                return jsonify({"error": "Sem permissão para esta ação."}), 403
            if user["status"] != "ativo":
                return jsonify({"error": "Conta suspensa."}), 403
            g.current_user = user
            if user["role"] == "operador":
                # Equipas: a função de cada funcionário limita o que pode fazer (ver ENDPOINT_PERMISSIONS).
                ctx = team_context(user)
                if not ctx["active"]:
                    return jsonify({"error": "O seu acesso à equipa está suspenso. Fale com o responsável da empresa."}), 403
                perm = ENDPOINT_PERMISSIONS.get(fn.__name__)
                if perm and perm not in ctx["perms"]:
                    log_action(user["id"], "acesso_negado", f"função {ctx['role']} sem '{perm}' em {request.path}")
                    return jsonify({"error": "A sua função na equipa não permite esta ação."}), 403
            return fn(*args, **kwargs)
        wrapper._rm_roles = roles
        return wrapper
    return decorator


# Permissão necessária, por endpoint, para quem entra como "operador" (Dono ou funcionário).
# None = sem restrição de função (o próprio endpoint limita os dados). Um endpoint acessível a
# operadores que não esteja aqui faz a app recusar arrancar (ver _check_endpoint_permissions).
ENDPOINT_PERMISSIONS = {
    "update_me": None, "create_payment": None, "payment_status": None, "list_notifications": None,
    "mark_all_notifications_read": None, "list_coupons": "bookings.view",
    "create_vehicle": "vehicles.manage", "update_vehicle": "vehicles.manage",
    "upload_vehicle_photos": "vehicles.manage", "delete_vehicle_photo": "vehicles.manage",
    "update_vehicle_location": "location.share", "get_vehicle_location": "location.view",
    "list_bookings": "bookings.view", "booking_receipt": "bookings.view", "list_inspections": "bookings.view",
    "cancel_booking": "bookings.manage", "booking_decision": "bookings.manage", "update_deposit": "bookings.manage",
    "assign_driver": "bookings.manage",
    "update_booking_status": "trips", "create_inspection": "inspections",
    "list_reviews": "reviews", "list_fines": "fines", "create_fine": "fines", "update_fine_status": "fines",
    "list_payments": "bookings.manage",   # valores pagos: não é para o motorista
    "list_messages": "messages", "send_message": "messages", "list_conversations": "messages",
    "create_maintenance": "maintenance", "list_vehicle_maintenance": "maintenance", "upcoming_maintenance": "maintenance",
    "list_maintenance_plans": "maintenance", "save_maintenance_plan": "maintenance", "stop_maintenance_plan": "maintenance",
    "list_vehicle_damages": "vehicles.view", "create_vehicle_damage": "damages", "update_damage": "damages",
    "owner_settings": "settings", "create_branch": "settings", "update_branch": "settings", "upload_logo": "settings",
    "delete_logo": "settings", "save_message_template": "settings", "owner_message_templates": "bookings.view",
    "team_activity": "members", "set_vehicle_branch": "vehicles.manage", "list_branches": "vehicles.view",
    "vehicle_file": "vehicles.view",
    "owner_clients": "bookings.view", "owner_client_file": "bookings.view", "owner_client_update": "bookings.manage",
    "owner_client_note": "bookings.view", "owner_client_note_delete": "bookings.view",
    "list_business_clients": "bookings.view", "business_client_file": "bookings.view",
    "create_business_client": "bookings.manage", "update_business_client": "bookings.manage",
    "owner_tariffs": "vehicles.view", "create_season": "vehicles.manage", "update_season": "vehicles.manage",
    "create_extra": "vehicles.manage", "update_extra": "vehicles.manage", "save_rental_policy": "vehicles.manage",
    "list_vehicle_blocks": "vehicles.view", "create_vehicle_block": "vehicles.manage",
    "delete_vehicle_block": "vehicles.manage",
    "list_expenses": "finance.reports", "create_expense": "finance.reports", "delete_expense": "finance.reports",
    "owner_profitability": "finance.reports", "owner_finance": "finance.reports", "report_channels_csv": "finance.reports",
    "booking_no_show_preview": "bookings.manage", "settle_booking_charge": "bookings.manage", "settle_fine": "fines", "report_bookings_csv": "finance.reports",
    "report_profitability_csv": "finance.reports",
    "owner_dashboard": "dashboard", "admin_stats": "dashboard", "occupancy_calendar": "calendar",
    "owner_profile_get": "company_profile", "owner_profile_update": "company_profile",
    "upload_owner_document": "company_profile", "list_own_documents": "company_profile",
    "get_document_file": "company_profile",
    "owner_balance": "finance.wallet", "owner_ledger": "finance.wallet", "request_payout": "finance.wallet",
    "list_payouts": "finance.wallet",
    "list_team_members": "members", "create_team_member": "members", "update_team_member": "members",
    "list_team_drivers": "bookings.manage",
    # Fase 3 (Trust)
    "upload_vehicle_document": "vehicles.manage", "list_vehicle_documents": "vehicles.manage",
    "get_vehicle_document_file": "vehicles.manage", "reply_review": "reviews",
    "create_customer_review": "bookings.manage", "get_customer_reputation": "bookings.view",
    "create_appeal": None, "list_appeals": None,   # o próprio endpoint verifica quem pode contestar o quê
    "booking_contract": "bookings.view", "vehicle_publish_status": "vehicles.view",
    "owner_alerts": "dashboard", "owner_plan_get": "dashboard", "owner_plan_set": None, "owner_ai_insights": "finance.reports",
    "owner_ai_ask": "finance.reports", "owner_today": "dashboard", "owner_customers": "bookings.manage",
    "owner_create_booking": "bookings.manage", "change_booking_vehicle": "bookings.manage",
    "change_booking_period": "bookings.manage", "booking_no_show": "bookings.manage", "booking_events_list": "bookings.view", "get_rental_rules": "bookings.view",
    "set_rental_rules": "bookings.manage", "booking_checkout": "bookings.manage", "booking_checkin_preview": "bookings.manage",
    "booking_checkin": "bookings.manage", "customer_damages": "bookings.view", "owner_credit": "dashboard",
    "owner_credit_topup": None, "booking_document_pdf": "bookings.view",
    "vehicle_inspection_history": "vehicles.view", "listing_help_endpoint": "vehicles.manage",
    "vehicle_import_template": "vehicles.manage", "vehicle_import": "vehicles.manage", "report_profitability_pdf": "finance.reports", "report_bookings_pdf": "finance.reports",
    # Fase 5 (GPS)
    "list_gps_devices": "location.view", "gps_device_diagnostics": "location.view", "create_gps_device": "vehicles.manage", "update_gps_device": "vehicles.manage",
    "gps_fleet": "location.view", "vehicle_track": "location.view", "list_geofences": "location.view",
    "create_geofence": "vehicles.manage", "delete_geofence": "vehicles.manage", "list_gps_alerts": "location.view",
    # Fase C (faturas)
    "owner_billing_get": "invoices", "owner_billing_set": None, "owner_invoices": "invoices",
    "booking_invoice_draft": "invoices", "booking_invoice_create": "invoices", "invoice_mark_paid": None,
    "invoice_cancel": None, "invoice_pdf": None, "owner_ridematch_invoices": "invoices", "invoice_declare_payment": None,
}


def _check_endpoint_permissions():
    missing = [name for name, f in app.view_functions.items()
               if "operador" in getattr(f, "_rm_roles", ()) and f.__name__ not in ENDPOINT_PERMISSIONS]
    if missing:
        raise RuntimeError(f"Endpoints de operador sem permissão definida em ENDPOINT_PERMISSIONS: {missing}")


def row_to_dict(row):
    return {k: row[k] for k in row.keys()} if row else None


# ---------------------------------------------------------------------------
# Validação de documentos (secção 7/12 do spec) — regras centralizadas em
# document_rules, não espalhadas pelo código. Isto é validação de FORMATO,
# não de autenticidade (isso pertence à Fase F: KYC/verificação no Admin).
# ---------------------------------------------------------------------------

DOC_LABELS = {
    "nuit": "NUIT",
    "bi": "número de BI",
    "carta_conducao": "número da carta de condução",
    "matricula": "matrícula",
}


def validate_document_format(document_type, value):
    """Devolve (True, None) se o valor for válido ou estiver vazio (campo opcional).
    Devolve (False, mensagem) se violar as regras de formato guardadas em document_rules."""
    if not value:
        return True, None
    db = get_db()
    rule = db.execute(
        "SELECT * FROM document_rules WHERE document_type=? AND active=1", (document_type,)
    ).fetchone()
    if not rule:
        return True, None
    value = normalize_document(document_type, value)
    label = DOC_LABELS.get(document_type, document_type)
    example = DOC_EXAMPLES.get(document_type, "")
    if rule["min_length"] and len(value) < rule["min_length"]:
        return False, f"O {label} deve ter pelo menos {rule['min_length']} caracteres.{example}"
    if rule["max_length"] and len(value) > rule["max_length"]:
        return False, f"O {label} deve ter no máximo {rule['max_length']} caracteres.{example}"
    try:
        if rule["pattern"] and not re.fullmatch(rule["pattern"], value):
            return False, f"Formato de {label} inválido.{example}"
    except re.error:
        log.error("Regra de documento inválida para %s: %r", document_type, rule["pattern"])
    return True, None


DOC_EXAMPLES = {
    "nuit": " Deve ter 9 dígitos, ex: 123456789.",
    "bi": " Deve ter 12 dígitos e 1 letra, ex: 110100123456B.",
    "carta_conducao": " Use só letras e números como aparecem na carta (6 a 15 caracteres).",
    "matricula": " Use o formato AAA-000-XX, ex: AAB-101-MP.",
}


def normalize_document(document_type, value):
    """Põe documentos num formato único (maiúsculas, sem espaços; matrícula com hífens)."""
    if value is None:
        return None
    v = str(value).strip().upper()
    if document_type in ("nuit", "bi", "carta_conducao"):
        v = re.sub(r"[\s.]", "", v)
    if document_type == "matricula":
        compact = re.sub(r"[^A-Z0-9]", "", v)
        m = re.fullmatch(r"([A-Z]{3})(\d{3})([A-Z]{2})", compact) or re.fullmatch(r"([A-Z]{1,3})(\d{2})(\d{2})", compact)
        v = "-".join(m.groups()) if m else v
    return v


# ---------------------------------------------------------------------------
# Validação rigorosa dos campos (o servidor é a última palavra — o frontend repete
# as mesmas regras só para avisar mais cedo).
# ---------------------------------------------------------------------------
PROVINCIAS = ("Maputo Cidade", "Maputo Província", "Gaza", "Inhambane", "Sofala", "Manica", "Tete",
              "Zambézia", "Nampula", "Cabo Delgado", "Niassa")
CAR_BRANDS = ("Toyota", "Honda", "Hyundai", "Nissan", "Mitsubishi", "Mazda", "Ford", "Volkswagen", "Kia", "BMW",
              "Mercedes-Benz", "Suzuki", "Isuzu", "Land Rover", "Chevrolet", "Renault", "Peugeot", "Fiat", "Jeep", "Audi")
_LETTERS = "A-Za-zÀ-ÖØ-öø-ÿ"
_NAME_RE = re.compile(rf"[{_LETTERS}][{_LETTERS}'’.-]*(\s+[{_LETTERS}][{_LETTERS}'’.-]*)+")
_PLACE_RE = re.compile(rf"[{_LETTERS}0-9][{_LETTERS}0-9 '’.,/-]*")


class ValidationError(Exception):
    def __init__(self, message, field=None):
        super().__init__(message)
        self.message, self.field = message, field


@app.errorhandler(ValidationError)
def _validation_error(e):
    return jsonify({"error": e.message, "field": e.field}), 400


@app.errorhandler(tariffs.TariffError)
def _tariff_error(e):
    return jsonify({"error": str(e), "field": e.field}), 400


@app.errorhandler(cset.SettingsError)
def _settings_error(e):
    return jsonify({"error": str(e), "field": e.field}), 400


@app.errorhandler(fin.FinanceError)
def _finance_error(e):
    return jsonify({"error": str(e), "field": e.field}), 400


def clean_text(value, max_len=200):
    return re.sub(r"\s+", " ", str(value or "")).strip()[:max_len]


def v_person_name(value, field="name", label="o nome completo"):
    v = clean_text(value, 120)
    if not v:
        raise ValidationError(f"Indique {label}.", field)
    if not _NAME_RE.fullmatch(v) or len(v) < 5:
        raise ValidationError(f"Escreva {label} (nome e apelido, só letras), ex: Ana Machava.", field)
    if any(len(w.strip(".")) < 2 for w in v.split()[:1] + v.split()[-1:]):
        raise ValidationError(f"Escreva {label} por extenso (nome e apelido), sem abreviaturas.", field)
    particles = {"de", "da", "do", "das", "dos", "e"}
    return " ".join(w if (w.lower() in particles and i) else w[:1].upper() + w[1:] for i, w in enumerate(v.split()))


def v_email(value, field="email"):
    v = (value or "").strip().lower()
    if len(v) > 254 or not re.fullmatch(r"[a-z0-9._%+-]+@[a-z0-9-]+(\.[a-z0-9-]+)*\.[a-z]{2,}", v):
        raise ValidationError("Indique um email válido, ex: nome@gmail.com.", field)
    return v


def v_password(value, field="password"):
    v = value or ""
    if len(v) < 8 or not re.search(r"[A-Za-z]", v) or not re.search(r"\d", v):
        raise ValidationError("A senha tem de ter pelo menos 8 caracteres, com letras e números.", field)
    if len(v) > 128:
        raise ValidationError("A senha é demasiado longa.", field)
    return v


def v_phone(value, field="phone", required=True):
    """Telefone com indicativo. Moçambique: +258 e 9 dígitos começados por 82–87."""
    raw = (value or "").strip()
    if not raw:
        if required:
            raise ValidationError("Indique o número de telefone.", field)
        return None
    m = re.fullmatch(r"\+(\d{1,4})\s*([\d\s-]+)", raw)
    if not m:
        raise ValidationError("Telefone inválido. Escolha o indicativo e escreva só números.", field)
    cc, num = m.group(1), re.sub(r"\D", "", m.group(2))
    if cc == "258":
        if not re.fullmatch(r"8[2-7]\d{7}", num):
            raise ValidationError("Número moçambicano inválido: deve ter 9 dígitos e começar por 82–87, ex: 84 123 4567.", field)
        return f"+258 {num[:2]} {num[2:5]} {num[5:]}"
    if not 6 <= len(num) <= 12:
        raise ValidationError("Número de telefone inválido.", field)
    return f"+{cc} {num}"


def v_place(value, field, label, required=True, min_len=2, max_len=120):
    v = clean_text(value, max_len)
    if not v:
        if required:
            raise ValidationError(f"Indique {label}.", field)
        return None
    if len(v) < min_len or not _PLACE_RE.fullmatch(v) or not re.search(rf"[{_LETTERS}]", v):
        raise ValidationError(f"{label[0].upper() + label[1:]} inválido(a): escreva por extenso, só letras e números.", field)
    return v


def v_province(value, field="province", required=True):
    v = clean_text(value, 40)
    if not v:
        if required:
            raise ValidationError("Escolha a província.", field)
        return None
    match = next((p for p in PROVINCIAS if p.lower() == v.lower()), None)
    if not match:
        raise ValidationError("Escolha uma província da lista.", field)
    return match


def v_document(doc_type, value, field, required=True):
    v = normalize_document(doc_type, value) if value else ""
    if not v:
        if required:
            raise ValidationError(f"Indique o {DOC_LABELS.get(doc_type, doc_type)}.", field)
        return None
    ok, err = validate_document_format(doc_type, v)
    if not ok:
        raise ValidationError(err, field)
    return v


def v_number(value, field, label, lo, hi, integer=False, required=True):
    if value in (None, ""):
        if required:
            raise ValidationError(f"Indique {label}.", field)
        return None
    try:
        n = float(str(value).replace(",", "."))
    except ValueError:
        raise ValidationError(f"{label[0].upper() + label[1:]}: escreva só números.", field)
    if integer and n != int(n):
        raise ValidationError(f"{label[0].upper() + label[1:]} tem de ser um número inteiro.", field)
    if not lo <= n <= hi:
        raise ValidationError(f"{label[0].upper() + label[1:]} tem de estar entre {lo:g} e {hi:g}.", field)
    return int(n) if integer else round(n, 2)


def v_cilindrada(value, fuel_type, field="cilindrada"):
    if fuel_type == "eletrico":
        return "Elétrico"
    raw = str(value or "").strip().lower().replace(",", ".").replace(" ", "")
    m = re.fullmatch(r"(\d{3,4})cc", raw) or re.fullmatch(r"(\d{3,4})", raw)
    if m:
        litres = int(m.group(1)) / 1000
    else:
        m = re.fullmatch(r"(\d{1,2}(\.\d)?)l?", raw)
        if not m:
            raise ValidationError("Cilindrada inválida. Escreva em litros, ex: 1.6 ou 2.4L.", field)
        litres = float(m.group(1))
    if not 0.6 <= litres <= 16:
        raise ValidationError("Cilindrada fora do normal (entre 0.6L e 16L).", field)
    return f"{litres:.1f}L"


def owner_verification_state(db, owner_id):
    """Devolve (verification_status, owner_type, company_verification_status|None) para um
    Dono. Usado para decidir se pode publicar veículos (secção 25 do spec) e pelo ecrã de
    KYC do Admin (Fase F)."""
    owner = db.execute("SELECT owner_type, verification_status FROM users WHERE id=?", (owner_id,)).fetchone()
    if not owner:
        return None, None, None
    company_status = None
    if owner["owner_type"] == "company":
        company = db.execute("SELECT verification_status FROM companies WHERE owner_id=?", (owner_id,)).fetchone()
        company_status = company["verification_status"] if company else None
    return owner["verification_status"], owner["owner_type"], company_status


# ---------------------------------------------------------------------------
# RideMatch Business — equipas e permissões
# Um "Dono" (operador) é dono da sua frota. Uma empresa pode ter funcionários (business_members),
# que também entram como "operador" mas trabalham na frota do Dono da empresa, só com as
# permissões da sua função. TODA a decisão "que frota e que ações" passa por team_context().
# ---------------------------------------------------------------------------
ALL_TEAM_PERMS = frozenset({
    "dashboard", "vehicles.view", "vehicles.manage", "bookings.view", "bookings.manage", "trips", "inspections",
    "calendar", "maintenance", "finance.reports", "finance.wallet", "messages", "reviews", "fines",
    "location.view", "location.share", "members", "company_profile", "invoices", "settings", "damages"})
ROLE_PERMISSIONS = {
    "admin_empresa": ALL_TEAM_PERMS - {"company_profile"},
    "gestor_frota": frozenset({"dashboard", "vehicles.view", "vehicles.manage", "bookings.view", "bookings.manage",
                               "trips", "inspections", "calendar", "maintenance", "finance.reports", "messages",
                               "reviews", "fines", "location.view", "location.share", "invoices", "damages"}),
    "operador_reservas": frozenset({"dashboard", "vehicles.view", "bookings.view", "bookings.manage", "trips",
                                    "inspections", "calendar", "messages", "reviews", "fines", "location.view", "invoices"}),
    "motorista": frozenset({"bookings.view", "trips", "inspections", "messages", "location.view", "location.share"}),
    # Fase H: oficina — vê a frota e trata de manutenção e danos; sem reservas, clientes nem dinheiro
    "mecanico": frozenset({"vehicles.view", "maintenance", "damages", "calendar"}),
}
TEAM_ROLE_LABELS = {"dono": "Dono", "admin_empresa": "Administrador da empresa", "gestor_frota": "Gestor de frota",
                    "operador_reservas": "Operador de reservas", "motorista": "Motorista", "mecanico": "Mecânico"}


def team_context(user=None):
    """Para um operador devolve {owner_id, role, perms, member, active}: a frota em que trabalha e o
    que pode fazer. Dono → a sua própria frota, todas as permissões. Funcionário → a frota do Dono da
    empresa, com as permissões da função. Para clientes/Admin devolve None."""
    user = user if user is not None else g.get("current_user")
    if user is None or user["role"] != "operador":
        return None
    cache = g.setdefault("_team_ctx", {})
    if user["id"] in cache:
        return cache[user["id"]]
    m = get_db().execute(
        "SELECT bm.id, bm.owner_id, bm.role, bm.status, o.status AS owner_status FROM business_members bm "
        "JOIN users o ON o.id=bm.owner_id WHERE bm.user_id=?", (user["id"],)).fetchone()
    if m:
        ctx = {"owner_id": m["owner_id"], "role": m["role"], "perms": ROLE_PERMISSIONS[m["role"]], "member": True,
               "member_id": m["id"], "active": m["status"] == "ativo" and m["owner_status"] == "ativo"}
    else:
        ctx = {"owner_id": user["id"], "role": "dono", "perms": ALL_TEAM_PERMS, "member": False, "member_id": None,
               "active": True}
    cache[user["id"]] = ctx
    return ctx


def fleet_owner_id(user=None):
    """Id do Dono cuja frota o utilizador gere (o próprio, ou o Dono da empresa onde trabalha)."""
    ctx = team_context(user)
    return ctx["owner_id"] if ctx else None


def has_perm(perm, user=None):
    user = user if user is not None else g.get("current_user")
    if user is None:
        return False
    if user["role"] == "admin":
        return True
    ctx = team_context(user)
    return bool(ctx and ctx["active"] and perm in ctx["perms"])


def is_team_driver(user=None):
    ctx = team_context(user)
    return bool(ctx and ctx["role"] == "motorista")


def owns_vehicle(vehicle, user):
    """True se o utilizador pode gerir este veículo: é Admin, ou o veículo pertence à frota em que
    trabalha (a sua, ou a da empresa). Impede que um Dono/empresa veja ou altere dados de OUTRO."""
    if user["role"] == "admin":
        return True
    return user["role"] == "operador" and vehicle["owner_id"] == fleet_owner_id(user)


def owner_is_verified(db, owner_id):
    user_status, owner_type, company_status = owner_verification_state(db, owner_id)
    if user_status != "verified":
        return False
    if owner_type == "company" and company_status != "verified":
        return False
    return True


# ---------------------------------------------------------------------------
# Auth endpoints
# ---------------------------------------------------------------------------

def validate_owner_details(data, owner_type):
    """Dados obrigatórios de um Dono (registo e Perfil/Cadastro) — iguais nos dois sítios."""
    company_in = data.get("company") or {}
    out = {"nuit": None, "bi_number": None, "license_number": None, "province": None, "address": None, "company": {}}
    if owner_type == "individual":
        out["bi_number"] = v_document("bi", data.get("bi_number"), "bi_number")
        out["license_number"] = v_document("carta_conducao", data.get("license_number"), "owner_license")
        out["nuit"] = v_document("nuit", data.get("nuit"), "nuit", required=False)
        out["province"] = v_province(data.get("province"), "province")
        out["address"] = v_place(data.get("address"), "address", "a morada", required=False, min_len=5, max_len=200)
    else:
        legal = clean_text(company_in.get("legal_name"), 150)
        if len(legal) < 3 or not re.search(rf"[{_LETTERS}]{{2}}", legal):
            raise ValidationError("Indique o nome legal da empresa, como está no registo (ex: Frotas Maputo, Lda).", "company_legal_name")
        reg = clean_text(company_in.get("registration_number"), 30) or None
        if reg and not re.fullmatch(r"[A-Za-z0-9/ .-]{3,30}", reg):
            raise ValidationError("Nº de registo/licença inválido.", "company_registration_number")
        out["province"] = v_province(company_in.get("province") or data.get("province"), "company_province")
        out["company"] = {
            "legal_name": legal,
            "trade_name": clean_text(company_in.get("trade_name"), 150) or None,
            "nuit": v_document("nuit", company_in.get("nuit"), "company_nuit"),
            "registration_number": reg,
            "representative_name": v_person_name(company_in.get("representative_name"), "company_representative_name",
                                                 "o nome do representante legal"),
            "representative_contact": v_phone(company_in.get("representative_contact"), "company_representative_contact"),
            "province": out["province"],
            "city": v_place(company_in.get("city"), "company_city", "a cidade", required=False),
            "address": v_place(company_in.get("address"), "company_address", "a morada", required=False, min_len=5, max_len=200),
        }
    return out


@app.post("/api/auth/register")
def register():
    data = request.get_json(force=True)
    if data.get("role") == "admin" and not _is_admin_entry():
        return jsonify({"error": "Operação não permitida."}), 403   # contas de Admin só pelo endereço secreto
    role = data.get("role") or "cliente"
    if role not in ("cliente", "operador", "admin"):
        return jsonify({"error": "Nível de acesso inválido."}), 400
    invite_code = data.get("invite_code", "")
    if role == "admin" and not hmac.compare_digest(str(invite_code), ADMIN_INVITE_CODE):
        return jsonify({"error": "Código de convite de administrador inválido."}), 403
    name = v_person_name(data.get("name"))
    email = v_email(data.get("email"))
    password = v_password(data.get("password"))
    phone = v_phone(data.get("phone"))
    city = v_place(data.get("city"), "city", "a cidade", required=(role == "operador"))
    # Cliente: a carta de condução só é obrigatória ao reservar "sem motorista".
    license_number = None if role == "operador" else \
        v_document("carta_conducao", data.get("license_number"), "license_number", required=False)
    owner_type, nuit, bi_number, province, address, company = None, None, None, None, None, {}
    if role == "operador":
        owner_type = data.get("owner_type") if data.get("owner_type") in ("individual", "company") else "individual"
        details = validate_owner_details(data, owner_type)
        nuit, bi_number, province, address = details["nuit"], details["bi_number"], details["province"], details["address"]
        license_number = details["license_number"]
        company = details["company"]

    db = get_db()
    exists = db.execute("SELECT id FROM users WHERE email=?", (email,)).fetchone()
    if exists:
        return jsonify({"error": "Já existe uma conta com este email."}), 409

    # Aprovação inteligente: se chegou até aqui, os dados obrigatórios (BI+carta para
    # particular; nome legal+NUIT+representante para empresa) já passaram todas as
    # validações de formato acima — por isso a conta fica logo "verified" em vez de
    # ficar às escuras à espera do Admin (que pode não estar online). Isto NÃO é
    # verificação de identidade (isso exigiria confirmar os documentos a sério) — é só
    # "os dados estão completos e no formato certo". O Admin continua a poder rever e
    # suspender/rejeitar a qualquer momento assim que entrar (fica tudo em auditoria).
    initial_verification_status = "verified" if role == "operador" else "pending"

    cur = db.execute(
        "INSERT INTO users (name,email,password_hash,role,phone,license_number,city,owner_type,nuit,bi_number,province,address,verification_status) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (name, email, generate_password_hash(password), role, phone, license_number, city,
         owner_type, nuit, bi_number, province, address, initial_verification_status),
    )
    db.commit()
    user = db.execute("SELECT * FROM users WHERE id=?", (cur.lastrowid,)).fetchone()

    if owner_type == "company":
        db.execute(
            "INSERT INTO companies (owner_id,legal_name,trade_name,nuit,registration_number,"
            "representative_name,representative_contact,province,city,address,verification_status) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (user["id"], company["legal_name"], company["trade_name"], company["nuit"],
             company["registration_number"], company["representative_name"], company["representative_contact"],
             company["province"], company["city"], company["address"], initial_verification_status),
        )
        db.commit()

    if role == "operador":
        db.execute(
            "INSERT INTO verification_audit_log (owner_id,actor_id,action,previous_status,new_status,reason) "
            "VALUES (?,?,?,?,?,?)",
            (user["id"], None, "aprovacao_automatica", None, initial_verification_status,
             "Dados completos e no formato exigido — aprovado automaticamente. "
             "Sujeito a revisão do Admin quando estiver disponível."),
        )
        db.commit()
        notify_role("admin", "Novo Dono aprovado automaticamente",
                    f"{name} registou-se como {'empresa' if owner_type=='company' else 'particular'} "
                    f"e foi aprovado automaticamente (dados completos). Reveja quando puder.")

    log_action(user["id"], "registo", f"nova conta ({role}{'/' + owner_type if owner_type else ''})")
    if role == "operador":
        send_email(email, "Bem-vindo à RideMatch!",
                   f"Olá {name},\n\nA sua conta de Dono foi criada e já está aprovada — pode começar já a "
                   f"adicionar veículos. A nossa equipa vai rever os seus dados em breve; se algo precisar "
                   f"de correção, entraremos em contacto.\n\n— Equipa RideMatch")
    else:
        send_email(email, "Bem-vindo à RideMatch!",
                   f"Olá {name},\n\nA sua conta ({role}) foi criada com sucesso na RideMatch.\n"
                   f"Já pode explorar os nossos veículos disponíveis e fazer a sua primeira reserva.\n\n— Equipa RideMatch")
    token = make_token(user)
    u = user_payload(user)
    return jsonify({"token": token, "user": u}), 201


@app.post("/api/auth/login")
def login():
    data = request.get_json(force=True)
    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""
    role = data.get("role")

    db = get_db()
    # Admin só entra pelo endereço secreto: pedidos de Admin vindos da página pública são
    # recusados com a MESMA mensagem de credenciais inválidas (não revela que a conta existe).
    _u = db.execute("SELECT id, role FROM users WHERE email=?", (email,)).fetchone()
    if (role == "admin" or (_u and _u["role"] == "admin")) and not _is_admin_entry():
        log_action(_u["id"] if _u else None, "login_falhado", f"email={email}")
        return jsonify({"error": "Credenciais inválidas."}), 401
    # Proteção contra força bruta (Fase J): bloqueia tentativas depois de várias falhas
    # seguidas para o mesmo email, em vez de aceitar tentativas ilimitadas.
    since = (datetime.datetime.utcnow() - datetime.timedelta(minutes=LOGIN_LOCKOUT_MINUTES)).strftime("%Y-%m-%d %H:%M:%S")
    recent_failures = db.execute(
        "SELECT COUNT(*) c FROM security_logs WHERE action='login_falhado' AND detail=? AND created_at >= ?",
        (f"email={email}", since),
    ).fetchone()["c"]
    if recent_failures >= LOGIN_MAX_ATTEMPTS:
        return jsonify({"error": f"Demasiadas tentativas falhadas para esta conta. "
                                  f"Tente novamente dentro de {LOGIN_LOCKOUT_MINUTES} minutos, "
                                  f"ou contacte o suporte."}), 429

    user = db.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
    if not user or not check_password_hash(user["password_hash"], password):
        log_action(user["id"] if user else None, "login_falhado", f"email={email}")
        remaining = LOGIN_MAX_ATTEMPTS - recent_failures - 1
        if 0 < remaining <= 2:
            return jsonify({"error": f"Credenciais inválidas. Restam {remaining} tentativa(s) "
                                      f"antes de a conta ficar temporariamente bloqueada."}), 401
        return jsonify({"error": "Credenciais inválidas."}), 401
    if role and user["role"] != role:
        return jsonify({"error": f"Esta conta não tem o nível de acesso '{role}'."}), 403
    if user["status"] != "ativo":
        return jsonify({"error": "Esta conta está suspensa. Contacte o suporte."}), 403

    log_action(user["id"], "login", "login bem-sucedido")
    token = make_token(user)
    u = user_payload(user)
    return jsonify({"token": token, "user": u})


def verify_google_credential(credential):
    """Valida o ID token do botão "Continuar com Google" junto da Google (assinatura, validade,
    destinatário = o nosso GOOGLE_CLIENT_ID e email verificado). Devolve o payload ou None."""
    if not GOOGLE_CLIENT_ID or not credential or len(credential) > 4096:
        return None
    url = GOOGLE_TOKENINFO_URL + "?" + urllib.parse.urlencode({"id_token": credential})
    try:
        with urllib.request.urlopen(url, timeout=10) as resp:
            info = json.loads(resp.read().decode("utf-8"))
    except Exception as e:  # noqa: BLE001
        log.warning("Google tokeninfo falhou: %r", e)
        return None
    if info.get("aud") != GOOGLE_CLIENT_ID or info.get("iss") not in ("accounts.google.com", "https://accounts.google.com"):
        return None
    if str(info.get("email_verified")).lower() != "true" or int(info.get("exp", 0)) < time.time():
        return None
    return info


@app.post("/api/auth/google")
def google_login():
    data = request.get_json(force=True)
    info = verify_google_credential(data.get("credential"))
    if not info:
        return jsonify({"error": "Não foi possível confirmar a sua conta Google. Tente novamente."}), 401
    email, sub = info["email"].lower(), info["sub"]
    db = get_db()
    user = db.execute("SELECT * FROM users WHERE google_sub=?", (sub,)).fetchone() \
        or db.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
    created = False
    if user:
        if user["role"] == "admin":
            # contas de Admin só entram com senha, pelo endereço secreto
            log_action(user["id"], "login_falhado", "google em conta admin")
            return jsonify({"error": "Esta conta não pode entrar com Google."}), 403
        if user["status"] != "ativo":
            return jsonify({"error": "Esta conta está suspensa. Contacte o suporte."}), 403
        if not user["google_sub"]:
            db.execute("UPDATE users SET google_sub=? WHERE id=?", (sub, user["id"]))
            db.commit()
    else:
        role = data.get("role") if data.get("role") in ("cliente", "operador") else "cliente"
        name = clean_text(info.get("name") or email.split("@")[0], 120)
        cur = db.execute(
            "INSERT INTO users (name,email,password_hash,role,owner_type,verification_status,google_sub) VALUES (?,?,?,?,?,?,?)",
            (name, email, generate_password_hash(secrets.token_urlsafe(32)), role,
             "individual" if role == "operador" else None, "pending", sub))
        db.commit()
        user = db.execute("SELECT * FROM users WHERE id=?", (cur.lastrowid,)).fetchone()
        created = True
        log_action(user["id"], "registo", f"nova conta ({role}) via Google")
        if role == "operador":
            db.execute("INSERT INTO verification_audit_log (owner_id,actor_id,action,previous_status,new_status,reason) "
                       "VALUES (?,?,?,?,?,?)", (user["id"], None, "registo_google", None, "pending",
                                                  "Conta criada com Google — falta completar o cadastro."))
            db.commit()
        send_email(email, "Bem-vindo à RideMatch!",
                   f"Olá {name},\n\nA sua conta foi criada com o Google. Complete o seu perfil (telefone"
                   f"{' e documentos' if role == 'operador' else ''}) para começar.\n\n— Equipa RideMatch")
    log_action(user["id"], "login", "login com Google")
    u = user_payload(user)
    return jsonify({"token": make_token(user), "user": u, "created": created,
                    "needs_profile": profile_incomplete(user)})


def profile_incomplete(user):
    if not user["phone"]:
        return True
    return user["role"] == "operador" and user["verification_status"] == "pending"


@app.put("/api/me")
@require_roles("cliente", "operador", "admin")
def update_me():
    """Cliente (e qualquer utilizador) atualiza nome, telefone, cidade e carta de condução."""
    data = request.get_json(force=True)
    user = g.current_user
    name = v_person_name(data.get("name"))
    phone = v_phone(data.get("phone"))
    city = v_place(data.get("city"), "city", "a cidade", required=False)
    license_number = v_document("carta_conducao", data.get("license_number"), "license_number", required=False)
    db = get_db()
    db.execute("UPDATE users SET name=?, phone=?, city=?, license_number=COALESCE(?, license_number) WHERE id=?",
               (name, phone, city, license_number, user["id"]))
    db.commit()
    log_action(user["id"], "perfil_atualizado", "")
    u = row_to_dict(db.execute("SELECT * FROM users WHERE id=?", (user["id"],)).fetchone())
    u.pop("password_hash")
    return jsonify(u)


@app.post("/api/auth/forgot-password")
def forgot_password():
    """Recuperação de senha por código, como o Google/Gmail: envia um código de 6 dígitos
    por email, válido por 15 minutos. A resposta é sempre a mesma quer o email exista ou
    não, para não revelar a ninguém quais emails estão registados na plataforma."""
    data = request.get_json(force=True)
    email = (data.get("email") or "").strip().lower()
    generic_msg = "Se existir uma conta com este email, enviámos um código de verificação."
    if not email:
        return jsonify({"error": "Indique o seu email."}), 400
    db = get_db()
    user = db.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
    if user:
        code = f"{secrets.randbelow(1000000):06d}"
        expires = (datetime.datetime.utcnow() + datetime.timedelta(minutes=15)).strftime("%Y-%m-%d %H:%M:%S")
        db.execute("UPDATE users SET reset_token=?, reset_token_expires=? WHERE id=?",
                   (code, expires, user["id"]))
        db.commit()
        send_email(email, "RideMatch — O seu código de verificação",
                   f"Olá {user['name']},\n\nO seu código de verificação para repor a senha é:\n\n"
                   f"    {code}\n\n"
                   f"Este código expira dentro de 15 minutos. Nunca partilhe este código com ninguém — "
                   f"nem a equipa RideMatch o pede por telefone ou chat.\n\n"
                   f"Se não foi você a pedir isto, ignore este email — a sua senha atual continua válida.\n\n"
                   f"— Equipa RideMatch")
        log_action(user["id"], "recuperacao_senha_pedida", f"email={email}")
    return jsonify({"message": generic_msg})


@app.post("/api/auth/reset-password")
def reset_password():
    data = request.get_json(force=True)
    email = (data.get("email") or "").strip().lower()
    code = (data.get("code") or "").strip()
    new_password = data.get("new_password") or ""
    if not email or not code:
        return jsonify({"error": "Indique o email e o código de verificação."}), 400
    v_password(new_password, "new_password")
    db = get_db()
    # Proteção contra força bruta no próprio código (só 6 dígitos = 1 milhão de
    # combinações, por isso o limite de tentativas é essencial aqui).
    since = (datetime.datetime.utcnow() - datetime.timedelta(minutes=15)).strftime("%Y-%m-%d %H:%M:%S")
    recent_failures = db.execute(
        "SELECT COUNT(*) c FROM security_logs WHERE action='codigo_recuperacao_falhado' AND detail=? AND created_at >= ?",
        (f"email={email}", since),
    ).fetchone()["c"]
    if recent_failures >= 5:
        return jsonify({"error": "Demasiadas tentativas com códigos errados. Peça um novo código dentro de 15 minutos."}), 429
    user = db.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
    valid = (user and user["reset_token"] == code and user["reset_token_expires"]
             and user["reset_token_expires"] >= datetime.datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"))
    if not valid:
        log_action(user["id"] if user else None, "codigo_recuperacao_falhado", f"email={email}")
        return jsonify({"error": "Código inválido ou expirado. Peça um novo código."}), 400
    db.execute("UPDATE users SET password_hash=?, reset_token=NULL, reset_token_expires=NULL WHERE id=?",
               (generate_password_hash(new_password), user["id"]))
    db.commit()
    log_action(user["id"], "senha_reposta", "senha alterada via código de recuperação")
    send_email(user["email"], "RideMatch — A sua senha foi alterada",
               f"Olá {user['name']},\n\nA sua senha foi alterada com sucesso. "
               f"Se não foi você, contacte o suporte imediatamente.\n\n— Equipa RideMatch")
    return jsonify({"message": "Senha alterada com sucesso. Já pode entrar com a nova senha."})


@app.get("/api/auth/me")
@require_roles()
def me():
    u = user_payload(g.current_user)
    u["needs_profile"] = profile_incomplete(g.current_user)
    return jsonify(u)


def company_display_name(owner_id):
    """Nome comercial (ou firma) da empresa; para particulares, o nome do Dono."""
    row = get_db().execute(
        "SELECT u.name, c.trade_name, c.legal_name FROM users u LEFT JOIN companies c ON c.owner_id=u.id WHERE u.id=?",
        (owner_id,)).fetchone()
    return (row["trade_name"] or row["legal_name"] or row["name"]) if row else None


def user_payload(user):
    """Dados do utilizador para o frontend (sem a senha), com a função na equipa quando é operador."""
    u = row_to_dict(user)
    u.pop("password_hash", None)
    u.pop("reset_token", None)
    u.pop("reset_token_expires", None)
    ctx = team_context(user)
    if ctx:
        owner = get_db().execute("SELECT name, owner_type FROM users WHERE id=?", (ctx["owner_id"],)).fetchone()
        u["team"] = {"owner_id": ctx["owner_id"], "role": ctx["role"], "role_label": TEAM_ROLE_LABELS[ctx["role"]],
                     "permissions": sorted(ctx["perms"]), "member": ctx["member"], "active": ctx["active"],
                     "company": company_display_name(ctx["owner_id"]) if owner else None,
                     "is_company": bool(owner and owner["owner_type"] == "company")}
    return u


# ---------------------------------------------------------------------------
# Vehicles
# ---------------------------------------------------------------------------

PUBLIC_VEHICLE_SQL = (
    " AND EXISTS (SELECT 1 FROM vehicle_photos vp WHERE vp.vehicle_id = v.id)"
    " AND v.approval_status='approved' AND v.status NOT IN ('manutencao','inativo')"
    " AND v.owner_id IN (SELECT id FROM users WHERE status='ativo' AND (role='admin' OR verification_status='verified'))"
    " AND NOT (EXISTS (SELECT 1 FROM app_meta am WHERE am.key='billing_status' AND am.value='ativa')"
    "  AND EXISTS (SELECT 1 FROM app_meta am WHERE am.key='prepaid_credit' AND am.value='ligado')"
    "  AND (SELECT role FROM users ou WHERE ou.id=v.owner_id)='operador'"
    "  AND COALESCE((SELECT SUM(cl.amount) FROM credit_ledger cl WHERE cl.owner_id=v.owner_id), 0) <= 0)"
)


@app.get("/api/vehicles")
def list_vehicles():
    db = get_db()
    expire_stale_bookings(db)
    viewer = current_user()
    viewer_role = viewer["role"] if viewer is not None and viewer["status"] == "ativo" else None
    q = """SELECT v.*,
                  (SELECT ROUND(AVG(rating),1) FROM reviews r WHERE r.vehicle_id=v.id AND r.status='publicada') AS avg_rating,
                  (SELECT COUNT(*) FROM reviews r WHERE r.vehicle_id=v.id AND r.status='publicada') AS review_count,
                  (SELECT COALESCE(p.thumb_url, p.url) FROM vehicle_photos p WHERE p.vehicle_id=v.id ORDER BY p.id ASC LIMIT 1) AS cover_photo,
                  (SELECT string_agg(x.url, '|' ORDER BY x.id) FROM (SELECT COALESCE(p.thumb_url, p.url) AS url, p.id FROM vehicle_photos p
                     WHERE p.vehicle_id=v.id ORDER BY p.id LIMIT 8) x) AS photo_list,
                  (SELECT owner_type FROM users u WHERE u.id=v.owner_id) AS owner_type,
                  (SELECT u.identity_verified_at IS NOT NULL FROM users u WHERE u.id=v.owner_id) AS owner_identity_verified
           FROM vehicles v WHERE 1=1"""
    params = []
    # Quem vê o quê: o Dono só vê a SUA frota no painel; o Admin vê tudo; o público e os
    # clientes só veem anúncios aprovados, com foto e de Donos ativos (nunca rascunhos).
    team = team_context(viewer) if viewer_role == "operador" else None
    if team is not None and not team["active"]:
        viewer_role = None      # funcionário suspenso: só vê o catálogo público
    public_view = bool(request.args.get("public_only") or viewer_role not in ("admin", "operador"))
    out = public_vehicle_dict if public_view else row_to_dict
    if public_view:
        q += PUBLIC_VEHICLE_SQL
    elif viewer_role == "operador":
        q += " AND v.owner_id=?"
        params.append(team["owner_id"])
        if team["role"] == "motorista":
            # o motorista só vê os veículos das viagens que lhe foram atribuídas
            q += (" AND v.id IN (SELECT vehicle_id FROM bookings WHERE assigned_driver_id=? "
                  "AND status IN ('confirmada','em_curso'))")
            params.append(viewer["id"])
    if request.args.get("category"):
        q += " AND category=?"
        params.append(request.args["category"])
    if request.args.get("tier"):
        q += " AND tier=?"
        params.append(request.args["tier"])
    # Província e cidade deixaram de ser filtros separados — "Onde" pesquisa em ambas as
    # colunas de uma vez (o formulário de veículo já as preenche com o mesmo valor).
    onde = request.args.get("provincia") or request.args.get("location")
    if onde:
        q += " AND (provincia=? OR location=?)"
        params.extend([onde, onde])
    if request.args.get("marca"):
        q += " AND marca=?"
        params.append(request.args["marca"])
    if request.args.get("max_price"):
        q += " AND price_per_day<=?"
        params.append(float(request.args["max_price"]))
    if request.args.get("min_price"):
        q += " AND price_per_day>=?"
        params.append(float(request.args["min_price"]))
    if request.args.get("status"):
        q += " AND status=?"
        params.append(request.args["status"])
    # Filtros avançados (secção 13 do spec) — só aplicados se o veículo tiver o dado
    # preenchido; nunca escondem um veículo por falta de informação, só por não bater
    # com o filtro escolhido.
    for field in ("transmission", "fuel_type", "color", "cilindrada", "body_type", "traction"):
        if request.args.get(field):
            q += f" AND {field}=?"
            params.append(request.args[field])
    if request.args.get("seats"):
        q += " AND seats=?"
        params.append(int(request.args["seats"]))
    if request.args.get("min_seats"):
        q += " AND seats>=?"
        params.append(int(request.args["min_seats"]))
    if request.args.get("year"):
        q += " AND year=?"
        params.append(int(request.args["year"]))
    if request.args.get("with_driver") in ("0", "1"):
        q += " AND with_driver=?"
        params.append(int(request.args["with_driver"]))
    if request.args.get("owner_type") in ("individual", "company"):
        q += " AND owner_id IN (SELECT id FROM users WHERE owner_type=?)"
        params.append(request.args["owner_type"])
    # Disponibilidade num intervalo de datas (secção 13: "Quando") — exclui veículos com
    # reserva confirmada/em curso que se sobreponha ao período pedido.
    start_date, end_date = request.args.get("start_date"), request.args.get("end_date")
    if start_date and end_date:
        q += f" AND v.id NOT IN ({BUSY_VEHICLES_SQL})"
        params.extend([end_date, start_date, end_date, start_date])
    raw_q = request.args.get("q", "").strip()
    if raw_q:
        term = f"%{raw_q}%"
        term = term.lower()
        q_exact = q + " AND (LOWER(name) LIKE ? OR LOWER(marca) LIKE ? OR LOWER(description) LIKE ?)"
        rows = db.execute(q_exact, params + [term, term, term]).fetchall()
        if rows:
            resp = jsonify([out(r) for r in rows])
            resp.headers["X-Search-Fuzzy"] = "0"
            return resp
        # Nada encontrado com correspondência exata — tenta encontrar o mais parecido
        # ("como o Google"), comparando o termo com nome/marca dos veículos que já
        # respeitam os outros filtros escolhidos (categoria, província, etc.).
        candidates = db.execute(q, params).fetchall()
        fuzzy_rows, suggestion = fuzzy_match_vehicles(raw_q, candidates)
        resp = jsonify([out(r) for r in fuzzy_rows])
        resp.headers["X-Search-Fuzzy"] = "1" if fuzzy_rows else "0"
        if suggestion:
            resp.headers["X-Search-Suggestion"] = suggestion
        return resp
    rows = db.execute(q + " ORDER BY v.id DESC", params).fetchall()
    return jsonify([out(r) for r in rows])


# Campos que NUNCA saem na API pública: a posição GPS do carro (só o cliente com reserva ativa,
# o Dono e o Admin a veem, por /api/vehicles/<id>/location) e notas internas da aprovação.
PRIVATE_VEHICLE_FIELDS = ("lat", "lng", "last_location_update", "approval_reason", "approved_by", "approved_at")


def public_vehicle_dict(row):
    d = row_to_dict(row)
    for k in PRIVATE_VEHICLE_FIELDS:
        d.pop(k, None)
    return d


def fuzzy_match_vehicles(term, candidates, threshold=0.55, limit=12):
    """Pesquisa aproximada ('como o Google'): quando a pesquisa exata não encontra nada,
    compara o termo escrito com cada palavra do nome/marca/categoria dos veículos e
    devolve os mais parecidos, mais uma sugestão "Quis dizer...?" com a palavra mais
    próxima encontrada. Usa difflib (biblioteca padrão) — sem dependências novas."""
    term_lower = term.lower()
    scored = []
    best_word, best_word_score = None, 0.0
    for row in candidates:
        d = row_to_dict(row)
        words = set()
        for field in ("name", "marca", "description"):
            val = d.get(field)
            if val:
                words.update(w.strip(".,;:!?()\"'") for w in str(val).split())
        words.add(CAT_LABEL_PT.get(d.get("category"), d.get("category") or ""))
        best_score_for_row = 0.0
        for word in words:
            if not word:
                continue
            score = difflib.SequenceMatcher(None, term_lower, word.lower()).ratio()
            if score > best_score_for_row:
                best_score_for_row = score
            if score > best_word_score and word.lower() != term_lower:
                best_word_score, best_word = score, word
        if best_score_for_row >= threshold:
            scored.append((best_score_for_row, row))
    scored.sort(key=lambda t: t[0], reverse=True)
    suggestion = best_word if best_word_score >= threshold else None
    return [r for _, r in scored[:limit]], suggestion


CAT_LABEL_PT = {"hatchback": "Hatchback", "sedan": "Sedan", "suv": "SUV", "pickup": "Pickup",
                "carrinha": "Carrinha", "camiao": "Camião", "minivan": "Minivan",
                "minibus": "Minibus / Hiace", "autocarro": "Autocarro / Coaster",
                "coupe": "Coupé", "cabrio": "Convertível", "outro": "Outros"}


# ---------------------------------------------------------------------------
# SmartMatch — recomendação de veículos (regras; a IA da Fase 4 usa o mesmo motor)
# ---------------------------------------------------------------------------
SMARTMATCH_WEIGHTS = smartmatch_weights()


@app.post("/api/smartmatch")
def smartmatch():
    """Aberto a visitantes: recebe a necessidade do cliente (formulário guiado) e devolve
    veículos REAIS do catálogo, só anúncios publicados e livres nas datas, com justificação."""
    data = request.get_json(force=True, silent=True) or {}
    try:
        criteria = parse_criteria(data, PROVINCIAS)
    except CriteriaError as e:
        raise ValidationError(e.message, e.field)
    db = get_db()
    expire_stale_bookings(db)
    rows = db.execute(
        f"""SELECT v.*,
                  (SELECT ROUND(AVG(rating),1) FROM reviews r WHERE r.vehicle_id=v.id AND r.status='publicada') AS avg_rating,
                  (SELECT COUNT(*) FROM reviews r WHERE r.vehicle_id=v.id AND r.status='publicada') AS review_count,
                  (SELECT COALESCE(p.thumb_url, p.url) FROM vehicle_photos p WHERE p.vehicle_id=v.id ORDER BY p.id ASC LIMIT 1) AS cover_photo,
                  (SELECT string_agg(x.url, '|' ORDER BY x.id) FROM (SELECT COALESCE(p.thumb_url, p.url) AS url, p.id FROM vehicle_photos p
                     WHERE p.vehicle_id=v.id ORDER BY p.id LIMIT 8) x) AS photo_list,
                  (SELECT owner_type FROM users u WHERE u.id=v.owner_id) AS owner_type,
                  (SELECT u.identity_verified_at IS NOT NULL FROM users u WHERE u.id=v.owner_id) AS owner_identity_verified
           FROM vehicles v WHERE 1=1 {PUBLIC_VEHICLE_SQL}""").fetchall()
    busy = {r["vehicle_id"] for r in db.execute(
        BUSY_VEHICLES_SQL, (criteria["end_date"], criteria["start_date"], criteria["end_date"], criteria["start_date"])
    ).fetchall()}
    result = smartmatch_recommend(criteria, [public_vehicle_dict(r) for r in rows], busy,
                                  deposit_days=DEPOSIT_DAYS, weights=SMARTMATCH_WEIGHTS)
    viewer = current_user()
    source = data.get("source") if data.get("source") in ("form", "texto-ia", "texto-regras") else "form"
    db.execute(
        "INSERT INTO smartmatch_requests (user_id, source, criteria, recommended_ids, possible_ids, recommended_count) "
        "VALUES (?,?,?,?,?,?)",
        (viewer["id"] if viewer is not None else None, source, json.dumps(criteria, ensure_ascii=False),
         ",".join(str(it["vehicle"]["id"]) for it in result["recommended"]),
         ",".join(str(it["vehicle"]["id"]) for it in result["possible"]), len(result["recommended"])))
    db.commit()
    return jsonify({"criteria": criteria, **result})


# ---------------------------------------------------------------------------
# SmartMatch em linguagem natural (Fase 4). A IA só interpreta o texto; os veículos, preços e
# disponibilidade vêm sempre do motor de regras acima. Sem ANTHROPIC_API_KEY usa-se o interpretador
# de regras em português — a pesquisa nunca depende da IA.
# ---------------------------------------------------------------------------
AI_ENABLED = ai_provider.provider() is not None     # Gemini ou Claude (services/ai_provider.py)
AI_REQUESTS_PER_HOUR = int(os.environ.get("AI_REQUESTS_PER_HOUR", "20"))    # por IP (controlo de custos)
AI_DAILY_LIMIT = int(os.environ.get("AI_DAILY_LIMIT", "500"))               # por processo
_ai_usage = {"day": None, "count": 0, "ips": {}}
_ai_lock = threading.Lock()


def _ai_quota_ok(ip):
    now = time.time()
    with _ai_lock:
        today = datetime.date.today().isoformat()
        if _ai_usage["day"] != today:
            _ai_usage.update(day=today, count=0, ips={})
        hits = [t for t in _ai_usage["ips"].get(ip, []) if t > now - 3600]
        if _ai_usage["count"] >= AI_DAILY_LIMIT or len(hits) >= AI_REQUESTS_PER_HOUR:
            _ai_usage["ips"][ip] = hits
            return False
        hits.append(now)
        _ai_usage["ips"][ip] = hits
        _ai_usage["count"] += 1
        return True


@app.post("/api/smartmatch/interpret")
def smartmatch_interpret():
    """Aberto a visitantes: transforma o pedido escrito em critérios para o cliente confirmar."""
    data = request.get_json(force=True, silent=True) or {}
    text = " ".join(str(data.get("text") or "").split())
    if len(text) < 8:
        raise ValidationError("Descreva o que precisa numa frase, ex: 8 pessoas de Maputo para Xai-Xai no sábado, 2 dias, com motorista.", "text")
    if len(text) > 600:
        raise ValidationError("Escreva no máximo 600 caracteres.", "text")
    use_ai = AI_ENABLED and _ai_quota_ok(request.remote_addr or "desconhecido")
    result = nl_interpret(text, provinces=PROVINCIAS, use_ai=use_ai)
    if result["ai_error"]:
        log.warning("SmartMatch IA indisponível (%s) — usado o interpretador de regras", result["ai_error"])
    if use_ai:   # registo de custos (visitantes não têm empresa: owner_id vazio)
        viewer = current_user()
        record_ai_usage(get_db(), None, viewer["id"] if viewer is not None else None, "smartmatch_texto",
                        ai_provider.provider(), ai_provider.model(), status="ok" if result["source"] == "ia" else "erro",
                        error=result["ai_error"])
    return jsonify({"fields": result["fields"], "missing": result["missing"],
                    "missing_labels": [NL_FIELD_LABELS[f] for f in result["missing"]],
                    "assumptions": result["assumptions"], "understood": result["understood"],
                    "source": "texto-" + result["source"], "ai_enabled": AI_ENABLED})


@app.get("/api/vehicles/<int:vid>/availability")
def vehicle_availability(vid):
    """Períodos ocupados de um anúncio público nos próximos 4 meses (sem dados de clientes)."""
    db = get_db()
    if not db.execute("SELECT v.id FROM vehicles v WHERE v.id=?" + PUBLIC_VEHICLE_SQL, (vid,)).fetchone():
        return jsonify({"error": "Veículo não encontrado."}), 404
    today = datetime.date.today()
    horizon = today + datetime.timedelta(days=120)
    rows = db.execute(
        "SELECT start_date, end_date FROM bookings WHERE vehicle_id=? AND status IN ('pendente','confirmada','em_curso') "
        "AND end_date > ? AND start_date < ? ORDER BY start_date", (vid, today.isoformat(), horizon.isoformat())).fetchall()
    busy = [{"start": r["start_date"], "end": r["end_date"]} for r in rows]
    # dias bloqueados pelo Dono (sem mostrar o motivo); "end" no mesmo formato das reservas (dia seguinte)
    for r in db.execute("SELECT start_date, end_date FROM vehicle_blocks WHERE vehicle_id=? AND end_date >= ? "
                        "AND start_date < ? ORDER BY start_date", (vid, today.isoformat(), horizon.isoformat())).fetchall():
        end_excl = (datetime.date.fromisoformat(r["end_date"]) + datetime.timedelta(days=1)).isoformat()
        busy.append({"start": r["start_date"], "end": end_excl})
    busy.sort(key=lambda b: b["start"])
    return jsonify({"vehicle_id": vid, "from": today.isoformat(), "to": horizon.isoformat(), "busy": busy})


@app.get("/api/vehicles/filters")
def vehicle_filter_options():
    """Devolve as opções realmente existentes na frota, para preencher os filtros da
    barra de pesquisa sem mostrar categorias/províncias/marcas sem nenhum veículo."""
    db = get_db()
    # uma só consulta (antes eram 9, cada uma uma ida e volta à base de dados)
    rows = db.execute(
        "SELECT category, provincia, location, marca, transmission, fuel_type, color, cilindrada, traction, seats "
        f"FROM vehicles v WHERE 1=1 {PUBLIC_VEHICLE_SQL}").fetchall()

    def distinct(col):
        return sorted({r[col] for r in rows if r[col] not in (None, "")})
    return jsonify({
        "categorias": distinct("category"),
        "locais": sorted(set(distinct("provincia")) | set(distinct("location"))),
        "marcas": distinct("marca"),
        "transmissoes": distinct("transmission"),
        "combustiveis": distinct("fuel_type"),
        "cores": distinct("color"),
        "cilindradas": distinct("cilindrada"),
        "tracoes": distinct("traction"),
        "lugares": distinct("seats"),
    })


@app.get("/api/vehicles/<int:vid>")
def get_vehicle(vid):
    db = get_db()
    row = db.execute(
        """SELECT v.*,
                  (SELECT ROUND(AVG(rating),1) FROM reviews r WHERE r.vehicle_id=v.id AND r.status='publicada') AS avg_rating,
                  (SELECT COUNT(*) FROM reviews r WHERE r.vehicle_id=v.id AND r.status='publicada') AS review_count,
                  (SELECT owner_type FROM users u WHERE u.id=v.owner_id) AS owner_type,
                  (SELECT u.identity_verified_at IS NOT NULL FROM users u WHERE u.id=v.owner_id) AS owner_identity_verified
           FROM vehicles v WHERE v.id=?""", (vid,)
    ).fetchone()
    if not row:
        return jsonify({"error": "Veículo não encontrado."}), 404
    viewer = current_user()
    can_manage = bool(viewer is not None and viewer["status"] == "ativo"
                      and viewer["role"] in ("admin", "operador") and owns_vehicle(row, viewer))
    if not can_manage and row["approval_status"] != "approved":
        return jsonify({"error": "Veículo não encontrado."}), 404
    photos = db.execute("SELECT id, url FROM vehicle_photos WHERE vehicle_id=? ORDER BY id ASC", (vid,)).fetchall()
    d = row_to_dict(row) if can_manage else public_vehicle_dict(row)
    d["photos"] = [row_to_dict(p) for p in photos]
    d["reviews"] = public_reviews(db, vid, 20)
    d["trust"] = vehicle_trust(db, row)
    d["owner_reputation"] = owner_reputation(db, row["owner_id"]) if row["owner_id"] else None
    return jsonify(d)


VEHICLE_SPEC_FIELDS = ["seats", "doors", "transmission", "fuel_type", "air_conditioning", "year", "description",
                       "marca", "cilindrada", "provincia", "color", "body_type", "with_driver",
                       "price_per_week", "price_per_month", "km_limit", "fuel_policy", "tier",
                       "traction", "driver_fee_per_day"]


VALID_CATEGORIES = ('hatchback', 'sedan', 'suv', 'pickup', 'carrinha', 'minivan', 'minibus', 'autocarro', 'camiao', 'coupe', 'cabrio', 'outro')
VALID_TIERS = ('economico', 'conforto', 'luxo')
# secção 11 do spec — lista fechada de cores, para os filtros conseguirem sempre
# encontrar o que o dono realmente preencheu (nada de "preto", "Black", "preto escuro"…)
VALID_COLORS = ('Preto', 'Branco', 'Cinzento', 'Prata', 'Azul', 'Vermelho', 'Verde',
                 'Amarelo', 'Castanho', 'Bege', 'Laranja', 'Roxo', 'Outra')
VALID_TRACTIONS = ('4x4', '2wd', 'sem_tracao')


MIN_VEHICLE_PHOTOS = int(os.environ.get("MIN_VEHICLE_PHOTOS", "3"))
# Preço/dia considerado normal por carroçaria (MT). Fora disto o anúncio vai para revisão manual.
PRICE_RANGES = {"hatchback": (800, 15000), "sedan": (900, 20000), "suv": (1500, 40000), "pickup": (1500, 35000),
                "carrinha": (1500, 30000), "minivan": (1500, 30000), "camiao": (3000, 80000),
                "minibus": (2500, 50000), "autocarro": (5000, 120000),
                "coupe": (2000, 60000), "cabrio": (2000, 60000), "outro": (500, 80000)}
OWNER_ID_DOCUMENTS = {"individual": ("bi",), "company": ("registo_empresa", "nuit_comprovativo")}


def validate_vehicle_payload(data):
    """Valida e limpa TODOS os campos de um veículo. Devolve um dict pronto a gravar."""
    out = {}
    name = clean_text(data.get("name"), 40)
    compact = re.sub(r"\s", "", name.lower())
    if len(name) < 2 or not re.search(rf"[{_LETTERS}]", name) or not re.fullmatch(rf"[{_LETTERS}0-9 .+/-]+", name) \
            or re.fullmatch(r"(.)\1+", compact) or compact in ("teste", "test", "carro", "xxx", "asd", "qwerty"):
        raise ValidationError("Indique o modelo real do veículo, ex: Corolla, Hilux, Tucson.", "name")
    out["name"] = name
    marca = clean_text(data.get("marca"), 30)
    known = next((b for b in CAR_BRANDS if b.lower() == marca.lower()), None)
    if known:
        marca = known
    elif len(marca) < 2 or not re.fullmatch(rf"[{_LETTERS}][{_LETTERS} -]+", marca):
        raise ValidationError("Indique a marca do veículo.", "marca")
    out["marca"] = marca
    for field, allowed, label in (("category", VALID_CATEGORIES, "a categoria"), ("color", VALID_COLORS, "a cor"),
                                  ("traction", VALID_TRACTIONS, "a tração"),
                                  ("transmission", ("manual", "automatica"), "a transmissão"),
                                  ("fuel_type", ("gasolina", "diesel", "eletrico", "hibrido"), "o combustível")):
        if data.get(field) not in allowed:
            raise ValidationError(f"Escolha {label} da lista.", field)
        out[field] = data[field]
    out["tier"] = data.get("tier") if data.get("tier") in VALID_TIERS else "economico"
    out["reservation_mode"] = data.get("reservation_mode") if data.get("reservation_mode") in ("instant", "request") else "instant"
    out["cilindrada"] = v_cilindrada(data.get("cilindrada"), out["fuel_type"])
    out["seats"] = v_number(data.get("seats"), "seats", "o número de lugares", 1, 80, integer=True)
    seat_rules = {"minibus": (8, 35, "Um minibus tem normalmente entre 8 e 35 lugares."),
                  "autocarro": (16, 80, "Um autocarro tem normalmente entre 16 e 80 lugares.")}
    if out["category"] in seat_rules:
        lo, hi, msg = seat_rules[out["category"]]
        if not lo <= out["seats"] <= hi:
            raise ValidationError(msg + " Confirme a categoria ou o número de lugares.", "seats")
    elif out["seats"] > 15 and out["category"] not in ("camiao", "outro"):
        raise ValidationError("Mais de 15 lugares: escolha a categoria Minibus ou Autocarro.", "category")
    out["doors"] = v_number(data.get("doors"), "doors", "o número de portas", 1, 6, integer=True, required=False)
    # Capacidades indicadas pelo Dono (opcionais). O SmartMatch nunca assume valores em falta.
    out["luggage_capacity"] = v_number(data.get("luggage_capacity"), "luggage_capacity",
                                       "o número de malas grandes", 0, 100, integer=True, required=False)
    out["cargo_capacity_kg"] = v_number(data.get("cargo_capacity_kg"), "cargo_capacity_kg",
                                        "a carga útil (kg)", 0, 60000, integer=True, required=False)
    this_year = datetime.date.today().year
    out["year"] = v_number(data.get("year"), "year", "o ano do veículo", 1980, this_year + 1, integer=True)
    out["price_per_day"] = v_number(data.get("price_per_day"), "price_per_day", "o preço por dia (MT)", 500, 200000)
    out["with_driver"] = 1 if str(data.get("with_driver")) in ("1", "True", "true") else 0
    out["driver_fee_per_day"] = v_number(data.get("driver_fee_per_day"), "driver_fee_per_day",
                                         "o custo do motorista por dia (MT)", 200, 20000) if out["with_driver"] else None
    out["air_conditioning"] = 0 if str(data.get("air_conditioning")) in ("0", "False", "false") else 1
    out["provincia"] = v_province(data.get("provincia"), "provincia")
    out["location"] = v_place(data.get("location"), "location", "a cidade/bairro onde o carro está", min_len=3)
    desc = clean_text(data.get("description"), 1000)
    if len(desc) < 20 or len(desc.split()) < 4:
        raise ValidationError("Escreva uma descrição de pelo menos 20 caracteres (estado do carro, extras, regras).",
                              "description")
    out["description"] = desc
    return out


def auto_review_vehicle(db, vehicle_id, notify_owner=True):
    """Aprovação inteligente: aprova sozinho um anúncio quando TUDO está conforme; caso
    contrário deixa-o pendente com a lista do que falta. Não aprova anúncios que o Admin
    rejeitou (esses voltam sempre à revisão humana). Devolve (estado, lista_de_problemas)."""
    v = db.execute("SELECT * FROM vehicles WHERE id=?", (vehicle_id,)).fetchone()
    if not v or (v["approval_status"] == "approved" and v["approved_by"] is not None):
        return (v["approval_status"] if v else None), []
    owner = db.execute("SELECT * FROM users WHERE id=?", (v["owner_id"],)).fetchone()
    blockers, manual = [], []   # blockers: o Dono resolve; manual: precisa de olhos humanos
    if not owner or owner["status"] != "ativo":
        blockers.append("conta do Dono suspensa")
    elif owner["role"] == "operador":
        if not owner_is_verified(db, owner["id"]):
            blockers.append("complete o cadastro em Perfil / Cadastro")
        wanted = OWNER_ID_DOCUMENTS.get(owner["owner_type"] or "individual", ("bi",))
        has_doc = db.execute(
            f"SELECT 1 FROM documents WHERE owner_id=? AND status!='rejected' AND document_type IN ({','.join('?' * len(wanted))})",
            (owner["id"], *wanted)).fetchone()
        if not has_doc:
            blockers.append("envie a foto do " + ("BI" if wanted == ("bi",) else "registo da empresa ou comprovativo de NUIT")
                            + " em Perfil / Cadastro")
    photos = db.execute("SELECT COUNT(*) c FROM vehicle_photos WHERE vehicle_id=? AND url NOT LIKE 'data:%'",
                        (vehicle_id,)).fetchone()["c"]
    if photos < MIN_VEHICLE_PHOTOS:
        blockers.append(f"envie pelo menos {MIN_VEHICLE_PHOTOS} fotos reais (tem {photos})")
    lo, hi = PRICE_RANGES.get(v["category"], (500, 80000))
    if not lo <= (v["price_per_day"] or 0) <= hi:
        manual.append(f"preço/dia fora do habitual para {CAT_LABEL_PT.get(v['category'], v['category'])} (MT {lo:,}–{hi:,})")
    if v["year"] and v["year"] < datetime.date.today().year - 25:
        manual.append("veículo com mais de 25 anos")
    if v["approval_status"] == "rejected" or (v["approval_status"] == "pending" and v["approved_by"] is not None):
        manual.append("anúncio já revisto pelo Admin")
    if owner and owner["role"] == "admin":
        blockers = [b for b in blockers if "fotos" in b]

    now_str = datetime.datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
    if not blockers and not manual:
        db.execute("UPDATE vehicles SET approval_status='approved', approval_reason=NULL, approved_by=NULL, approved_at=? "
                   "WHERE id=?", (now_str, vehicle_id))
        db.commit()
        if v["approval_status"] != "approved":
            log_action(owner["id"] if owner else None, "veiculo_aprovado_auto", f"id={vehicle_id}")
            if notify_owner and owner:
                notify(owner["id"], "Anúncio publicado",
                       f"O seu veículo '{v['name']}' cumpre todos os requisitos e já está visível para os clientes.", "sucesso")
            notify_role("admin", "Veículo aprovado automaticamente",
                        f"'{v['marca'] or ''} {v['name']}' ({v['plate']}) foi publicado automaticamente. Pode rever ou rejeitar em Veículos.")
        return "approved", []
    if v["approval_status"] == "rejected":
        return "rejected", blockers + manual
    reason = "Falta: " + "; ".join(blockers) if blockers else "Em revisão pela equipa: " + "; ".join(manual)
    was_listed = v["approval_status"] == "approved"
    db.execute("UPDATE vehicles SET approval_status='pending', approval_reason=? WHERE id=?", (reason, vehicle_id))
    db.commit()
    if manual and not blockers and (v["approval_reason"] or "") != reason:
        notify_role("admin", "Veículo para rever",
                    f"'{v['marca'] or ''} {v['name']}' ({v['plate']}) precisa de revisão manual: {'; '.join(manual)}.", "alerta")
        if owner and notify_owner:
            notify(owner["id"], "Anúncio em revisão",
                   f"'{v['name']}' ({v['plate']}) está completo, mas a equipa RideMatch vai confirmar antes de publicar: "
                   f"{'; '.join(manual)}. Se algum dado estiver errado, corrija-o em Veículos → Editar.", "info")
    if was_listed and notify_owner and owner:
        notify(owner["id"], "Anúncio em revisão", f"O veículo '{v['name']}' saiu da pesquisa. {reason}.", "alerta")
    return "pending", blockers + manual


def vehicle_publish_steps(db, v):
    """Lista do que falta para um anúncio aparecer aos clientes, em passos que o Dono consegue resolver."""
    owner = db.execute("SELECT * FROM users WHERE id=?", (v["owner_id"],)).fetchone()
    photos = db.execute("SELECT COUNT(*) c FROM vehicle_photos WHERE vehicle_id=? AND url NOT LIKE 'data:%'",
                        (v["id"],)).fetchone()["c"]
    steps = [{"key": "photos", "ok": photos >= MIN_VEHICLE_PHOTOS, "have": photos, "need": MIN_VEHICLE_PHOTOS,
              "label": f"Pelo menos {MIN_VEHICLE_PHOTOS} fotos reais do veículo ({photos} enviada{'s' if photos != 1 else ''})"}]
    if owner and owner["role"] == "operador":
        wanted = OWNER_ID_DOCUMENTS.get(owner["owner_type"] or "individual", ("bi",))
        has_doc = db.execute(
            f"SELECT 1 FROM documents WHERE owner_id=? AND vehicle_id IS NULL AND status!='rejected' "
            f"AND document_type IN ({','.join('?' * len(wanted))})", (owner["id"], *wanted)).fetchone()
        steps.append({"key": "id_document", "ok": bool(has_doc), "doc_type": wanted[0],
                      "label": "Foto do BI do Dono" if wanted == ("bi",) else "Registo da empresa ou comprovativo de NUIT"})
        steps.append({"key": "account", "ok": owner["status"] == "ativo" and owner_is_verified(db, owner["id"]),
                      "label": "Cadastro do Dono completo e verificado"})
    return steps


@app.get("/api/vehicles/<int:vid>/publish-status")
@require_roles("admin", "operador")
def vehicle_publish_status(vid):
    db = get_db()
    v = db.execute("SELECT * FROM vehicles WHERE id=?", (vid,)).fetchone()
    if not v:
        return jsonify({"error": "Veículo não encontrado."}), 404
    if not owns_vehicle(v, g.current_user):
        return jsonify({"error": "Este veículo não é da sua frota."}), 403
    if v["approval_status"] != "approved":
        auto_review_vehicle(db, vid, notify_owner=False)
        v = db.execute("SELECT * FROM vehicles WHERE id=?", (vid,)).fetchone()
    visible = bool(db.execute("SELECT 1 FROM vehicles v WHERE v.id=?" + PUBLIC_VEHICLE_SQL, (vid,)).fetchone())
    return jsonify({"approval_status": v["approval_status"], "approval_reason": v["approval_reason"], "visible": visible,
                    "in_maintenance": v["status"] == "manutencao", "steps": vehicle_publish_steps(db, v),
                    "can_upload_id": g.current_user["role"] == "operador" and has_perm("company_profile")})


def review_owner_vehicles(db, owner_id):
    """Volta a avaliar os anúncios pendentes de um Dono (ex: depois de enviar o BI)."""
    for row in db.execute("SELECT id FROM vehicles WHERE owner_id=? AND approval_status='pending'", (owner_id,)).fetchall():
        auto_review_vehicle(db, row["id"])


@app.post("/api/vehicles")
@require_roles("admin", "operador")
def create_vehicle():
    data = request.get_json(force=True)
    clean = validate_vehicle_payload(data)
    plate = v_document("matricula", data.get("plate"), "plate")
    db = get_db()
    # o Dono (Operador) só pode criar veículos para si próprio; o Admin pode indicar owner_id
    user = g.current_user
    if user["role"] == "operador":
        owner_id = fleet_owner_id()
        if not owner_is_verified(db, owner_id):
            return jsonify({"error": "Complete primeiro o seu cadastro em Perfil / Cadastro (dados e documentos) "
                                      "antes de publicar veículos."}), 403
        if plans_enforced():
            _, plan = owner_plan(db, owner_id)
            limit = plan and plan.get("vehicle_limit")
            if limit and db.execute("SELECT COUNT(*) c FROM vehicles WHERE owner_id=?", (owner_id,)).fetchone()["c"] >= limit:
                return jsonify({"error": f"O plano {plan['name']} permite até {limit} veículos.",
                                "upgrade_required": True}), 403
    else:
        # Admin: pode criar para um Dono (owner_id) ou, sem indicar, como frota própria da plataforma
        owner_id = int(data.get("owner_id") or user["id"])
    if db.execute("SELECT 1 FROM vehicles WHERE plate=?", (plate,)).fetchone():
        raise ValidationError("Já existe um veículo registado com esta matrícula.", "plate")
    clean.update({"plate": plate, "owner_id": owner_id, "approval_status": "pending",
                  "approval_reason": f"Falta: envie pelo menos {MIN_VEHICLE_PHOTOS} fotos reais (tem 0)"})
    cols = list(clean.keys())
    try:
        cur = db.execute(f"INSERT INTO vehicles ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                         [clean[c] for c in cols])
        db.commit()
    except DB_INTEGRITY_ERROR:
        db.rollback()
        raise ValidationError("Já existe um veículo registado com esta matrícula.", "plate")
    log_action(user["id"], "veiculo_criado", plate)
    status, issues = auto_review_vehicle(db, cur.lastrowid, notify_owner=False)
    if status != "approved" and issues:
        notify_team(fleet_owner_id(user) if user["role"] == "operador" else user["id"], "Anúncio ainda não publicado",
                    f"'{data.get('marca') or ''} {data.get('name')}' ({plate}) ainda não aparece aos clientes. Falta: "
                    f"{'; '.join(issues)}. Em Veículos, carregue em 'O que falta' para resolver.", "alerta",
                    roles=("admin_empresa", "gestor_frota"))
    row = row_to_dict(db.execute("SELECT * FROM vehicles WHERE id=?", (cur.lastrowid,)).fetchone())
    row["review_issues"] = issues
    return jsonify(row), 201


@app.put("/api/vehicles/<int:vid>")
@require_roles("admin", "operador")
def update_vehicle(vid):
    data = request.get_json(force=True)
    db = get_db()
    vehicle = db.execute("SELECT * FROM vehicles WHERE id=?", (vid,)).fetchone()
    if not vehicle:
        return jsonify({"error": "Veículo não encontrado."}), 404
    if not owns_vehicle(vehicle, g.current_user):
        return jsonify({"error": "Sem permissão para alterar este veículo."}), 403
    if "status" in data and data["status"] not in ("disponivel", "alugado", "manutencao", "inativo"):
        return jsonify({"error": "Estado inválido."}), 400
    updates = {}
    if "status" in data:
        updates["status"] = data["status"]
        if data["status"] == "inativo" and vehicle["status"] != "inativo":
            reason = data.get("inactive_reason")
            if reason not in care_svc.INACTIVE_REASONS:
                raise ValidationError("Escolha o motivo (vendido, avariado…).", "inactive_reason")
            busy = db.execute("SELECT id, start_date FROM bookings WHERE vehicle_id=? AND status IN ('pendente','confirmada','em_curso') "
                              "ORDER BY start_date LIMIT 1", (vid,)).fetchone()
            if busy:
                return jsonify({"error": f"Este veículo ainda tem a reserva RM-{busy['id']:06d} ({fmt_dt_pt(busy['start_date'])}) "
                                         "por cumprir. Termine-a ou cancele-a antes de o inativar."}), 409
            updates.update({"inactive_reason": reason, "inactive_note": clean_text(data.get("inactive_note"), 200) or None,
                            "inactive_since": _local_now().strftime("%Y-%m-%d")})
        elif data["status"] != "inativo" and vehicle["status"] == "inativo":
            updates.update({"inactive_reason": None, "inactive_note": None, "inactive_since": None})
    spec_keys = set(data) - {"status", "plate", "owner_id", "inactive_reason", "inactive_note"}
    if spec_keys:
        # valida o veículo completo (o que já existia + o que mudou), nunca só os campos enviados
        merged = {**row_to_dict(vehicle), **{k: data[k] for k in spec_keys}}
        clean = validate_vehicle_payload(merged)
        updates.update({k: val for k, val in clean.items() if vehicle[k] != val})
    if updates:
        set_clause = ", ".join(f"{k}=?" for k in updates)
        db.execute(f"UPDATE vehicles SET {set_clause} WHERE id=?", (*updates.values(), vid))
        status_keys = {"status", "inactive_reason", "inactive_note", "inactive_since"}
        if vehicle["approval_status"] == "rejected" and g.current_user["role"] != "admin" and set(updates) - status_keys:
            # corrigido depois de rejeitado pelo Admin -> volta à revisão humana
            db.execute("UPDATE vehicles SET approval_status='pending', approval_reason=? WHERE id=?",
                       ("Em revisão pela equipa: corrigido depois de rejeitado", vid))
            notify_role("admin", "Veículo reenviado para revisão",
                        f"{g.current_user['name']} corrigiu o veículo '{vehicle['name']}' e reenviou-o para aprovação.")
        db.commit()
        if set(updates) - status_keys:
            auto_review_vehicle(db, vid)
    log_action(g.current_user["id"], "veiculo_atualizado", f"id={vid}" + (f" estado={updates['status']}" if "status" in updates else ""))
    row = db.execute("SELECT * FROM vehicles WHERE id=?", (vid,)).fetchone()
    return jsonify(row_to_dict(row))


@app.put("/api/admin/vehicles/<int:vid>/approval")
@require_roles("admin")
def review_vehicle(vid):
    """Admin aprova ou rejeita um veículo (rejeitar exige motivo). Um veículo só aparece aos
    clientes depois de aprovado E com pelo menos 1 foto. O Dono é sempre notificado."""
    data = request.get_json(force=True)
    status = data.get("status")
    reason = (data.get("reason") or "").strip() or None
    if status not in ("approved", "rejected", "pending"):
        return jsonify({"error": "Estado inválido."}), 400
    if status == "rejected" and not reason:
        return jsonify({"error": "Indique o motivo da rejeição."}), 400
    db = get_db()
    vehicle = db.execute("SELECT * FROM vehicles WHERE id=?", (vid,)).fetchone()
    if not vehicle:
        return jsonify({"error": "Veículo não encontrado."}), 404
    if status == "approved" and not db.execute("SELECT 1 FROM vehicle_photos WHERE vehicle_id=?", (vid,)).fetchone():
        # aprovar sem fotos deixava o anúncio "aprovado" mas invisível, sem ninguém perceber porquê
        return jsonify({"error": "Este veículo ainda não tem fotos e não aparece aos clientes sem pelo menos uma. "
                                 "Peça ao Dono para as enviar em Veículos → Fotos."}), 409
    now_str = datetime.datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
    db.execute("UPDATE vehicles SET approval_status=?, approval_reason=?, approved_by=?, approved_at=? WHERE id=?",
               (status, reason if status == "rejected" else None, g.current_user["id"], now_str, vid))
    db.commit()
    log_action(g.current_user["id"], "veiculo_revisto", f"id={vid} -> {status}")
    if vehicle["owner_id"]:
        if status == "approved":
            notify(vehicle["owner_id"], "Veículo aprovado", f"O seu veículo '{vehicle['name']}' foi aprovado e já pode aparecer aos clientes (desde que tenha pelo menos 1 foto).", "sucesso")
        elif status == "rejected":
            notify(vehicle["owner_id"], "Veículo rejeitado", f"O veículo '{vehicle['name']}' foi rejeitado. Motivo: {reason}. Corrija os dados e ele volta a ser analisado.", "alerta")
    return jsonify(row_to_dict(db.execute("SELECT * FROM vehicles WHERE id=?", (vid,)).fetchone()))


# ---------------------------------------------------------------------------
# Galeria de fotos do veículo
# ---------------------------------------------------------------------------

@app.post("/api/vehicles/<int:vid>/photos")
@require_roles("admin", "operador")
def upload_vehicle_photos(vid):
    db = get_db()
    vehicle = db.execute("SELECT * FROM vehicles WHERE id=?", (vid,)).fetchone()
    if not vehicle:
        return jsonify({"error": "Veículo não encontrado."}), 404
    if not owns_vehicle(vehicle, g.current_user):
        return jsonify({"error": "Sem permissão para gerir fotos deste veículo."}), 403
    existing = db.execute("SELECT COUNT(*) c FROM vehicle_photos WHERE vehicle_id=?", (vid,)).fetchone()["c"]
    files = [f for f in request.files.getlist("photos") if f and f.filename]
    if not files:
        return jsonify({"error": "Escolha pelo menos uma foto."}), 400
    if existing + len(files) > MAX_VEHICLE_PHOTOS:
        return jsonify({"error": f"Cada veículo pode ter no máximo {MAX_VEHICLE_PHOTOS} fotos."}), 400
    known_hashes = set()
    for p in db.execute("SELECT url, sha256 FROM vehicle_photos WHERE vehicle_id=?", (vid,)).fetchall():
        if p["sha256"]:
            known_hashes.add(p["sha256"])
            continue
        try:
            fp = os.path.join(VEHICLE_PHOTOS_FOLDER, os.path.basename(p["url"]))
            ensure_local_file(fp)
            with open(fp, "rb") as fh:
                known_hashes.add(hashlib.sha256(fh.read()).hexdigest())
        except OSError:
            pass
    saved, refused = [], []
    for f in files:
        content = f.read()
        kind = image_kind(content)
        if not kind:
            refused.append(f"{f.filename}: não é uma imagem JPG/PNG/WEBP")
            continue
        if len(content) < MIN_PHOTO_BYTES:
            refused.append(f"{f.filename}: imagem demasiado pequena/baixa qualidade")
            continue
        digest = hashlib.sha256(content).hexdigest()
        if digest in known_hashes:
            refused.append(f"{f.filename}: foto repetida")
            continue
        known_hashes.add(digest)
        base = uuid.uuid4().hex
        big, ext = optimize_image(content, 1600)
        small, ext_s = optimize_image(content, 640)
        filename, thumbname = f"{base}.{ext}", f"{base}_t.{ext_s}"
        store_file(os.path.join(VEHICLE_PHOTOS_FOLDER, filename), big)
        store_file(os.path.join(VEHICLE_PHOTOS_FOLDER, thumbname), small)
        url, thumb = f"/uploads/vehicles/{filename}", f"/uploads/vehicles/{thumbname}"
        cur = db.execute("INSERT INTO vehicle_photos (vehicle_id, url, thumb_url, sha256) VALUES (?,?,?,?)",
                         (vid, url, thumb, digest))
        saved.append({"id": cur.lastrowid, "url": url})
    db.commit()
    log_action(g.current_user["id"], "fotos_veiculo_adicionadas", f"veiculo id={vid} fotos={len(saved)}")
    if not saved:
        return jsonify({"error": "Nenhuma foto aceite. " + "; ".join(refused)}), 400
    status, issues = auto_review_vehicle(db, vid)
    return jsonify({"saved": saved, "refused": refused, "approval_status": status, "issues": issues}), 201


MAX_VEHICLE_PHOTOS = 12
MIN_PHOTO_BYTES = int(os.environ.get("MIN_PHOTO_KB", "15")) * 1024


def optimize_image(content, max_side):
    """Reduz uma foto para a web: endireita (EXIF), limita o lado maior e grava em JPEG progressivo.
    Uma foto de telemóvel de 4 MB fica com ~200–300 KB (1600 px) ou ~40 KB (640 px). Se falhar, devolve o original."""
    try:
        from PIL import Image, ImageOps
        im = Image.open(io.BytesIO(content))
        im = ImageOps.exif_transpose(im)
        if im.mode in ("RGBA", "LA", "P"):
            im = im.convert("RGBA")
            bg = Image.new("RGB", im.size, (255, 255, 255))
            bg.paste(im, mask=im.split()[-1])
            im = bg
        elif im.mode != "RGB":
            im = im.convert("RGB")
        im.thumbnail((max_side, max_side), Image.LANCZOS)
        out = io.BytesIO()
        im.save(out, "JPEG", quality=82 if max_side > 800 else 76, optimize=True, progressive=True)
        data = out.getvalue()
        return (data, "jpg") if data else (content, image_kind(content))
    except Exception:  # noqa: BLE001 — imagem estranha: fica a original (já validada por image_kind)
        return content, image_kind(content)


def image_kind(content):
    """Confirma pelo conteúdo (não pelo nome do ficheiro) que é mesmo uma imagem."""
    if content[:3] == b"\xff\xd8\xff":
        return "jpg"
    if content[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return "webp"
    return None


@app.delete("/api/vehicles/<int:vid>/photos/<int:pid>")
@require_roles("admin", "operador")
def delete_vehicle_photo(vid, pid):
    db = get_db()
    vehicle = db.execute("SELECT * FROM vehicles WHERE id=?", (vid,)).fetchone()
    if not vehicle:
        return jsonify({"error": "Veículo não encontrado."}), 404
    if not owns_vehicle(vehicle, g.current_user):
        return jsonify({"error": "Sem permissão para gerir fotos deste veículo."}), 403
    photo = db.execute("SELECT * FROM vehicle_photos WHERE id=? AND vehicle_id=?", (pid, vid)).fetchone()
    if not photo:
        return jsonify({"error": "Foto não encontrada."}), 404
    db.execute("DELETE FROM vehicle_photos WHERE id=?", (pid,))
    db.commit()
    auto_review_vehicle(db, vid)
    for u in (photo["url"], photo["thumb_url"]):
        if not u or str(u).startswith("data:"):
            continue
        remove_stored_file(os.path.join(VEHICLE_PHOTOS_FOLDER, os.path.basename(u)))
    log_action(g.current_user["id"], "foto_veiculo_removida", f"veiculo id={vid} foto id={pid}")
    return jsonify({"ok": True})


@app.put("/api/vehicles/<int:vid>/location")
@require_roles("admin", "operador")
def update_vehicle_location(vid):
    data = request.get_json(force=True, silent=True) or {}
    pos = gps_clean_position(data)
    if not pos:
        raise ValidationError("Posição GPS inválida.", "lat")
    db = get_db()
    vehicle = db.execute("SELECT * FROM vehicles WHERE id=?", (vid,)).fetchone()
    if not vehicle:
        return jsonify({"error": "Veículo não encontrado."}), 404
    if not owns_vehicle(vehicle, g.current_user) or not driver_has_vehicle(db, g.current_user, vid):
        return jsonify({"error": "Sem permissão para atualizar a localização deste veículo."}), 403
    record_position(db, vehicle, pos, "telemovel", user_id=g.current_user["id"])
    row = db.execute("SELECT * FROM vehicles WHERE id=?", (vid,)).fetchone()
    return jsonify(row_to_dict(row))


@app.get("/api/vehicles/<int:vid>/location")
@require_roles("admin", "operador", "cliente")
def get_vehicle_location(vid):
    db = get_db()
    user = g.current_user
    if user["role"] == "cliente":
        booking = db.execute(
            """SELECT * FROM bookings WHERE vehicle_id=? AND user_id=?
               AND status IN ('confirmada','em_curso') LIMIT 1""",
            (vid, user["id"]),
        ).fetchone()
        if not booking:
            return jsonify({"error": "Só pode ver a localização de um veículo que reservou."}), 403
    row = db.execute("SELECT id,name,plate,lat,lng,last_location_update,owner_id FROM vehicles WHERE id=?", (vid,)).fetchone()
    if not row:
        return jsonify({"error": "Veículo não encontrado."}), 404
    # um Dono (ou equipa) só vê a posição dos veículos da sua frota; o motorista só os das suas viagens
    if user["role"] == "operador" and not (owns_vehicle(row, user) and driver_has_vehicle(db, user, vid)):
        return jsonify({"error": "Este veículo não é da sua frota."}), 403
    d = row_to_dict(row)
    d.pop("owner_id", None)
    return jsonify(d)


def driver_has_vehicle(db, user, vid):
    """Para motoristas da equipa: True só se tiver uma viagem atribuída (confirmada/em curso) neste veículo.
    Para os outros utilizadores devolve sempre True (as outras regras já se aplicam)."""
    if not is_team_driver(user):
        return True
    return db.execute("SELECT 1 FROM bookings WHERE vehicle_id=? AND assigned_driver_id=? "
                      "AND status IN ('confirmada','em_curso') LIMIT 1", (vid, user["id"])).fetchone() is not None


# ---------------------------------------------------------------------------
# Bookings
# ---------------------------------------------------------------------------

@app.get("/api/bookings")
@require_roles("admin", "operador", "cliente")
def list_bookings():
    db = get_db()
    expire_stale_bookings(db)
    user = g.current_user
    if user["role"] == "cliente":
        rows = db.execute(
            """SELECT b.*, v.name AS vehicle_name, v.plate,
                      CASE WHEN b.status IN ('confirmada','em_curso','concluida')
                           THEN (SELECT o.phone FROM users o WHERE o.id=v.owner_id) END AS owner_phone,
                      (SELECT COALESCE(c.trade_name, c.legal_name, o.name) FROM users o LEFT JOIN companies c ON c.owner_id=o.id
                        WHERE o.id=v.owner_id) AS owner_display_name,
                      EXISTS(SELECT 1 FROM reviews r WHERE r.booking_id=b.id) AS has_review,
                      (SELECT COUNT(*) FROM inspections i WHERE i.booking_id=b.id AND i.customer_response IS NULL) AS inspections_to_confirm,
                      (SELECT a.status FROM appeals a WHERE a.kind='caucao' AND a.target_id=b.id ORDER BY a.id DESC LIMIT 1) AS deposit_appeal,
                      (SELECT i.id FROM invoices i WHERE i.booking_id=b.id AND i.kind='aluguer' AND i.status<>'anulada' LIMIT 1) AS invoice_id,
                      (SELECT i.number FROM invoices i WHERE i.booking_id=b.id AND i.kind='aluguer' AND i.status<>'anulada' LIMIT 1) AS invoice_number,
                      (SELECT i.status FROM invoices i WHERE i.booking_id=b.id AND i.kind='aluguer' AND i.status<>'anulada' LIMIT 1) AS invoice_status,
                      EXISTS(SELECT 1 FROM payments p WHERE p.booking_id=b.id AND p.status='pendente' AND p.provider='manual') AS payment_in_review
               FROM bookings b
               JOIN vehicles v ON v.id=b.vehicle_id WHERE b.user_id=? ORDER BY b.id DESC""",
            (user["id"],),
        ).fetchall()
    elif user["role"] == "operador":
        # Um Dono (ou a sua equipa) só vê reservas dos veículos da sua frota; o motorista só as
        # viagens que lhe foram atribuídas.
        driver_filter = "AND b.assigned_driver_id=?" if is_team_driver() else ""
        rows = db.execute(
            f"""SELECT b.*, v.name AS vehicle_name, v.plate, u.name AS customer_name, CASE WHEN b.status='pendente' AND COALESCE(b.source,'online')='online' THEN NULL ELSE u.phone END AS customer_phone,
                      (SELECT dr.name FROM users dr WHERE dr.id=b.assigned_driver_id) AS driver_name,
                      EXISTS(SELECT 1 FROM customer_reviews cr WHERE cr.booking_id=b.id) AS customer_reviewed,
                      (SELECT COUNT(*) FROM inspections i WHERE i.booking_id=b.id AND i.customer_response='contestada') AS inspections_contested,
                      (SELECT i.id FROM invoices i WHERE i.booking_id=b.id AND i.kind='aluguer' AND i.status<>'anulada' LIMIT 1) AS invoice_id,
                      (SELECT i.number FROM invoices i WHERE i.booking_id=b.id AND i.kind='aluguer' AND i.status<>'anulada' LIMIT 1) AS invoice_number,
                      (SELECT i.status FROM invoices i WHERE i.booking_id=b.id AND i.kind='aluguer' AND i.status<>'anulada' LIMIT 1) AS invoice_status,
                      EXISTS(SELECT 1 FROM payments p WHERE p.booking_id=b.id AND p.status='pendente' AND p.provider='manual') AS payment_in_review,
                      EXISTS(SELECT 1 FROM customer_profiles cp WHERE cp.owner_id=v.owner_id AND cp.customer_id=b.user_id AND cp.blacklisted=1) AS customer_blacklisted,
                      EXISTS(SELECT 1 FROM customer_profiles cp WHERE cp.owner_id=v.owner_id AND cp.customer_id=b.user_id AND cp.vip=1) AS customer_vip,
                      (SELECT bc.name FROM business_clients bc WHERE bc.id=b.business_client_id) AS business_name
               FROM bookings b
               JOIN vehicles v ON v.id=b.vehicle_id
               JOIN users u ON u.id=b.user_id WHERE v.owner_id=? {driver_filter} ORDER BY b.id DESC""",
            (fleet_owner_id(),) + ((user["id"],) if is_team_driver() else ()),
        ).fetchall()
    else:
        rows = db.execute(
            """SELECT b.*, v.name AS vehicle_name, v.plate, u.name AS customer_name, u.phone AS customer_phone,
                      (SELECT dr.name FROM users dr WHERE dr.id=b.assigned_driver_id) AS driver_name,
                      EXISTS(SELECT 1 FROM customer_reviews cr WHERE cr.booking_id=b.id) AS customer_reviewed,
                      (SELECT COUNT(*) FROM inspections i WHERE i.booking_id=b.id AND i.customer_response='contestada') AS inspections_contested,
                      EXISTS(SELECT 1 FROM payments p WHERE p.booking_id=b.id AND p.status='pendente' AND p.provider='manual') AS payment_in_review
               FROM bookings b
               JOIN vehicles v ON v.id=b.vehicle_id
               JOIN users u ON u.id=b.user_id ORDER BY b.id DESC"""
        ).fetchall()
    return jsonify([row_to_dict(r) for r in rows])


def apply_coupon(db, code, subtotal):
    """Valida um código de cupão e devolve (desconto, erro). A utilização só é contada quando
    a reserva é PAGA (ver _confirm_payment) — reservas abandonadas não gastam o cupão."""
    if not code:
        return 0, None
    coupon = db.execute("SELECT * FROM coupons WHERE code=? AND active=1", (code.strip().upper(),)).fetchone()
    if not coupon:
        return 0, "Código de cupão inválido ou inativo."
    if coupon["valid_until"] and coupon["valid_until"] < datetime.date.today().isoformat():
        return 0, "Este cupão já expirou."
    if coupon["max_uses"] is not None and coupon["used_count"] >= coupon["max_uses"]:
        return 0, "Este cupão já atingiu o limite de utilizações."
    if coupon["discount_type"] == "percentagem":
        discount = round(subtotal * min(float(coupon["discount_value"]), 100) / 100, 2)
    else:
        discount = min(float(coupon["discount_value"]), subtotal)
    return discount, None


def parse_booking_dates(start_date, end_date, allow_past=False):
    """Valida as datas de uma reserva. Devolve (start, end, dias, erro)."""
    try:
        start = datetime.date.fromisoformat(str(start_date))
        end = datetime.date.fromisoformat(str(end_date))
    except ValueError:
        return None, None, 0, "Datas inválidas."
    if end <= start:
        return None, None, 0, "A data de fim tem de ser depois da data de início."
    if not allow_past and start < datetime.date.today():
        return None, None, 0, "A data de início não pode ser no passado."
    if (end - start).days > 365:
        return None, None, 0, "Uma reserva não pode ter mais de 365 dias."
    return start, end, (end - start).days, None


# Veículos ocupados num período [início, devolução): reservas ativas OU dias bloqueados pelo Dono.
# Reservas: o dia de devolução fica livre para o cliente seguinte. Bloqueios: os dias "de" e "até"
# estão ambos indisponíveis (até inclusive). Parâmetros: (fim, início, fim, início).
BUSY_VEHICLES_SQL = (
    "SELECT vehicle_id FROM bookings WHERE status IN ('pendente','confirmada','em_curso') "
    "AND start_date < ? AND end_date > ? "
    "UNION SELECT vehicle_id FROM vehicle_blocks WHERE start_date < ? AND end_date >= ?"
)


VEHICLE_LOCK = 7101   # espaço dos bloqueios por veículo (pg_advisory_xact_lock)


def lock_vehicle_dates(db, vehicle_id):
    """Serializa, por veículo, "verificar se as datas estão livres → gravar". Sem isto, dois pedidos ao mesmo tempo
    podiam ambos ver as datas livres e ficar com o mesmo carro. Liberta-se no commit/rollback (ou no fim do pedido)."""
    if hasattr(db, "lock"):
        db.lock(VEHICLE_LOCK, vehicle_id)


def vehicle_has_overlap(db, vehicle_id, start_date, end_date, exclude_booking_id=None):
    """True se o período pedido colide com uma reserva ativa (pendente/confirmada/em curso) ou com
    dias bloqueados pelo Dono. Um dia de devolução pode ser o dia de levantamento da reserva seguinte."""
    q = ("SELECT 1 FROM bookings WHERE vehicle_id=? AND status IN ('pendente','confirmada','em_curso') "
         "AND start_date < ? AND end_date > ?")
    params = [vehicle_id, str(end_date), str(start_date)]
    if exclude_booking_id:
        q += " AND id != ?"
        params.append(exclude_booking_id)
    if db.execute(q + " LIMIT 1", params).fetchone() is not None:
        return True
    return vehicle_block_overlap(db, vehicle_id, start_date, end_date) is not None


def vehicle_block_overlap(db, vehicle_id, start_date, end_date):
    return db.execute("SELECT * FROM vehicle_blocks WHERE vehicle_id=? AND start_date < ? AND end_date >= ? LIMIT 1",
                      (vehicle_id, str(end_date), str(start_date))).fetchone()


_last_expire_check = 0.0


def expire_stale_bookings(db, force=False):
    """Cancela reservas por pagar há mais de PENDING_BOOKING_HOURS, para não bloquearem as datas
    do veículo para sempre. Não toca em reservas com um pagamento ainda em verificação.
    Corre no máximo 1 vez por minuto (por processo) — não precisa de ser a cada pedido."""
    global _last_expire_check
    if not force and time.time() - _last_expire_check < 60:
        return
    _last_expire_check = time.time()
    cutoff = (datetime.datetime.utcnow() - datetime.timedelta(hours=PENDING_BOOKING_HOURS)).strftime("%Y-%m-%d %H:%M:%S")
    waiting_owner = "('aguarda')" if billing_active() else "('aguarda','')"
    stale = db.execute(
        f"SELECT id, user_id FROM bookings WHERE status='pendente' AND COALESCE(owner_decision,'') NOT IN {waiting_owner} "
        "AND COALESCE(owner_decided_at, created_at) < ? "
        "AND NOT EXISTS (SELECT 1 FROM payments p WHERE p.booking_id=bookings.id AND p.status IN ('pendente','concluido'))",
        (cutoff,),
    ).fetchall()
    for b in stale:
        db.execute("UPDATE bookings SET status='cancelada', cancel_reason=?, cancelled_by='sistema', cancelled_from='pendente' "
                   "WHERE id=? AND status='pendente'", ("Cancelada automaticamente: pagamento não recebido a tempo.", b["id"]))
        db.execute("INSERT INTO notifications (user_id, title, message, type) VALUES (?,?,?,?)",
                   (b["user_id"], "Reserva expirada",
                    f"A reserva #{b['id']} foi cancelada porque o pagamento não foi feito a tempo.", "alerta"))
    # pedidos a que o Dono não respondeu a tempo
    owner_cutoff = (datetime.datetime.utcnow() - datetime.timedelta(hours=OWNER_RESPONSE_HOURS)).strftime("%Y-%m-%d %H:%M:%S")
    unanswered = db.execute(
        f"SELECT id, user_id FROM bookings WHERE status='pendente' AND COALESCE(owner_decision,'') IN {waiting_owner} AND created_at < ?",
        (owner_cutoff,)).fetchall()
    for b in unanswered:
        db.execute("UPDATE bookings SET status='cancelada', owner_decision='recusado', cancel_reason=?, cancelled_by='sistema', "
                   "cancelled_from='pendente' WHERE id=? AND status='pendente'", ("O Dono não respondeu ao pedido a tempo.", b["id"]))
        db.execute("INSERT INTO notifications (user_id, title, message, type) VALUES (?,?,?,?)",
                   (b["user_id"], "Pedido sem resposta",
                    f"O Dono não respondeu ao pedido #{b['id']} a tempo e o pedido foi cancelado. Não foi cobrado nada — "
                    f"experimente outro veículo no SmartMatch.", "alerta"))
    if stale or unanswered:
        db.commit()


def booking_amount_due(booking):
    """Total a pagar por uma reserva: aluguer − desconto + motorista + entrega + caução.
    Fonte única deste cálculo (reserva, pagamento, comprovativo)."""
    return round(booking["total_price"] - (booking["discount_amount"] or 0) + (booking["driver_fee_amount"] or 0)
                 + (booking["delivery_fee"] or 0) + (booking["deposit_amount"] or 0) + (_extras_of(booking) or 0), 2)


def fleet_tariffs(db, owner_id):
    """Épocas ativas, extras/seguros ativos e política de aluguer de uma frota (Fase F)."""
    seasons = [row_to_dict(r) for r in db.execute(
        "SELECT * FROM rate_seasons WHERE owner_id=? AND active=1 ORDER BY start_date, id", (owner_id,)).fetchall()]
    extras = [row_to_dict(r) for r in db.execute(
        "SELECT * FROM rental_extras WHERE owner_id=? AND active=1 ORDER BY kind, price, name", (owner_id,)).fetchall()]
    pol = db.execute("SELECT * FROM rental_policies WHERE owner_id=?", (owner_id,)).fetchone()
    return seasons, extras, (row_to_dict(pol) if pol else None)


def priced_rental(db, vehicle, start, end, price_per_day=None, seasons=None):
    """Valor do aluguer com as épocas da frota. Devolve (total, nota, detalhe)."""
    if seasons is None:
        seasons = fleet_tariffs(db, vehicle["owner_id"])[0]
    price = float(price_per_day) if price_per_day is not None else float(vehicle["price_per_day"])
    return tariffs.season_total(price, start, end, seasons, vehicle["id"])


def save_booking_extras(db, bid, lines):
    for x in lines:
        db.execute("INSERT INTO booking_extras (booking_id, extra_id, kind, name, price, charge, qty, amount, excess_amount) "
                   "VALUES (?,?,?,?,?,?,?,?,?)", (bid, x["extra_id"], x["kind"], x["name"], x["price"], x["charge"],
                                                  x["qty"], x["amount"], x["excess_amount"]))
    total = round(sum(x["amount"] for x in lines), 2)
    db.execute("UPDATE bookings SET extras_amount=? WHERE id=?", (total, bid))
    return total


def recompute_booking_extras(db, bid, days):
    """Datas mudaram: os extras "por dia" acompanham os dias (atualiza as linhas, não apaga)."""
    rows = [row_to_dict(r) for r in db.execute("SELECT * FROM booking_extras WHERE booking_id=?", (bid,)).fetchall()]
    for x in tariffs.recompute_lines(rows, days):
        db.execute("UPDATE booking_extras SET amount=? WHERE id=?", (x["amount"], x["id"]))
    total = round(sum(x["amount"] for x in tariffs.recompute_lines(rows, days)), 2)
    db.execute("UPDATE bookings SET extras_amount=? WHERE id=?", (total, bid))
    return total


def _parse_day(value):
    try:
        return datetime.date.fromisoformat(str(value)[:10]) if value else None
    except ValueError:
        return None


def _extras_of(booking):
    try:
        return float(booking["extras_amount"] or 0)
    except (KeyError, IndexError, TypeError):
        return 0.0


def release_vehicle_if_idle(db, vehicle_id):
    """Volta a pôr o veículo 'disponível' se não houver nenhuma viagem em curso nele."""
    busy = db.execute("SELECT 1 FROM bookings WHERE vehicle_id=? AND status='em_curso' LIMIT 1", (vehicle_id,)).fetchone()
    if not busy:
        db.execute("UPDATE vehicles SET status='disponivel' WHERE id=? AND status='alugado'", (vehicle_id,))


def reverse_booking_revenue(db, booking, reason):
    """Ao cancelar uma reserva já paga, anula no ledger o que tinha sido creditado ao Dono e à
    plataforma (lançamentos de débito — nunca se apagam registos). O reembolso ao cliente é
    feito pelo Admin fora da plataforma; fica um aviso para ele."""
    credits = db.execute(
        "SELECT account_type, owner_id, SUM(CASE WHEN direction='credit' THEN amount ELSE -amount END) AS net "
        "FROM ledger_entries WHERE booking_id=? GROUP BY account_type, owner_id", (booking["id"],),
    ).fetchall()
    now_str = datetime.datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
    reversed_any = False
    for c in credits:
        if c["net"] and c["net"] > 0:
            db.execute(
                "INSERT INTO ledger_entries (account_type,owner_id,booking_id,direction,amount,notes,created_at) "
                "VALUES (?,?,?,'debit',?,?,?)",
                (c["account_type"], c["owner_id"], booking["id"], round(c["net"], 2),
                 f"Anulação — reserva #{booking['id']} cancelada ({reason})", now_str),
            )
            reversed_any = True
    paid = db.execute("SELECT COALESCE(SUM(amount),0) s FROM payments WHERE booking_id=? AND status='concluido'",
                      (booking["id"],)).fetchone()["s"]
    return reversed_any, float(paid or 0)


@app.post("/api/bookings")
@require_roles("cliente")
def create_booking():
    data = request.get_json(force=True)
    vehicle_id = data.get("vehicle_id")
    start_date, end_date = data.get("start_date"), data.get("end_date")
    if not all([vehicle_id, start_date, end_date]):
        return jsonify({"error": "Faltam dados da reserva."}), 400
    start, end, days, date_error = parse_booking_dates(start_date, end_date)
    if date_error:
        return jsonify({"error": date_error}), 400
    start_date, end_date = start.isoformat(), end.isoformat()
    if not g.current_user["phone"]:
        raise ValidationError("Antes de reservar, indique o seu telefone em Perfil (o Dono precisa de o contactar).", "phone")
    db = get_db()
    expire_stale_bookings(db)
    vehicle = db.execute("SELECT v.* FROM vehicles v WHERE v.id=?" + PUBLIC_VEHICLE_SQL, (int(vehicle_id),)).fetchone()
    if not vehicle:
        return jsonify({"error": "Este veículo não está disponível para reserva."}), 404
    if prepaid_blocked(db, vehicle["owner_id"]) or is_blacklisted(db, vehicle["owner_id"], g.current_user["id"]):
        # lista negra da frota: a mesma mensagem neutra (o cliente não fica a saber das notas privadas da frota)
        return jsonify({"error": "Este veículo não está a aceitar pedidos de momento. Escolha outro veículo."}), 409
    lock_vehicle_dates(db, vehicle["id"])
    if vehicle_has_overlap(db, vehicle["id"], start_date, end_date):
        return jsonify({"error": "O veículo já está reservado (total ou parcialmente) nessas datas. "
                                  "Escolha outras datas ou outro veículo."}), 409

    # "Com/sem motorista" é uma escolha do cliente no momento da reserva, mas só é possível
    # escolher "com motorista" se o próprio veículo oferecer essa opção (definida pelo Dono
    # ao publicar o veículo, com o preço extra correspondente).
    wants_driver = data.get("with_driver") in (None, 1, "1", True)
    with_driver = 1 if (wants_driver and vehicle["with_driver"]) else 0
    driver_license = None
    if with_driver == 0:
        raw_license = data.get("driver_license_number") or g.current_user["license_number"]
        if not raw_license:
            raise ValidationError("Para reservar sem motorista é obrigatório indicar a carta de condução do condutor.",
                                  "driver_license_number")
        driver_license = v_document("carta_conducao", raw_license, "driver_license_number")

    # Fase F: épocas, extras/seguro e regras do condutor da frota
    f_seasons, f_extras, f_policy = fleet_tariffs(db, vehicle["owner_id"])
    extra_lines = tariffs.choose_extras(f_extras, data.get("extras"), data.get("insurance_id"), days)
    birth = _parse_day(data.get("birth_date")) or _parse_day(g.current_user["birth_date"])
    lic_at = _parse_day(data.get("license_issued_at")) or _parse_day(g.current_user["license_issued_at"])
    if data.get("birth_date") and not _parse_day(data.get("birth_date")):
        raise ValidationError("Indique a data de nascimento (dia/mês/ano).", "birth_date")
    if birth and not (datetime.date(1920, 1, 1) <= birth <= datetime.date.today()):
        raise ValidationError("A data de nascimento não parece certa.", "birth_date")
    if lic_at and not (datetime.date(1940, 1, 1) <= lic_at <= datetime.date.today()):
        raise ValidationError("A data de emissão da carta não parece certa.", "license_issued_at")
    if with_driver == 0:
        problem = tariffs.check_driver(f_policy, birth, lic_at, start)
        if problem:
            raise ValidationError(*problem)
    if birth and birth != _parse_day(g.current_user["birth_date"]):
        db.execute("UPDATE users SET birth_date=? WHERE id=?", (birth.isoformat(), g.current_user["id"]))
    if lic_at and lic_at != _parse_day(g.current_user["license_issued_at"]):
        db.execute("UPDATE users SET license_issued_at=? WHERE id=?", (lic_at.isoformat(), g.current_user["id"]))

    total, season_note, _sd = priced_rental(db, vehicle, start, end, seasons=f_seasons)
    deposit = round(DEPOSIT_DAYS * vehicle["price_per_day"], 2)
    # o preço com motorista é um extra por dia, definido pelo próprio Dono no veículo —
    # comunica-se ao Dono e ao Cliente exatamente o mesmo valor, para não haver surpresas.
    driver_fee_amount = round(days * vehicle["driver_fee_per_day"], 2) if with_driver and vehicle["driver_fee_per_day"] else 0

    # sem cobrança pela plataforma o cliente paga ao Dono: um cupão da RideMatch sairia do bolso do Dono
    coupon_code = ((data.get("coupon_code") or "").strip().upper() or None) if billing_active() else None
    discount, coupon_error = apply_coupon(db, coupon_code, total)
    if coupon_error:
        return jsonify({"error": coupon_error}), 400

    delivery_requested = bool(data.get("delivery_requested"))
    delivery_address = v_place(data.get("delivery_address"), "delivery_address",
                               "a morada de entrega (rua, número/bairro e cidade)", min_len=10, max_len=300) \
        if delivery_requested else None
    delivery_fee = DELIVERY_FEE if delivery_requested else 0
    pickup_location = v_place(data.get("pickup_location") or vehicle["location"], "pickup_location",
                              "o local de levantamento", min_len=3)
    dropoff_location = v_place(data.get("dropoff_location") or pickup_location, "dropoff_location",
                               "o local de devolução", min_len=3)

    if data.get("accept_contract") not in (True, 1, "1", "true"):
        raise ValidationError("Leia e aceite o contrato de aluguer para continuar.", "accept_contract")
    ensure_contract_template(db)
    contract_version = current_contract_template(db)["version"]

    # "Aprovo cada pedido": a reserva fica à espera do Dono e o pagamento só abre depois de aceite.
    # Com a faturação desligada não há pagamento pela plataforma: TODAS as reservas são pedidos que o Dono confirma.
    needs_approval = (vehicle["reservation_mode"] or "instant") == "request" or not billing_active()
    if with_driver == 0 and not g.current_user["license_number"]:
        db.execute("UPDATE users SET license_number=? WHERE id=?", (driver_license, g.current_user["id"]))
    cur = db.execute(
        """INSERT INTO bookings (user_id,vehicle_id,start_date,end_date,total_price,pickup_location,
                                  dropoff_location,delivery_requested,delivery_address,delivery_fee,
                                  coupon_code,discount_amount,deposit_amount,with_driver,driver_license_number,
                                  driver_fee_amount,owner_decision,contract_version,contract_accepted_at,source,season_note)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'online',?)""",
        (g.current_user["id"], vehicle["id"], start_date, end_date, total, pickup_location,
         dropoff_location, int(delivery_requested), delivery_address, delivery_fee,
         coupon_code if discount else None, discount, deposit, with_driver, driver_license, driver_fee_amount,
         "aguarda" if needs_approval else None, contract_version,
         datetime.datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"), season_note),
    )
    booking_id = cur.lastrowid
    extras_total = save_booking_extras(db, booking_id, extra_lines)
    db.commit()
    log_action(g.current_user["id"], "reserva_criada", f"veiculo id={vehicle['id']} reserva id={booking_id}")
    driver_label = (f"com motorista (+MT {driver_fee_amount:,.0f})" if with_driver
                    else "sem motorista")
    if needs_approval:
        notify(g.current_user["id"], "Pedido enviado ao Dono",
               f"O seu pedido para {vehicle['name']} ({start_date} a {end_date}) foi enviado. O Dono tem "
               f"{OWNER_RESPONSE_HOURS:.0f} horas para responder; "
               + ("só paga depois de ele aceitar." if billing_active()
                  else "quando ele confirmar, combina o pagamento diretamente com ele."), "info")
        notify_team(vehicle["owner_id"], "Novo pedido de reserva",
               f"{g.current_user['name']} pediu {vehicle['name']} de {start_date} a {end_date} — {driver_label}. "
               f"Aceite ou recuse em Reservas (tem {OWNER_RESPONSE_HOURS:.0f} horas).", "alerta")
    else:
        notify(g.current_user["id"], "Reserva criada",
               f"A sua reserva de {vehicle['name']} ({driver_label}) aguarda pagamento para ser confirmada.", "alerta")
        notify_team(vehicle["owner_id"], "Nova reserva",
               f"{g.current_user['name']} reservou {vehicle['name']} de {start_date} a {end_date} — {driver_label}. "
               f"Fica confirmada quando for paga.", "info")
    grand_total = round(total - discount + delivery_fee + deposit + driver_fee_amount + extras_total, 2)
    return jsonify({"id": booking_id, "total_price": total, "deposit_amount": deposit,
                     "discount_amount": discount, "delivery_fee": delivery_fee,
                     "with_driver": with_driver, "driver_fee_amount": driver_fee_amount,
                     "grand_total": grand_total, "status": "pendente", "extras_amount": extras_total,
                     "season_note": season_note,
                     "requires_owner_approval": needs_approval, "billing_active": billing_active()}), 201


@app.put("/api/bookings/<int:bid>/dates")
@require_roles("cliente")
def update_booking_dates(bid):
    data = request.get_json(force=True)
    start, end, days, date_error = parse_booking_dates(data.get("start_date"), data.get("end_date"))
    if date_error:
        return jsonify({"error": date_error}), 400
    start_date, end_date = start.isoformat(), end.isoformat()
    db = get_db()
    booking = db.execute("SELECT * FROM bookings WHERE id=?", (bid,)).fetchone()
    if not booking or booking["user_id"] != g.current_user["id"]:
        return jsonify({"error": "Reserva não encontrada."}), 404
    if booking["status"] != "pendente":
        return jsonify({"error": "Só pode alterar as datas de uma reserva ainda não paga."}), 409
    if booking["owner_decision"] in ("aguarda", "aceite"):
        return jsonify({"error": "Este pedido é avaliado pelo Dono para as datas indicadas. Para outras datas, "
                                  "cancele e faça um novo pedido."}), 409
    if db.execute("SELECT 1 FROM payments WHERE booking_id=? AND status='pendente'", (bid,)).fetchone():
        return jsonify({"error": "Há um pagamento desta reserva em verificação — não é possível alterar as datas agora."}), 409
    lock_vehicle_dates(db, booking["vehicle_id"])
    if vehicle_has_overlap(db, booking["vehicle_id"], start_date, end_date, exclude_booking_id=bid):
        return jsonify({"error": "O veículo já está reservado nessas datas."}), 409
    vehicle = db.execute("SELECT * FROM vehicles WHERE id=?", (booking["vehicle_id"],)).fetchone()
    total, season_note, _sd = priced_rental(db, vehicle, start, end)
    db.execute("UPDATE bookings SET season_note=? WHERE id=?", (season_note, bid))
    recompute_booking_extras(db, bid, days)
    driver_fee_amount = round(days * vehicle["driver_fee_per_day"], 2) \
        if booking["with_driver"] and vehicle["driver_fee_per_day"] else 0
    discount, coupon_error = apply_coupon(db, booking["coupon_code"], total)
    if coupon_error:
        discount = 0  # o cupão deixou de ser válido entretanto — reserva continua, sem desconto
    db.execute(
        "UPDATE bookings SET start_date=?, end_date=?, total_price=?, driver_fee_amount=?, discount_amount=? WHERE id=?",
        (start_date, end_date, total, driver_fee_amount, discount, bid),
    )
    db.commit()
    log_action(g.current_user["id"], "reserva_alterada", f"id={bid} novas datas {start_date}–{end_date}")
    updated = db.execute("SELECT * FROM bookings WHERE id=?", (bid,)).fetchone()
    return jsonify({"ok": True, "total_price": total, "grand_total": booking_amount_due(updated)})


def _cancel_booking_effects(db, booking, actor, reason):
    """Efeitos comuns de cancelar uma reserva (pelo cliente, Dono ou Admin)."""
    by = {"cliente": "cliente", "operador": "dono", "admin": "admin"}.get(actor["role"] if actor else None, "sistema")
    db.execute("UPDATE bookings SET status='cancelada', cancel_reason=?, cancelled_by=?, cancelled_from=? WHERE id=?",
               (reason or "", by, booking["status"], booking["id"]))
    # pagamentos ainda em verificação deixam de fazer sentido
    db.execute("UPDATE payments SET status='falhado', error='Reserva cancelada' WHERE booking_id=? AND status='pendente'",
               (booking["id"],))
    reversed_any, paid = (False, 0.0)
    if booking["status"] in ("confirmada", "em_curso"):
        reversed_any, paid = reverse_booking_revenue(db, booking, reason or "cancelamento")
    release_vehicle_if_idle(db, booking["vehicle_id"])
    db.commit()
    if paid > 0:
        notify_role("admin", "Reembolso a processar",
                    f"A reserva #{booking['id']} foi cancelada depois de paga (MT {paid:,.2f}). "
                    f"Processe o reembolso ao cliente e a caução.", "alerta")
    return paid


@app.put("/api/bookings/<int:bid>/cancel")
@require_roles("cliente", "admin", "operador")
def cancel_booking(bid):
    data = request.get_json(force=True, silent=True) or {}
    db = get_db()
    booking = db.execute("SELECT b.*, v.owner_id AS vehicle_owner_id, v.name AS vehicle_name FROM bookings b "
                         "JOIN vehicles v ON v.id=b.vehicle_id WHERE b.id=?", (bid,)).fetchone()
    if not booking:
        return jsonify({"error": "Reserva não encontrada."}), 404
    user = g.current_user
    if user["role"] == "cliente" and booking["user_id"] != user["id"]:
        return jsonify({"error": "Esta reserva não lhe pertence."}), 403
    if user["role"] == "operador" and not operator_can_see_booking(booking, user):
        return jsonify({"error": "Esta reserva não é de um veículo seu."}), 403
    if booking["status"] in ("concluida", "cancelada"):
        return jsonify({"error": "Esta reserva já não pode ser cancelada."}), 409
    if user["role"] == "cliente" and booking["status"] == "em_curso":
        return jsonify({"error": "A viagem já começou — fale com o Dono pelo chat para terminar a reserva."}), 409
    reason = (data.get("reason") or "").strip()[:300]
    fee = 0.0
    if user["role"] == "cliente":
        fee, _pol = _cancel_fee_for(db, booking)
    paid = _cancel_booking_effects(db, booking, user, reason)
    if fee:
        db.execute("UPDATE bookings SET cancellation_fee=?, fee_kind='cancelamento', fee_status='pendente' WHERE id=?", (fee, bid))
        booking_event(db, bid, "taxa_cancelamento", f"MT {fee:.2f} pela política de cancelamento da frota")
        db.commit()
    if user["role"] != "cliente" and data.get("refund_amount") not in (None, ""):
        refund = v_number(data.get("refund_amount"), "refund_amount", "o valor a devolver (MT)", 0, 10_000_000)
        db.execute("UPDATE bookings SET refund_amount=? WHERE id=?", (refund, bid))
        booking_event(db, bid, "cancelada", f"a devolver MT {refund:.2f}; {reason}")
        db.commit()
    log_action(user["id"], "reserva_cancelada", f"id={bid}")
    refund_note = (f" O valor pago (MT {paid:,.2f}) será devolvido pela equipa RideMatch." if paid > 0 else "")
    if user["role"] != "cliente":
        notify(booking["user_id"], "Reserva cancelada",
               f"A sua reserva de {booking['vehicle_name']} foi cancelada.{refund_note}", "alerta")
    else:
        notify_team(booking["vehicle_owner_id"], "Reserva cancelada pelo cliente",
               f"A reserva #{bid} ({booking['vehicle_name']}) foi cancelada pelo cliente."
               + (f" Pela sua política de cancelamento, o cliente deve MT {fee:,.2f}.".replace(",", " ") if fee else ""), "alerta")
        if paid > 0:
            notify(user["id"], "Reserva cancelada", f"A sua reserva foi cancelada.{refund_note}", "info")
    return jsonify({"ok": True, "refund_due": paid, "cancellation_fee": fee})


@app.put("/api/bookings/<int:bid>/decision")
@require_roles("admin", "operador")
def booking_decision(bid):
    """O Dono aceita ou recusa um pedido de reserva (veículos em "aprovo cada pedido")."""
    data = request.get_json(force=True, silent=True) or {}
    decision = data.get("decision")
    note = clean_text(data.get("note"), 300) or None
    if decision not in ("aceite", "recusado"):
        raise ValidationError("Escolha aceitar ou recusar.", "decision")
    db = get_db()
    booking, err = _booking_for_viewer(db, bid)
    if err:
        return err
    pending_states = ("aguarda",) if billing_active() else ("aguarda", None, "aceite")
    if booking["status"] != "pendente" or booking["owner_decision"] not in pending_states:
        return jsonify({"error": "Este pedido já foi respondido ou já não está pendente."}), 409
    now_str = datetime.datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
    if decision == "aceite" and not billing_active():
        lock_vehicle_dates(db, booking["vehicle_id"])
        fresh = db.execute("SELECT status, owner_decision FROM bookings WHERE id=?", (bid,)).fetchone()
        if fresh["status"] != "pendente" or fresh["owner_decision"] not in pending_states:
            return jsonify({"error": "Este pedido já foi respondido ou já não está pendente."}), 409
        if vehicle_has_overlap(db, booking["vehicle_id"], booking["start_date"], booking["end_date"], exclude_booking_id=bid):
            return jsonify({"error": "O veículo já tem outra reserva confirmada nessas datas."}), 409
        db.execute("UPDATE bookings SET status='confirmada', owner_decision='aceite', owner_decided_at=?, owner_decision_note=? "
                   "WHERE id=? AND status='pendente'", (now_str, note, bid))
        db.commit()
        total = booking_amount_due(booking)
        notify(booking["user_id"], "Reserva confirmada pelo Dono",
               f"O Dono confirmou a reserva de {booking['vehicle_name']} ({booking['start_date']} a {booking['end_date']})."
               f"{' Mensagem: ' + note if note else ''} O pagamento (MT {total:,.2f}, incluindo a caução) é combinado "
               f"diretamente com o Dono — a RideMatch não cobra nada nesta fase.".replace(",", " "), "sucesso")
        log_action(g.current_user["id"], "pedido_respondido", f"reserva id={bid} -> confirmada (sem pagamento pela plataforma)")
        return jsonify({"ok": True, "decision": decision, "status": "confirmada"})
    if decision == "aceite":
        db.execute("UPDATE bookings SET owner_decision='aceite', owner_decided_at=?, owner_decision_note=? "
                   "WHERE id=? AND owner_decision='aguarda'", (now_str, note, bid))
        db.commit()
        notify(booking["user_id"], "Pedido aceite — já pode pagar",
               f"O Dono aceitou o seu pedido de {booking['vehicle_name']} ({booking['start_date']} a {booking['end_date']})."
               f"{' Mensagem: ' + note if note else ''} Pague em {PENDING_BOOKING_HOURS:.0f} horas para confirmar a reserva.",
               "sucesso")
    else:
        db.execute("UPDATE bookings SET status='cancelada', owner_decision='recusado', owner_decided_at=?, cancelled_by='dono', "
                   "cancelled_from='pendente', owner_decision_note=?, cancel_reason=? WHERE id=? AND status='pendente'",
                   (now_str, note, "Recusado pelo Dono" + (f": {note}" if note else ""), bid))
        db.commit()
        notify(booking["user_id"], "Pedido não aceite",
               f"O Dono não pôde aceitar o pedido de {booking['vehicle_name']}.{' Motivo: ' + note if note else ''} "
               f"Não foi cobrado nada — o SmartMatch pode sugerir alternativas.", "alerta")
    log_action(g.current_user["id"], "pedido_respondido", f"reserva id={bid} -> {decision}")
    return jsonify({"ok": True, "decision": decision})


def operator_can_see_booking(booking, user):
    """Reserva de um veículo da frota em que o operador trabalha; o motorista só as que lhe foram atribuídas."""
    if booking["vehicle_owner_id"] != fleet_owner_id(user):
        return False
    if is_team_driver(user):
        return booking["assigned_driver_id"] == user["id"]
    return True


def _booking_for_viewer(db, bid):
    """Devolve (booking, erro) garantindo que quem pede é o cliente da reserva, o Dono do
    veículo ou um Admin — nunca outro cliente ou outro Dono."""
    booking = db.execute(
        """SELECT b.*, v.name AS vehicle_name, v.plate, v.category, v.owner_id AS vehicle_owner_id,
                  u.name AS customer_name, u.email AS customer_email
           FROM bookings b JOIN vehicles v ON v.id=b.vehicle_id JOIN users u ON u.id=b.user_id
           WHERE b.id=?""", (bid,)
    ).fetchone()
    if not booking:
        return None, (jsonify({"error": "Reserva não encontrada."}), 404)
    user = g.current_user
    if user["role"] == "cliente" and booking["user_id"] != user["id"]:
        return None, (jsonify({"error": "Esta reserva não lhe pertence."}), 403)
    if user["role"] == "operador" and not operator_can_see_booking(booking, user):
        return None, (jsonify({"error": "Esta reserva não é de um veículo seu."}), 403)
    return booking, None


@app.get("/api/bookings/<int:bid>/receipt")
@require_roles("cliente", "admin", "operador")
def booking_receipt(bid):
    db = get_db()
    booking, err = _booking_for_viewer(db, bid)
    if err:
        return err
    payments = db.execute(
        "SELECT * FROM payments WHERE booking_id=? ORDER BY id DESC", (bid,)
    ).fetchall()
    b = row_to_dict(booking)
    b["amount_due"] = booking_amount_due(booking)
    b["extras"] = [row_to_dict(x) for x in db.execute(
        "SELECT name, kind, qty, charge, amount, excess_amount FROM booking_extras WHERE booking_id=? ORDER BY kind, id", (bid,)).fetchall()]
    if g.current_user["role"] == "operador":
        b.pop("customer_email", None)
    return jsonify({"booking": b, "payments": [row_to_dict(p) for p in payments]})


BOOKING_TRANSITIONS = {
    # estado atual -> estados para onde o Dono pode mudar (o Admin pode tudo)
    "pendente": ("cancelada",),
    "confirmada": ("em_curso", "cancelada"),
    "em_curso": ("concluida",),
    "concluida": (),
    "cancelada": (),
}


@app.put("/api/bookings/<int:bid>/status")
@require_roles("admin", "operador")
def update_booking_status(bid):
    data = request.get_json(force=True)
    status = data.get("status")
    valid = ("pendente", "confirmada", "em_curso", "concluida", "cancelada")
    if status not in valid:
        return jsonify({"error": "Estado inválido."}), 400
    db = get_db()
    booking = db.execute("SELECT b.*, v.owner_id AS vehicle_owner_id, v.lat AS vehicle_lat, v.lng AS vehicle_lng, "
                         "v.name AS vehicle_name FROM bookings b JOIN vehicles v ON v.id=b.vehicle_id WHERE b.id=?",
                         (bid,)).fetchone()
    if not booking:
        return jsonify({"error": "Reserva não encontrada."}), 404
    is_admin = g.current_user["role"] == "admin"
    if not is_admin and not operator_can_see_booking(booking, g.current_user):
        return jsonify({"error": "Sem permissão para alterar esta reserva."}), 403
    if status == booking["status"]:
        return jsonify({"ok": True, "status": status})
    if not is_admin and status not in BOOKING_TRANSITIONS.get(booking["status"], ()):
        # um Dono não pode, por ex., marcar como "confirmada" uma reserva que não foi paga
        return jsonify({"error": f"Não é possível passar de '{STATUS_LABEL_PT.get(booking['status'])}' para "
                                  f"'{STATUS_LABEL_PT.get(status)}'. Uma reserva só fica confirmada quando é paga."}), 409
    if status == "cancelada" and not has_perm("bookings.manage"):
        return jsonify({"error": "A sua função na equipa não permite cancelar reservas."}), 403
    if status == "cancelada":
        paid = _cancel_booking_effects(db, booking, g.current_user, (data.get("reason") or "").strip()[:300])
        log_action(g.current_user["id"], "reserva_atualizada", f"id={bid} -> cancelada")
        refund_note = f" O valor pago (MT {paid:,.2f}) será devolvido pela equipa RideMatch." if paid > 0 else ""
        notify(booking["user_id"], "Reserva cancelada",
               f"A sua reserva de {booking['vehicle_name']} foi cancelada.{refund_note}", "alerta")
        return jsonify({"ok": True, "status": status, "refund_due": paid})

    now_str = datetime.datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
    extra_sql, extra_params = "", []
    # Ao iniciar/concluir a viagem, grava a posição GPS do veículo NESSE momento (a
    # última recebida via "Partilhar GPS") — tal como um levantamento/devolução
    # registado num serviço de aluguer com condutor.
    if status == "em_curso":
        extra_sql = ", trip_started_at=?, trip_started_lat=?, trip_started_lng=?"
        extra_params = [now_str, booking["vehicle_lat"], booking["vehicle_lng"]]
    elif status == "concluida":
        extra_sql = ", trip_ended_at=?, trip_ended_lat=?, trip_ended_lng=?"
        extra_params = [now_str, booking["vehicle_lat"], booking["vehicle_lng"]]
    db.execute(f"UPDATE bookings SET status=?{extra_sql} WHERE id=?", [status] + extra_params + [bid])
    if status == "concluida":
        charge_prepaid_commission(db, bid)
    if status == "em_curso":
        db.execute("UPDATE vehicles SET status='alugado' WHERE id=?", (booking["vehicle_id"],))
    else:
        release_vehicle_if_idle(db, booking["vehicle_id"])
    db.commit()
    log_action(g.current_user["id"], "reserva_atualizada", f"id={bid} -> {status}")
    if status == "em_curso":
        msg = "A sua viagem começou! Pode acompanhar a localização do veículo ao vivo em 'Minhas reservas'."
    elif status == "concluida":
        msg = "A sua viagem terminou. Obrigado por usar a RideMatch — já pode avaliar o veículo."
    else:
        msg = f"O estado da sua reserva passou para '{STATUS_LABEL_PT.get(status, status)}'."
    notify(booking["user_id"], "Reserva atualizada", msg,
           "sucesso" if status in ("confirmada", "em_curso", "concluida") else "alerta")
    return jsonify({"ok": True, "status": status})


STATUS_LABEL_PT = {
    "pendente": "Pendente", "confirmada": "Confirmada", "em_curso": "Em curso",
    "concluida": "Concluída", "cancelada": "Cancelada",
}


@app.put("/api/bookings/<int:bid>/deposit")
@require_roles("admin", "operador")
def update_deposit(bid):
    data = request.get_json(force=True)
    status = data.get("status")
    if status not in ("devolvida", "retida"):
        return jsonify({"error": "Estado da caução inválido."}), 400
    db = get_db()
    booking = db.execute("SELECT b.*, v.owner_id AS vehicle_owner_id FROM bookings b "
                          "JOIN vehicles v ON v.id=b.vehicle_id WHERE b.id=?", (bid,)).fetchone()
    if not booking:
        return jsonify({"error": "Reserva não encontrada."}), 404
    if g.current_user["role"] != "admin" and booking["vehicle_owner_id"] != fleet_owner_id():
        return jsonify({"error": "Sem permissão para alterar esta reserva."}), 403
    if booking["status"] not in ("em_curso", "concluida"):
        return jsonify({"error": "A caução só é processada depois do levantamento do veículo."}), 409
    if status == "retida" and not (data.get("notes") or "").strip():
        return jsonify({"error": "Indique o motivo para reter a caução."}), 400
    db.execute(
        "UPDATE bookings SET deposit_status=?, deposit_notes=? WHERE id=?",
        (status, data.get("notes", ""), bid),
    )
    db.commit()
    log_action(g.current_user["id"], "caucao_atualizada", f"reserva id={bid} -> {status}")
    msg = "A sua caução foi devolvida na totalidade." if status == "devolvida" else \
          f"A sua caução foi retida: {data.get('notes','sem motivo indicado')}"
    notify(booking["user_id"], "Caução processada", msg, "sucesso" if status == "devolvida" else "alerta")
    return jsonify({"ok": True, "status": status})


# ---------------------------------------------------------------------------
# Inspeção digital (fotos de entrega e devolução do veículo)
# ---------------------------------------------------------------------------

@app.post("/api/bookings/<int:bid>/inspection")
@require_roles("admin", "operador")
def create_inspection(bid):
    """Inspeção de entrega/devolução: quilometragem, combustível, danos/observações e fotos.
    A quilometragem atualiza o conta-quilómetros do veículo (nunca para trás)."""
    db = get_db()
    booking, err = _booking_for_viewer(db, bid)
    if err:
        return err
    if booking["status"] not in ("confirmada", "em_curso", "concluida"):
        return jsonify({"error": "Só é possível registar inspeções de reservas pagas."}), 409
    insp_type = request.form.get("type")
    if insp_type not in ("entrega", "devolucao"):
        raise ValidationError("Escolha se é a entrega ou a devolução.", "type")
    if db.execute("SELECT 1 FROM inspections WHERE booking_id=? AND type=?", (bid, insp_type)).fetchone():
        return jsonify({"error": "Já existe uma inspeção de " + ("entrega" if insp_type == "entrega" else "devolução")
                                 + " para esta reserva. Se algo mudou, registe-o nas notas da devolução."}), 409
    iid, saved_files, odometer, fuel = _save_inspection(db, booking, insp_type, request.form, request.files)
    db.commit()
    log_action(g.current_user["id"], "inspecao_criada", f"reserva id={bid} tipo={insp_type} km={odometer} fotos={len(saved_files)}")
    notify(booking["user_id"], "Inspeção do veículo registada",
           f"Foi registada a inspeção de {('entrega' if insp_type == 'entrega' else 'devolução')} da reserva #{bid}: "
           f"{odometer:,} km, combustível {FUEL_LEVELS[fuel]}. Pode ver as fotos e notas em Minhas reservas.".replace(",", " "),
           "info")
    return jsonify({"id": iid, "photos": saved_files}), 201


def _save_inspection(db, booking, insp_type, form, files_in):
    """Grava uma vistoria (km, combustível, acessórios, danos, notas e fotos) e acerta o conta-quilómetros.
    Não faz commit. Devolve (id, fotos, km, combustível)."""
    bid = booking["id"]
    odometer = v_number(form.get("odometer"), "odometer", "a quilometragem (km)", 0, 3000000, integer=True)
    fuel = form.get("fuel_level")
    if fuel not in FUEL_LEVELS:
        raise ValidationError("Escolha o nível de combustível.", "fuel_level")
    notes = clean_text(form.get("notes"), 1000) or None
    damages = clean_text(form.get("damages"), 1000) or None
    accessories = sorted({a for a in form.getlist("accessories") if a in ACCESSORIES})
    if insp_type == "devolucao":
        delivery = db.execute("SELECT odometer FROM inspections WHERE booking_id=? AND type='entrega' "
                              "ORDER BY id DESC LIMIT 1", (bid,)).fetchone()
        if delivery and delivery["odometer"] is not None and odometer < int(delivery["odometer"]):
            raise ValidationError(f"A quilometragem da devolução não pode ser menor que a da entrega "
                                  f"({int(delivery['odometer']):,} km).".replace(",", " "), "odometer")
    files = [f for f in files_in.getlist("photos") if f and f.filename]
    if len(files) > 20:
        raise ValidationError("Máximo de 20 fotos por inspeção.", "photos")
    saved_files = []
    for f in files:
        content = f.read()
        kind = image_kind(content)
        if not kind:
            continue
        content, kind = optimize_image(content, 1600)
        filename = f"{uuid.uuid4().hex}.{kind}"
        store_file(os.path.join(UPLOAD_FOLDER, filename), content)
        saved_files.append(f"/uploads/inspections/{filename}")
    cur = db.execute(
        """INSERT INTO inspections (booking_id,type,odometer,fuel_level,notes,photos,created_by,accessories,damages)
           VALUES (?,?,?,?,?,?,?,?,?)""",
        (bid, insp_type, odometer, fuel, notes, json.dumps(saved_files), g.current_user["id"], json.dumps(accessories), damages),
    )
    db.execute("UPDATE vehicles SET odometer_km=? WHERE id=? AND (odometer_km IS NULL OR odometer_km < ?)",
               (odometer, booking["vehicle_id"], odometer))
    return cur.lastrowid, saved_files, odometer, fuel


FUEL_LEVELS = {"vazio": "reserva/vazio", "1/4": "1/4", "1/2": "1/2", "3/4": "3/4", "cheio": "cheio"}


@app.get("/api/bookings/<int:bid>/inspections")
@require_roles("cliente", "admin", "operador")
def list_inspections(bid):
    db = get_db()
    booking, err = _booking_for_viewer(db, bid)
    if err:
        return err
    rows = db.execute(
        "SELECT * FROM inspections WHERE booking_id=? ORDER BY id ASC", (bid,)
    ).fetchall()
    items = []
    for r in rows:
        d = row_to_dict(r)
        d["photos"] = json.loads(d["photos"] or "[]")
        try:
            acc = json.loads(d.get("accessories") or "[]")
        except ValueError:
            acc = []
        d["accessories"] = acc
        d["accessories_labels"] = [ACCESSORIES[a] for a in acc if a in ACCESSORIES]
        items.append(d)
    return jsonify(items)


# ---------------------------------------------------------------------------
# Avaliações
# ---------------------------------------------------------------------------

@app.post("/api/reviews")
@require_roles("cliente")
def create_review():
    data = request.get_json(force=True)
    booking_id = data.get("booking_id")
    try:
        rating = int(data.get("rating"))
    except (TypeError, ValueError):
        rating = None
    if not booking_id or rating not in (1, 2, 3, 4, 5):
        return jsonify({"error": "Indique a reserva e uma classificação de 1 a 5."}), 400
    db = get_db()
    booking = db.execute("SELECT * FROM bookings WHERE id=?", (booking_id,)).fetchone()
    if not booking or booking["user_id"] != g.current_user["id"]:
        return jsonify({"error": "Reserva não encontrada."}), 404
    if booking["status"] != "concluida":
        return jsonify({"error": "Só pode avaliar reservas já concluídas."}), 409
    existing = db.execute("SELECT id FROM reviews WHERE booking_id=?", (booking_id,)).fetchone()
    if existing:
        return jsonify({"error": "Já avaliou esta reserva."}), 409
    db.execute(
        "INSERT INTO reviews (booking_id,user_id,vehicle_id,rating,comment) VALUES (?,?,?,?,?)",
        (booking_id, g.current_user["id"], booking["vehicle_id"], rating, (data.get("comment") or "").strip()[:1000]),
    )
    db.commit()
    log_action(g.current_user["id"], "avaliacao_criada", f"reserva id={booking_id} nota={rating}")
    notify_role("admin", "Nova avaliação", f"{g.current_user['name']} deu {rating}★ a uma reserva concluída.")
    return jsonify({"ok": True}), 201


@app.get("/api/reviews")
@require_roles("admin", "operador")
def list_reviews():
    db = get_db()
    if g.current_user["role"] == "operador":
        rows = db.execute(
            """SELECT r.*, u.name AS customer_name, v.name AS vehicle_name, v.plate FROM reviews r
               JOIN users u ON u.id=r.user_id JOIN vehicles v ON v.id=r.vehicle_id
               WHERE v.owner_id=? ORDER BY r.id DESC""", (fleet_owner_id(),)
        ).fetchall()
    else:
        rows = db.execute(
            """SELECT r.*, u.name AS customer_name, v.name AS vehicle_name, v.plate FROM reviews r
               JOIN users u ON u.id=r.user_id JOIN vehicles v ON v.id=r.vehicle_id
               ORDER BY r.id DESC"""
        ).fetchall()
    return jsonify([row_to_dict(r) for r in rows])


# ---------------------------------------------------------------------------
# Fines (multas)
# ---------------------------------------------------------------------------

@app.get("/api/fines")
@require_roles("admin", "operador", "cliente")
def list_fines():
    db = get_db()
    user = g.current_user
    if user["role"] == "cliente":
        rows = db.execute(
            """SELECT f.*, v.name AS vehicle_name, v.plate FROM fines f
               JOIN vehicles v ON v.id=f.vehicle_id WHERE f.user_id=? AND f.status <> 'anulada' ORDER BY f.id DESC""",
            (user["id"],),
        ).fetchall()
        return jsonify([_fine_out(db, r) for r in rows])
    else:
        owner_filter = "WHERE v.owner_id=?" if user["role"] == "operador" else ""
        rows = db.execute(
            f"""SELECT f.*, v.name AS vehicle_name, v.plate, u.name AS customer_name FROM fines f
               JOIN vehicles v ON v.id=f.vehicle_id
               JOIN users u ON u.id=f.user_id {owner_filter} ORDER BY f.id DESC""",
            (fleet_owner_id(),) if user["role"] == "operador" else (),
        ).fetchall()
    return jsonify([_fine_out(db, r) for r in rows])


def _fine_out(db, f):
    """Multa com o contrato a que pertence (nº, período) e o prazo — o que a liga ao aluguer."""
    out = row_to_dict(f)
    out["kind_label"] = fin.FINE_KINDS.get(f["kind"] or "outro", fin.FINE_KINDS["outro"])["label"]
    out["paid_method_label"] = fin.PAY_METHODS.get(f["paid_method"]) if f["paid_method"] else None
    out["overdue"] = f["status"] == "pendente" and fin.overdue(f["due_date"], _local_now().date())
    if f["booking_id"]:
        b = db.execute("SELECT start_date, end_date, pickup_time, return_time, contract_accepted_at FROM bookings WHERE id=?",
                       (f["booking_id"],)).fetchone()
        if b:
            out.update({"contract_number": f"RM-{f['booking_id']:06d}", "booking_start": str(b["start_date"])[:10],
                        "booking_end": str(b["end_date"])[:10], "contract_signed": bool(b["contract_accepted_at"])})
    return out


@app.post("/api/fines")
@require_roles("admin", "operador")
def create_fine():
    data = request.get_json(force=True)
    # A multa é sempre ligada a uma RESERVA: o cliente e o veículo saem dela (assim um Dono não
    # consegue multar um cliente que nunca alugou o carro dele).
    booking_id = data.get("booking_id")
    reason = clean_text(data.get("reason"), 300)
    if not booking_id:
        raise ValidationError("Escolha a reserva.", "booking_id")
    if len(reason) < 5 or not re.search(rf"[{_LETTERS}]{{3}}", reason):
        raise ValidationError("Descreva o motivo da multa (ex: excesso de velocidade na EN1).", "reason")
    amount = v_number(data.get("amount"), "amount", "o valor da multa (MT)", 50, 1000000)
    data["location"] = v_place(data.get("location"), "location", "o local", required=False, min_len=3)
    db = get_db()
    booking = db.execute("SELECT b.*, v.owner_id AS vehicle_owner_id FROM bookings b JOIN vehicles v ON v.id=b.vehicle_id "
                         "WHERE b.id=?", (int(booking_id),)).fetchone()
    if not booking:
        return jsonify({"error": "Reserva não encontrada."}), 404
    if g.current_user["role"] != "admin" and booking["vehicle_owner_id"] != fleet_owner_id():
        return jsonify({"error": "Só pode multar reservas dos veículos da sua frota."}), 403
    if booking["status"] not in ("confirmada", "em_curso", "concluida"):
        return jsonify({"error": "Só é possível registar multas em reservas confirmadas, em curso ou concluídas."}), 409
    # Fase G: a multa fica ligada ao contrato — tipo, data da infração dentro do aluguer, prazo e nº do auto
    kind, occurred, due = fin.check_fine(data.get("kind") or "outro", data.get("occurred_at"), booking["start_date"],
                                         booking["end_date"], _local_now().date(), data.get("due_date"))
    reference = clean_text(data.get("reference"), 60) or None
    data["user_id"], data["vehicle_id"], data["amount"], data["reason"] = booking["user_id"], booking["vehicle_id"], amount, reason
    cur = db.execute(
        """INSERT INTO fines (booking_id,user_id,vehicle_id,reason,amount,location,issued_by,kind,occurred_at,due_date,reference)
           VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        (booking["id"], booking["user_id"], booking["vehicle_id"], reason,
         amount, (data.get("location") or "").strip()[:200] or None, g.current_user["id"], kind, occurred, due, reference),
    )
    booking_event(db, booking["id"], "multa", f"{fin.FINE_KINDS[kind]['label']}: MT {amount:.2f} — {reason}")
    db.commit()
    log_action(g.current_user["id"], "multa_emitida", f"utilizador id={data['user_id']} valor={data['amount']}")
    notify(data["user_id"], "Nova multa registada",
           f"Contrato RM-{booking['id']:06d}: multa de MT {data['amount']:.0f} — {data['reason']}. "
           f"Prazo: {datetime.date.fromisoformat(due).strftime('%d/%m/%Y')}. Pode contestar em 'Multas'.", "alerta")
    cliente = db.execute("SELECT name, email FROM users WHERE id=?", (data["user_id"],)).fetchone()
    if cliente:
        send_email(cliente["email"], "Nova multa registada — RideMatch",
                   f"Olá {cliente['name']},\n\nFoi registada uma multa de MT {data['amount']:.0f} associada ao motivo: "
                   f"{data['reason']} (contrato RM-{booking['id']:06d}).\nPrazo de pagamento: {datetime.date.fromisoformat(due).strftime('%d/%m/%Y')}.\n"
                   + ("Pode consultar e pagar esta multa na plataforma, em 'Multas'." if billing_active()
                      else "O pagamento é feito diretamente ao Dono do carro. Se não concordar, pode contestar na plataforma, em 'Multas'.")
                   + "\n\n— Equipa RideMatch")
    return jsonify({"id": cur.lastrowid}), 201


@app.put("/api/fines/<int:fid>/status")
@require_roles("admin", "operador", "cliente")
def update_fine_status(fid):
    data = request.get_json(force=True)
    status = data.get("status")
    if status not in ("pendente", "paga", "contestada"):
        return jsonify({"error": "Estado inválido."}), 400
    db = get_db()
    fine = db.execute("SELECT * FROM fines WHERE id=?", (fid,)).fetchone()
    if not fine:
        return jsonify({"error": "Multa não encontrada."}), 404
    user = g.current_user
    if user["role"] == "cliente":
        # o cliente só pode contestar (com motivo); "paga" só através de um pagamento confirmado
        if fine["user_id"] != user["id"] or status != "contestada":
            return jsonify({"error": "Sem permissão para esta alteração."}), 403
        if fine["status"] != "pendente":
            return jsonify({"error": "Só se contesta uma multa por pagar."}), 409
        motive = clean_text(data.get("reason"), 500)
        if len(motive) < 10:
            raise ValidationError("Explique porque contesta a multa (ex: nesse dia o carro estava parado no hotel).", "reason")
        db.execute("UPDATE fines SET status='contestada', contest_reason=?, contested_at=? WHERE id=?",
                   (motive, _local_now().strftime("%Y-%m-%d %H:%M:%S"), fid))
        if fine["booking_id"]:
            booking_event(db, fine["booking_id"], "multa_contestada", motive)
        db.commit()
        log_action(user["id"], "multa_contestada", f"id={fid}")
        owner = db.execute("SELECT owner_id FROM vehicles WHERE id=?", (fine["vehicle_id"],)).fetchone()
        if owner:
            notify_team(owner["owner_id"], "Multa contestada", f"O cliente contestou a multa #{fid}: {motive}", "alerta", roles=("admin_empresa", "gestor_frota"))
        return jsonify({"ok": True, "status": "contestada"})
    elif user["role"] == "operador":
        vehicle = db.execute("SELECT owner_id FROM vehicles WHERE id=?", (fine["vehicle_id"],)).fetchone()
        if not vehicle or vehicle["owner_id"] != fleet_owner_id():
            return jsonify({"error": "Sem permissão para esta multa."}), 403
    db.execute("UPDATE fines SET status=? WHERE id=?", (status, fid))
    db.commit()
    log_action(user["id"], "multa_atualizada", f"id={fid} -> {status}")
    return jsonify({"ok": True, "status": status})


@app.post("/api/fines/<int:fid>/settle")
@require_roles("admin", "operador")
def settle_fine(fid):
    """O Dono regista o pagamento (com o meio), anula a multa ou mantém-na depois de uma contestação (respondendo)."""
    db = get_db()
    fine = db.execute("SELECT f.*, v.owner_id FROM fines f JOIN vehicles v ON v.id=f.vehicle_id WHERE f.id=?", (fid,)).fetchone()
    if not fine or (g.current_user["role"] != "admin" and fine["owner_id"] != fleet_owner_id()):
        return jsonify({"error": "Multa não encontrada."}), 404
    data = request.get_json(force=True, silent=True) or {}
    action = data.get("action")
    note = clean_text(data.get("note"), 500) or None
    now = _local_now().strftime("%Y-%m-%d %H:%M:%S")
    if fine["status"] in ("paga", "anulada"):
        return jsonify({"error": "Esta multa já está fechada."}), 409
    if action == "paga":
        method = data.get("method")
        if method not in fin.PAY_METHODS:
            raise ValidationError("Escolha como foi paga.", "method")
        if method == "caucao":
            b = db.execute("SELECT deposit_amount, deposit_received FROM bookings WHERE id=?", (fine["booking_id"],)).fetchone()
            dep = float((b["deposit_received"] if b and b["deposit_received"] is not None else (b["deposit_amount"] if b else 0)) or 0)
            if fine["amount"] > dep:
                raise ValidationError(f"A caução desta reserva (MT {dep:,.2f}) não chega para a multa.".replace(",", " "), "method")
        db.execute("UPDATE fines SET status='paga', paid_at=?, paid_method=?, paid_by=?, resolution_note=COALESCE(?, resolution_note) "
                   "WHERE id=?", (now, method, g.current_user["id"], note, fid))
        msg = f"A multa #{fid} (MT {fine['amount']:,.2f}) ficou registada como paga ({fin.PAY_METHODS[method]}).".replace(",", " ")
    elif action == "anulada":
        if not note or len(note) < 5:
            raise ValidationError("Escreva porque anula a multa (o cliente vê).", "note")
        db.execute("UPDATE fines SET status='anulada', resolution_note=?, resolved_at=?, resolved_by=? WHERE id=?",
                   (note, now, g.current_user["id"], fid))
        msg = f"A multa #{fid} foi anulada: {note}"
    elif action == "manter":
        if fine["status"] != "contestada":
            return jsonify({"error": "Só se responde a uma multa contestada."}), 409
        if not note or len(note) < 10:
            raise ValidationError("Responda ao cliente: porque a multa se mantém (ex: auto n.º 123, câmara da EN4).", "note")
        db.execute("UPDATE fines SET status='pendente', resolution_note=?, resolved_at=?, resolved_by=? WHERE id=?",
                   (note, now, g.current_user["id"], fid))
        msg = f"A sua contestação da multa #{fid} foi analisada e a multa mantém-se: {note}"
    else:
        raise ValidationError("Ação inválida.", "action")
    if fine["booking_id"]:
        booking_event(db, fine["booking_id"], "multa_" + action, msg)
    db.commit()
    log_action(g.current_user["id"], "multa_" + action, f"id={fid}")
    notify(fine["user_id"], "Multa atualizada", msg, "info")
    return jsonify({"ok": True})


# ---------------------------------------------------------------------------
# Payments (M-Pesa / e-Mola / Cartão — processamento simulado)
# ---------------------------------------------------------------------------

def record_booking_revenue(db, booking, payment):
    """Regista no ledger a parte do Dono e a comissão da plataforma para uma reserva paga.
    Só entradas (nunca update/delete) — o saldo de cada Dono calcula-se sempre a partir
    do histórico completo, nunca de um campo somado à mão."""
    vehicle = db.execute("SELECT owner_id FROM vehicles WHERE id=?", (booking["vehicle_id"],)).fetchone()
    owner_id = vehicle["owner_id"] if vehicle else None
    if not owner_id:
        return  # veículo sem Dono definido — não deveria acontecer em dados novos
    rate = owner_commission_rate(db, owner_id)
    # a comissão incide sobre o aluguer (já com desconto) + motorista; a caução não é receita
    # (é devolvida ou retida à parte) e a taxa de entrega fica 100% na plataforma.
    rental_base = round(booking["total_price"] - (booking["discount_amount"] or 0) + (booking["driver_fee_amount"] or 0)
                        + _extras_of(booking), 2)
    platform_fee = round(rental_base * rate / 100, 2)
    owner_net = round(rental_base - platform_fee, 2)
    now_str = datetime.datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
    db.execute(
        """INSERT INTO ledger_entries (account_type,owner_id,booking_id,payment_id,direction,amount,notes,created_at)
           VALUES ('owner_payable',?,?,?,'credit',?,?,?)""",
        (owner_id, booking["id"], payment["id"], owner_net, f"Aluguer reserva #{booking['id']} (taxa {rate}%)", now_str),
    )
    db.execute(
        """INSERT INTO ledger_entries (account_type,owner_id,booking_id,payment_id,direction,amount,notes,created_at)
           VALUES ('platform_fee',?,?,?,'credit',?,?,?)""",
        (owner_id, booking["id"], payment["id"], platform_fee, f"Comissão reserva #{booking['id']} (taxa {rate}%)", now_str),
    )
    notify(owner_id, "Reserva paga",
           f"A reserva #{booking['id']} foi paga e está confirmada. O seu valor líquido (MT {owner_net:.2f}) "
           f"fica disponível para levantamento.", "sucesso")


def get_owner_balance(db, owner_id):
    credit = db.execute(
        "SELECT COALESCE(SUM(amount),0) s FROM ledger_entries WHERE owner_id=? AND account_type='owner_payable' AND direction='credit'",
        (owner_id,),
    ).fetchone()["s"]
    debit = db.execute(
        "SELECT COALESCE(SUM(amount),0) s FROM ledger_entries WHERE owner_id=? AND account_type='owner_payable' AND direction='debit'",
        (owner_id,),
    ).fetchone()["s"]
    return round(float(credit) - float(debit), 2)


def _confirm_payment(db, payment):
    """Aplica os efeitos de um pagamento confirmado (reserva/multa) — usado pelo fluxo
    simulado, pela confirmação manual do Admin e pelo webhook real da PaySuite.
    É idempotente: um webhook repetido não credita o Dono duas vezes."""
    cur = db.execute("UPDATE payments SET status='concluido', error=NULL WHERE id=? AND status != 'concluido'",
                     (payment["id"],))
    if cur.rowcount == 0:
        db.commit()
        return False
    booking_id, fine_id = payment["booking_id"], payment["fine_id"]
    target_user_id = payment["user_id"]
    amount, method, reference = payment["amount"], payment["method"], payment["reference"]
    if booking_id:
        booking = db.execute("SELECT * FROM bookings WHERE id=?", (booking_id,)).fetchone()
        if booking and booking["status"] == "pendente":
            db.execute("UPDATE bookings SET status='confirmada' WHERE id=?", (booking_id,))
            if booking["coupon_code"]:
                db.execute("UPDATE coupons SET used_count = used_count + 1 WHERE code=?", (booking["coupon_code"],))
            record_booking_revenue(db, booking, payment)
        else:
            # pagamento chegou para uma reserva já paga ou cancelada (ex: expirou, ou pagou 2x)
            notify_role("admin", "Pagamento a rever",
                        f"Recebido pagamento {reference} (MT {amount:.2f}) para a reserva #{booking_id}, que já estava "
                        f"'{booking['status'] if booking else 'inexistente'}'. Verifique e reembolse se necessário.", "alerta")
    if fine_id:
        db.execute("UPDATE fines SET status='paga' WHERE id=?", (fine_id,))
        notify_role("admin", "Multa paga", f"Multa #{fine_id} foi paga.")
    db.commit()
    log_action(target_user_id, "pagamento_confirmado", f"{method} {reference} MT{amount}")
    notify(target_user_id, "Pagamento confirmado",
           f"Pagamento de MT {amount:.0f} via {PAY_METHOD_LABEL.get(method, method)} concluído. Referência {reference}.", "sucesso")
    target_user = db.execute("SELECT name, email FROM users WHERE id=?", (target_user_id,)).fetchone()
    if target_user:
        send_email(target_user["email"], "Pagamento confirmado — RideMatch",
                   f"Olá {target_user['name']},\n\nO seu pagamento de MT {amount:.0f} via {PAY_METHOD_LABEL.get(method, method)} foi "
                   f"confirmado com sucesso.\nReferência: {reference}\n\n— Equipa RideMatch")
    return True


PAY_METHOD_LABEL = {"mpesa": "M-Pesa", "emola": "e-Mola", "cartao": "Cartão"}


@app.get("/api/admin/owners")
@require_roles("admin")
def list_owners():
    db = get_db()
    owners = db.execute("SELECT * FROM users WHERE role='operador' "
                        "AND id NOT IN (SELECT user_id FROM business_members) ORDER BY name").fetchall()
    plans_by_code = {p["code"]: p for p in db.execute("SELECT code, name, commission_rate FROM plans").fetchall()}
    particular_limit = particular_max_vehicles()
    result = []
    for o in owners:
        d = row_to_dict(o)
        for k in ("password_hash", "reset_token", "reset_token_expires"):
            d.pop(k, None)
        d["balance"] = get_owner_balance(db, o["id"])
        d["vehicle_count"] = db.execute("SELECT COUNT(*) c FROM vehicles WHERE owner_id=?", (o["id"],)).fetchone()["c"]
        plan = plans_by_code.get(owner_plan_code(o)) or plans_by_code.get(plan_svc.DEFAULT_PLAN)
        d["plan"] = {"code": plan["code"], "name": plan["name"]} if plan else None
        d["founding_partner"] = bool(o["founding_partner"])
        d["over_particular_limit"] = (o["owner_type"] or "individual") != "company" and d["vehicle_count"] > particular_limit
        d["effective_commission_rate"] = plan_svc.effective_commission(o["commission_rate"], plan and plan["commission_rate"],
                                                                       DEFAULT_COMMISSION_RATE)
        if o["owner_type"] == "company":
            d["company"] = row_to_dict(db.execute("SELECT * FROM companies WHERE owner_id=?", (o["id"],)).fetchone())
        result.append(d)
    return jsonify(result)


@app.get("/api/admin/billing")
@require_roles("admin")
def admin_billing_get():
    db = get_db()
    hist = db.execute("SELECT s.created_at, s.detail, u.name FROM security_logs s LEFT JOIN users u ON u.id=s.user_id "
                      "WHERE s.action='faturacao_estado' ORDER BY s.id DESC LIMIT 20").fetchall()
    return jsonify({"status": billing_status(), "label": BILLING_STATUSES[billing_status()], "statuses": BILLING_STATUSES,
                    "activation_allowed": BILLING_ACTIVATION_ALLOWED, "activation_phrase": BILLING_ACTIVATION_PHRASE,
                    "payment_mode": PAYMENT_MODE, "paysuite_configured": PAYSUITE_ENABLED,
                    "default_commission_rate": DEFAULT_COMMISSION_RATE,
                    "history": [row_to_dict(h) for h in hist]})


@app.put("/api/admin/billing")
@require_roles("admin")
def admin_billing_set():
    """Muda o estado global da faturação. Ativar cobranças exige autorização no servidor
    (BILLING_ACTIVATION_ALLOWED=1) e a frase de confirmação escrita pelo Admin."""
    data = request.get_json(force=True, silent=True) or {}
    status = data.get("status")
    if status not in BILLING_STATUSES:
        raise ValidationError("Estado de faturação inválido.", "status")
    if status == "ativa":
        if not BILLING_ACTIVATION_ALLOWED:
            return jsonify({"error": "A ativação de cobranças está bloqueada no servidor. Só depois da formalização da "
                                     "empresa e dos meios de pagamento se define BILLING_ACTIVATION_ALLOWED=1."}), 409
        if (data.get("confirm") or "").strip() != BILLING_ACTIVATION_PHRASE:
            raise ValidationError(f"Para ativar cobranças escreva exatamente: {BILLING_ACTIVATION_PHRASE}", "confirm")
    previous = billing_status()
    db = get_db()
    db.executescript(f"INSERT INTO app_meta (key, value) VALUES ('billing_status', '{status}') "
                     "ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value")
    g._billing_status = status
    log_action(g.current_user["id"], "faturacao_estado", f"{previous} -> {status}")
    return jsonify({"ok": True, "status": status, "label": BILLING_STATUSES[status]})


# ---------------------------------------------------------------------------
# Planos (Fase "Planos e arquitetura comercial"). Configuráveis pelo Admin; sem cobranças nesta fase.
# ---------------------------------------------------------------------------
PLAN_ENFORCEMENT = {"desligada": "Desligada (tudo disponível)", "ligada": "Ligada (funcionalidades por plano)"}


def _plan_payload(data, existing=None):
    """Valida os campos editáveis de um plano. Preço/comissão vazios = "a definir"."""
    out = {}
    if existing is None or "name" in data:
        name = " ".join(str(data.get("name") or "").split())
        if not 2 <= len(name) <= 40:
            raise ValidationError("Indique o nome do plano (2 a 40 caracteres).", "name")
        out["name"] = name
    if "description" in data:
        out["description"] = (str(data.get("description") or "").strip() or None)
        if out["description"] and len(out["description"]) > 400:
            raise ValidationError("A descrição tem no máximo 400 caracteres.", "description")

    def num(field, lo, hi, integer=False, label=""):
        if field not in data:
            return
        v = data.get(field)
        if v in (None, ""):
            out[field] = None
            return
        try:
            v = int(v) if integer else round(float(v), 2)
        except (TypeError, ValueError):
            raise ValidationError(f"{label} inválido.", field)
        if not lo <= v <= hi:
            raise ValidationError(f"{label} deve estar entre {lo} e {hi}.", field)
        out[field] = v
    num("commission_rate", 0, plan_svc.MAX_PLAN_COMMISSION, label="Comissão")
    num("ai_daily_limit", 0, 10_000, True, "Limite diário de IA")
    num("ai_monthly_limit", 0, 300_000, True, "Limite mensal de IA")
    num("vehicle_limit", 1, 10_000, True, "Limite de veículos")
    if "features" in data:
        if not isinstance(data["features"], list):
            raise ValidationError("Lista de funcionalidades inválida.", "features")
        out["features"] = json.dumps(plan_svc.clean_features(data["features"]))
    if "active" in data:
        out["active"] = 1 if data.get("active") else 0
    if "sort_order" in data:
        num("sort_order", 0, 1000, True, "Ordem")
    if "billing_model" in data:
        if data["billing_model"] not in plan_svc.BILLING_MODELS:
            raise ValidationError("Modelo de cobrança inválido.", "billing_model")
        out["billing_model"] = data["billing_model"]
    if "audience" in data:
        if data["audience"] not in plan_svc.AUDIENCES:
            raise ValidationError("Público do plano inválido.", "audience")
        out["audience"] = data["audience"]
    model_ = out.get("billing_model") or (existing["billing_model"] if existing is not None else "percentagem")
    if "price_tiers" in data or (model_ == "mensalidade" and existing is None):
        if model_ == "mensalidade":
            try:
                out["price_tiers"] = json.dumps(plan_svc.clean_tiers(data.get("price_tiers") or plan_svc.DEFAULT_TIERS))
            except (ValueError, TypeError) as exc:
                raise ValidationError(str(exc), "price_tiers")
        else:
            out["price_tiers"] = None
    return out


@app.get("/api/admin/plans")
@require_roles("admin")
def admin_plans_list():
    db = get_db()
    counts = {r["code"]: r["c"] for r in db.execute(
        f"SELECT COALESCE(plan_code, CASE WHEN owner_type='company' THEN '{plan_svc.COMPANY_PLAN}' "
        f"ELSE '{plan_svc.DEFAULT_PLAN}' END) AS code, COUNT(*) c FROM users WHERE role='operador' "
        "AND id NOT IN (SELECT user_id FROM business_members) GROUP BY 1").fetchall()}
    founders = db.execute("SELECT COUNT(*) c FROM users WHERE role='operador' AND founding_partner=1").fetchone()["c"]
    plans = []
    for row in db.execute("SELECT * FROM plans ORDER BY sort_order, id").fetchall():
        d = plan_dict(row)
        d["owners"] = counts.get(d["code"], 0)
        plans.append(d)
    return jsonify({"plans": plans, "features": plan_svc.FEATURES, "founders": founders,
                    "feature_list": [[k, v] for k, v in plan_svc.FEATURES.items()],
                    "enforcement": meta_get("plan_enforcement", "desligada"), "enforcement_labels": PLAN_ENFORCEMENT,
                    "enforced": plans_enforced(), "billing_active": billing_active(),
                    "default_commission_rate": DEFAULT_COMMISSION_RATE, "default_plan": plan_svc.DEFAULT_PLAN,
                    "company_plan": plan_svc.COMPANY_PLAN, "billing_models": plan_svc.BILLING_MODELS,
                    "audiences": plan_svc.AUDIENCES, "particular_max_vehicles": particular_max_vehicles(),
                    "founder_benefit": plan_svc.FOUNDER_BENEFIT})


@app.post("/api/admin/plans")
@require_roles("admin")
def admin_plan_create():
    data = request.get_json(force=True, silent=True) or {}
    code = str(data.get("code") or "").strip().lower()
    if not re.fullmatch(r"[a-z][a-z0-9_]{2,29}", code):
        raise ValidationError("Código do plano: 3 a 30 letras minúsculas, números ou _ (ex: empresa_plus).", "code")
    db = get_db()
    if db.execute("SELECT 1 FROM plans WHERE code=?", (code,)).fetchone():
        raise ValidationError("Já existe um plano com esse código.", "code")
    fields = _plan_payload(data)
    fields.setdefault("features", json.dumps(plan_svc.BASIC_FEATURES))
    fields["code"] = code
    cols = list(fields)
    db.execute(f"INSERT INTO plans ({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)})", [fields[c] for c in cols])
    db.commit()
    log_action(g.current_user["id"], "plano_criado", f"plano {code}")
    return jsonify(get_plan(db, code)), 201


@app.put("/api/admin/plans/<code>")
@require_roles("admin")
def admin_plan_update(code):
    db = get_db()
    row = db.execute("SELECT * FROM plans WHERE code=?", (code,)).fetchone()
    if not row:
        return jsonify({"error": "Plano não encontrado."}), 404
    data = request.get_json(force=True, silent=True) or {}
    fields = _plan_payload(data, existing=row)
    if code in (plan_svc.DEFAULT_PLAN, plan_svc.COMPANY_PLAN) and fields.get("active") == 0:
        raise ValidationError("Os planos por defeito (Básico e Empresa) não podem ser desativados.", "active")
    if code == plan_svc.DEFAULT_PLAN and (fields.get("billing_model") == "mensalidade" or fields.get("audience") == "empresa"):
        raise ValidationError("O Básico é o plano dos particulares: tem de ser só percentagem e aberto a particulares.",
                              "billing_model")
    if not fields:
        return jsonify(plan_dict(row))
    changes = []
    for k, v in fields.items():
        old = row[k]
        if k == "features":
            added = set(json.loads(v)) - set(json.loads(old or "[]"))
            removed = set(json.loads(old or "[]")) - set(json.loads(v))
            if added or removed:
                changes.append(f"funcionalidades +{sorted(added)} -{sorted(removed)}")
        elif old != v:
            changes.append(f"{k}: {old} -> {v}")
    sets = ", ".join(f"{k}=?" for k in fields) + ", updated_at=datetime('now')"
    db.execute(f"UPDATE plans SET {sets} WHERE code=?", list(fields.values()) + [code])
    db.commit()
    if changes:
        log_action(g.current_user["id"], "plano_alterado", f"plano {code}: " + "; ".join(changes)[:900])
    return jsonify(get_plan(db, code))


@app.put("/api/admin/plans-enforcement")
@require_roles("admin")
def admin_plan_enforcement():
    """Ligar a aplicação dos planos só é possível com a faturação ativa (fase de monetização autorizada)."""
    data = request.get_json(force=True, silent=True) or {}
    value = data.get("enforcement")
    if value not in PLAN_ENFORCEMENT:
        raise ValidationError("Valor inválido.", "enforcement")
    if value == "ligada" and not billing_active():
        return jsonify({"error": "Os planos só podem limitar funcionalidades depois de a faturação estar ativa. "
                                 "Na fase de validação todos os Donos têm acesso a tudo, sem custo."}), 409
    previous = meta_get("plan_enforcement", "desligada")
    meta_set("plan_enforcement", value)
    get_db().commit()
    g.pop("_plans_enforced", None)
    log_action(g.current_user["id"], "planos_aplicacao", f"{previous} -> {value}")
    return jsonify({"ok": True, "enforcement": value, "enforced": plans_enforced()})


@app.put("/api/admin/owners/<int:oid>/plan")
@require_roles("admin")
def admin_owner_plan(oid):
    """Muda o plano de um Dono e/ou marca-o como Parceiro Fundador. Não cria cobranças."""
    db = get_db()
    owner = db.execute("SELECT * FROM users WHERE id=? AND role='operador' "
                       "AND id NOT IN (SELECT user_id FROM business_members)", (oid,)).fetchone()
    if not owner:
        return jsonify({"error": "Dono não encontrado."}), 404
    data = request.get_json(force=True, silent=True) or {}
    founder = bool(data.get("founding_partner")) if "founding_partner" in data else bool(owner["founding_partner"])
    code = data.get("plan_code") or (plan_svc.FOUNDER_PLAN if founder and not owner["founding_partner"]
                                     else owner_plan_code(owner))
    note = (str(data.get("note") or "").strip() or None)
    if note and len(note) > 300:
        raise ValidationError("A nota tem no máximo 300 caracteres.", "note")
    return _change_owner_plan(db, owner, code, founder, note, by_owner=False)


def _change_owner_plan(db, owner, code, founder, note, by_owner):
    """Regras comuns para mudar o plano (Admin ou o próprio Dono). Nunca cria cobranças."""
    oid = owner["id"]
    plan = db.execute("SELECT * FROM plans WHERE code=?", (code,)).fetchone()
    if not plan:
        raise ValidationError("Plano inexistente.", "plan_code")
    previous = owner_plan_code(owner)
    if not plan["active"] and code != previous:
        raise ValidationError("Esse plano está desativado.", "plan_code")
    if not plan_svc.audience_allows(plan["audience"], owner["owner_type"]):
        raise ValidationError("Esse plano é só para empresas." if plan["audience"] == "empresa"
                              else "Esse plano é só para particulares.", "plan_code")
    if previous == code and founder == bool(owner["founding_partner"]):
        return jsonify({"ok": True, "unchanged": True, "plan_code": code})
    now = datetime.datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
    db.execute("UPDATE users SET plan_code=?, plan_started_at=CASE WHEN ? <> ? OR plan_started_at IS NULL "
               "THEN ? ELSE plan_started_at END, founding_partner=?, founding_partner_since=? WHERE id=?",
               (code, previous, code, now, 1 if founder else 0,
                (owner["founding_partner_since"] or now) if founder else None, oid))
    db.execute("INSERT INTO plan_changes (owner_id, actor_id, previous_plan, new_plan, founding_partner, note) "
               "VALUES (?,?,?,?,?,?)", (oid, g.current_user["id"], previous, code, 1 if founder else 0,
                                        note or ("escolhido pelo próprio Dono" if by_owner else None)))
    db.commit()
    log_action(g.current_user["id"], "plano_dono", f"dono id={oid} {previous} -> {code}" + (" (fundador)" if founder else "")
               + (" (pelo Dono)" if by_owner else ""))
    if not by_owner:
        msg = f"A sua conta passou para o plano {plan['name']}."
        if founder and not owner["founding_partner"]:
            msg = f"Bem-vindo aos Parceiros Fundadores da RideMatch! {plan_svc.FOUNDER_BENEFIT}"
        notify(oid, "Plano atualizado", msg + " Durante a fase de validação não há qualquer cobrança.", "sucesso")
    return jsonify({"ok": True, "plan_code": code, "founding_partner": founder})


@app.put("/api/owner/plan")
@require_roles("operador")
def owner_plan_set():
    """O Dono escolhe o plano entre os permitidos ao seu tipo de conta (ex: empresa pequena → só percentagem)."""
    if team_context()["member"]:
        return jsonify({"error": "Só o responsável da conta pode mudar o plano."}), 403
    db = get_db()
    owner = db.execute("SELECT * FROM users WHERE id=?", (g.current_user["id"],)).fetchone()
    code = str((request.get_json(force=True, silent=True) or {}).get("plan_code") or "")
    return _change_owner_plan(db, owner, code, bool(owner["founding_partner"]), None, by_owner=True)


@app.put("/api/admin/plans-settings")
@require_roles("admin")
def admin_plans_settings():
    data = request.get_json(force=True, silent=True) or {}
    try:
        limit = int(data.get("particular_max_vehicles"))
    except (TypeError, ValueError):
        raise ValidationError("Indique um número de veículos.", "particular_max_vehicles")
    if not 1 <= limit <= 100:
        raise ValidationError("O limite deve estar entre 1 e 100 veículos.", "particular_max_vehicles")
    previous = particular_max_vehicles()
    meta_set("particular_max_vehicles", str(limit))
    get_db().commit()
    log_action(g.current_user["id"], "planos_limite_particular", f"{previous} -> {limit}")
    return jsonify({"ok": True, "particular_max_vehicles": limit})


@app.get("/api/admin/owners/<int:oid>/plan-history")
@require_roles("admin")
def admin_owner_plan_history(oid):
    rows = get_db().execute("SELECT c.*, u.name AS actor_name FROM plan_changes c LEFT JOIN users u ON u.id=c.actor_id "
                            "WHERE c.owner_id=? ORDER BY c.id DESC LIMIT 50", (oid,)).fetchall()
    return jsonify([row_to_dict(r) for r in rows])


@app.get("/api/owner/plan")
@require_roles("operador")
def owner_plan_get():
    """O plano da conta (ou da empresa onde o funcionário trabalha), o que inclui e o uso da IA. Sem preços cobrados."""
    db = get_db()
    oid = fleet_owner_id()
    u, plan = owner_plan(db, oid)
    enforced = plans_enforced()
    fleet = db.execute("SELECT COUNT(*) c FROM vehicles WHERE owner_id=? AND status<>'inativo'", (oid,)).fetchone()["c"]
    owner_type = u["owner_type"] or "individual"
    catalog = [p for p in (plan_dict(r) for r in db.execute("SELECT * FROM plans WHERE active=1 ORDER BY sort_order, id").fetchall())
               if plan_svc.audience_allows(p["audience"], owner_type)]
    if plan and not any(p["code"] == plan["code"] for p in catalog):
        catalog.append(plan)
    for p in catalog:
        p["effective_commission_rate"] = plan_svc.effective_commission(None, p.get("commission_rate"), DEFAULT_COMMISSION_RATE)
        p["monthly_for_fleet"], p["tier_label"] = plan_monthly_for(p, fleet)
    limit = particular_max_vehicles()
    return jsonify({
        "owner_type": owner_type, "fleet_size": fleet, "can_change": not team_context()["member"],
        "particular_max_vehicles": limit, "over_particular_limit": owner_type != "company" and fleet > limit,
        "plan": plan, "founding_partner": bool(u["founding_partner"]), "founding_partner_since": u["founding_partner_since"],
        "founder_benefit": plan_svc.FOUNDER_BENEFIT if u["founding_partner"] else None,
        "plan_started_at": u["plan_started_at"],
        "billing_active": billing_active(), "enforced": enforced, "all_features_unlocked": not enforced,
        "commission_rate": owner_commission_rate(db, oid), "features": plan_svc.FEATURES,
        "feature_list": [[k, v] for k, v in plan_svc.FEATURES.items()], "catalog": catalog,
        "ai": ai_usage_status(db, oid), "ai_enabled": AI_ENABLED,
    })


@app.get("/api/admin/owners/<int:oid>/audit")
@require_roles("admin")
def owner_verification_audit(oid):
    db = get_db()
    rows = db.execute(
        """SELECT v.*, a.name AS actor_name FROM verification_audit_log v
           LEFT JOIN users a ON a.id = v.actor_id
           WHERE v.owner_id=? ORDER BY v.id DESC""",
        (oid,),
    ).fetchall()
    return jsonify([row_to_dict(r) for r in rows])


@app.put("/api/admin/owners/<int:oid>/verification")
@require_roles("admin")
def update_owner_verification(oid):
    """Fase F: Admin aprova/rejeita/suspende/reativa um particular ou empresa.
    Isto é validação de IDENTIDADE feita por uma pessoa (o Admin) — não confundir com a
    validação de FORMATO automática que já corre no registo/edição (validate_document_format).
    Nunca "auto-verifica" nada; o Admin decide sempre."""
    data = request.get_json(force=True)
    new_status = data.get("status")
    reason = (data.get("reason") or "").strip() or None
    valid_statuses = ("pending", "under_review", "verified", "rejected", "suspended")
    if new_status not in valid_statuses:
        return jsonify({"error": "Estado de verificação inválido."}), 400
    if new_status in ("rejected", "suspended") and not reason:
        return jsonify({"error": "Indique o motivo para rejeitar ou suspender."}), 400

    db = get_db()
    owner = db.execute("SELECT * FROM users WHERE id=? AND role='operador'", (oid,)).fetchone()
    if not owner:
        return jsonify({"error": "Dono não encontrado."}), 404

    previous_status = owner["verification_status"]
    db.execute("UPDATE users SET verification_status=? WHERE id=?", (new_status, oid))
    # o selo só existe depois desta decisão humana; rejeitar/suspender retira-o
    if new_status == "verified":
        db.execute("UPDATE users SET identity_verified_at=?, identity_verified_by=? WHERE id=?",
                   (datetime.datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"), g.current_user["id"], oid))
    elif new_status in ("rejected", "suspended", "pending"):
        db.execute("UPDATE users SET identity_verified_at=NULL, identity_verified_by=NULL WHERE id=?", (oid,))
    if owner["owner_type"] == "company":
        db.execute("UPDATE companies SET verification_status=?, updated_at=datetime('now') WHERE owner_id=?",
                   (new_status, oid))
    db.execute(
        "INSERT INTO verification_audit_log (owner_id,actor_id,action,previous_status,new_status,reason) "
        "VALUES (?,?,?,?,?,?)",
        (oid, g.current_user["id"], "revisao_admin", previous_status, new_status, reason),
    )
    db.commit()
    log_action(g.current_user["id"], "verificacao_dono", f"dono id={oid} {previous_status}->{new_status}")
    review_owner_vehicles(db, oid)

    status_msg = {
        "verified": "A sua conta foi verificada. Já pode publicar veículos normalmente.",
        "rejected": f"O seu cadastro foi rejeitado. Motivo: {reason}. Reveja os dados em Perfil / Cadastro e submeta novamente.",
        "under_review": "O seu cadastro está em análise pela nossa equipa.",
        "suspended": f"A sua conta de Dono foi suspensa. Motivo: {reason}.",
        "pending": "O seu cadastro voltou a ficar pendente de análise.",
    }.get(new_status)
    if status_msg:
        notify(oid, "Estado de verificação atualizado", status_msg,
               "sucesso" if new_status == "verified" else ("alerta" if new_status in ("rejected", "suspended") else "info"))
        send_email(owner["email"], "RideMatch — Estado da sua conta de Dono", status_msg)

    updated = row_to_dict(db.execute("SELECT * FROM users WHERE id=?", (oid,)).fetchone())
    updated.pop("password_hash")
    return jsonify(updated)


@app.put("/api/admin/owners/<int:oid>/commission")
@require_roles("admin")
def update_owner_commission(oid):
    data = request.get_json(force=True)
    rate = data.get("commission_rate")
    rate = float(rate) if rate not in (None, "") else None
    if rate is None or not (MIN_COMMISSION_RATE <= rate <= MAX_COMMISSION_RATE):
        return jsonify({"error": f"A taxa deve estar entre {MIN_COMMISSION_RATE}% e {MAX_COMMISSION_RATE}%."}), 400
    db = get_db()
    db.execute("UPDATE users SET commission_rate=? WHERE id=?", (rate, oid))
    db.commit()
    log_action(g.current_user["id"], "comissao_atualizada", f"dono id={oid} taxa={rate}%")
    return jsonify({"ok": True})


@app.get("/api/config")
def public_config():
    return jsonify({"billing_status": billing_status(), "billing_active": billing_active(),
                    "paysuite_enabled": PAYSUITE_ENABLED, "payment_mode": PAYMENT_MODE,
                    "google_client_id": GOOGLE_CLIENT_ID,
                    "manual_payment_instructions": MANUAL_PAYMENT_INSTRUCTIONS if PAYMENT_MODE == "manual" else None,
                    "delivery_fee": DELIVERY_FEE, "deposit_days": DEPOSIT_DAYS,
                    "pending_booking_hours": PENDING_BOOKING_HOURS, "owner_response_hours": OWNER_RESPONSE_HOURS,
                    "ai_enabled": AI_ENABLED, "ai_provider": ai_provider.provider(), "traccar_enabled": bool(TRACCAR_WEBHOOK_SECRET),
                    "plans_enforced": plans_enforced(), "prepaid_active": prepaid_active()})


@app.get("/healthz")
def healthz():
    """Verificação de saúde para o Render: confirma que a base de dados responde."""
    try:
        get_db().execute("SELECT 1 AS ok").fetchone()
        return jsonify({"ok": True})
    except Exception:  # noqa: BLE001
        log.exception("healthz: base de dados indisponível")
        return jsonify({"ok": False}), 503


@app.get("/api/public/stats")
def public_stats():
    """Números reais para a página inicial (em vez de valores inventados)."""
    row = get_db().execute(
        f"""SELECT (SELECT COUNT(*) FROM vehicles v WHERE 1=1 {PUBLIC_VEHICLE_SQL}) AS vehicles,
                   (SELECT COUNT(DISTINCT COALESCE(provincia, location)) FROM vehicles v WHERE 1=1 {PUBLIC_VEHICLE_SQL}) AS cities,
                   (SELECT ROUND(AVG(rating),1) FROM reviews WHERE status='publicada') AS avg_rating,
                   (SELECT COUNT(*) FROM reviews) AS reviews""").fetchone()
    return jsonify({"vehicles": row["vehicles"], "cities": row["cities"], "reviews": row["reviews"],
                    "avg_rating": float(row["avg_rating"]) if row["avg_rating"] is not None else None})


@app.get("/api/document-rules")
def document_rules_public():
    """Regras de formato de documentos (secção 7 do spec), para o frontend validar/mostrar
    limites sem duplicar números mágicos. Não expõe nada sensível — só formato, não dados."""
    db = get_db()
    rows = db.execute("SELECT document_type,country,min_length,max_length,pattern,requires_expiry "
                       "FROM document_rules WHERE active=1").fetchall()
    return jsonify([row_to_dict(r) for r in rows])


@app.get("/api/admin/document-rules")
@require_roles("admin")
def document_rules_admin_list():
    db = get_db()
    rows = db.execute("SELECT * FROM document_rules ORDER BY document_type").fetchall()
    return jsonify([row_to_dict(r) for r in rows])


@app.put("/api/admin/document-rules/<int:rule_id>")
@require_roles("admin")
def document_rules_admin_update(rule_id):
    """Permite ao Admin ajustar o nº de dígitos/formato exigido por documento (ex: NUIT,
    BI, carta, matrícula) sem precisar de mexer na base de dados diretamente. Alterações
    aqui só afetam FORMATO (comprimento/padrão) — nunca validam autenticidade."""
    data = request.get_json(force=True)
    db = get_db()
    rule = db.execute("SELECT * FROM document_rules WHERE id=?", (rule_id,)).fetchone()
    if not rule:
        return jsonify({"error": "Regra não encontrada."}), 404
    min_length = data.get("min_length", rule["min_length"])
    max_length = data.get("max_length", rule["max_length"])
    if min_length is not None and max_length is not None and int(min_length) > int(max_length):
        return jsonify({"error": "O mínimo não pode ser maior que o máximo."}), 400
    if data.get("pattern"):
        try:
            re.compile(data["pattern"])
        except re.error:
            return jsonify({"error": "Formato (expressão regular) inválido."}), 400
    db.execute(
        "UPDATE document_rules SET min_length=?, max_length=?, pattern=?, requires_expiry=?, active=? WHERE id=?",
        (min_length, max_length, data.get("pattern", rule["pattern"]),
         int(bool(data.get("requires_expiry", rule["requires_expiry"]))),
         int(bool(data.get("active", rule["active"]))), rule_id),
    )
    db.commit()
    log_action(g.current_user["id"], "regra_documento_atualizada",
               f"{rule['document_type']}: {min_length}-{max_length} dígitos")
    return jsonify(row_to_dict(db.execute("SELECT * FROM document_rules WHERE id=?", (rule_id,)).fetchone()))


@app.post("/api/payments")
@require_roles("cliente", "admin", "operador")
def create_payment():
    data = request.get_json(force=True)
    method = data.get("method")
    booking_id = data.get("booking_id")
    fine_id = data.get("fine_id")
    if method not in ("mpesa", "emola", "cartao"):
        return jsonify({"error": "Método de pagamento inválido."}), 400
    if not booking_id and not fine_id:
        return jsonify({"error": "Indique uma reserva ou multa a pagar."}), 400
    if not billing_active():
        return jsonify({"error": "Os pagamentos pela RideMatch ainda não estão ativos. "
                                 "Combine o pagamento diretamente com o Dono.", "billing_active": False}), 409
    if PAYMENT_MODE == "manual" and method == "cartao":
        return jsonify({"error": "Pagamento por cartão ainda não está disponível. Use M-Pesa ou e-Mola."}), 400

    db = get_db()
    user = g.current_user
    if user["role"] != "cliente":
        return jsonify({"error": "Só o cliente pode pagar as suas reservas e multas."}), 403
    expire_stale_bookings(db)

    if booking_id:
        booking = db.execute("SELECT * FROM bookings WHERE id=?", (int(booking_id),)).fetchone()
        if not booking or booking["user_id"] != user["id"]:
            return jsonify({"error": "Reserva não encontrada."}), 404
        if booking["status"] != "pendente":
            return jsonify({"error": "Esta reserva já não aguarda pagamento."}), 409
        if booking["owner_decision"] == "aguarda":
            return jsonify({"error": "O Dono ainda não aceitou este pedido. Será notificado quando puder pagar."}), 409
        amount = booking_amount_due(booking)
        booking_id, fine_id = booking["id"], None
        description = f"RideMatch - Reserva {booking_id}"
        pending_q = ("SELECT * FROM payments WHERE booking_id=? AND status='pendente'", (booking_id,))
    else:
        fine = db.execute("SELECT * FROM fines WHERE id=?", (int(fine_id),)).fetchone()
        if not fine or fine["user_id"] != user["id"]:
            return jsonify({"error": "Multa não encontrada."}), 404
        if fine["status"] == "paga":
            return jsonify({"error": "Esta multa já está paga."}), 409
        amount = round(float(fine["amount"]), 2)
        booking_id, fine_id = None, fine["id"]
        description = f"RideMatch - Multa {fine_id}"
        pending_q = ("SELECT * FROM payments WHERE fine_id=? AND status='pendente'", (fine_id,))

    pending = db.execute(*pending_q).fetchone()
    if pending and pending["provider"] == "manual":
        return jsonify({"error": "Já enviou um pagamento que está a ser verificado pela equipa. "
                                  "Será notificado assim que for confirmado."}), 409

    reference = make_payment_reference(method)
    target_user_id = user["id"]

    if PAYMENT_MODE == "paysuite":
        cur = db.execute(
            """INSERT INTO payments (user_id,booking_id,fine_id,amount,method,reference,status,provider)
               VALUES (?,?,?,?,?,?,'pendente','paysuite')""",
            (target_user_id, booking_id, fine_id, amount, method, reference),
        )
        db.commit()
        payment_id = cur.lastrowid
        checkout_url, external_id, error = paysuite_create_payment(amount, reference, description, method)
        if error or not checkout_url:
            error = error or "resposta sem checkout_url"
            db.execute("UPDATE payments SET status='falhado', error=? WHERE id=?", (error[:500], payment_id))
            db.commit()
            log_action(user["id"], "pagamento_falhado", f"PaySuite: {error[:300]}")
            log.error("PaySuite falhou (%s): %s", reference, error)
            return jsonify({"error": "Não foi possível iniciar o pagamento neste momento. Tente novamente dentro de "
                                      "alguns minutos ou escolha outro método."}), 502
        db.execute("UPDATE payments SET external_id=? WHERE id=?", (str(external_id) if external_id else None, payment_id))
        db.commit()
        log_action(user["id"], "pagamento_iniciado", f"paysuite {reference}")
        return jsonify({"id": payment_id, "reference": reference, "amount": amount,
                         "status": "pendente", "checkout_url": checkout_url}), 201

    if PAYMENT_MODE == "manual":
        tx = re.sub(r"\s+", "", (data.get("transaction_ref") or "")).upper()[:40]
        payer_phone = (data.get("phone") or "").strip()[:30]
        if len(tx) < 4:
            return jsonify({"error": "Indique o código da transação M-Pesa/e-Mola (vem na SMS de confirmação)."}), 400
        dup = db.execute("SELECT 1 FROM payments WHERE external_id=? AND provider='manual' AND status!='falhado'",
                         (tx,)).fetchone()
        if dup:
            return jsonify({"error": "Este código de transação já foi usado noutro pagamento."}), 409
        cur = db.execute(
            """INSERT INTO payments (user_id,booking_id,fine_id,amount,method,reference,status,provider,external_id,error)
               VALUES (?,?,?,?,?,?,'pendente','manual',?,?)""",
            (target_user_id, booking_id, fine_id, amount, method, reference, tx,
             f"Telefone do pagador: {payer_phone}" if payer_phone else None),
        )
        db.commit()
        log_action(user["id"], "pagamento_manual_enviado", f"{method} tx={tx} MT{amount}")
        notify_role("admin", "Pagamento para confirmar",
                    f"{user['name']} indicou o pagamento {PAY_METHOD_LABEL[method]} {tx} de MT {amount:,.2f} "
                    f"({'reserva #' + str(booking_id) if booking_id else 'multa #' + str(fine_id)}). Confirme em Pagamentos.",
                    "alerta")
        notify(user["id"], "Pagamento em verificação",
               f"Recebemos o código {tx}. A equipa vai confirmar o pagamento de MT {amount:,.2f} em breve.", "info")
        return jsonify({"id": cur.lastrowid, "reference": reference, "amount": amount, "status": "pendente",
                         "manual": True}), 201

    # --- fluxo simulado (só desenvolvimento/testes) ---
    cur = db.execute(
        """INSERT INTO payments (user_id,booking_id,fine_id,amount,method,reference,status,provider)
           VALUES (?,?,?,?,?,?,'pendente','simulado')""",
        (target_user_id, booking_id, fine_id, amount, method, reference),
    )
    db.commit()
    payment = db.execute("SELECT * FROM payments WHERE id=?", (cur.lastrowid,)).fetchone()
    _confirm_payment(db, payment)
    return jsonify({"id": payment["id"], "reference": reference, "amount": amount, "status": "concluido"}), 201


@app.put("/api/admin/payments/<int:pid>/confirm")
@require_roles("admin")
def admin_confirm_payment(pid):
    """Admin confirma um pagamento manual (depois de ver o dinheiro na conta M-Pesa/e-Mola)."""
    db = get_db()
    payment = db.execute("SELECT * FROM payments WHERE id=?", (pid,)).fetchone()
    if not payment:
        return jsonify({"error": "Pagamento não encontrado."}), 404
    if payment["status"] != "pendente":
        return jsonify({"error": "Este pagamento já foi processado."}), 409
    _confirm_payment(db, payment)
    log_action(g.current_user["id"], "pagamento_confirmado_admin", f"id={pid} ref={payment['reference']}")
    return jsonify({"ok": True})


@app.put("/api/admin/payments/<int:pid>/reject")
@require_roles("admin")
def admin_reject_payment(pid):
    data = request.get_json(force=True, silent=True) or {}
    reason = (data.get("reason") or "").strip()[:300] or "Pagamento não encontrado na conta."
    db = get_db()
    payment = db.execute("SELECT * FROM payments WHERE id=?", (pid,)).fetchone()
    if not payment:
        return jsonify({"error": "Pagamento não encontrado."}), 404
    if payment["status"] != "pendente":
        return jsonify({"error": "Este pagamento já foi processado."}), 409
    db.execute("UPDATE payments SET status='falhado', error=? WHERE id=?", (reason, pid))
    db.commit()
    log_action(g.current_user["id"], "pagamento_rejeitado_admin", f"id={pid} {reason}")
    notify(payment["user_id"], "Pagamento não confirmado",
           f"Não conseguimos confirmar o pagamento {payment['external_id'] or payment['reference']} "
           f"(MT {payment['amount']:,.2f}): {reason} Pode tentar novamente.", "alerta")
    return jsonify({"ok": True})


@app.get("/api/payments/<int:pid>/status")
@require_roles("cliente", "admin", "operador")
def payment_status(pid):
    db = get_db()
    payment = db.execute("SELECT * FROM payments WHERE id=?", (pid,)).fetchone()
    if not payment:
        return jsonify({"error": "Pagamento não encontrado."}), 404
    if g.current_user["role"] != "admin" and payment["user_id"] != g.current_user["id"]:
        return jsonify({"error": "Este pagamento não lhe pertence."}), 403
    return jsonify({"status": payment["status"], "error": payment["error"] if payment["status"] == "falhado" else None})


@app.post("/api/webhooks/paysuite")
def paysuite_webhook():
    raw_body = request.get_data()
    signature = request.headers.get("X-Webhook-Signature", "")
    # sem segredo configurado NÃO se aceita nenhum webhook — senão qualquer pessoa marcaria pagamentos como pagos
    if not verify_paysuite_signature(raw_body, signature):
        return jsonify({"error": "Assinatura inválida."}), 401

    payload = request.get_json(force=True, silent=True) or {}
    event = payload.get("event")
    data = payload.get("data") or {}
    external_id = data.get("id")
    reference = data.get("reference")
    if not external_id and not reference:
        return jsonify({"error": "Payload sem id."}), 400

    db = get_db()
    payment = None
    if external_id:
        payment = db.execute("SELECT * FROM payments WHERE external_id=? AND provider='paysuite'",
                             (str(external_id),)).fetchone()
    if not payment and reference:
        payment = db.execute("SELECT * FROM payments WHERE reference=? AND provider='paysuite'", (reference,)).fetchone()
    if not payment:
        return jsonify({"ok": True})  # evento não corresponde a nenhum pagamento nosso — ignorar

    if event == "payment.success":
        paid_amount = data.get("amount")
        try:
            if paid_amount is not None and abs(float(paid_amount) - float(payment["amount"])) > 0.01:
                log.error("PaySuite: valor diferente para %s: recebido %s, esperado %s",
                          payment["reference"], paid_amount, payment["amount"])
                notify_role("admin", "Pagamento com valor diferente",
                            f"O pagamento {payment['reference']} chegou com MT {paid_amount} em vez de MT {payment['amount']}. Verifique.",
                            "alerta")
                return jsonify({"ok": True})
        except (TypeError, ValueError):
            pass
        _confirm_payment(db, payment)
    elif event == "payment.failed" and payment["status"] == "pendente":
        err = str(data.get("error") or data.get("message") or "motivo desconhecido")[:300]
        db.execute("UPDATE payments SET status='falhado', error=? WHERE id=?", (err, payment["id"]))
        db.commit()
        notify(payment["user_id"], "Pagamento falhou",
               f"O pagamento de MT {payment['amount']:.0f} não foi concluído: {err}. Pode tentar novamente.", "alerta")
    return jsonify({"ok": True})


@app.get("/api/payments")
@require_roles("cliente", "admin", "operador")
def list_payments():
    db = get_db()
    user = g.current_user
    if user["role"] == "cliente":
        rows = db.execute("SELECT * FROM payments WHERE user_id=? ORDER BY id DESC", (user["id"],)).fetchall()
    elif user["role"] == "operador":
        # o Dono só vê os pagamentos das reservas/multas dos SEUS veículos
        rows = db.execute(
            """SELECT p.id, p.booking_id, p.fine_id, p.amount, p.method, p.reference, p.status, p.provider,
                      p.created_at, u.name AS customer_name
               FROM payments p JOIN users u ON u.id=p.user_id
               LEFT JOIN bookings b ON b.id=p.booking_id
               LEFT JOIN fines f ON f.id=p.fine_id
               JOIN vehicles v ON v.id = COALESCE(b.vehicle_id, f.vehicle_id)
               WHERE v.owner_id=? ORDER BY p.id DESC""", (fleet_owner_id(),)
        ).fetchall()
    else:
        rows = db.execute(
            """SELECT p.*, u.name AS customer_name, u.phone AS customer_phone FROM payments p
               JOIN users u ON u.id=p.user_id ORDER BY p.id DESC LIMIT 500"""
        ).fetchall()
    return jsonify([row_to_dict(r) for r in rows])


# ---------------------------------------------------------------------------
# Notifications
# ---------------------------------------------------------------------------

@app.get("/api/notifications")
@require_roles("cliente", "admin", "operador")
def list_notifications():
    db = get_db()
    uid = g.current_user["id"]
    rows = db.execute(
        "SELECT n.*, (SELECT COUNT(*) FROM notifications u WHERE u.user_id=? AND u.read=0) AS unread_total "
        "FROM notifications n WHERE n.user_id=? ORDER BY n.id DESC LIMIT 40", (uid, uid)
    ).fetchall()
    unread = rows[0]["unread_total"] if rows else 0
    return jsonify({"items": [{k: r[k] for k in r.keys() if k != "unread_total"} for r in rows], "unread": unread})


@app.put("/api/notifications/read-all")
@require_roles("cliente", "admin", "operador")
def mark_all_notifications_read():
    db = get_db()
    db.execute("UPDATE notifications SET read=1 WHERE user_id=?", (g.current_user["id"],))
    db.commit()
    return jsonify({"ok": True})


# ---------------------------------------------------------------------------
# Chat (cliente ↔ operador/admin, por reserva)
# ---------------------------------------------------------------------------

@app.get("/api/bookings/<int:bid>/messages")
@require_roles("cliente", "admin", "operador")
def list_messages(bid):
    db = get_db()
    booking = db.execute("SELECT b.*, v.owner_id AS vehicle_owner_id FROM bookings b "
                          "JOIN vehicles v ON v.id=b.vehicle_id WHERE b.id=?", (bid,)).fetchone()
    if not booking:
        return jsonify({"error": "Reserva não encontrada."}), 404
    if g.current_user["role"] == "cliente" and booking["user_id"] != g.current_user["id"]:
        return jsonify({"error": "Esta reserva não lhe pertence."}), 403
    if g.current_user["role"] == "operador" and not operator_can_see_booking(booking, g.current_user):
        return jsonify({"error": "Esta reserva não é de um veículo seu."}), 403
    rows = db.execute(
        """SELECT m.*, u.name AS sender_name, u.role AS sender_role FROM messages m
           JOIN users u ON u.id=m.sender_id WHERE m.booking_id=? ORDER BY m.id ASC""", (bid,)
    ).fetchall()
    return jsonify([row_to_dict(r) for r in rows])


@app.post("/api/bookings/<int:bid>/messages")
@require_roles("cliente", "admin", "operador")
def send_message(bid):
    data = request.get_json(force=True)
    body = (data.get("body") or "").strip()
    if not body:
        return jsonify({"error": "Escreva uma mensagem."}), 400
    if len(body) > 2000:
        return jsonify({"error": "Mensagem demasiado longa (máx. 2000 caracteres)."}), 400
    db = get_db()
    booking = db.execute("SELECT b.*, v.owner_id AS vehicle_owner_id FROM bookings b "
                          "JOIN vehicles v ON v.id=b.vehicle_id WHERE b.id=?", (bid,)).fetchone()
    if not booking:
        return jsonify({"error": "Reserva não encontrada."}), 404
    user = g.current_user
    if user["role"] == "cliente" and booking["user_id"] != user["id"]:
        return jsonify({"error": "Esta reserva não lhe pertence."}), 403
    if user["role"] == "operador" and not operator_can_see_booking(booking, user):
        return jsonify({"error": "Esta reserva não é de um veículo seu."}), 403
    cur = db.execute("INSERT INTO messages (booking_id, sender_id, body) VALUES (?,?,?)", (bid, user["id"], body))
    db.commit()
    if user["role"] == "cliente":
        # notificar só o Dono deste veículo — não todos os Donos da plataforma
        notify_team(booking["vehicle_owner_id"], "Nova mensagem", f"{user['name']} enviou uma mensagem sobre a reserva #{bid}.")
        if booking["assigned_driver_id"]:
            notify(booking["assigned_driver_id"], "Nova mensagem", f"{user['name']} enviou uma mensagem sobre a reserva #{bid}.")
    else:
        notify(booking["user_id"], "Nova mensagem", f"{user['name']} respondeu à sua mensagem sobre a reserva #{bid}.")
    return jsonify({"id": cur.lastrowid}), 201


@app.get("/api/messages/conversations")
@require_roles("admin", "operador")
def list_conversations():
    db = get_db()
    owner_filter = "AND v.owner_id=?" if g.current_user["role"] == "operador" else ""
    params = (fleet_owner_id(),) if g.current_user["role"] == "operador" else ()
    if is_team_driver():
        owner_filter += " AND b.assigned_driver_id=?"
        params = params + (g.current_user["id"],)
    rows = db.execute(
        f"""SELECT b.id AS booking_id, v.name AS vehicle_name, v.plate, u.name AS customer_name,
                  (SELECT COUNT(*) FROM messages m WHERE m.booking_id=b.id) AS message_count,
                  (SELECT body FROM messages m WHERE m.booking_id=b.id ORDER BY m.id DESC LIMIT 1) AS last_message,
                  (SELECT created_at FROM messages m WHERE m.booking_id=b.id ORDER BY m.id DESC LIMIT 1) AS last_at
           FROM bookings b JOIN vehicles v ON v.id=b.vehicle_id JOIN users u ON u.id=b.user_id
           WHERE (SELECT COUNT(*) FROM messages m WHERE m.booking_id=b.id) > 0 {owner_filter}
           ORDER BY last_at DESC""", params
    ).fetchall()
    return jsonify([row_to_dict(r) for r in rows])


# ---------------------------------------------------------------------------
# Registo de emails (para o Admin ver o que foi/seria enviado)
# ---------------------------------------------------------------------------

@app.get("/api/emails")
@require_roles("admin")
def list_emails():
    db = get_db()
    rows = db.execute("SELECT * FROM email_log ORDER BY id DESC LIMIT 100").fetchall()
    return jsonify({"items": [row_to_dict(r) for r in rows], "email_enabled": EMAIL_ENABLED})


# ---------------------------------------------------------------------------
# Cupões / descontos
# ---------------------------------------------------------------------------

@app.get("/api/coupons")
@require_roles("admin", "operador")
def list_coupons():
    db = get_db()
    rows = db.execute("SELECT * FROM coupons ORDER BY id DESC").fetchall()
    return jsonify([row_to_dict(r) for r in rows])


@app.post("/api/coupons")
@require_roles("admin")
def create_coupon():
    data = request.get_json(force=True)
    code = (data.get("code") or "").strip().upper()
    discount_type = data.get("discount_type")
    if not re.fullmatch(r"[A-Z0-9]{4,20}", code):
        raise ValidationError("O código deve ter 4 a 20 letras/números, sem espaços (ex: BEMVINDO15).", "code")
    if discount_type not in ("percentagem", "fixo"):
        raise ValidationError("Escolha o tipo de desconto.", "discount_type")
    discount_value = v_number(data.get("discount_value"), "discount_value", "o valor do desconto",
                              1, 90 if discount_type == "percentagem" else 100000)
    if data.get("valid_until"):
        try:
            if datetime.date.fromisoformat(data["valid_until"]) < datetime.date.today():
                raise ValidationError("A validade não pode ser no passado.", "valid_until")
        except ValueError:
            raise ValidationError("Data de validade inválida.", "valid_until")
    data["max_uses"] = v_number(data.get("max_uses"), "max_uses", "o máximo de utilizações", 1, 100000,
                                integer=True, required=False)
    db = get_db()
    try:
        cur = db.execute(
            """INSERT INTO coupons (code, discount_type, discount_value, valid_until, max_uses)
               VALUES (?,?,?,?,?)""",
            (code, discount_type, discount_value, data.get("valid_until"), data.get("max_uses")),
        )
        db.commit()
    except DB_INTEGRITY_ERROR:
        return jsonify({"error": "Já existe um cupão com este código."}), 409
    log_action(g.current_user["id"], "cupao_criado", code)
    return jsonify({"id": cur.lastrowid}), 201


@app.put("/api/coupons/<int:cid>/status")
@require_roles("admin")
def update_coupon_status(cid):
    data = request.get_json(force=True)
    active = 1 if data.get("active") else 0
    db = get_db()
    db.execute("UPDATE coupons SET active=? WHERE id=?", (active, cid))
    db.commit()
    log_action(g.current_user["id"], "cupao_atualizado", f"id={cid} ativo={active}")
    return jsonify({"ok": True})


# ---------------------------------------------------------------------------
# Manutenção da frota
# ---------------------------------------------------------------------------

@app.post("/api/vehicles/<int:vid>/maintenance")
@require_roles("admin", "operador")
def create_maintenance(vid):
    data = request.get_json(force=True)
    if data.get("type") not in care_svc.MAINT_TYPES:
        raise ValidationError("Escolha o tipo de manutenção.", "type")
    for k in ("done_at", "next_due_at"):
        if data.get(k):
            try:
                datetime.date.fromisoformat(data[k])
            except ValueError:
                raise ValidationError("Data inválida.", k)
    if not data.get("done_at") and not data.get("next_due_at"):
        raise ValidationError("Indique quando foi feita ou quando é a próxima.", "done_at")
    if data.get("done_at") and data["done_at"] > datetime.date.today().isoformat():
        raise ValidationError("A data 'Feito em' não pode ser no futuro.", "done_at")
    data["cost"] = v_number(data.get("cost"), "cost", "o custo (MT)", 0, 10000000, required=False)
    data["description"] = clean_text(data.get("description"), 300) or None
    km = v_number(data.get("odometer_km"), "odometer_km", "a quilometragem (km)", 0, 3000000, required=False, integer=True)
    db = get_db()
    vehicle = db.execute("SELECT * FROM vehicles WHERE id=?", (vid,)).fetchone()
    if not vehicle:
        return jsonify({"error": "Veículo não encontrado."}), 404
    if not owns_vehicle(vehicle, g.current_user):
        return jsonify({"error": "Sem permissão para registar manutenção neste veículo."}), 403
    cur = db.execute(
        """INSERT INTO maintenance_records (vehicle_id,type,description,done_at,next_due_at,cost,created_by,odometer_km)
           VALUES (?,?,?,?,?,?,?,?)""",
        (vid, data["type"], data.get("description"), data.get("done_at"), data.get("next_due_at"),
         data.get("cost"), g.current_user["id"], km),
    )
    if km is not None:
        db.execute("UPDATE vehicles SET odometer_km=? WHERE id=? AND (odometer_km IS NULL OR odometer_km < ?)", (km, vid, km))
    if data.get("done_at"):
        # o plano deste tipo passa a contar a partir desta manutenção (se for a mais recente)
        db.execute("UPDATE maintenance_plans SET last_done_at=?, last_done_km=COALESCE(?, last_done_km), notified_for=NULL "
                   "WHERE vehicle_id=? AND type=? AND active=1 AND (last_done_at IS NULL OR last_done_at <= ?)",
                   (data["done_at"], km if km is not None else vehicle["odometer_km"], vid, data["type"], data["done_at"]))
    db.commit()
    log_action(g.current_user["id"], "manutencao_registada", f"veiculo id={vid} tipo={data['type']}")
    return jsonify({"id": cur.lastrowid}), 201


@app.get("/api/vehicles/<int:vid>/maintenance")
@require_roles("admin", "operador")
def list_vehicle_maintenance(vid):
    db = get_db()
    vehicle = db.execute("SELECT * FROM vehicles WHERE id=?", (vid,)).fetchone()
    if not vehicle:
        return jsonify({"error": "Veículo não encontrado."}), 404
    if not owns_vehicle(vehicle, g.current_user):
        return jsonify({"error": "Sem permissão para ver a manutenção deste veículo."}), 403
    rows = db.execute(
        "SELECT * FROM maintenance_records WHERE vehicle_id=? ORDER BY id DESC", (vid,)
    ).fetchall()
    return jsonify([row_to_dict(r) for r in rows])


@app.get("/api/maintenance/upcoming")
@require_roles("admin", "operador")
def upcoming_maintenance():
    db = get_db()
    today = datetime.date.today().isoformat()
    limit = (datetime.date.today() + datetime.timedelta(days=30)).isoformat()
    owner_filter = "AND v.owner_id=?" if g.current_user["role"] == "operador" else ""
    params = [limit] if g.current_user["role"] != "operador" else [limit, fleet_owner_id()]
    rows = db.execute(
        f"""SELECT m.*, v.name AS vehicle_name, v.plate FROM maintenance_records m
           JOIN vehicles v ON v.id=m.vehicle_id
           WHERE m.next_due_at IS NOT NULL AND m.next_due_at <= ? {owner_filter}
             AND v.status <> 'inativo'
             AND NOT EXISTS (SELECT 1 FROM maintenance_plans mp WHERE mp.vehicle_id=m.vehicle_id AND mp.type=m.type AND mp.active=1)
           ORDER BY m.next_due_at ASC""", params
    ).fetchall()
    result = []
    for r in rows:
        d = row_to_dict(r)
        d["overdue"] = d["next_due_at"] < today
        result.append(d)
    return jsonify(result)


# ---------------------------------------------------------------------------
# Fase D — planos de manutenção, danos e ficha do veículo (regras em services/fleet_care.py)
# ---------------------------------------------------------------------------
def _care_error(exc):
    raise ValidationError(str(exc), exc.field)


def _plan_out(p, odometer_km=None):
    d = row_to_dict(p)
    d.update(care_svc.plan_due(d, odometer_km))
    d["type_label"] = care_svc.MAINT_TYPES.get(d["type"], d["type"])
    d["rule_label"] = care_svc.plan_rule_label(d)
    return d


def fleet_plans(db, vehicle_id=None):
    """Planos ativos da frota de quem pede (ou de um veículo), com a próxima data/km e o estado."""
    scope, params = fleet_scope()
    q = (f"SELECT mp.*, v.name AS vehicle_name, v.marca, v.plate, v.odometer_km AS vehicle_km FROM maintenance_plans mp "
         f"JOIN vehicles v ON v.id=mp.vehicle_id WHERE mp.active=1 AND v.status<>'inativo' {scope}")
    if vehicle_id:
        q += " AND mp.vehicle_id=?"
        params = params + [vehicle_id]
    order = {"atrasada": 0, "proxima": 1, "sem_registo": 2, "em_dia": 3}
    out = [_plan_out(p, p["vehicle_km"]) for p in db.execute(q + " ORDER BY v.name, mp.type", params).fetchall()]
    return sorted(out, key=lambda x: (order[x["status"]], x["next_date"] or "9999"))


_last_maint_check = 0.0
MAINT_PLAN_LOCK = 7404   # um pedido de planos de cada vez por frota (evita planos duplicados)


def check_maintenance_due(db, force=False):
    """Avisa a equipa (no máximo 1x/hora) quando um plano fica "a chegar" ou "em atraso" — uma vez por ciclo."""
    global _last_maint_check
    if not force and time.time() - _last_maint_check < 3600:
        return
    _last_maint_check = time.time()
    rows = db.execute("SELECT mp.*, v.owner_id, v.name AS vehicle_name, v.plate, v.odometer_km AS vehicle_km "
                      "FROM maintenance_plans mp JOIN vehicles v ON v.id=mp.vehicle_id "
                      "WHERE mp.active=1 AND v.status<>'inativo' AND v.owner_id IS NOT NULL").fetchall()
    sent = False
    for p in rows:
        due = care_svc.plan_due(row_to_dict(p), p["vehicle_km"])
        if due["status"] not in ("proxima", "atrasada"):
            continue
        key = f"{due['status']}|{due['next_date']}|{due['next_km']}"
        if p["notified_for"] == key:
            continue
        label = care_svc.MAINT_TYPES.get(p["type"], p["type"])
        when = " e ".join(x for x in (f"em {fmt_dt_pt(due['next_date'])}" if due["next_date"] else "",
                                      f"aos {due['next_km']:,} km".replace(",", " ") if due["next_km"] else "") if x)
        late = due["status"] == "atrasada"
        notify_team(p["owner_id"], "Manutenção em atraso" if late else "Manutenção a chegar",
                    f"{label} de {p['vehicle_name']} ({p['plate']}) {'estava marcada' if late else 'está marcada'} {when}. "
                    "Depois de a fazer, registe-a em Manutenção.", "alerta", roles=("admin_empresa", "gestor_frota"))
        db.execute("UPDATE maintenance_plans SET notified_for=? WHERE id=?", (key, p["id"]))
        sent = True
    if sent:
        db.commit()


@app.get("/api/maintenance/plans")
@require_roles("admin", "operador")
def list_maintenance_plans():
    db = get_db()
    check_maintenance_due(db)
    scope, params = fleet_scope()
    vehicles = db.execute(f"SELECT v.id, v.name, v.marca, v.plate, v.odometer_km FROM vehicles v WHERE v.status<>'inativo' {scope} "
                          "ORDER BY v.name", params).fetchall()
    return jsonify({"plans": fleet_plans(db), "vehicles": [row_to_dict(v) for v in vehicles],
                    "templates": care_svc.PLAN_TEMPLATES, "types": care_svc.MAINT_TYPES})


@app.post("/api/maintenance/plans")
@require_roles("admin", "operador")
def save_maintenance_plan():
    """Cria (ou atualiza) o plano de um tipo para um ou vários veículos da frota."""
    data = request.get_json(force=True, silent=True) or {}
    try:
        plan = care_svc.clean_plan(data, _local_now().date())
    except care_svc.FleetCareError as exc:
        _care_error(exc)
    try:
        ids = sorted({int(x) for x in (data.get("vehicle_ids") or [])})
    except (TypeError, ValueError):
        ids = []
    if not ids or len(ids) > 500:
        raise ValidationError("Escolha pelo menos um veículo.", "vehicle_ids")
    if plan["last_done_km"] is not None and len(ids) > 1:
        # cada carro tem a sua quilometragem: o mesmo número para vários carros estaria errado
        raise ValidationError("Os km da última vez são de um só carro. Para vários carros deixe em branco e indique-os "
                              "depois em \"Já fiz\" ou na ficha de cada um.", "last_done_km")
    db = get_db()
    vehicles = []
    for vid in ids:
        v, err = fleet_vehicle(db, vid)
        if err:
            return err
        vehicles.append(v)
    db.lock(MAINT_PLAN_LOCK, fleet_owner_id() or 0)
    created = updated = 0
    for v in vehicles:
        last_at, last_km = plan["last_done_at"], plan["last_done_km"]
        if not last_at:
            # sem data indicada: usa a última manutenção desse tipo já registada
            prev = db.execute("SELECT done_at, odometer_km FROM maintenance_records WHERE vehicle_id=? AND type=? AND done_at IS NOT NULL "
                              "ORDER BY done_at DESC, id DESC LIMIT 1", (v["id"], plan["type"])).fetchone()
            if prev:
                last_at, last_km = prev["done_at"], last_km if last_km is not None else prev["odometer_km"]
        cur = db.execute("SELECT id FROM maintenance_plans WHERE vehicle_id=? AND type=? AND active=1", (v["id"], plan["type"])).fetchone()
        if cur:
            db.execute("UPDATE maintenance_plans SET every_km=?, every_months=?, last_done_at=COALESCE(?, last_done_at), "
                       "last_done_km=COALESCE(?, last_done_km), notified_for=NULL WHERE id=?",
                       (plan["every_km"], plan["every_months"], last_at, last_km, cur["id"]))
            updated += 1
        else:
            db.execute("INSERT INTO maintenance_plans (vehicle_id, type, every_km, every_months, last_done_at, last_done_km, created_by) "
                       "VALUES (?,?,?,?,?,?,?)", (v["id"], plan["type"], plan["every_km"], plan["every_months"], last_at, last_km,
                                                  g.current_user["id"]))
            created += 1
    db.commit()
    log_action(g.current_user["id"], "plano_manutencao", f"tipo={plan['type']} veiculos={ids}")
    return jsonify({"created": created, "updated": updated, "plans": fleet_plans(db)}), 201


@app.delete("/api/maintenance/plans/<int:pid>")
@require_roles("admin", "operador")
def stop_maintenance_plan(pid):
    """Deixa de seguir um plano (fica guardado, desativado)."""
    db = get_db()
    p = db.execute("SELECT * FROM maintenance_plans WHERE id=? AND active=1", (pid,)).fetchone()
    if not p:
        return jsonify({"error": "Plano não encontrado."}), 404
    _, err = fleet_vehicle(db, p["vehicle_id"])
    if err:
        return err
    db.execute("UPDATE maintenance_plans SET active=0 WHERE id=?", (pid,))
    db.commit()
    log_action(g.current_user["id"], "plano_manutencao_parado", f"plano id={pid}")
    return jsonify({"ok": True})


def _damage_out(r):
    d = row_to_dict(r)
    d["part_label"] = care_svc.DAMAGE_PARTS.get(d.get("part") or "outro", "Outro")
    d["severity_label"] = care_svc.DAMAGE_SEVERITY.get(d.get("severity") or "ligeiro", "Ligeiro")
    d["status_label"] = care_svc.DAMAGE_STATUS.get(d["status"], d["status"])
    d["open"] = d["status"] in care_svc.OPEN_DAMAGE
    try:
        d["photos"] = json.loads(d.get("photos") or "[]")
    except ValueError:
        d["photos"] = []
    return d


def vehicle_damages(db, vid, only_open=False):
    q = ("SELECT d.*, u.name AS customer_name FROM damages d LEFT JOIN users u ON u.id=d.customer_id WHERE d.vehicle_id=?"
         + (" AND d.status IN ('registado','em_reparacao')" if only_open else "") + " ORDER BY d.id DESC LIMIT 200")
    return [_damage_out(r) for r in db.execute(q, (vid,)).fetchall()]


@app.get("/api/vehicles/<int:vid>/damages")
@require_roles("admin", "operador")
def list_vehicle_damages(vid):
    db = get_db()
    _, err = fleet_vehicle(db, vid)
    if err:
        return err
    return jsonify({"damages": vehicle_damages(db, vid, request.args.get("open") == "1"),
                    "parts": care_svc.DAMAGE_PARTS, "severity": care_svc.DAMAGE_SEVERITY, "status": care_svc.DAMAGE_STATUS})


@app.post("/api/vehicles/<int:vid>/damages")
@require_roles("admin", "operador")
def create_vehicle_damage(vid):
    """Regista um dano encontrado no carro (fora da devolução, que já os regista sozinha). Fotos opcionais (até 6)."""
    db = get_db()
    v, err = fleet_vehicle(db, vid)
    if err:
        return err
    f = request.form if request.form else (request.get_json(force=True, silent=True) or {})
    try:
        dmg = care_svc.clean_damage(f)
    except care_svc.FleetCareError as exc:
        _care_error(exc)
    booking_id = customer_id = None
    if f.get("booking_id"):
        try:
            b = db.execute("SELECT id, user_id FROM bookings WHERE id=? AND vehicle_id=?", (int(f.get("booking_id")), vid)).fetchone()
        except (TypeError, ValueError):
            b = None
        if not b:
            raise ValidationError("Essa reserva não é deste veículo.", "booking_id")
        booking_id, customer_id = b["id"], b["user_id"]
    amount = v_number(f.get("amount"), "amount", "o valor cobrado ao cliente (MT)", 0, 10000000, required=False) or 0
    if amount and not booking_id:
        raise ValidationError("Só se cobra ao cliente um dano ligado a uma reserva.", "amount")
    files = [x for x in request.files.getlist("photos") if x and x.filename] if request.files else []
    if len(files) > 6:
        raise ValidationError("Máximo de 6 fotos por dano.", "photos")
    photos = []
    for x in files:
        content = x.read()
        if not image_kind(content):
            raise ValidationError(f"{x.filename}: não é uma imagem JPG/PNG/WEBP.", "photos")
        content, kind = optimize_image(content, 1600)
        name = f"{uuid.uuid4().hex}.{kind}"
        store_file(os.path.join(UPLOAD_FOLDER, name), content)
        photos.append(f"/uploads/inspections/{name}")
    cur = db.execute("INSERT INTO damages (vehicle_id, booking_id, customer_id, description, amount, photos, created_by, part, severity, updated_at) "
                     "VALUES (?,?,?,?,?,?,?,?,?,?)", (vid, booking_id, customer_id, dmg["description"], amount, json.dumps(photos),
                                                      g.current_user["id"], dmg["part"], dmg["severity"], _local_now().strftime("%Y-%m-%d %H:%M:%S")))
    db.commit()
    log_action(g.current_user["id"], "dano_registado", f"veiculo id={vid} dano id={cur.lastrowid}")
    return jsonify(_damage_out(db.execute("SELECT d.*, NULL AS customer_name FROM damages d WHERE d.id=?", (cur.lastrowid,)).fetchone())), 201


@app.put("/api/damages/<int:did>")
@require_roles("admin", "operador")
def update_damage(did):
    """Acompanha a reparação: estado, custo e data. Ao marcar reparado pode lançar o custo nas despesas do carro."""
    data = request.get_json(force=True, silent=True) or {}
    db = get_db()
    d = db.execute("SELECT * FROM damages WHERE id=?", (did,)).fetchone()
    if not d:
        return jsonify({"error": "Dano não encontrado."}), 404
    v, err = fleet_vehicle(db, d["vehicle_id"])
    if err:
        return err
    status = data.get("status", d["status"])
    if status not in care_svc.DAMAGE_STATUS:
        raise ValidationError("Estado inválido.", "status")
    cost = v_number(data.get("repair_cost"), "repair_cost", "o custo da reparação (MT)", 0, 10000000, required=False)
    repaired_at = None
    if status == "reparado":
        try:
            repaired_at = datetime.date.fromisoformat(str(data.get("repaired_at") or _local_now().date().isoformat())[:10])
        except ValueError:
            raise ValidationError("Data inválida.", "repaired_at")
        if repaired_at > _local_now().date():
            raise ValidationError("A data da reparação não pode ser no futuro.", "repaired_at")
    now = _local_now().strftime("%Y-%m-%d %H:%M:%S")
    db.execute("UPDATE damages SET status=?, repair_cost=COALESCE(?, repair_cost), repaired_at=?, notes=COALESCE(?, notes), updated_at=? "
               "WHERE id=?", (status, cost, repaired_at.isoformat() if repaired_at else None,
                              clean_text(data.get("notes"), 300) or None, now, did))
    expense = None
    if status == "reparado" and cost and data.get("add_expense") and has_perm("finance.reports") and v["owner_id"]:
        cur = db.execute("INSERT INTO vehicle_expenses (vehicle_id, owner_id, category, amount, expense_date, notes, created_by) "
                         "VALUES (?,?,?,?,?,?,?)", (v["id"], v["owner_id"], "manutencao", cost, repaired_at.isoformat(),
                                                    f"Reparação: {d['description']}"[:200], g.current_user["id"]))
        expense = cur.lastrowid
    db.commit()
    log_action(g.current_user["id"], "dano_atualizado", f"dano id={did} estado={status}")
    out = _damage_out(db.execute("SELECT d.*, u.name AS customer_name FROM damages d LEFT JOIN users u ON u.id=d.customer_id "
                                 "WHERE d.id=?", (did,)).fetchone())
    out["expense_id"] = expense
    return jsonify(out)


@app.get("/api/vehicles/<int:vid>/file")
@require_roles("admin", "operador")
def vehicle_file(vid):
    """Ficha do veículo: dados, estado, documentos, manutenção (planos e histórico), danos, bloqueios, últimas reservas e,
    para quem vê as finanças, o dinheiro deste ano. Só da frota de quem pede."""
    db = get_db()
    v, err = fleet_vehicle(db, vid)
    if err:
        return err
    check_maintenance_due(db)
    today = _local_now().date()
    year_start = today.replace(month=1, day=1).isoformat()
    vd = row_to_dict(v)
    vd["photos"] = [row_to_dict(p) for p in db.execute("SELECT id, url, thumb_url FROM vehicle_photos WHERE vehicle_id=? ORDER BY id LIMIT 8",
                                                       (vid,)).fetchall()]
    vd["inactive_reason_label"] = care_svc.INACTIVE_REASONS.get(v["inactive_reason"]) if v["inactive_reason"] else None
    docs = []
    for d in db.execute("SELECT * FROM documents WHERE vehicle_id=? ORDER BY id DESC", (vid,)).fetchall():
        if any(x["document_type"] == d["document_type"] for x in docs):
            continue          # só o mais recente de cada tipo
        x = _doc_out(d)
        x["document_type"] = d["document_type"]
        x["label"] = VEHICLE_DOCUMENT_TYPES.get(d["document_type"], d["document_type"])
        x["expired"] = bool(d["expires_at"] and d["expires_at"] < today.isoformat())
        x["expiring"] = bool(d["expires_at"] and not x["expired"] and d["expires_at"] <= (today + datetime.timedelta(days=30)).isoformat())
        docs.append(x)
    maint = [dict(row_to_dict(m), type_label=care_svc.MAINT_TYPES.get(m["type"], m["type"])) for m in db.execute(
        "SELECT * FROM maintenance_records WHERE vehicle_id=? ORDER BY COALESCE(done_at, next_due_at) DESC, id DESC LIMIT 30", (vid,)).fetchall()]
    blocks = [row_to_dict(b) for b in db.execute("SELECT * FROM vehicle_blocks WHERE vehicle_id=? AND end_date >= ? ORDER BY start_date",
                                                 (vid, today.isoformat())).fetchall()]
    bookings = [row_to_dict(b) for b in db.execute(
        "SELECT b.id, b.start_date, b.end_date, b.status, b.total_price, b.source, u.name AS customer_name FROM bookings b "
        "JOIN users u ON u.id=b.user_id WHERE b.vehicle_id=? ORDER BY b.start_date DESC, b.id DESC LIMIT 10", (vid,)).fetchall()] \
        if has_perm("bookings.view") else []          # o mecânico não vê clientes nem valores das reservas
    damages = vehicle_damages(db, vid)
    stats = db.execute("SELECT COUNT(*) n, COALESCE(SUM(CASE WHEN status IN ('confirmada','em_curso','concluida') THEN 1 ELSE 0 END),0) done "
                       "FROM bookings WHERE vehicle_id=?", (vid,)).fetchone()
    out = {"vehicle": vd, "documents": docs, "plans": fleet_plans(db, vid), "maintenance": maint, "damages": damages,
           "open_damages": sum(1 for d in damages if d["open"]), "blocks": blocks, "bookings": bookings,
           "counts": {"bookings": stats["n"], "rentals": stats["done"]}, "money": None,
           "labels": {"inactive": care_svc.INACTIVE_REASONS, "block": BLOCK_REASONS}}
    if has_perm("finance.reports"):
        rented = db.execute("SELECT start_date, end_date, total_price FROM bookings WHERE vehicle_id=? AND status IN ('confirmada','em_curso','concluida') "
                            "AND end_date > ?", (vid, year_start)).fetchall()
        days = sum(len(fleet_days_in_range(r["start_date"], r["end_date"], today.replace(month=1, day=1), today + datetime.timedelta(days=1)))
                   for r in rented)
        revenue = sum(float(r["total_price"] or 0) for r in rented if str(r["start_date"]) >= year_start)
        expenses = db.execute("SELECT COALESCE(SUM(amount),0) s FROM vehicle_expenses WHERE vehicle_id=? AND expense_date >= ?",
                              (vid, year_start)).fetchone()["s"]
        maint_cost = db.execute("SELECT COALESCE(SUM(cost),0) s FROM maintenance_records WHERE vehicle_id=? AND done_at >= ?",
                                (vid, year_start)).fetchone()["s"]
        charged = db.execute("SELECT COALESCE(SUM(amount),0) s FROM damages WHERE vehicle_id=? AND created_at >= ?",
                             (vid, year_start)).fetchone()["s"]
        out["money"] = {"year": today.year, "revenue": round(revenue, 2), "expenses": round(float(expenses), 2),
                        "maintenance": round(float(maint_cost), 2), "damages_charged": round(float(charged), 2),
                        "result": round(revenue - float(expenses) - float(maint_cost), 2), "days_rented": days,
                        "days_so_far": (today - today.replace(month=1, day=1)).days + 1}
    return jsonify(out)


# ---------------------------------------------------------------------------
# Fase E — clientes da frota: notas, frequentes, lista negra e empresas clientes (regras em services/customers.py).
# Tudo é PRIVADO de cada frota: nunca aparece ao cliente nem a outras empresas.
# ---------------------------------------------------------------------------
def _cust_error(exc):
    raise ValidationError(str(exc), exc.field)


FLEET_LINK_SQL = ("(u.created_by_owner=? OR EXISTS (SELECT 1 FROM bookings bx JOIN vehicles vx ON vx.id=bx.vehicle_id "
                  "WHERE bx.user_id=u.id AND vx.owner_id=?))")
# contacto visível só depois de haver uma reserva confirmada (ou feita pela equipa) — como nas reservas
CONTACT_OK_SQL = ("(u.created_by_owner=? OR EXISTS (SELECT 1 FROM bookings bc JOIN vehicles vc ON vc.id=bc.vehicle_id "
                  "WHERE bc.user_id=u.id AND vc.owner_id=? AND (bc.status IN ('confirmada','em_curso','concluida','no_show') "
                  "OR COALESCE(bc.source,'online')<>'online')))")


def customer_profile(db, owner_id, customer_id):
    p = db.execute("SELECT * FROM customer_profiles WHERE owner_id=? AND customer_id=?", (owner_id, customer_id)).fetchone()
    return row_to_dict(p) if p else {"vip": 0, "blacklisted": 0, "blacklist_reason": None, "business_client_id": None}


def is_blacklisted(db, owner_id, customer_id):
    return bool(owner_id and db.execute("SELECT 1 FROM customer_profiles WHERE owner_id=? AND customer_id=? AND blacklisted=1",
                                        (owner_id, customer_id)).fetchone())


def _fleet_customer(db, cid):
    """O cliente, se for desta frota (já reservou ou foi registado pela equipa)."""
    oid = fleet_owner_id()
    u = db.execute(f"SELECT u.*, {CONTACT_OK_SQL} AS contact_ok FROM users u WHERE u.id=? AND u.role='cliente' AND {FLEET_LINK_SQL}",
                   (oid, oid, cid, oid, oid)).fetchone()
    if not u:
        return None, (jsonify({"error": "Cliente não encontrado na sua frota."}), 404)
    return u, None


def _business_client(db, bcid, oid=None):
    oid = oid or fleet_owner_id()
    try:
        return db.execute("SELECT * FROM business_clients WHERE id=? AND owner_id=?", (int(bcid), oid)).fetchone()
    except (TypeError, ValueError):
        return None


def _public_email(e):
    return None if not e or str(e).endswith(".invalid") else e


@app.get("/api/owner/clients")
@require_roles("operador")
def owner_clients():
    """Lista de clientes da frota com o historial nesta frota e as marcas da equipa."""
    db = get_db()
    oid = fleet_owner_id()
    q = "%" + clean_text(request.args.get("q"), 60).lower() + "%"
    rows = db.execute(
        f"""SELECT u.id, u.name, u.phone, u.email, {CONTACT_OK_SQL} AS contact_ok,
                  COUNT(b.id) AS bookings,
                  COALESCE(SUM(CASE WHEN b.status='concluida' THEN 1 ELSE 0 END),0) AS done,
                  COALESCE(SUM(CASE WHEN b.status='no_show' THEN 1 ELSE 0 END),0) AS no_shows,
                  COALESCE(SUM(CASE WHEN b.status='cancelada' THEN 1 ELSE 0 END),0) AS cancelled,
                  COALESCE(SUM(CASE WHEN b.status IN ('confirmada','em_curso','concluida') THEN b.total_price ELSE 0 END),0) AS spent,
                  MAX(b.start_date) AS last_date
           FROM users u LEFT JOIN bookings b ON b.user_id=u.id AND b.vehicle_id IN (SELECT id FROM vehicles WHERE owner_id=?)
           WHERE u.role='cliente' AND {FLEET_LINK_SQL}
             AND (LOWER(u.name) LIKE ? OR COALESCE(u.phone,'') LIKE ? OR LOWER(u.email) LIKE ?)
           GROUP BY u.id, u.name, u.phone, u.email ORDER BY MAX(b.start_date) DESC NULLS LAST, u.name LIMIT 500""",
        (oid, oid, oid, oid, oid, q, q, q)).fetchall()
    profs = {p["customer_id"]: row_to_dict(p) for p in db.execute("SELECT * FROM customer_profiles WHERE owner_id=?", (oid,)).fetchall()}
    bcs = {b["id"]: b["name"] for b in db.execute("SELECT id, name FROM business_clients WHERE owner_id=?", (oid,)).fetchall()}
    notes = {r["customer_id"]: r["n"] for r in db.execute("SELECT customer_id, COUNT(*) n FROM customer_notes WHERE owner_id=? "
                                                          "GROUP BY customer_id", (oid,)).fetchall()}
    out = []
    for r in rows:
        p = profs.get(r["id"], {})
        ok = bool(r["contact_ok"])
        out.append({"id": r["id"], "name": r["name"], "phone": r["phone"] if ok else None, "email": _public_email(r["email"]) if ok else None,
                    "bookings": r["bookings"], "done": r["done"], "no_shows": r["no_shows"], "cancelled": r["cancelled"],
                    "spent": round(float(r["spent"] or 0), 2), "last_date": r["last_date"], "vip": bool(p.get("vip")),
                    "blacklisted": bool(p.get("blacklisted")), "business_client_id": p.get("business_client_id"),
                    "business_name": bcs.get(p.get("business_client_id")), "notes": notes.get(r["id"], 0)})
    f = request.args.get("filter")
    if f == "vip":
        out = [x for x in out if x["vip"]]
    elif f == "lista_negra":
        out = [x for x in out if x["blacklisted"]]
    elif f == "empresa":
        out = [x for x in out if x["business_client_id"]]
    return jsonify({"clients": out, "counts": {"all": len(rows), "vip": sum(1 for p in profs.values() if p["vip"]),
                                               "lista_negra": sum(1 for p in profs.values() if p["blacklisted"]),
                                               "empresa": sum(1 for p in profs.values() if p["business_client_id"])},
                    "business_clients": [{"id": k, "name": v} for k, v in sorted(bcs.items(), key=lambda x: x[1])]})


@app.get("/api/owner/clients/<int:cid>")
@require_roles("operador")
def owner_client_file(cid):
    db = get_db()
    u, err = _fleet_customer(db, cid)
    if err:
        return err
    oid = fleet_owner_id()
    ok = bool(u["contact_ok"])
    prof = customer_profile(db, oid, cid)
    bookings = [row_to_dict(b) for b in db.execute(
        "SELECT b.id, b.start_date, b.end_date, b.status, b.total_price, b.source, b.business_client_id, v.name AS vehicle_name, v.plate "
        "FROM bookings b JOIN vehicles v ON v.id=b.vehicle_id WHERE b.user_id=? AND v.owner_id=? ORDER BY b.start_date DESC, b.id DESC LIMIT 50",
        (cid, oid)).fetchall()]
    notes = [row_to_dict(n) for n in db.execute(
        "SELECT n.id, n.body, n.created_at, n.created_by, a.name AS author FROM customer_notes n LEFT JOIN users a ON a.id=n.created_by "
        "WHERE n.owner_id=? AND n.customer_id=? ORDER BY n.id DESC", (oid, cid)).fetchall()]
    damages = [row_to_dict(d) for d in db.execute(
        "SELECT d.description, d.amount, d.created_at, d.booking_id, v.plate FROM damages d JOIN vehicles v ON v.id=d.vehicle_id "
        "WHERE d.customer_id=? AND v.owner_id=? ORDER BY d.id DESC", (cid, oid)).fetchall()]
    bc = _business_client(db, prof.get("business_client_id"), oid) if prof.get("business_client_id") else None
    by = db.execute("SELECT name FROM users WHERE id=?", (prof.get("blacklisted_by"),)).fetchone() if prof.get("blacklisted_by") else None
    spent = sum(float(b["total_price"] or 0) for b in bookings if b["status"] in ("confirmada", "em_curso", "concluida"))
    rep = customer_reputation(db, cid)
    return jsonify({
        "customer": {"id": u["id"], "name": u["name"], "phone": u["phone"] if ok else None, "email": _public_email(u["email"]) if ok else None,
                     "license_number": u["license_number"] if ok else None, "city": u["city"], "since": u["created_at"],
                     "registered_by_team": u["created_by_owner"] == oid},
        "contact_hidden": not ok,
        "profile": {"vip": bool(prof.get("vip")), "blacklisted": bool(prof.get("blacklisted")), "blacklist_reason": prof.get("blacklist_reason"),
                    "blacklisted_at": prof.get("blacklisted_at"), "blacklisted_by": by["name"] if by else None,
                    "business_client_id": prof.get("business_client_id"), "business_client": row_to_dict(bc) if bc else None},
        "stats": {"bookings": len(bookings), "done": sum(1 for b in bookings if b["status"] == "concluida"),
                  "no_shows": sum(1 for b in bookings if b["status"] == "no_show"),
                  "cancelled": sum(1 for b in bookings if b["status"] == "cancelada"), "spent": round(spent, 2),
                  "damages": len(damages), "damages_charged": round(sum(float(d["amount"] or 0) for d in damages), 2)},
        "reputation": rep, "bookings": bookings, "notes": notes, "damages": damages,
        "business_clients": [row_to_dict(x) for x in db.execute("SELECT id, name FROM business_clients WHERE owner_id=? AND active=1 ORDER BY name",
                                                               (oid,)).fetchall()],
        "can_delete_any_note": team_context(g.current_user)["role"] in ("dono", "admin_empresa")})


@app.put("/api/owner/clients/<int:cid>")
@require_roles("operador")
def owner_client_update(cid):
    """Marcas da equipa sobre o cliente: frequente, lista negra (com motivo) e empresa a que pertence."""
    data = request.get_json(force=True, silent=True) or {}
    db = get_db()
    u, err = _fleet_customer(db, cid)
    if err:
        return err
    oid = fleet_owner_id()
    prof = customer_profile(db, oid, cid)
    vip = int(bool(data["vip"])) if "vip" in data else int(prof.get("vip") or 0)
    black, reason, b_at, b_by = int(prof.get("blacklisted") or 0), prof.get("blacklist_reason"), prof.get("blacklisted_at"), prof.get("blacklisted_by")
    if "blacklisted" in data:
        if data["blacklisted"] and not black:
            try:
                reason = care_cust.clean_blacklist_reason(data.get("blacklist_reason"))
            except care_cust.CustomerError as exc:
                _cust_error(exc)
            black, b_at, b_by = 1, _local_now().strftime("%Y-%m-%d %H:%M:%S"), g.current_user["id"]
        elif not data["blacklisted"]:
            black, reason, b_at, b_by = 0, None, None, None
    bcid = prof.get("business_client_id")
    if "business_client_id" in data:
        if data["business_client_id"] in (None, "", 0, "0"):
            bcid = None
        else:
            bc = _business_client(db, data["business_client_id"], oid)
            if not bc:
                raise ValidationError("Empresa cliente não encontrada.", "business_client_id")
            bcid = bc["id"]
    now = _local_now().strftime("%Y-%m-%d %H:%M:%S")
    db.execute("INSERT INTO customer_profiles (owner_id, customer_id, vip, blacklisted, blacklist_reason, blacklisted_at, blacklisted_by, "
               "business_client_id, updated_at) VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT (owner_id, customer_id) DO UPDATE SET "
               "vip=EXCLUDED.vip, blacklisted=EXCLUDED.blacklisted, blacklist_reason=EXCLUDED.blacklist_reason, "
               "blacklisted_at=EXCLUDED.blacklisted_at, blacklisted_by=EXCLUDED.blacklisted_by, "
               "business_client_id=EXCLUDED.business_client_id, updated_at=EXCLUDED.updated_at",
               (oid, cid, vip, black, reason, b_at, b_by, bcid, now))
    active = db.execute("SELECT COUNT(*) c FROM bookings b JOIN vehicles v ON v.id=b.vehicle_id WHERE b.user_id=? AND v.owner_id=? "
                        "AND b.status IN ('pendente','confirmada','em_curso')", (cid, oid)).fetchone()["c"]
    db.commit()
    if "blacklisted" in data and bool(data["blacklisted"]) != bool(prof.get("blacklisted")):
        log_action(g.current_user["id"], "cliente_lista_negra" if black else "cliente_fora_lista_negra",
                   f"cliente id={cid} frota={oid}" + (f" motivo={reason}" if black else ""))
    return jsonify({"ok": True, "vip": bool(vip), "blacklisted": bool(black), "business_client_id": bcid,
                    "active_bookings": active if black else 0})


@app.post("/api/owner/clients/<int:cid>/notes")
@require_roles("operador")
def owner_client_note(cid):
    db = get_db()
    _, err = _fleet_customer(db, cid)
    if err:
        return err
    try:
        body = care_cust.clean_note((request.get_json(force=True, silent=True) or {}).get("body"))
    except care_cust.CustomerError as exc:
        _cust_error(exc)
    cur = db.execute("INSERT INTO customer_notes (owner_id, customer_id, body, created_by) VALUES (?,?,?,?)",
                     (fleet_owner_id(), cid, body, g.current_user["id"]))
    db.commit()
    return jsonify({"id": cur.lastrowid, "body": body, "author": g.current_user["name"]}), 201


@app.delete("/api/owner/clients/<int:cid>/notes/<int:nid>")
@require_roles("operador")
def owner_client_note_delete(cid, nid):
    """Apaga uma nota: quem a escreveu, ou o responsável da conta."""
    db = get_db()
    n = db.execute("SELECT * FROM customer_notes WHERE id=? AND customer_id=? AND owner_id=?", (nid, cid, fleet_owner_id())).fetchone()
    if not n:
        return jsonify({"error": "Nota não encontrada."}), 404
    if n["created_by"] != g.current_user["id"] and team_context(g.current_user)["role"] not in ("dono", "admin_empresa"):
        return jsonify({"error": "Só quem escreveu a nota (ou o responsável da conta) a pode apagar."}), 403
    db.execute("DELETE FROM customer_notes WHERE id=?", (nid,))
    db.commit()
    log_action(g.current_user["id"], "nota_cliente_apagada", f"cliente id={cid} nota id={nid}")
    return jsonify({"ok": True})


def _bc_out(db, bc):
    d = row_to_dict(bc)
    d["terms_label"] = care_cust.terms_label(bc["payment_terms_days"])
    d["members"] = db.execute("SELECT COUNT(*) c FROM customer_profiles WHERE owner_id=? AND business_client_id=?",
                              (bc["owner_id"], bc["id"])).fetchone()["c"]
    open_inv = db.execute("SELECT COUNT(*) n, COALESCE(SUM(total),0) s FROM invoices i JOIN bookings b ON b.id=i.booking_id "
                          "WHERE i.issuer_id=? AND b.business_client_id=? AND i.status IN ('emitida','pagamento_declarado')",
                          (bc["owner_id"], bc["id"])).fetchone()
    d["open_invoices"], d["open_amount"] = open_inv["n"], round(float(open_inv["s"] or 0), 2)
    return d



# ======================= Fase F — tarifas da frota =======================
def _season_out(r, names):
    d = row_to_dict(r)
    d["vehicle_name"] = names.get(d["vehicle_id"]) if d.get("vehicle_id") else None
    return d


@app.get("/api/owner/tariffs")
@require_roles("operador")
def owner_tariffs():
    db = get_db()
    oid = fleet_owner_id()
    names = {r["id"]: f"{r['name']} ({r['plate']})" for r in db.execute(
        "SELECT id, name, plate FROM vehicles WHERE owner_id=? ORDER BY name", (oid,)).fetchall()}
    seasons = [_season_out(r, names) for r in db.execute(
        "SELECT * FROM rate_seasons WHERE owner_id=? ORDER BY active DESC, start_date DESC, id DESC", (oid,)).fetchall()]
    extras = [row_to_dict(r) for r in db.execute(
        "SELECT x.*, (SELECT COUNT(*) FROM booking_extras be WHERE be.extra_id=x.id) AS uses FROM rental_extras x "
        "WHERE x.owner_id=? ORDER BY x.active DESC, x.kind, x.name", (oid,)).fetchall()]
    pol = db.execute("SELECT * FROM rental_policies WHERE owner_id=?", (oid,)).fetchone()
    today = _local_now().date().isoformat()
    return jsonify({"seasons": seasons, "extras": extras, "policy": row_to_dict(pol) if pol else None,
                    "vehicles": [{"id": k, "name": v} for k, v in names.items()], "today": today,
                    "charges": tariffs.CHARGES, "policy_text": tariffs.policy_text(row_to_dict(pol) if pol else None)})


def _own_vehicle_or_error(db, vid, oid):
    if vid and not db.execute("SELECT 1 FROM vehicles WHERE id=? AND owner_id=?", (vid, oid)).fetchone():
        raise ValidationError("Escolha um veículo da sua frota.", "vehicle_id")


@app.post("/api/owner/seasons")
@require_roles("operador")
def create_season():
    db = get_db()
    oid = fleet_owner_id()
    d = tariffs.clean_season(request.get_json(force=True, silent=True) or {})
    _own_vehicle_or_error(db, d["vehicle_id"], oid)
    cur = db.execute("INSERT INTO rate_seasons (owner_id, vehicle_id, name, start_date, end_date, pct, created_by) "
                     "VALUES (?,?,?,?,?,?,?)", (oid, d["vehicle_id"], d["name"], d["start_date"], d["end_date"], d["pct"],
                                                g.current_user["id"]))
    db.commit()
    log_action(g.current_user["id"], "epoca_criada", f"{d['name']} {d['start_date']}..{d['end_date']} {d['pct']:+g}%")
    return jsonify({"id": cur.lastrowid}), 201


@app.put("/api/owner/seasons/<int:sid>")
@require_roles("operador")
def update_season(sid):
    db = get_db()
    oid = fleet_owner_id()
    row = db.execute("SELECT * FROM rate_seasons WHERE id=? AND owner_id=?", (sid, oid)).fetchone()
    if not row:
        return jsonify({"error": "Época não encontrada."}), 404
    data = request.get_json(force=True, silent=True) or {}
    if set(data) == {"active"}:
        db.execute("UPDATE rate_seasons SET active=? WHERE id=?", (1 if data["active"] else 0, sid))
        db.commit()
        log_action(g.current_user["id"], "epoca_" + ("ativada" if data["active"] else "desativada"), f"id={sid}")
        return jsonify({"ok": True})
    d = tariffs.clean_season(data)
    _own_vehicle_or_error(db, d["vehicle_id"], oid)
    db.execute("UPDATE rate_seasons SET vehicle_id=?, name=?, start_date=?, end_date=?, pct=? WHERE id=?",
               (d["vehicle_id"], d["name"], d["start_date"], d["end_date"], d["pct"], sid))
    db.commit()
    log_action(g.current_user["id"], "epoca_editada", f"id={sid}")
    return jsonify({"ok": True})


@app.post("/api/owner/extras")
@require_roles("operador")
def create_extra():
    db = get_db()
    d = tariffs.clean_extra(request.get_json(force=True, silent=True) or {})
    cur = db.execute("INSERT INTO rental_extras (owner_id, kind, name, description, price, charge, excess_amount, max_qty, created_by) "
                     "VALUES (?,?,?,?,?,?,?,?,?)", (fleet_owner_id(), d["kind"], d["name"], d["description"], d["price"],
                                                    d["charge"], d["excess_amount"], d["max_qty"], g.current_user["id"]))
    db.commit()
    log_action(g.current_user["id"], "extra_criado", f"{d['kind']} {d['name']} MT {d['price']}")
    return jsonify({"id": cur.lastrowid}), 201


@app.put("/api/owner/extras/<int:eid>")
@require_roles("operador")
def update_extra(eid):
    db = get_db()
    if not db.execute("SELECT 1 FROM rental_extras WHERE id=? AND owner_id=?", (eid, fleet_owner_id())).fetchone():
        return jsonify({"error": "Extra não encontrado."}), 404
    data = request.get_json(force=True, silent=True) or {}
    if set(data) == {"active"}:
        db.execute("UPDATE rental_extras SET active=? WHERE id=?", (1 if data["active"] else 0, eid))
    else:
        d = tariffs.clean_extra(data)
        # as reservas já feitas guardam o nome e o preço do momento: mudar aqui só vale para as próximas
        db.execute("UPDATE rental_extras SET kind=?, name=?, description=?, price=?, charge=?, excess_amount=?, max_qty=? WHERE id=?",
                   (d["kind"], d["name"], d["description"], d["price"], d["charge"], d["excess_amount"], d["max_qty"], eid))
    db.commit()
    log_action(g.current_user["id"], "extra_editado", f"id={eid}")
    return jsonify({"ok": True})


@app.put("/api/owner/rental-policy")
@require_roles("operador")
def save_rental_policy():
    db = get_db()
    oid = fleet_owner_id()
    d = tariffs.clean_policy(request.get_json(force=True, silent=True) or {})
    now = _local_now().strftime("%Y-%m-%d %H:%M:%S")
    db.execute("INSERT INTO rental_policies (owner_id, min_age, min_license_years, cancel_free_hours, cancel_fee_pct, cancel_note, "
               "no_show_fee_pct, updated_by, updated_at) VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT (owner_id) DO UPDATE SET "
               "min_age=EXCLUDED.min_age, min_license_years=EXCLUDED.min_license_years, cancel_free_hours=EXCLUDED.cancel_free_hours, "
               "cancel_fee_pct=EXCLUDED.cancel_fee_pct, cancel_note=EXCLUDED.cancel_note, no_show_fee_pct=EXCLUDED.no_show_fee_pct, "
               "updated_by=EXCLUDED.updated_by, updated_at=EXCLUDED.updated_at",
               (oid, d["min_age"], d["min_license_years"], d["cancel_free_hours"], d["cancel_fee_pct"], d["cancel_note"],
                d["no_show_fee_pct"], g.current_user["id"], now))
    db.commit()
    log_action(g.current_user["id"], "politica_aluguer", json.dumps(d, ensure_ascii=False)[:300])
    return jsonify({"ok": True, "policy": d, "policy_text": tariffs.policy_text(d)})


def _public_vehicle(db, vid):
    return db.execute("SELECT v.* FROM vehicles v WHERE v.id=?" + PUBLIC_VEHICLE_SQL, (vid,)).fetchone()


@app.get("/api/vehicles/<int:vid>/terms")
def vehicle_terms(vid):
    """Público: extras, seguros, épocas dos próximos meses e regras da frota deste carro (para a ficha e o pedido)."""
    db = get_db()
    v = _public_vehicle(db, vid)
    if not v:
        return jsonify({"error": "Veículo não encontrado."}), 404
    seasons, extras, pol = fleet_tariffs(db, v["owner_id"])
    today = _local_now().date()
    horizon = (today + datetime.timedelta(days=365)).isoformat()
    upcoming = [{"name": s["name"], "start_date": s["start_date"], "end_date": s["end_date"], "pct": s["pct"]}
                for s in seasons if (not s["vehicle_id"] or s["vehicle_id"] == vid)
                and s["end_date"] >= today.isoformat() and s["start_date"] <= horizon]
    pub = lambda x: {k: x[k] for k in ("id", "kind", "name", "description", "price", "charge", "excess_amount", "max_qty")}
    return jsonify({"extras": [pub(x) for x in extras if x["kind"] == "extra"],
                    "insurance": [pub(x) for x in extras if x["kind"] == "seguro"],
                    "seasons": upcoming, "policy": {k: (pol or {}).get(k) for k in
                                                    ("min_age", "min_license_years", "cancel_free_hours", "cancel_fee_pct")},
                    "policy_text": tariffs.policy_text(pol)})


@app.post("/api/vehicles/<int:vid>/quote")
def vehicle_quote(vid):
    """Público: preço de um período com épocas, motorista e extras — o mesmo cálculo que a reserva vai usar."""
    db = get_db()
    data = request.get_json(force=True, silent=True) or {}
    v = _public_vehicle(db, vid)
    if not v:
        # a equipa também pede orçamentos de carros seus que ainda não estão publicados (balcão)
        u = current_user()
        if u is not None and u["role"] == "operador" and u["status"] == "ativo":
            g.current_user = u
            v = db.execute("SELECT * FROM vehicles WHERE id=? AND owner_id=?", (vid, fleet_owner_id())).fetchone()
        if not v:
            return jsonify({"error": "Veículo não encontrado."}), 404
    start, end, days, date_error = parse_booking_dates(data.get("start_date"), data.get("end_date"), allow_past=True)
    if date_error:
        return jsonify({"error": date_error, "field": "start_date"}), 400
    seasons, extras, _pol = fleet_tariffs(db, v["owner_id"])
    base = data.get("price_per_day")
    base = v_number(base, "price_per_day", "o preço por dia (MT)", 1, 1_000_000) if base not in (None, "") else None
    rental, note, detail = tariffs.season_total(base if base is not None else v["price_per_day"], start, end, seasons, v["id"])
    lines = tariffs.choose_extras(extras, data.get("extras"), data.get("insurance_id"), days)
    driver = round(days * float(v["driver_fee_per_day"] or 0), 2) \
        if (str(data.get("with_driver")) in ("1", "True", "true") and v["with_driver"]) else 0
    extras_total = round(sum(x["amount"] for x in lines), 2)
    return jsonify({"days": days, "rental": rental, "season_note": note, "seasons": detail, "driver_fee": driver,
                    "extras": lines, "extras_total": extras_total, "base_per_day": float(base if base is not None else v["price_per_day"]),
                    "total": round(rental + driver + extras_total, 2)})


def _cancel_fee_for(db, booking):
    """Taxa que a política da frota prevê se o CLIENTE cancelar agora (só reservas já confirmadas)."""
    pol = db.execute("SELECT * FROM rental_policies WHERE owner_id=?", (booking["vehicle_owner_id"],)).fetchone()
    pol = row_to_dict(pol) if pol else None
    if booking["status"] != "confirmada":
        return 0.0, pol
    hh = str(booking["pickup_time"] or "09:00")[:5]
    try:
        start_at = datetime.datetime.fromisoformat(f"{str(booking['start_date'])[:10]}T{hh}")
    except ValueError:
        start_at = datetime.datetime.fromisoformat(f"{str(booking['start_date'])[:10]}T09:00")
    base = float(booking["total_price"] or 0) - float(booking["discount_amount"] or 0) \
        + float(booking["driver_fee_amount"] or 0) + _extras_of(booking)
    fee, _left = tariffs.cancellation_fee(pol, start_at, _local_now().replace(tzinfo=None), base)
    return fee, pol


@app.get("/api/bookings/<int:bid>/cancel-preview")
@require_roles("cliente")
def cancel_preview(bid):
    db = get_db()
    b = db.execute("SELECT b.*, v.owner_id AS vehicle_owner_id FROM bookings b JOIN vehicles v ON v.id=b.vehicle_id "
                   "WHERE b.id=? AND b.user_id=?", (bid, g.current_user["id"])).fetchone()
    if not b:
        return jsonify({"error": "Reserva não encontrada."}), 404
    fee, pol = _cancel_fee_for(db, b)
    return jsonify({"fee": fee, "policy_text": tariffs.policy_text(pol)})


@app.get("/api/owner/business-clients")
@require_roles("operador")
def list_business_clients():
    db = get_db()
    rows = db.execute("SELECT * FROM business_clients WHERE owner_id=? ORDER BY active DESC, name", (fleet_owner_id(),)).fetchall()
    return jsonify({"business_clients": [_bc_out(db, r) for r in rows], "terms": list(care_cust.PAY_TERMS)})


@app.post("/api/owner/business-clients")
@require_roles("operador")
def create_business_client():
    try:
        d = care_cust.clean_business_client(request.get_json(force=True, silent=True) or {})
    except care_cust.CustomerError as exc:
        _cust_error(exc)
    db = get_db()
    oid = fleet_owner_id()
    if db.execute("SELECT 1 FROM business_clients WHERE owner_id=? AND LOWER(name)=LOWER(?)", (oid, d["name"])).fetchone():
        raise ValidationError("Já tem uma empresa cliente com esse nome.", "name")
    cur = db.execute("INSERT INTO business_clients (owner_id, name, nuit, address, contact_name, phone, email, payment_terms_days, "
                     "discount_pct, notes, created_by) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                     (oid, d["name"], d["nuit"], d["address"], d["contact_name"], d["phone"], d["email"], d["payment_terms_days"],
                      d["discount_pct"], d["notes"], g.current_user["id"]))
    db.commit()
    log_action(g.current_user["id"], "empresa_cliente_criada", f"id={cur.lastrowid} {d['name']}")
    return jsonify(_bc_out(db, db.execute("SELECT * FROM business_clients WHERE id=?", (cur.lastrowid,)).fetchone())), 201


@app.put("/api/owner/business-clients/<int:bcid>")
@require_roles("operador")
def update_business_client(bcid):
    db = get_db()
    bc = _business_client(db, bcid)
    if not bc:
        return jsonify({"error": "Empresa cliente não encontrada."}), 404
    data = request.get_json(force=True, silent=True) or {}
    if set(data) == {"active"}:
        db.execute("UPDATE business_clients SET active=? WHERE id=?", (1 if data["active"] else 0, bcid))
    else:
        try:
            d = care_cust.clean_business_client({**row_to_dict(bc), **data})
        except care_cust.CustomerError as exc:
            _cust_error(exc)
        db.execute("UPDATE business_clients SET name=?, nuit=?, address=?, contact_name=?, phone=?, email=?, payment_terms_days=?, "
                   "discount_pct=?, notes=? WHERE id=?", (d["name"], d["nuit"], d["address"], d["contact_name"], d["phone"], d["email"],
                                                         d["payment_terms_days"], d["discount_pct"], d["notes"], bcid))
    db.commit()
    log_action(g.current_user["id"], "empresa_cliente_alterada", f"id={bcid}")
    return jsonify(_bc_out(db, db.execute("SELECT * FROM business_clients WHERE id=?", (bcid,)).fetchone()))


@app.get("/api/owner/business-clients/<int:bcid>")
@require_roles("operador")
def business_client_file(bcid):
    """Extrato da empresa cliente: condutores, reservas e faturas (o que deve)."""
    db = get_db()
    bc = _business_client(db, bcid)
    if not bc:
        return jsonify({"error": "Empresa cliente não encontrada."}), 404
    oid = fleet_owner_id()
    members = [row_to_dict(m) for m in db.execute(
        "SELECT u.id, u.name FROM customer_profiles p JOIN users u ON u.id=p.customer_id WHERE p.owner_id=? AND p.business_client_id=? "
        "ORDER BY u.name", (oid, bcid)).fetchall()]
    bookings = [row_to_dict(b) for b in db.execute(
        "SELECT b.id, b.start_date, b.end_date, b.status, b.total_price, u.name AS customer_name, v.name AS vehicle_name, v.plate, "
        "(SELECT i.number FROM invoices i WHERE i.booking_id=b.id AND i.kind='aluguer' AND i.status<>'anulada' LIMIT 1) AS invoice_number, "
        "(SELECT i.status FROM invoices i WHERE i.booking_id=b.id AND i.kind='aluguer' AND i.status<>'anulada' LIMIT 1) AS invoice_status "
        "FROM bookings b JOIN vehicles v ON v.id=b.vehicle_id JOIN users u ON u.id=b.user_id "
        "WHERE v.owner_id=? AND b.business_client_id=? ORDER BY b.start_date DESC LIMIT 200", (oid, bcid)).fetchall()]
    return jsonify({"business_client": _bc_out(db, bc), "members": members, "bookings": bookings,
                    "spent": round(sum(float(b["total_price"] or 0) for b in bookings if b["status"] in ("confirmada", "em_curso", "concluida")), 2)})


# ---------------------------------------------------------------------------
# Calendário de ocupação
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# RideMatch Owner — painel, bloqueios de datas, despesas, rentabilidade e relatórios
# ---------------------------------------------------------------------------
def fleet_scope(alias="v"):
    """Limita consultas à frota de quem pede: o Dono vê só os seus veículos; o Admin vê tudo."""
    u = g.current_user
    if u["role"] == "admin":
        return "", []
    return f" AND {alias}.owner_id=?", [fleet_owner_id(u)]


def fleet_vehicle(db, vid):
    """Devolve (veículo, erro) garantindo que o veículo é da frota de quem pede."""
    vehicle = db.execute("SELECT * FROM vehicles WHERE id=?", (vid,)).fetchone()
    if not vehicle:
        return None, (jsonify({"error": "Veículo não encontrado."}), 404)
    if not owns_vehicle(vehicle, g.current_user):
        return None, (jsonify({"error": "Este veículo não é da sua frota."}), 403)
    return vehicle, None


def parse_period(default_days=None):
    """Período ?from=AAAA-MM-DD&to=AAAA-MM-DD (inclusive). Por defeito: mês corrente até hoje."""
    today = datetime.date.today()
    try:
        p_from = datetime.date.fromisoformat(request.args.get("from")) if request.args.get("from") else today.replace(day=1)
        p_to = datetime.date.fromisoformat(request.args.get("to")) if request.args.get("to") else today
    except ValueError:
        raise ValidationError("Datas do período inválidas.", "from")
    if p_to < p_from:
        raise ValidationError("A data final tem de ser igual ou posterior à inicial.", "to")
    if (p_to - p_from).days > 366:
        raise ValidationError("O período máximo é de 1 ano.", "to")
    return p_from, p_to


BLOCK_REASONS = {"uso_pessoal": "Uso pessoal", "manutencao": "Manutenção", "outro": "Outro"}
EXPENSE_CATEGORIES = {"combustivel": "Combustível", "seguro": "Seguro", "manutencao": "Manutenção", "pneus": "Pneus",
                      "taxas": "Taxas e licenças", "limpeza": "Limpeza", "motorista": "Motorista", "outro": "Outro"}


@app.get("/api/vehicles/<int:vid>/blocks")
@require_roles("admin", "operador")
def list_vehicle_blocks(vid):
    db = get_db()
    _, err = fleet_vehicle(db, vid)
    if err:
        return err
    rows = db.execute("SELECT * FROM vehicle_blocks WHERE vehicle_id=? AND end_date >= ? ORDER BY start_date",
                      (vid, datetime.date.today().isoformat())).fetchall()
    return jsonify([row_to_dict(r) for r in rows])


@app.post("/api/vehicles/<int:vid>/blocks")
@require_roles("admin", "operador")
def create_vehicle_block(vid):
    """O Dono marca dias em que o veículo não está disponível (uso pessoal, manutenção…)."""
    data = request.get_json(force=True, silent=True) or {}
    db = get_db()
    vehicle, err = fleet_vehicle(db, vid)
    if err:
        return err
    try:
        start = datetime.date.fromisoformat(str(data.get("start_date")))
        end = datetime.date.fromisoformat(str(data.get("end_date")))
    except ValueError:
        raise ValidationError("Escolha as datas de início e de fim.", "start_date")
    if start < datetime.date.today():
        raise ValidationError("Não é possível bloquear datas no passado.", "start_date")
    if end < start:
        raise ValidationError("A data final tem de ser igual ou posterior à inicial.", "end_date")
    if (end - start).days > 366:
        raise ValidationError("Um bloqueio pode ter no máximo 1 ano.", "end_date")
    reason = data.get("reason") if data.get("reason") in BLOCK_REASONS else "outro"
    lock_vehicle_dates(db, vid)
    clash = db.execute(
        "SELECT id, start_date, end_date FROM bookings WHERE vehicle_id=? AND status IN ('pendente','confirmada','em_curso') "
        "AND start_date <= ? AND end_date > ? LIMIT 1", (vid, end.isoformat(), start.isoformat())).fetchone()
    if clash:
        return jsonify({"error": f"Já existe a reserva #{clash['id']} nesse período ({clash['start_date']} a "
                                  f"{clash['end_date']}). Cancele-a ou escolha outras datas."}), 409
    cur = db.execute("INSERT INTO vehicle_blocks (vehicle_id,start_date,end_date,reason,notes,created_by) VALUES (?,?,?,?,?,?)",
                     (vid, start.isoformat(), end.isoformat(), reason, clean_text(data.get("notes"), 200) or None,
                      g.current_user["id"]))
    db.commit()
    log_action(g.current_user["id"], "bloqueio_criado", f"veiculo id={vid} {start}..{end} {reason}")
    return jsonify(row_to_dict(db.execute("SELECT * FROM vehicle_blocks WHERE id=?", (cur.lastrowid,)).fetchone())), 201


@app.delete("/api/vehicles/<int:vid>/blocks/<int:block_id>")
@require_roles("admin", "operador")
def delete_vehicle_block(vid, block_id):
    db = get_db()
    _, err = fleet_vehicle(db, vid)
    if err:
        return err
    if not db.execute("SELECT 1 FROM vehicle_blocks WHERE id=? AND vehicle_id=?", (block_id, vid)).fetchone():
        return jsonify({"error": "Bloqueio não encontrado."}), 404
    db.execute("DELETE FROM vehicle_blocks WHERE id=?", (block_id,))
    db.commit()
    log_action(g.current_user["id"], "bloqueio_removido", f"veiculo id={vid} bloqueio id={block_id}")
    return jsonify({"ok": True})


@app.get("/api/owner/expenses")
@require_roles("admin", "operador")
def list_expenses():
    db = get_db()
    p_from, p_to = parse_period()
    scope, params = fleet_scope()
    q = (f"SELECT e.*, v.name AS vehicle_name, v.plate FROM vehicle_expenses e JOIN vehicles v ON v.id=e.vehicle_id "
         f"WHERE e.expense_date >= ? AND e.expense_date <= ? {scope}")
    params = [p_from.isoformat(), p_to.isoformat()] + params
    if request.args.get("vehicle_id"):
        q += " AND e.vehicle_id=?"
        params.append(int(request.args["vehicle_id"]))
    rows = db.execute(q + " ORDER BY e.expense_date DESC, e.id DESC LIMIT 500", params).fetchall()
    return jsonify([row_to_dict(r) for r in rows])


@app.post("/api/owner/expenses")
@require_roles("admin", "operador")
def create_expense():
    data = request.get_json(force=True, silent=True) or {}
    db = get_db()
    if not data.get("vehicle_id"):
        raise ValidationError("Escolha o veículo.", "vehicle_id")
    vehicle, err = fleet_vehicle(db, int(data["vehicle_id"]))
    if err:
        return err
    if data.get("category") not in EXPENSE_CATEGORIES:
        raise ValidationError("Escolha o tipo de despesa.", "category")
    amount = v_number(data.get("amount"), "amount", "o valor (MT)", 1, 10000000)
    try:
        exp_date = datetime.date.fromisoformat(str(data.get("expense_date")))
    except ValueError:
        raise ValidationError("Indique a data da despesa.", "expense_date")
    if exp_date > datetime.date.today():
        raise ValidationError("A data da despesa não pode ser no futuro.", "expense_date")
    cur = db.execute("INSERT INTO vehicle_expenses (vehicle_id,owner_id,category,amount,expense_date,notes,created_by) "
                     "VALUES (?,?,?,?,?,?,?)",
                     (vehicle["id"], vehicle["owner_id"], data["category"], amount, exp_date.isoformat(),
                      clean_text(data.get("notes"), 200) or None, g.current_user["id"]))
    db.commit()
    log_action(g.current_user["id"], "despesa_registada", f"veiculo id={vehicle['id']} {data['category']} MT{amount}")
    return jsonify({"id": cur.lastrowid}), 201


@app.delete("/api/owner/expenses/<int:eid>")
@require_roles("admin", "operador")
def delete_expense(eid):
    db = get_db()
    row = db.execute("SELECT e.*, v.owner_id AS v_owner FROM vehicle_expenses e JOIN vehicles v ON v.id=e.vehicle_id "
                     "WHERE e.id=?", (eid,)).fetchone()
    if not row:
        return jsonify({"error": "Despesa não encontrada."}), 404
    if g.current_user["role"] != "admin" and row["v_owner"] != fleet_owner_id():
        return jsonify({"error": "Esta despesa não é da sua frota."}), 403
    db.execute("DELETE FROM vehicle_expenses WHERE id=?", (eid,))
    db.commit()
    log_action(g.current_user["id"], "despesa_removida", f"id={eid}")
    return jsonify({"ok": True})


def _fleet_profitability(db, p_from, p_to, vehicle_id=None):
    """Indicadores por veículo (services/fleet.py) — só da frota de quem pede."""
    scope, params = fleet_scope()
    q = (f"SELECT v.id, v.name, v.marca, v.plate, v.category, v.status, "
         f"(SELECT COALESCE(u.commission_rate, (SELECT p.commission_rate FROM plans p WHERE p.code=COALESCE(u.plan_code, "
         f"CASE WHEN u.owner_type='company' THEN '{plan_svc.COMPANY_PLAN}' ELSE '{plan_svc.DEFAULT_PLAN}' END))) "
         f"FROM users u WHERE u.id=v.owner_id) AS commission_rate FROM vehicles v WHERE 1=1 {scope}")
    if vehicle_id:
        q += " AND v.id=?"
        params = params + [vehicle_id]
    vehicles = db.execute(q + " ORDER BY v.name", params).fetchall()
    if not vehicles:
        return [], fleet_totals([])
    ids = [v["id"] for v in vehicles]
    marks = ",".join("?" * len(ids))
    f, t = p_from.isoformat(), p_to.isoformat()
    t_excl = (p_to + datetime.timedelta(days=1)).isoformat()
    group = lambda rows: {vid: [r for r in rows if r["vehicle_id"] == vid] for vid in ids}
    bookings = group(db.execute(
        f"SELECT id, vehicle_id, start_date, end_date, status, total_price, discount_amount, driver_fee_amount, extras_amount "
        f"FROM bookings WHERE vehicle_id IN ({marks}) AND status IN ('confirmada','em_curso','concluida') "
        f"AND start_date < ? AND end_date > ?", ids + [t_excl, f]).fetchall())
    blocks = group(db.execute(f"SELECT vehicle_id, start_date, end_date, reason FROM vehicle_blocks WHERE vehicle_id IN ({marks}) "
                              f"AND start_date <= ? AND end_date >= ?", ids + [t, f]).fetchall())
    expenses = group(db.execute(f"SELECT vehicle_id, amount, expense_date FROM vehicle_expenses WHERE vehicle_id IN ({marks}) "
                                f"AND expense_date >= ? AND expense_date <= ?", ids + [f, t]).fetchall())
    maint = group(db.execute(f"SELECT vehicle_id, cost, done_at FROM maintenance_records WHERE vehicle_id IN ({marks}) "
                             f"AND done_at >= ? AND done_at <= ?", ids + [f, t]).fetchall())
    booking_ids = [b["id"] for rows in bookings.values() for b in rows]
    ledger = {}
    if booking_ids:
        for r in db.execute(
                f"SELECT booking_id, account_type, SUM(CASE WHEN direction='credit' THEN amount ELSE -amount END) AS s "
                f"FROM ledger_entries WHERE booking_id IN ({','.join('?' * len(booking_ids))}) "
                f"GROUP BY booking_id, account_type", booking_ids).fetchall():
            entry = ledger.setdefault(r["booking_id"], {"fee": 0.0, "net": 0.0})
            entry["fee" if r["account_type"] == "platform_fee" else "net"] += float(r["s"] or 0)
    out = []
    for v in vehicles:
        st = fleet_vehicle_stats(f, t, [row_to_dict(b) for b in bookings[v["id"]]], [row_to_dict(b) for b in blocks[v["id"]]],
                                 [row_to_dict(e) for e in expenses[v["id"]]], [row_to_dict(m) for m in maint[v["id"]]], ledger,
                                 commission_rate=float(v["commission_rate"] or DEFAULT_COMMISSION_RATE),
                                 billing_active=billing_active())
        st.update({"vehicle_id": v["id"], "name": v["name"], "marca": v["marca"], "plate": v["plate"],
                   "category": v["category"], "status": v["status"]})
        out.append(st)
    return out, fleet_totals(out)



# ---------------------------------------------------------------------------
# Fase G — Finanças da frota: vendas por canal, faltas e tudo o que está por receber
# ---------------------------------------------------------------------------

def _finance_data(db, p_from, p_to, branch_id=None):
    oid = fleet_owner_id()
    rows = [row_to_dict(r) for r in db.execute(
        "SELECT b.id, b.source, b.status, b.start_date, b.end_date, b.total_price, b.discount_amount, b.driver_fee_amount, "
        "b.extras_amount, b.cancellation_fee, b.fee_status FROM bookings b JOIN vehicles v ON v.id=b.vehicle_id "
        "WHERE v.owner_id=? AND b.start_date >= ? AND b.start_date <= ? AND b.status <> 'pendente'"
        + (" AND v.branch_id=?" if branch_id else ""),
        (oid, p_from.isoformat(), p_to.isoformat()) + ((branch_id,) if branch_id else ())).fetchall()]
    channels, totals = fin.channel_report(rows)
    today = _local_now().date()
    q = lambda sql, args: [row_to_dict(r) for r in db.execute(sql, args).fetchall()]
    fines = [_fine_out(db, r) for r in db.execute(
        "SELECT f.*, v.name AS vehicle_name, v.plate, u.name AS customer_name FROM fines f JOIN vehicles v ON v.id=f.vehicle_id "
        "JOIN users u ON u.id=f.user_id WHERE v.owner_id=? AND f.status IN ('pendente','contestada') ORDER BY f.due_date, f.id",
        (oid,)).fetchall()]
    fees = q("SELECT b.id, b.cancellation_fee AS amount, b.fee_kind, b.status, b.start_date, u.name AS customer_name, "
             "v.name AS vehicle_name, v.plate FROM bookings b JOIN vehicles v ON v.id=b.vehicle_id JOIN users u ON u.id=b.user_id "
             "WHERE v.owner_id=? AND b.cancellation_fee > 0 AND b.fee_status='pendente' ORDER BY b.start_date", (oid,))
    balances = q("SELECT b.id, b.balance_due AS amount, b.end_date, u.name AS customer_name, v.name AS vehicle_name, v.plate "
                 "FROM bookings b JOIN vehicles v ON v.id=b.vehicle_id JOIN users u ON u.id=b.user_id "
                 "WHERE v.owner_id=? AND b.balance_due > 0 AND b.balance_status='pendente' ORDER BY b.end_date", (oid,))
    invoices = q("SELECT id, number, customer_name, total AS amount, due_date, status, booking_id FROM invoices "
                 "WHERE issuer_id=? AND status IN ('emitida','pagamento_declarado') ORDER BY due_date, id", (oid,))
    for x in invoices:
        x["overdue"] = fin.overdue(x["due_date"], today)
    no_shows = q("SELECT b.id, b.start_date, b.cancellation_fee AS fee, b.fee_status, b.source, u.name AS customer_name, "
                 "v.name AS vehicle_name FROM bookings b JOIN vehicles v ON v.id=b.vehicle_id JOIN users u ON u.id=b.user_id "
                 "WHERE v.owner_id=? AND b.status='no_show' AND b.start_date >= ? AND b.start_date <= ? ORDER BY b.start_date DESC",
                 (oid, p_from.isoformat(), p_to.isoformat()))
    collected = db.execute(
        "SELECT COALESCE(SUM(f.amount),0) s FROM fines f JOIN vehicles v ON v.id=f.vehicle_id WHERE v.owner_id=? "
        "AND f.status='paga' AND f.paid_at >= ? AND f.paid_at < ?",
        (oid, p_from.isoformat(), (p_to + datetime.timedelta(days=1)).isoformat())).fetchone()["s"]
    fees_collected = db.execute(
        "SELECT COALESCE(SUM(b.cancellation_fee),0) s FROM bookings b JOIN vehicles v ON v.id=b.vehicle_id WHERE v.owner_id=? "
        "AND b.fee_status='paga' AND b.fee_settled_at >= ? AND b.fee_settled_at < ?",
        (oid, p_from.isoformat(), (p_to + datetime.timedelta(days=1)).isoformat())).fetchone()["s"]
    receivable = {
        "fines": fines, "fees": fees, "balances": balances, "invoices": invoices,
        "total": round(sum(float(x["amount"]) for x in fines) + sum(float(x["amount"]) for x in fees)
                       + sum(float(x["amount"]) for x in balances) + sum(float(x["amount"]) for x in invoices), 2),
        "overdue": round(sum(float(x["amount"]) for x in fines if x["overdue"])
                         + sum(float(x["amount"]) for x in invoices if x["overdue"]), 2),
    }
    totals.update({"fines_collected": round(float(collected or 0), 2), "fees_collected": round(float(fees_collected or 0), 2)})
    return {"from": p_from.isoformat(), "to": p_to.isoformat(), "channels": channels, "totals": totals,
            "receivable": receivable, "no_shows": no_shows, "pay_methods": fin.PAY_METHODS, "fine_kinds":
            {k: v["label"] for k, v in fin.FINE_KINDS.items()}, "fine_kinds_in_period":
            [k for k, v in fin.FINE_KINDS.items() if v["no_periodo"]], "billing_active": billing_active(),
            "branches": [row_to_dict(r) for r in db.execute("SELECT id, name FROM branches WHERE owner_id=? AND active=1 ORDER BY name",
                                                             (oid,)).fetchall()], "branch_id": branch_id}


@app.get("/api/owner/finance")
@require_roles("operador")
def owner_finance():
    p_from, p_to = parse_period()
    db = get_db()
    return jsonify(_finance_data(db, p_from, p_to, _branch_of_fleet(db, request.args.get("branch_id"), fleet_owner_id())))


@app.get("/api/owner/reports/channels.csv")
@require_roles("operador")
def report_channels_csv():
    p_from, p_to = parse_period()
    d = _finance_data(get_db(), p_from, p_to)
    rows = [[r["label"], r["requests"], r["bookings"], r["days"], r["value"], r["avg"], r["share"], r["cancelled"],
             r["no_shows"], r["fees"]] for r in d["channels"]]
    t = d["totals"]
    rows.append(["Total", t["requests"], t["bookings"], t["days"], t["value"], t["avg"], 100 if t["value"] else 0,
                 t["cancelled"], t["no_shows"], t["fees"]])
    return _csv_response(f"vendas-por-canal-{d['from']}-a-{d['to']}.csv",
                        ["Canal", "Pedidos", "Reservas", "Dias", "Valor (MT)", "Valor médio (MT)", "% do valor",
                         "Cancelamentos", "Faltas", "Taxas (MT)"], rows)


# ---------------------------------------------------------------------------
# Fase H — Definições da frota: logótipo, filiais, modelos de mensagens e registo de atividade
# ---------------------------------------------------------------------------

def _branch_of_fleet(db, branch_id, owner_id):
    """Valida que a filial é desta frota (None = sem filial)."""
    if branch_id in (None, "", 0, "0"):
        return None
    try:
        bid = int(branch_id)
    except (TypeError, ValueError):
        raise ValidationError("Filial inválida.", "branch_id")
    if not db.execute("SELECT 1 FROM branches WHERE id=? AND owner_id=?", (bid, owner_id)).fetchone():
        raise ValidationError("Essa filial não é da sua frota.", "branch_id")
    return bid


def _logo_bytes(db, owner_id):
    import base64
    r = db.execute("SELECT data FROM company_logos WHERE owner_id=?", (owner_id,)).fetchone()
    if not r:
        return None
    try:
        return base64.b64decode(r["data"])
    except ValueError:
        return None


def _templates_for(db, owner_id):
    saved = {r["key"]: r["body"] for r in db.execute("SELECT key, body FROM message_templates WHERE owner_id=?", (owner_id,)).fetchall()}
    return {k: {"label": t["label"], "when": t["when"], "default": t["default"], "body": saved.get(k)} for k, t in cset.TEMPLATES.items()}


@app.get("/api/owner/settings")
@require_roles("operador")
def owner_settings():
    db = get_db()
    oid = fleet_owner_id()
    owner = db.execute("SELECT owner_type FROM users WHERE id=?", (oid,)).fetchone()
    branches = [row_to_dict(r) for r in db.execute(
        "SELECT b.*, (SELECT COUNT(*) FROM vehicles v WHERE v.branch_id=b.id AND v.owner_id=b.owner_id) AS vehicles, "
        "(SELECT COUNT(*) FROM business_members m WHERE m.branch_id=b.id AND m.owner_id=b.owner_id) AS members "
        "FROM branches b WHERE b.owner_id=? ORDER BY b.active DESC, b.name", (oid,)).fetchall()]
    logo = db.execute("SELECT updated_at FROM company_logos WHERE owner_id=?", (oid,)).fetchone()
    return jsonify({"is_company": bool(owner and owner["owner_type"] == "company"), "company": company_display_name(oid),
                    "branches": branches, "logo_url": f"/api/owners/{oid}/logo?v={logo['updated_at'].replace(' ', 'T')}" if logo else None,
                    "templates": _templates_for(db, oid), "placeholders": cset.PLACEHOLDERS,
                    "can_activity": has_perm("members") or team_context()["role"] == "dono"})


@app.post("/api/owner/branches")
@require_roles("operador")
def create_branch():
    db = get_db()
    d = cset.clean_branch(request.get_json(force=True, silent=True) or {})
    oid = fleet_owner_id()
    if db.execute("SELECT 1 FROM branches WHERE owner_id=? AND LOWER(name)=LOWER(?)", (oid, d["name"])).fetchone():
        raise ValidationError("Já tem uma filial com esse nome.", "name")
    cur = db.execute("INSERT INTO branches (owner_id, name, city, address, phone, created_by) VALUES (?,?,?,?,?,?)",
                     (oid, d["name"], d["city"], d["address"], d["phone"], g.current_user["id"]))
    db.commit()
    log_action(g.current_user["id"], "filial_criada", d["name"])
    return jsonify({"id": cur.lastrowid}), 201


@app.put("/api/owner/branches/<int:bid>")
@require_roles("operador")
def update_branch(bid):
    db = get_db()
    oid = fleet_owner_id()
    if not db.execute("SELECT 1 FROM branches WHERE id=? AND owner_id=?", (bid, oid)).fetchone():
        return jsonify({"error": "Filial não encontrada."}), 404
    data = request.get_json(force=True, silent=True) or {}
    if set(data) == {"active"}:
        db.execute("UPDATE branches SET active=? WHERE id=?", (1 if data["active"] else 0, bid))
    else:
        d = cset.clean_branch(data)
        if db.execute("SELECT 1 FROM branches WHERE owner_id=? AND LOWER(name)=LOWER(?) AND id<>?", (oid, d["name"], bid)).fetchone():
            raise ValidationError("Já tem uma filial com esse nome.", "name")
        db.execute("UPDATE branches SET name=?, city=?, address=?, phone=? WHERE id=?",
                   (d["name"], d["city"], d["address"], d["phone"], bid))
    db.commit()
    log_action(g.current_user["id"], "filial_editada", f"id={bid}")
    return jsonify({"ok": True})


@app.get("/api/owner/branches")
@require_roles("operador")
def list_branches():
    rows = get_db().execute("SELECT id, name, city, address, phone FROM branches WHERE owner_id=? AND active=1 ORDER BY name",
                            (fleet_owner_id(),)).fetchall()
    return jsonify([row_to_dict(r) for r in rows])


@app.put("/api/vehicles/<int:vid>/branch")
@require_roles("operador")
def set_vehicle_branch(vid):
    db = get_db()
    vehicle, err = fleet_vehicle(db, vid)
    if err:
        return err
    branch_id = _branch_of_fleet(db, (request.get_json(force=True, silent=True) or {}).get("branch_id"), fleet_owner_id())
    db.execute("UPDATE vehicles SET branch_id=? WHERE id=?", (branch_id, vid))
    db.commit()
    log_action(g.current_user["id"], "veiculo_atualizado", f"veiculo id={vid} filial={branch_id}")
    return jsonify({"ok": True, "branch_id": branch_id})


@app.post("/api/owner/logo")
@require_roles("operador")
def upload_logo():
    import base64
    f = request.files.get("logo")
    if not f:
        raise ValidationError("Escolha a imagem do logótipo.", "logo")
    content = f.read()
    if not image_kind(content):
        raise ValidationError("O logótipo tem de ser uma imagem JPG, PNG ou WEBP.", "logo")
    if len(content) > 3 * 1024 * 1024:
        raise ValidationError("A imagem é grande demais (máximo 3 MB).", "logo")
    data, kind = optimize_image(content, 480)
    db = get_db()
    oid = fleet_owner_id()
    now = _local_now().strftime("%Y-%m-%d %H:%M:%S")
    db.execute("INSERT INTO company_logos (owner_id, mime, data, updated_by, updated_at) VALUES (?,?,?,?,?) "
               "ON CONFLICT (owner_id) DO UPDATE SET mime=EXCLUDED.mime, data=EXCLUDED.data, updated_by=EXCLUDED.updated_by, "
               "updated_at=EXCLUDED.updated_at",
               (oid, "image/jpeg" if kind == "jpg" else f"image/{kind}", base64.b64encode(data).decode(), g.current_user["id"], now))
    db.commit()
    log_action(g.current_user["id"], "logotipo", f"{len(data)} bytes")
    return jsonify({"ok": True, "logo_url": f"/api/owners/{oid}/logo?v={now.replace(' ', 'T')}"}), 201


@app.delete("/api/owner/logo")
@require_roles("operador")
def delete_logo():
    db = get_db()
    db.execute("DELETE FROM company_logos WHERE owner_id=?", (fleet_owner_id(),))
    db.commit()
    log_action(g.current_user["id"], "logotipo", "removido")
    return jsonify({"ok": True})


@app.get("/api/owners/<int:oid>/logo")
def owner_logo(oid):
    """Logótipo público da empresa (aparece nos documentos e na ficha dos carros)."""
    import base64
    r = get_db().execute("SELECT mime, data FROM company_logos WHERE owner_id=?", (oid,)).fetchone()
    if not r:
        return jsonify({"error": "Sem logótipo."}), 404
    resp = app.response_class(base64.b64decode(r["data"]), mimetype=r["mime"])
    resp.headers["Cache-Control"] = "public, max-age=86400"
    return resp


@app.put("/api/owner/message-templates/<key>")
@require_roles("operador")
def save_message_template(key):
    db = get_db()
    oid = fleet_owner_id()
    body = cset.clean_template(key, (request.get_json(force=True, silent=True) or {}).get("body"))
    if body is None:
        db.execute("DELETE FROM message_templates WHERE owner_id=? AND key=?", (oid, key))
    else:
        db.execute("INSERT INTO message_templates (owner_id, key, body, updated_by, updated_at) VALUES (?,?,?,?,?) "
                   "ON CONFLICT (owner_id, key) DO UPDATE SET body=EXCLUDED.body, updated_by=EXCLUDED.updated_by, "
                   "updated_at=EXCLUDED.updated_at", (oid, key, body, g.current_user["id"], _local_now().strftime("%Y-%m-%d %H:%M:%S")))
    db.commit()
    log_action(g.current_user["id"], "modelo_mensagem", key)
    return jsonify({"ok": True, "body": body})


@app.get("/api/owner/message-templates")
@require_roles("operador")
def owner_message_templates():
    """Textos de WhatsApp que a equipa usa (o da empresa, ou o da RideMatch se não houver)."""
    db = get_db()
    oid = fleet_owner_id()
    t = _templates_for(db, oid)
    return jsonify({"templates": {k: v["body"] or v["default"] for k, v in t.items()}, "empresa": company_display_name(oid)})


@app.get("/api/owner/activity")
@require_roles("operador")
def team_activity():
    """Quem fez o quê na frota: o Dono e os funcionários. Só ações de trabalho; nunca dados de outra empresa."""
    db = get_db()
    oid = fleet_owner_id()
    people = {oid: {"name": None, "role": "Dono"}}
    for r in db.execute("SELECT bm.user_id, bm.role FROM business_members bm WHERE bm.owner_id=?", (oid,)).fetchall():
        people[r["user_id"]] = {"role": TEAM_ROLE_LABELS.get(r["role"], r["role"])}
    who = request.args.get("user_id")
    ids = [int(who)] if who and who.isdigit() and int(who) in people else list(people)
    actions = list(cset.ACTIONS)
    try:
        limit = max(10, min(300, int(request.args.get("limit", 100))))
    except ValueError:
        limit = 100
    rows = db.execute(
        f"SELECT s.user_id, s.action, s.detail, s.created_at, u.name FROM security_logs s JOIN users u ON u.id=s.user_id "
        f"WHERE s.user_id IN ({','.join('?' * len(ids))}) AND s.action IN ({','.join('?' * len(actions))}) "
        f"ORDER BY s.id DESC LIMIT ?", ids + actions + [limit]).fetchall()
    plates = {r["id"]: r["plate"] for r in db.execute("SELECT id, plate FROM vehicles WHERE owner_id=?", (oid,)).fetchall()}
    names = {r["id"]: r["name"] for r in db.execute(
        f"SELECT id, name FROM users WHERE id IN ({','.join('?' * len(people))})", list(people)).fetchall()}
    return jsonify({"items": [{"user_id": r["user_id"], "name": r["name"], "role": people[r["user_id"]]["role"],
                               "action": r["action"], "label": cset.action_label(r["action"]),
                               "detail": cset.clean_detail(r["detail"], plates), "created_at": r["created_at"]} for r in rows],
                    "people": [{"id": k, "name": names.get(k), "role": v["role"]} for k, v in people.items()]})


@app.get("/api/owner/profitability")
@require_roles("admin", "operador")
@require_plan_feature("relatorios_financeiros")
def owner_profitability():
    p_from, p_to = parse_period()
    rows, tot = _fleet_profitability(get_db(), p_from, p_to,
                                     int(request.args["vehicle_id"]) if request.args.get("vehicle_id") else None)
    note = ("Estimativa de gestão com base no que está registado na plataforma (reservas pagas, "
            "comissões, despesas e manutenções). Não substitui a contabilidade oficial.")
    if not billing_active():
        note = ("Estimativa de gestão com base nas reservas confirmadas, despesas e manutenções registadas. "
                "Nesta fase os pagamentos são feitos diretamente ao Dono e a RideMatch não cobra comissões: "
                "a coluna \"comissão estimada\" é só uma simulação do que seria cobrado no futuro. "
                "Não substitui a contabilidade oficial.")
    return jsonify({"from": p_from.isoformat(), "to": p_to.isoformat(), "vehicles": rows, "totals": tot,
                    "billing_active": billing_active(), "note": note})


@app.get("/api/owner/dashboard")
@require_roles("admin", "operador")
def owner_dashboard():
    db = get_db()
    expire_stale_bookings(db)
    check_maintenance_due(db)
    scope, params = fleet_scope()
    today = datetime.date.today()
    t, week = today.isoformat(), (today + datetime.timedelta(days=7)).isoformat()
    vehicles = db.execute(f"SELECT v.id, v.status, v.approval_status FROM vehicles v WHERE 1=1 {scope}", params).fetchall()
    ids = [v["id"] for v in vehicles] or [0]
    marks = ",".join("?" * len(ids))
    busy_today = {r["vehicle_id"] for r in db.execute(
        f"SELECT vehicle_id FROM ({BUSY_VEHICLES_SQL}) x WHERE vehicle_id IN ({marks})",
        [(today + datetime.timedelta(days=1)).isoformat(), t, (today + datetime.timedelta(days=1)).isoformat(), t] + ids
    ).fetchall()}
    rows = lambda sql, extra=(): [row_to_dict(r) for r in db.execute(sql, list(extra)).fetchall()]
    base = ("SELECT b.id, b.start_date, b.end_date, b.status, b.owner_decision, v.name AS vehicle_name, v.plate, "
            "u.name AS customer_name, CASE WHEN b.status='pendente' AND COALESCE(b.source,'online')='online' THEN NULL ELSE u.phone END AS customer_phone FROM bookings b JOIN vehicles v ON v.id=b.vehicle_id "
            f"JOIN users u ON u.id=b.user_id WHERE b.vehicle_id IN ({marks}) ")
    month_start = today.replace(day=1).isoformat()
    owner_filter = "" if g.current_user["role"] == "admin" else " AND owner_id=?"
    income = db.execute(
        "SELECT COALESCE(SUM(CASE WHEN direction='credit' THEN amount ELSE -amount END),0) s FROM ledger_entries "
        f"WHERE account_type='owner_payable' AND booking_id IS NOT NULL AND created_at >= ?{owner_filter}",
        [month_start] + ([] if g.current_user["role"] == "admin" else [fleet_owner_id()])).fetchone()["s"]
    return jsonify({
        "vehicles": {
            "total": len(vehicles),
            "published": sum(1 for v in vehicles if v["approval_status"] == "approved"),
            "pending_approval": sum(1 for v in vehicles if v["approval_status"] != "approved"),
            "available_today": sum(1 for v in vehicles if v["approval_status"] == "approved"
                                   and v["status"] not in ("manutencao", "alugado", "inativo") and v["id"] not in busy_today),
            "on_trip": sum(1 for v in vehicles if v["status"] == "alugado"),
            "maintenance": sum(1 for v in vehicles if v["status"] == "manutencao"),
            "inactive": sum(1 for v in vehicles if v["status"] == "inativo"),
        },
        "requests": rows(base + ("AND b.status='pendente' AND b.owner_decision='aguarda' " if billing_active() else
                                 "AND b.status='pendente' AND COALESCE(b.owner_decision,'aguarda') IN ('aguarda','aceite') ")
                         + "ORDER BY b.created_at", ids),
        "awaiting_payment": sum(1 for _ in rows(base + "AND b.status='pendente' AND COALESCE(b.owner_decision,'') != 'aguarda'", ids))
                            if billing_active() else 0,
        "pickups": rows(base + "AND b.status='confirmada' AND b.start_date >= ? AND b.start_date <= ? ORDER BY b.start_date",
                        ids + [t, week]),
        "returns": rows(base + "AND b.status IN ('confirmada','em_curso') AND b.end_date >= ? AND b.end_date <= ? "
                               "ORDER BY b.end_date", ids + [t, week]),
        "maintenance_due": rows(
            f"SELECT m.id, m.type, m.next_due_at, v.name AS vehicle_name, v.plate FROM maintenance_records m "
            f"JOIN vehicles v ON v.id=m.vehicle_id WHERE m.vehicle_id IN ({marks}) AND m.next_due_at IS NOT NULL "
            f"AND m.next_due_at <= ? ORDER BY m.next_due_at",
            ids + [(today + datetime.timedelta(days=30)).isoformat()]),
        "income_month": round(float(income or 0), 2) if billing_active() else _recorded_revenue(db, ids, month_start),
        "billing_active": billing_active(),
        "balance": get_owner_balance(db, fleet_owner_id()) if has_perm("finance.wallet") and g.current_user["role"] == "operador" else None,
        "can_see_income": has_perm("finance.reports"),
        "last_30_days": _fleet_kpis_30d(db) if has_perm("finance.reports") else None,
    })


def _fleet_kpis_30d(db):
    """Ocupação e receita dos últimos 30 dias (e dos 30 anteriores, para comparar) — com os mesmos cálculos da Rentabilidade."""
    today = datetime.date.today()
    _rows, cur = _fleet_profitability(db, today - datetime.timedelta(days=29), today)
    _rows2, prev = _fleet_profitability(db, today - datetime.timedelta(days=59), today - datetime.timedelta(days=30))
    return {"utilization": cur["utilization"], "previous_utilization": prev["utilization"], "gross": cur["gross"],
            "previous_gross": prev["gross"], "bookings": cur["bookings"], "result": cur["result"]}


def _recorded_revenue(db, vehicle_ids, since):
    """Receita registada (reservas confirmadas desde a data), paga diretamente ao Dono — sem faturação ativa."""
    marks = ",".join("?" * len(vehicle_ids))
    r = db.execute(f"SELECT COALESCE(SUM(total_price - discount_amount + delivery_fee + COALESCE(driver_fee_amount,0) + COALESCE(extras_amount,0)),0) s "
                   f"FROM bookings WHERE vehicle_id IN ({marks}) AND status IN ('confirmada','em_curso','concluida') "
                   f"AND start_date >= ?", list(vehicle_ids) + [since]).fetchone()
    return round(float(r["s"] or 0), 2)


MAINT_TYPE_LABELS_PT = {"troca_oleo": "Troca de óleo", "pneus": "Pneus", "revisao": "Revisão geral", "seguro": "Seguro",
                        "inspecao": "Inspeção", "outro": "Manutenção"}


def _alert_facts(db):
    """Factos reais da frota de quem pede, para services/alerts.py."""
    today = datetime.date.today()
    now = datetime.datetime.utcnow()
    scope, params = fleet_scope()
    vehicles = db.execute(f"SELECT v.id, v.name, v.marca, v.plate, v.approval_status, v.approved_at, v.created_at FROM vehicles v "
                          f"WHERE 1=1 {scope}", params).fetchall()
    ids = [v["id"] for v in vehicles] or [0]
    marks = ",".join("?" * len(ids))
    vname = {v["id"]: f"{v['marca'] or ''} {v['name']}".strip() for v in vehicles}
    last_end = {r["vehicle_id"]: r["e"] for r in db.execute(
        f"SELECT vehicle_id, MAX(end_date) e FROM bookings WHERE vehicle_id IN ({marks}) AND status IN ('confirmada','em_curso','concluida') "
        f"AND start_date <= ? GROUP BY vehicle_id", ids + [today.isoformat()]).fetchall()}
    upcoming = {r["vehicle_id"]: r["s"] for r in db.execute(
        f"SELECT vehicle_id, MIN(start_date) s FROM bookings WHERE vehicle_id IN ({marks}) AND status IN ('pendente','confirmada','em_curso') "
        f"AND end_date > ? GROUP BY vehicle_id", ids + [today.isoformat()]).fetchall()}
    waiting = "('aguarda')" if billing_active() else "('aguarda','','aceite')"
    reqs = []
    for r in db.execute(f"SELECT b.id, b.vehicle_id, b.created_at, u.name FROM bookings b JOIN users u ON u.id=b.user_id "
                        f"WHERE b.vehicle_id IN ({marks}) AND b.status='pendente' AND COALESCE(b.owner_decision,'') IN {waiting}",
                        ids).fetchall():
        try:
            hours = (now - datetime.datetime.fromisoformat(str(r["created_at"])[:19])).total_seconds() / 3600
        except ValueError:
            continue
        reqs.append({"id": r["id"], "vehicle": vname.get(r["vehicle_id"]), "customer": r["name"], "created_at": r["created_at"],
                     "hours_waiting": hours, "deadline_hours": OWNER_RESPONSE_HOURS})
    _r, cur = _fleet_profitability(db, today - datetime.timedelta(days=29), today)
    _r2, prev = _fleet_profitability(db, today - datetime.timedelta(days=59), today - datetime.timedelta(days=30))
    d30, d60 = (today - datetime.timedelta(days=30)).isoformat(), (today - datetime.timedelta(days=60)).isoformat()
    canc = lambda by, since, until: db.execute(
        f"SELECT COUNT(*) c FROM bookings WHERE vehicle_id IN ({marks}) AND status='cancelada' AND cancelled_by=? "
        f"AND cancelled_from IN ('confirmada','em_curso') AND created_at >= ? AND created_at < ?", ids + [by, since, until]).fetchone()["c"]
    tomorrow = (today + datetime.timedelta(days=1)).isoformat()
    soon = (today + datetime.timedelta(days=30)).isoformat()
    docs = [{"vehicle": vname.get(d["vehicle_id"]), "plate": d["plate"],
             "type_label": VEHICLE_DOCUMENT_TYPES.get(d["document_type"], d["document_type"]), "expires_at": d["expires_at"]}
            for d in db.execute(f"SELECT d.vehicle_id, d.document_type, d.expires_at, v.plate FROM documents d JOIN vehicles v ON v.id=d.vehicle_id "
                                f"WHERE d.vehicle_id IN ({marks}) AND d.status='verified' AND d.expires_at IS NOT NULL AND d.expires_at <= ? "
                                f"AND NOT EXISTS (SELECT 1 FROM documents n WHERE n.vehicle_id=d.vehicle_id AND n.document_type=d.document_type "
                                f"AND n.status='verified' AND n.expires_at > ? AND n.id != d.id)", ids + [soon, soon]).fetchall()]
    maint = [{"vehicle": vname.get(m["vehicle_id"]), "plate": m["plate"],
              "type_label": MAINT_TYPE_LABELS_PT.get(m["type"], m["type"]), "next_due_at": m["next_due_at"]}
             for m in db.execute(f"SELECT m.vehicle_id, m.type, m.next_due_at, v.plate FROM maintenance_records m JOIN vehicles v ON v.id=m.vehicle_id "
                                 f"WHERE m.vehicle_id IN ({marks}) AND m.next_due_at IS NOT NULL AND m.next_due_at <= ? "
                                 f"AND NOT EXISTS (SELECT 1 FROM maintenance_records n WHERE n.vehicle_id=m.vehicle_id AND n.type=m.type "
                                 f"AND n.done_at > m.done_at)", ids + [(today + datetime.timedelta(days=7)).isoformat()]).fetchall()]
    reviews = [{"id": r["id"], "vehicle": vname.get(r["vehicle_id"]), "rating": r["rating"], "comment": r["comment"], "created_at": r["created_at"]}
               for r in db.execute(f"SELECT id, vehicle_id, rating, comment, created_at FROM reviews WHERE vehicle_id IN ({marks}) "
                                   f"AND status='publicada' AND rating <= 2 AND owner_reply IS NULL AND created_at >= ?", ids + [d30]).fetchall()]
    return {"requests": reqs,
            "vehicles": [{"id": v["id"], "name": vname[v["id"]], "plate": v["plate"], "published": v["approval_status"] == "approved",
                          "created_or_published_at": v["approved_at"] or v["created_at"], "last_rental_end": last_end.get(v["id"]),
                          "next_booking_start": upcoming.get(v["id"])} for v in vehicles],
            "occupancy": {"current": cur["utilization"], "previous": prev["utilization"]},
            "cancellations": {"owner_current": canc("dono", d30, tomorrow), "client_current": canc("cliente", d30, tomorrow),
                              "client_previous": canc("cliente", d60, d30)},
            "negative_reviews": reviews, "documents": docs, "maintenance": maint}


@app.get("/api/owner/alerts")
@require_roles("admin", "operador")
def owner_alerts():
    """Alertas de gestão calculados com os dados reais da frota de quem pede (regras, sem IA)."""
    db = get_db()
    expire_stale_bookings(db)
    alerts = build_alerts(_alert_facts(db))
    return jsonify({"alerts": alerts, "count": len(alerts), "idle_days": ALERT_IDLE_DAYS})


# ---------------------------------------------------------------------------
# RideMatch AI — assistente de gestão. O backend calcula; a IA (Gemini/Claude) só interpreta. Sem IA, as
# respostas vêm das regras (services/assistant.py). Cada empresa só vê os seus dados (fleet_scope).
# ---------------------------------------------------------------------------
def _assistant_facts(db):
    today = datetime.date.today()
    scope, params = fleet_scope()
    rows, cur = _fleet_profitability(db, today - datetime.timedelta(days=29), today)
    _r2, prev = _fleet_profitability(db, today - datetime.timedelta(days=59), today - datetime.timedelta(days=30))
    info = {v["id"]: v for v in db.execute(f"SELECT v.id, v.price_per_day, v.tier, v.category, v.provincia FROM vehicles v "
                                           f"WHERE 1=1 {scope}", params).fetchall()}
    vehicles = []
    for r in rows:
        i = info.get(r["vehicle_id"])
        vehicles.append({**r, "price_per_day": float(i["price_per_day"] or 0) if i else 0,
                         "tier": i["tier"] if i else None})
    ids = [v["vehicle_id"] for v in vehicles] or [0]
    marks = ",".join("?" * len(ids))
    gross_sql = "COALESCE(SUM(total_price - discount_amount + delivery_fee + COALESCE(driver_fee_amount,0) + COALESCE(extras_amount,0)),0)"

    def week(start, end):
        r = db.execute(f"SELECT COUNT(*) c, {gross_sql} s FROM bookings WHERE vehicle_id IN ({marks}) "
                       f"AND status IN ('confirmada','em_curso','concluida') AND created_at >= ? AND created_at < ?",
                       ids + [start.isoformat(), end.isoformat()]).fetchone()
        return {"bookings": r["c"], "value": round(float(r["s"] or 0), 2)}
    tomorrow = today + datetime.timedelta(days=1)
    in7 = (today + datetime.timedelta(days=7)).isoformat()
    pickups = db.execute(f"SELECT COUNT(*) c FROM bookings WHERE vehicle_id IN ({marks}) AND status='confirmada' "
                         f"AND start_date >= ? AND start_date < ?", ids + [today.isoformat(), in7]).fetchone()["c"]
    returns = db.execute(f"SELECT COUNT(*) c FROM bookings WHERE vehicle_id IN ({marks}) AND status IN ('confirmada','em_curso') "
                         f"AND end_date >= ? AND end_date < ?", ids + [today.isoformat(), in7]).fetchone()["c"]
    alert_facts = _alert_facts(db)
    alerts = build_alerts(alert_facts)
    return {"today": today.isoformat(), "billing_active": billing_active(), "vehicles": vehicles,
            "kpis": {"utilization": cur["utilization"], "previous_utilization": prev["utilization"], "gross": cur["gross"],
                     "previous_gross": prev["gross"], "bookings": cur["bookings"], "costs": cur["costs"],
                     "result": cur["result"]},
            "week": week(today - datetime.timedelta(days=6), tomorrow),
            "previous_week": week(today - datetime.timedelta(days=13), today - datetime.timedelta(days=6)),
            "upcoming": {"pickups": pickups, "returns": returns},
            "pending_requests": len(alert_facts.get("requests") or []), "alerts": alerts}


def _market_prices(db, owner_id):
    """Preços/dia de veículos PUBLICADOS de outros Donos, por categoria e segmento — os mesmos que qualquer visitante
    vê na pesquisa. Só se usam agregados (mediana), nunca dados de outra empresa."""
    market = {}
    for r in db.execute("SELECT v.category, v.tier, v.price_per_day FROM vehicles v WHERE v.owner_id <> ? "
                        "AND v.price_per_day > 0" + PUBLIC_VEHICLE_SQL, (owner_id or 0,)).fetchall():
        market.setdefault((r["category"], r["tier"]), []).append(float(r["price_per_day"]))
    return market


def _assistant_insights(db):
    facts = _assistant_facts(db)
    prices = ai_assistant.price_recommendations(facts["vehicles"], _market_prices(db, fleet_owner_id()))
    return facts, ai_assistant.weekly_summary(facts), prices


@app.get("/api/owner/ai/insights")
@require_roles("operador")
@require_plan_feature("assistente_ia")
def owner_ai_insights():
    """Resumo da semana, recomendações de preço e alertas — regras, sem gastar a quota de IA."""
    db = get_db()
    expire_stale_bookings(db)
    facts, summary, prices = _assistant_insights(db)
    return jsonify({"summary": summary, "prices": prices, "alerts": facts["alerts"], "kpis": facts["kpis"],
                    "ai": {**ai_provider.status(), "quota": ai_usage_status(db, fleet_owner_id())},
                    "suggested_questions": ai_assistant.SUGGESTED_QUESTIONS})


@app.post("/api/owner/ai/ask")
@require_roles("operador")
@require_plan_feature("assistente_ia")
def owner_ai_ask():
    data = request.get_json(force=True, silent=True) or {}
    question = " ".join(str(data.get("question") or "").split())
    if len(question) < 3:
        raise ValidationError("Escreva a sua pergunta.", "question")
    if len(question) > ai_assistant.MAX_QUESTION:
        raise ValidationError(f"Escreva no máximo {ai_assistant.MAX_QUESTION} caracteres.", "question")
    db = get_db()
    oid, uid = fleet_owner_id(), g.current_user["id"]
    expire_stale_bookings(db)
    facts, summary, prices = _assistant_insights(db)
    fallback = ai_assistant.fallback_answer(summary, prices)
    quota = ai_usage_status(db, oid)
    if not AI_ENABLED:
        return jsonify({"answer": fallback, "source": "regras", "notice": "A RideMatch AI ainda não está ligada: "
                        "resposta com os indicadores calculados pelo sistema.", "quota": quota})
    if not quota["allowed"]:
        return jsonify({"answer": fallback, "source": "regras", "notice": quota["reason"], "quota": quota})
    try:
        res = ai_provider.generate(ai_assistant.SYSTEM_PROMPT,
                                   ai_assistant.build_user_prompt(ai_assistant.ai_context(facts, prices), question),
                                   max_tokens=900, temperature=0.3)
    except ai_provider.AIUnavailable as exc:
        log.warning("RideMatch AI indisponível (%s) — resposta de regras", exc)
        record_ai_usage(db, oid, uid, "assistente", ai_provider.provider(), ai_provider.model(), status="erro", error=exc)
        return jsonify({"answer": fallback, "source": "regras", "quota": ai_usage_status(db, oid),
                        "notice": "A IA não respondeu agora; mostramos os indicadores calculados pelo sistema."})
    record_ai_usage(db, oid, uid, "assistente", res["provider"], res["model"], res["input_tokens"], res["output_tokens"])
    return jsonify({"answer": res["text"][:4000], "source": "ia", "provider": res["provider"],
                    "quota": ai_usage_status(db, oid)})


@app.get("/api/admin/ai")
@require_roles("admin")
def admin_ai_status():
    """Estado da IA e consumo (pedidos e tokens) — controlo de custos."""
    db = get_db()
    today = datetime.date.today()
    month = today.replace(day=1).isoformat()
    tot = db.execute("SELECT COUNT(*) c, COALESCE(SUM(input_tokens),0) i, COALESCE(SUM(output_tokens),0) o, "
                     "SUM(CASE WHEN status<>'ok' THEN 1 ELSE 0 END) e FROM ai_usage WHERE created_at >= ?", (month,)).fetchone()
    day = db.execute("SELECT COUNT(*) c FROM ai_usage WHERE created_at >= ?", (today.isoformat(),)).fetchone()["c"]
    top = db.execute("SELECT a.owner_id, u.name, COUNT(*) c FROM ai_usage a LEFT JOIN users u ON u.id=a.owner_id "
                     "WHERE a.created_at >= ? GROUP BY a.owner_id, u.name ORDER BY c DESC LIMIT 10", (month,)).fetchall()
    last_err = db.execute("SELECT created_at, feature, error FROM ai_usage WHERE status<>'ok' ORDER BY id DESC LIMIT 1").fetchone()
    return jsonify({**ai_provider.status(), "requests_today": day, "requests_month": tot["c"],
                    "last_error": row_to_dict(last_err) if last_err else None,
                    "input_tokens_month": int(tot["i"] or 0), "output_tokens_month": int(tot["o"] or 0),
                    "errors_month": int(tot["e"] or 0), "top_owners": [row_to_dict(r) for r in top]})


@app.post("/api/admin/ai/test")
@require_roles("admin")
def admin_ai_test():
    """Testa a chave configurada no servidor com um pedido mínimo e regista o resultado."""
    res = ai_provider.test_connection()
    if res["enabled"]:
        record_ai_usage(get_db(), None, g.current_user["id"], "teste", res.get("provider"), res.get("model"),
                        status="ok" if res["ok"] else "erro", error=None if res["ok"] else res["detail"])
    log_action(g.current_user["id"], "ia_teste", ("ok " if res["ok"] else "falhou: ") + res["detail"][:200])
    return jsonify(res)

# ---------------------------------------------------------------------------
# Operação diária (Rent-a-Car): painel de hoje, reserva manual, trocar carro, alterar período, no-show.
# Tudo só dentro da frota de quem pede; datas protegidas pelo bloqueio por veículo (lock_vehicle_dates).
# ---------------------------------------------------------------------------
def booking_event(db, booking_id, kind, detail):
    db.execute("INSERT INTO booking_events (booking_id, actor_id, kind, detail) VALUES (?,?,?,?)",
               (booking_id, g.current_user["id"] if g.get("current_user") is not None else None, kind, str(detail)[:500]))


def _manage_booking(db, bid):
    """Reserva da frota de quem pede, para a equipa a gerir (não o cliente)."""
    booking, err = _booking_for_viewer(db, bid)
    if err:
        return None, err
    if g.current_user["role"] == "operador" and not has_perm("bookings.manage"):
        return None, (jsonify({"error": "A sua função na equipa não permite esta ação."}), 403)
    return booking, None


def _local_now():
    """Hora local de Moçambique (UTC+2, sem horário de verão)."""
    return datetime.datetime.utcnow() + datetime.timedelta(hours=2)


@app.get("/api/owner/today")
@require_roles("admin", "operador")
def owner_today():
    """O ecrã da manhã: o que há hoje e amanhã, atrasos, carros livres e indicadores rápidos."""
    db = get_db()
    expire_stale_bookings(db)
    now = _local_now()
    today = now.date()
    scope, params = fleet_scope()
    vehicles = [row_to_dict(v) for v in db.execute(
        f"SELECT v.id, v.name, v.marca, v.plate, v.category, v.status FROM vehicles v WHERE 1=1 {scope} ORDER BY v.name",
        params).fetchall()]
    ids = [v["id"] for v in vehicles] or [0]
    marks = ",".join("?" * len(ids))
    bookings = [row_to_dict(b) for b in db.execute(
        f"SELECT b.id, b.vehicle_id, b.status, b.start_date, b.end_date, b.pickup_time, b.return_time, b.source, "
        f"u.name AS customer_name, u.phone AS customer_phone, v.name AS vehicle_name, v.plate FROM bookings b "
        f"JOIN users u ON u.id=b.user_id JOIN vehicles v ON v.id=b.vehicle_id WHERE b.vehicle_id IN ({marks}) "
        f"AND b.status IN ('confirmada','em_curso') AND b.end_date >= ?", ids + [(today - datetime.timedelta(days=60)).isoformat()]
    ).fetchall()]
    blocks = [row_to_dict(x) for x in db.execute(
        f"SELECT vehicle_id, start_date, end_date FROM vehicle_blocks WHERE vehicle_id IN ({marks}) AND end_date >= ?",
        ids + [today.isoformat()]).fetchall()]
    board = ops.today_board(bookings, vehicles, blocks, today, now.strftime("%H:%M"))
    monday = today - datetime.timedelta(days=today.weekday())
    _rw, week = _fleet_profitability(db, monday, monday + datetime.timedelta(days=6))
    month_start = today.replace(day=1)
    next_month = (month_start + datetime.timedelta(days=32)).replace(day=1)
    _rm, month = _fleet_profitability(db, month_start, next_month - datetime.timedelta(days=1))
    pending = db.execute(f"SELECT COUNT(*) c FROM bookings WHERE vehicle_id IN ({marks}) AND status='pendente'", ids).fetchone()["c"]
    return jsonify({**board, "today": today.isoformat(), "now": now.strftime("%H:%M"),
                    "category_labels": listing_help.CATEGORY_LABELS, "source_labels": ops.SOURCES,
                    "kpis": {"week_occupancy": week["utilization"], "week_from": monday.isoformat(),
                             "month_revenue": month["gross"], "month_label": month_start.strftime("%m/%Y"),
                             "pending_requests": pending},
                    "alerts": build_alerts(_alert_facts(db)) if g.current_user["role"] == "operador" else []})


@app.get("/api/owner/customers")
@require_roles("admin", "operador")
def owner_customers():
    """Clientes desta frota (que já reservaram ou que a equipa registou), para a reserva manual."""
    db = get_db()
    oid = fleet_owner_id() if g.current_user["role"] == "operador" else g.current_user["id"]
    q = "%" + clean_text(request.args.get("q"), 60).lower() + "%"
    rows = db.execute(
        "SELECT u.id, u.name, u.phone, u.license_number, CASE WHEN u.email LIKE '%@clientes.ridematch.invalid' THEN NULL "
        "ELSE u.email END AS email, "
        "(SELECT cp.blacklisted FROM customer_profiles cp WHERE cp.owner_id=? AND cp.customer_id=u.id) AS blacklisted, "
        "(SELECT cp.business_client_id FROM customer_profiles cp WHERE cp.owner_id=? AND cp.customer_id=u.id) AS business_client_id "
        "FROM users u WHERE u.role='cliente' AND (u.created_by_owner=? OR u.id IN "
        "(SELECT b.user_id FROM bookings b JOIN vehicles v ON v.id=b.vehicle_id WHERE v.owner_id=?)) "
        "AND (LOWER(u.name) LIKE ? OR COALESCE(u.phone,'') LIKE ? OR LOWER(u.email) LIKE ?) ORDER BY u.name LIMIT 30",
        (oid, oid, oid, oid, q, q, q)).fetchall()
    return jsonify([row_to_dict(r) for r in rows])


def _manual_customer(db, data, owner_id):
    """Cliente da reserva manual: um já conhecido desta frota, um cliente RideMatch (pelo email) ou um novo."""
    if data.get("customer_id"):
        row = db.execute("SELECT * FROM users WHERE id=? AND role='cliente' AND (created_by_owner=? OR id IN "
                         "(SELECT b.user_id FROM bookings b JOIN vehicles v ON v.id=b.vehicle_id WHERE v.owner_id=?))",
                         (int(data["customer_id"]), owner_id, owner_id)).fetchone()
        if not row:
            raise ValidationError("Cliente não encontrado nesta frota.", "customer_id")
        return row
    c = data.get("customer") or {}
    name = clean_text(c.get("name"), 80)
    if len(name) < 3 or not re.search(rf"[{_LETTERS}]", name):
        raise ValidationError("Indique o nome do cliente.", "customer_name")
    phone = v_phone(c.get("phone"), "customer_phone")
    email = clean_text(c.get("email"), 120).lower()
    if email:
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-z]{2,}", email):
            raise ValidationError("Email inválido.", "customer_email")
        existing = db.execute("SELECT * FROM users WHERE LOWER(email)=?", (email,)).fetchone()
        if existing:
            if existing["role"] != "cliente":
                raise ValidationError("Este email pertence a uma conta que não é de cliente.", "customer_email")
            return existing
    else:
        email = f"sem-email+{uuid.uuid4().hex[:16]}@clientes.ridematch.invalid"   # domínio reservado: nunca recebe emails
    lic = v_document("carta_conducao", c.get("license_number"), "customer_license") if c.get("license_number") else None
    cur = db.execute("INSERT INTO users (name,email,password_hash,role,phone,license_number,created_by_owner) "
                     "VALUES (?,?,?,?,?,?,?)", (name, email, generate_password_hash(uuid.uuid4().hex), "cliente",
                                                phone, lic, owner_id))
    return db.execute("SELECT * FROM users WHERE id=?", (cur.lastrowid,)).fetchone()


@app.post("/api/owner/bookings")
@require_roles("admin", "operador")
def owner_create_booking():
    """Reserva feita pela equipa (balcão, telefone, WhatsApp…): fica logo confirmada, com a origem registada."""
    data = request.get_json(force=True, silent=True) or {}
    db = get_db()
    try:
        vid = int(data.get("vehicle_id"))
    except (TypeError, ValueError):
        raise ValidationError("Escolha o veículo.", "vehicle_id")
    vehicle, err = fleet_vehicle(db, vid)
    if err:
        return err
    if vehicle["status"] == "manutencao":
        raise ValidationError("Este veículo está em manutenção.", "vehicle_id")
    if vehicle["status"] == "inativo":
        raise ValidationError("Este veículo está inativo. Reative-o em Veículos para o poder alugar.", "vehicle_id")
    start, end, days, date_error = parse_booking_dates(data.get("start_date"), data.get("end_date"))
    if date_error:
        raise ValidationError(date_error, "start_date")
    source = data.get("source")
    if source not in ops.MANUAL_SOURCES:
        raise ValidationError("Indique a origem da reserva (balcão, telefone, WhatsApp…).", "source")
    try:
        pickup_time, return_time = ops.clean_time(data.get("pickup_time")), ops.clean_time(data.get("return_time"))
    except ValueError as exc:
        raise ValidationError(str(exc), "pickup_time")
    owner_id = vehicle["owner_id"]
    customer = _manual_customer(db, data, owner_id)
    prof = customer_profile(db, owner_id, customer["id"])
    if prof.get("blacklisted"):
        raise ValidationError(f"{customer['name']} está na lista negra da sua frota ({prof.get('blacklist_reason')}). "
                              "Se quiser alugar-lhe na mesma, retire-o da lista em Clientes.", "customer_id")
    bc = None
    if data.get("business_client_id") not in (None, "", 0, "0"):
        bc = _business_client(db, data["business_client_id"], owner_id)
        if not bc or not bc["active"]:
            raise ValidationError("Empresa cliente não encontrada.", "business_client_id")
    elif prof.get("business_client_id") and "business_client_id" not in data:
        bc = _business_client(db, prof["business_client_id"], owner_id)
    with_driver = 1 if (str(data.get("with_driver")) in ("1", "True", "true") and vehicle["with_driver"]) else 0
    price = v_number(data.get("price_per_day"), "price_per_day", "o preço por dia (MT)", 100, 1_000_000) \
        if data.get("price_per_day") not in (None, "") else (
            care_cust.discounted(vehicle["price_per_day"], bc["discount_pct"]) if bc else float(vehicle["price_per_day"]))
    deposit = v_number(data.get("deposit_amount"), "deposit_amount", "a caução (MT)", 0, 10_000_000) \
        if data.get("deposit_amount") not in (None, "") else round(DEPOSIT_DAYS * price, 2)
    driver_fee = round(days * float(vehicle["driver_fee_per_day"] or 0), 2) if with_driver else 0
    # Fase F: preço indicado à mão vale tal e qual; sem preço, aplicam-se as épocas da frota (e o desconto da empresa)
    f_seasons, f_extras, _pol = fleet_tariffs(db, owner_id)
    if data.get("price_per_day") not in (None, ""):
        rental, season_note = round(days * price, 2), None
    else:
        rental, season_note, _sd = priced_rental(db, vehicle, start, end, price_per_day=price, seasons=f_seasons)
    extra_lines = tariffs.choose_extras(f_extras, data.get("extras"), data.get("insurance_id"), days)
    lock_vehicle_dates(db, vid)
    if vehicle_has_overlap(db, vid, start.isoformat(), end.isoformat()):
        db.rollback()
        return jsonify({"error": "O veículo já está reservado ou bloqueado nessas datas.", "field": "start_date"}), 409
    ensure_contract_template(db)
    cur = db.execute(
        "INSERT INTO bookings (user_id,vehicle_id,start_date,end_date,total_price,status,pickup_location,dropoff_location,"
        "deposit_amount,with_driver,driver_license_number,driver_fee_amount,owner_decision,owner_decided_at,contract_version,"
        "source,pickup_time,return_time,created_by,internal_notes,business_client_id,season_note) VALUES (?,?,?,?,?,'confirmada',?,?,?,?,?,?,'aceite',?,?,?,?,?,?,?,?,?)",
        (customer["id"], vid, start.isoformat(), end.isoformat(), rental,
         clean_text(data.get("pickup_location"), 200) or vehicle["location"], clean_text(data.get("dropoff_location"), 200) or vehicle["location"],
         deposit, with_driver, customer["license_number"], driver_fee,
         datetime.datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"), current_contract_template(db)["version"],
         source, pickup_time, return_time, g.current_user["id"], clean_text(data.get("notes"), 500) or None, bc["id"] if bc else None,
         season_note))
    bid = cur.lastrowid
    extras_total = save_booking_extras(db, bid, extra_lines)
    if bc and not prof.get("business_client_id"):
        # o condutor fica ligado à empresa para as próximas reservas
        db.execute("INSERT INTO customer_profiles (owner_id, customer_id, business_client_id, updated_at) VALUES (?,?,?,?) "
                   "ON CONFLICT (owner_id, customer_id) DO UPDATE SET business_client_id=EXCLUDED.business_client_id",
                   (owner_id, customer["id"], bc["id"], _local_now().strftime("%Y-%m-%d %H:%M:%S")))
    booking_event(db, bid, "criada_manual", f"origem={source}")
    db.commit()
    log_action(g.current_user["id"], "reserva_manual", f"reserva id={bid} veiculo id={vid} origem={source}")
    if not str(customer["email"]).endswith(".invalid"):
        notify(customer["id"], "Reserva confirmada",
               f"Reserva de {vehicle['marca'] or ''} {vehicle['name']} de {start} a {end} confirmada pela equipa.".replace("  ", " "), "sucesso")
    return jsonify({"id": bid, "customer_id": customer["id"], "total_price": rental, "extras_amount": extras_total,
                    "season_note": season_note, "status": "confirmada"}), 201


@app.put("/api/bookings/<int:bid>/vehicle")
@require_roles("admin", "operador")
def change_booking_vehicle(bid):
    """Trocar o carro atribuído (ex: avaria). Mantém o preço combinado, salvo reprice=true."""
    data = request.get_json(force=True, silent=True) or {}
    db = get_db()
    booking, err = _manage_booking(db, bid)
    if err:
        return err
    if booking["status"] not in ("pendente", "confirmada", "em_curso"):
        return jsonify({"error": "Só é possível trocar o carro de reservas ativas."}), 409
    try:
        new_vid = int(data.get("vehicle_id"))
    except (TypeError, ValueError):
        raise ValidationError("Escolha o novo veículo.", "vehicle_id")
    if new_vid == booking["vehicle_id"]:
        raise ValidationError("Escolha um veículo diferente.", "vehicle_id")
    new_v, err = fleet_vehicle(db, new_vid)
    if err:
        return err
    if new_v["owner_id"] != booking["vehicle_owner_id"]:
        raise ValidationError("O novo veículo tem de ser da mesma frota.", "vehicle_id")
    today = _local_now().date()
    start = max(datetime.date.fromisoformat(str(booking["start_date"])[:10]), today) if booking["status"] == "em_curso" \
        else datetime.date.fromisoformat(str(booking["start_date"])[:10])
    for v_id in sorted((booking["vehicle_id"], new_vid)):      # sempre pela mesma ordem: sem bloqueios cruzados
        lock_vehicle_dates(db, v_id)
    if vehicle_has_overlap(db, new_vid, start.isoformat(), str(booking["end_date"])[:10], exclude_booking_id=bid):
        db.rollback()
        return jsonify({"error": f"{new_v['name']} ({new_v['plate']}) não está livre nessas datas."}), 409
    total = booking["total_price"]
    if data.get("reprice"):
        days = (datetime.date.fromisoformat(str(booking["end_date"])[:10]) - datetime.date.fromisoformat(str(booking["start_date"])[:10])).days
        total, season_note, _sd = priced_rental(db, new_v, datetime.date.fromisoformat(str(booking["start_date"])[:10]),
                                                datetime.date.fromisoformat(str(booking["end_date"])[:10]))
        db.execute("UPDATE bookings SET season_note=? WHERE id=?", (season_note, bid))
    db.execute("UPDATE bookings SET vehicle_id=?, total_price=? WHERE id=?", (new_vid, total, bid))
    booking_event(db, bid, "carro_trocado", f"{booking['plate']} -> {new_v['plate']}; total {booking['total_price']} -> {total}")
    db.commit()
    log_action(g.current_user["id"], "reserva_troca_carro", f"reserva id={bid} {booking['plate']} -> {new_v['plate']}")
    notify(booking["user_id"], "Veículo da reserva alterado",
           f"A sua reserva #{bid} passou para {new_v['marca'] or ''} {new_v['name']} ({new_v['plate']}).".replace("  ", " "), "info")
    return jsonify({"ok": True, "vehicle_id": new_vid, "total_price": total})


@app.put("/api/bookings/<int:bid>/period")
@require_roles("admin", "operador")
def change_booking_period(bid):
    """Prolongar ou encurtar (e acertar horas). Mantém o preço por dia combinado."""
    data = request.get_json(force=True, silent=True) or {}
    db = get_db()
    booking, err = _manage_booking(db, bid)
    if err:
        return err
    if booking["status"] not in ("pendente", "confirmada", "em_curso"):
        return jsonify({"error": "Só é possível alterar reservas ativas."}), 409
    old_s = datetime.date.fromisoformat(str(booking["start_date"])[:10])
    old_e = datetime.date.fromisoformat(str(booking["end_date"])[:10])
    started = booking["status"] == "em_curso"
    try:
        new_s = old_s if started or not data.get("start_date") else datetime.date.fromisoformat(str(data["start_date"]))
        new_e = datetime.date.fromisoformat(str(data.get("end_date") or old_e))
    except ValueError:
        raise ValidationError("Datas inválidas.", "end_date")
    if new_e <= new_s:
        raise ValidationError("A devolução tem de ser depois do levantamento.", "end_date")
    if not started and new_s < _local_now().date() and new_s != old_s:
        raise ValidationError("O levantamento não pode passar para uma data no passado.", "start_date")
    if (new_e - new_s).days > 365:
        raise ValidationError("Uma reserva não pode ter mais de 365 dias.", "end_date")
    try:
        p_time = ops.clean_time(data["pickup_time"]) if "pickup_time" in data else booking["pickup_time"]
        r_time = ops.clean_time(data["return_time"]) if "return_time" in data else booking["return_time"]
    except ValueError as exc:
        raise ValidationError(str(exc), "return_time")
    lock_vehicle_dates(db, booking["vehicle_id"])
    if vehicle_has_overlap(db, booking["vehicle_id"], new_s.isoformat(), new_e.isoformat(), exclude_booking_id=bid):
        db.rollback()
        return jsonify({"error": "O veículo já tem outra reserva ou bloqueio nesse período.", "field": "end_date"}), 409
    total, driver_fee = ops.reprice_period(booking["total_price"], booking["driver_fee_amount"], (old_e - old_s).days,
                                           (new_e - new_s).days)
    db.execute("UPDATE bookings SET start_date=?, end_date=?, pickup_time=?, return_time=?, total_price=?, driver_fee_amount=? "
               "WHERE id=?", (new_s.isoformat(), new_e.isoformat(), p_time, r_time, total, driver_fee, bid))
    recompute_booking_extras(db, bid, max(1, (new_e - new_s).days))
    booking_event(db, bid, "periodo_alterado", f"{old_s}→{old_e} passou a {new_s}→{new_e}; total {booking['total_price']} -> {total}")
    db.commit()
    log_action(g.current_user["id"], "reserva_periodo", f"reserva id={bid} {old_s}..{old_e} -> {new_s}..{new_e}")
    notify(booking["user_id"], "Datas da reserva alteradas",
           f"A sua reserva #{bid} ({booking['vehicle_name']}) passou a ser de {new_s} a {new_e}. Novo valor: MT {total:,.2f}.".replace(",", " "),
           "info")
    return jsonify({"ok": True, "start_date": new_s.isoformat(), "end_date": new_e.isoformat(), "total_price": total,
                    "driver_fee_amount": driver_fee})


@app.post("/api/bookings/<int:bid>/no-show")
@require_roles("admin", "operador")
def booking_no_show(bid):
    """O cliente não apareceu no levantamento: a reserva fecha como no-show e o carro fica livre."""
    db = get_db()
    booking, err = _manage_booking(db, bid)
    if err:
        return err
    if booking["status"] != "confirmada":
        return jsonify({"error": "Só uma reserva confirmada (ainda não levantada) pode ser marcada como no-show."}), 409
    if datetime.date.fromisoformat(str(booking["start_date"])[:10]) > _local_now().date():
        return jsonify({"error": "Só pode marcar no-show a partir do dia do levantamento."}), 409
    body = request.get_json(force=True, silent=True) or {}
    note = clean_text(body.get("note"), 300) or None
    # Fase G: taxa de falta pela política da frota (a equipa pode não a cobrar)
    fee = _no_show_fee_for(db, booking) if body.get("charge_fee", True) not in (False, 0, "0", "false") else 0.0
    db.execute("UPDATE bookings SET status='no_show', no_show_at=?, cancelled_by='dono', cancelled_from='confirmada', "
               "cancel_reason=?, cancellation_fee=?, fee_kind=?, fee_status=? WHERE id=? AND status='confirmada'",
               (datetime.datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"), note or "Cliente não compareceu", fee,
                "falta" if fee else None, "pendente" if fee else None, bid))
    booking_event(db, bid, "no_show", (note or "") + (f" · taxa de falta MT {fee:.2f}" if fee else ""))
    db.commit()
    log_action(g.current_user["id"], "reserva_no_show", f"reserva id={bid} taxa={fee}")
    notify(booking["user_id"], "Reserva fechada: não compareceu",
           f"A reserva #{bid} ({booking['vehicle_name']}) foi fechada porque o levantamento não foi feito."
           + (f" Pela política da frota, há uma taxa de falta de MT {fee:,.2f} a pagar ao Dono.".replace(",", " ") if fee else ""),
           "alerta")
    return jsonify({"ok": True, "status": "no_show", "fee": fee})


def _no_show_fee_for(db, booking):
    pol = db.execute("SELECT no_show_fee_pct FROM rental_policies WHERE owner_id=(SELECT owner_id FROM vehicles WHERE id=?)",
                     (booking["vehicle_id"],)).fetchone()
    base = float(booking["total_price"] or 0) - float(booking["discount_amount"] or 0) \
        + float(booking["driver_fee_amount"] or 0) + _extras_of(booking)
    return fin.no_show_fee(row_to_dict(pol) if pol else None, base)


@app.get("/api/bookings/<int:bid>/no-show-preview")
@require_roles("admin", "operador")
def booking_no_show_preview(bid):
    db = get_db()
    booking, err = _manage_booking(db, bid)
    if err:
        return err
    pol = db.execute("SELECT no_show_fee_pct FROM rental_policies WHERE owner_id=(SELECT owner_id FROM vehicles WHERE id=?)",
                     (booking["vehicle_id"],)).fetchone()
    return jsonify({"fee": _no_show_fee_for(db, booking), "pct": float(pol["no_show_fee_pct"] or 0) if pol else 0.0})


@app.post("/api/bookings/<int:bid>/charges/settle")
@require_roles("admin", "operador")
def settle_booking_charge(bid):
    """Taxa de cancelamento/falta ou valor em falta da devolução: recebido (com o meio) ou perdoado."""
    db = get_db()
    booking, err = _manage_booking(db, bid)
    if err:
        return err
    data = request.get_json(force=True, silent=True) or {}
    what, action = data.get("what"), data.get("action")
    if what not in ("fee", "balance"):
        raise ValidationError("Escolha o valor a acertar.", "what")
    amount = float(booking["cancellation_fee"] or 0) if what == "fee" else float(booking["balance_due"] or 0)
    status = booking["fee_status"] if what == "fee" else booking["balance_status"]
    if amount <= 0 or status != "pendente":
        return jsonify({"error": "Não há nada por receber nesta reserva."}), 409
    if action == "paga":
        method = data.get("method")
        if method not in fin.PAY_METHODS:
            raise ValidationError("Escolha como foi pago.", "method")
    elif action == "perdoada":
        method = None
    else:
        raise ValidationError("Ação inválida.", "action")
    now = _local_now().strftime("%Y-%m-%d %H:%M:%S")
    col = "fee" if what == "fee" else "balance"
    db.execute(f"UPDATE bookings SET {col}_status=?, {col}_settled_at=?, {col}_method=? WHERE id=? AND {col}_status='pendente'",
               (action, now, method, bid))
    label = {"fee": "taxa de " + (booking["fee_kind"] or "cancelamento"), "balance": "valor em falta da devolução"}[what]
    booking_event(db, bid, "acerto", f"{label} MT {amount:.2f}: " + (f"recebida ({fin.PAY_METHODS[method]})" if method else "perdoada"))
    db.commit()
    log_action(g.current_user["id"], "acerto_valor", f"reserva id={bid} {what} {action}")
    if action == "perdoada":
        notify(booking["user_id"], "Valor perdoado", f"Reserva #{bid}: a {label} (MT {amount:,.2f}) foi perdoada pelo Dono.".replace(",", " "), "info")
    return jsonify({"ok": True, "status": action})


@app.get("/api/bookings/<int:bid>/events")
@require_roles("admin", "operador")
def booking_events_list(bid):
    db = get_db()
    booking, err = _booking_for_viewer(db, bid)
    if err:
        return err
    rows = db.execute("SELECT e.kind, e.detail, e.created_at, u.name AS actor_name FROM booking_events e "
                      "LEFT JOIN users u ON u.id=e.actor_id WHERE e.booking_id=? ORDER BY e.id DESC", (bid,)).fetchall()
    return jsonify([row_to_dict(r) for r in rows])

# ---------------------------------------------------------------------------
# Entrega (check-out) e devolução (check-in) ao balcão — services/checkin.py faz as contas.
# ---------------------------------------------------------------------------
def rental_rules(db, owner_id):
    row = db.execute("SELECT rental_rules FROM owner_settings WHERE owner_id=?", (owner_id,)).fetchone()
    try:
        return {**ck.DEFAULT_RULES, **(json.loads(row["rental_rules"]) if row and row["rental_rules"] else {})}
    except ValueError:
        return dict(ck.DEFAULT_RULES)


def save_rental_rules(db, owner_id, rules):
    db.execute("INSERT INTO owner_settings (owner_id, rental_rules, updated_at) VALUES (?, ?, datetime('now')) "
               "ON CONFLICT (owner_id) DO UPDATE SET rental_rules=EXCLUDED.rental_rules, updated_at=EXCLUDED.updated_at",
               (owner_id, json.dumps(rules)))


@app.get("/api/owner/rental-rules")
@require_roles("admin", "operador")
def get_rental_rules():
    oid = fleet_owner_id() if g.current_user["role"] == "operador" else g.current_user["id"]
    return jsonify({"rules": rental_rules(get_db(), oid), "defaults": ck.DEFAULT_RULES,
                    "deposit_methods": ck.DEPOSIT_METHODS})


@app.put("/api/owner/rental-rules")
@require_roles("operador")
def set_rental_rules():
    db = get_db()
    oid = fleet_owner_id()
    try:
        rules = ck.clean_rules(request.get_json(force=True, silent=True) or {}, rental_rules(db, oid))
    except ValueError as exc:
        raise ValidationError(exc.args[1], exc.args[0])
    save_rental_rules(db, oid, rules)
    db.commit()
    log_action(g.current_user["id"], "regras_devolucao", json.dumps(rules))
    return jsonify({"ok": True, "rules": rules})


def _save_signature(data_url):
    """Assinatura desenhada no ecrã (data URL PNG) → ficheiro. Devolve o caminho público."""
    import base64
    raw = str(data_url or "")
    if not raw.startswith("data:image/png;base64,"):
        raise ValidationError("Peça ao cliente para assinar no quadro.", "signature")
    try:
        content = base64.b64decode(raw.split(",", 1)[1], validate=True)
    except ValueError:
        raise ValidationError("Assinatura inválida.", "signature")
    if len(content) > 600_000 or image_kind(content) != "png":
        raise ValidationError("Assinatura inválida.", "signature")
    filename = f"assinatura_{uuid.uuid4().hex}.png"
    store_file(os.path.join(SIGNATURES_FOLDER, filename), content)      # pasta privada: nunca servida ao público
    return f"sig:{filename}"


@app.post("/api/bookings/<int:bid>/checkout")
@require_roles("admin", "operador")
def booking_checkout(bid):
    """Entrega do carro: documentos conferidos, vistoria com fotos, contrato assinado e caução recebida → em curso."""
    db = get_db()
    booking, err = _manage_booking(db, bid)
    if err:
        return err
    if booking["status"] != "confirmada":
        return jsonify({"error": "Só se entrega o carro de uma reserva confirmada."}), 409
    f = request.form
    if f.get("documents_checked") != "1":
        raise ValidationError("Confirme que viu o documento de identificação e a carta de condução do condutor.",
                              "documents_checked")
    id_doc = clean_text(f.get("id_document"), 40) or None
    if not booking["with_driver"]:
        lic = v_document("carta_conducao", f.get("license_number") or booking["driver_license_number"], "license_number")
        try:
            exp = datetime.date.fromisoformat(str(f.get("license_expiry")))
        except ValueError:
            raise ValidationError("Indique a validade da carta de condução.", "license_expiry")
        if exp < datetime.date.fromisoformat(str(booking["end_date"])[:10]):
            raise ValidationError("A carta de condução caduca antes do fim do aluguer — não é possível entregar o carro.",
                                  "license_expiry")
    else:
        lic, exp = booking["driver_license_number"], None
    signer = clean_text(f.get("signed_by"), 80) or booking["customer_name"]
    signature = None
    if f.get("signature"):
        signature = _save_signature(f.get("signature"))
    elif not booking["contract_accepted_at"]:
        raise ValidationError("Peça ao cliente para assinar o contrato no quadro.", "signature")
    dep = v_number(f.get("deposit_received"), "deposit_received", "a caução recebida (MT)", 0, 10_000_000) \
        if f.get("deposit_received") not in (None, "") else 0.0
    method = f.get("deposit_method") or None
    if dep > 0 and method not in ck.DEPOSIT_METHODS:
        raise ValidationError("Indique como foi recebida a caução.", "deposit_method")
    if db.execute("SELECT 1 FROM inspections WHERE booking_id=? AND type='entrega'", (bid,)).fetchone():
        iid, photos = None, []
    else:
        iid, photos, _km, _fuel = _save_inspection(db, booking, "entrega", f, request.files)
    now = datetime.datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
    db.execute("UPDATE bookings SET status='em_curso', trip_started_at=?, checkout_at=?, checkout_by=?, id_document=?, "
               "driver_license_number=?, license_expiry=?, signature_path=COALESCE(?, signature_path), signed_by=?, "
               "signed_at=CASE WHEN ? IS NOT NULL THEN ? ELSE signed_at END, contract_accepted_at=COALESCE(contract_accepted_at, ?), "
               "deposit_received=?, deposit_method=?, deposit_reference=? WHERE id=? AND status='confirmada'",
               (now, now, g.current_user["id"], id_doc, lic, exp.isoformat() if exp else None, signature, signer,
                signature, now, now if signature else None, dep, method if dep > 0 else None,
                clean_text(f.get("deposit_reference"), 80) or None, bid))
    db.execute("UPDATE vehicles SET status='alugado' WHERE id=?", (booking["vehicle_id"],))
    booking_event(db, bid, "entrega", f"caução MT {dep:.2f} ({method or '—'}); contrato {'assinado no balcão' if signature else 'aceite online'}")
    db.commit()
    log_action(g.current_user["id"], "entrega_checkout", f"reserva id={bid}")
    notify(booking["user_id"], "Carro entregue",
           f"Boa viagem! O {booking['vehicle_name']} foi entregue (reserva #{bid}). Devolução prevista a {str(booking['end_date'])[:10]}"
           + (f" às {booking['return_time']}" if booking["return_time"] else "") + ".", "sucesso")
    return jsonify({"ok": True, "status": "em_curso", "inspection_id": iid, "photos": photos})


def _checkin_calc(db, booking, data):
    """Extras e caução da devolução, a partir da vistoria de entrega e das regras da frota (sem gravar)."""
    rules = rental_rules(db, booking["vehicle_owner_id"])
    for k in ("late_grace_hours", "km_per_day", "extra_km_fee", "fuel_fee_per_quarter"):
        if k in (data.get("rules") or {}):
            try:
                rules = ck.clean_rules({k: data["rules"][k]}, rules)
            except ValueError as exc:
                raise ValidationError(exc.args[1], exc.args[0])
    out = db.execute("SELECT odometer, fuel_level FROM inspections WHERE booking_id=? AND type='entrega' ORDER BY id DESC LIMIT 1",
                     (booking["id"],)).fetchone()
    try:
        km_in = int(data["odometer"]) if data.get("odometer") not in (None, "") else None
    except (TypeError, ValueError):
        raise ValidationError("Quilometragem inválida.", "odometer")
    returned_at = _local_now().replace(second=0, microsecond=0)
    if data.get("returned_at"):
        try:
            returned_at = datetime.datetime.fromisoformat(str(data["returned_at"]).replace("T", " ")[:16])
        except ValueError:
            raise ValidationError("Data/hora de devolução inválida.", "returned_at")
    s = datetime.date.fromisoformat(str(booking["start_date"])[:10])
    e = datetime.date.fromisoformat(str(booking["end_date"])[:10])
    veh = db.execute("SELECT km_limit FROM vehicles WHERE id=?", (booking["vehicle_id"],)).fetchone()

    def items(key):
        v = data.get(key) or []
        if isinstance(v, str):
            try:
                v = json.loads(v)
            except ValueError:
                v = []
        return v if isinstance(v, list) else []
    try:
        extras = ck.compute_extras(end_date=e, return_time=booking["return_time"], returned_at=returned_at, days=(e - s).days,
                                   total_price=booking["total_price"], km_out=out["odometer"] if out else None, km_in=km_in,
                                   fuel_out=out["fuel_level"] if out else None, fuel_in=data.get("fuel_level"), rules=rules,
                                   km_per_day_vehicle=veh["km_limit"] if veh else None,
                                   damages=items("damages"), other=items("other"))
    except ValueError as exc:
        raise ValidationError(exc.args[1] if len(exc.args) > 1 else str(exc), "damages")
    deposit = booking["deposit_received"] if booking["deposit_received"] is not None else booking["deposit_amount"]
    settle = ck.settle_deposit(deposit or 0, extras["total"], data.get("retain"))
    return {"extras": extras, "settle": settle, "rules": rules, "returned_at": returned_at.strftime("%Y-%m-%d %H:%M"),
            "delivery": {"odometer": out["odometer"] if out else None, "fuel": out["fuel_level"] if out else None}}


@app.post("/api/bookings/<int:bid>/checkin/preview")
@require_roles("admin", "operador")
def booking_checkin_preview(bid):
    db = get_db()
    booking, err = _manage_booking(db, bid)
    if err:
        return err
    if booking["status"] != "em_curso":
        return jsonify({"error": "Só se recebe o carro de uma reserva em curso."}), 409
    return jsonify(_checkin_calc(db, booking, request.get_json(force=True, silent=True) or {}))


@app.post("/api/bookings/<int:bid>/checkin")
@require_roles("admin", "operador")
def booking_checkin(bid):
    """Devolução: vistoria, comparação com a entrega, extras, acerto da caução e fecho do contrato."""
    db = get_db()
    booking, err = _manage_booking(db, bid)
    if err:
        return err
    if booking["status"] != "em_curso":
        return jsonify({"error": "Só se recebe o carro de uma reserva em curso."}), 409
    f = request.form
    data = {k: f.get(k) for k in ("odometer", "fuel_level", "returned_at", "retain", "damages", "other")}
    try:
        data["rules"] = json.loads(f.get("rules") or "{}")
    except ValueError:
        data["rules"] = {}
    calc = _checkin_calc(db, booking, data)
    if db.execute("SELECT 1 FROM inspections WHERE booking_id=? AND type='devolucao'", (bid,)).fetchone():
        photos = []
    else:
        _iid, photos, _km, _fuel = _save_inspection(db, booking, "devolucao", f, request.files)
    st = calc["settle"]
    for line in calc["extras"]["lines"]:
        if line["kind"] == "dano":
            db.execute("INSERT INTO damages (vehicle_id, booking_id, customer_id, description, amount, photos, created_by) "
                       "VALUES (?,?,?,?,?,?,?)", (booking["vehicle_id"], bid, booking["user_id"], line["detail"], line["amount"],
                                                 json.dumps(photos), g.current_user["id"]))
    now = datetime.datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
    deposit_status = "retida" if st["retained"] > 0 else "devolvida"
    note = (f"Devolução: extras MT {calc['extras']['total']:.2f}; caução retida MT {st['retained']:.2f}, devolvida "
            f"MT {st['to_return']:.2f}" + (f"; cliente ainda deve MT {st['balance_due']:.2f}" if st["balance_due"] else ""))
    db.execute("UPDATE bookings SET status='concluida', trip_ended_at=?, checkin_at=?, checkin_by=?, extras_json=?, extras_total=?, "
               "deposit_retained=?, deposit_returned=?, balance_due=?, contract_closed_at=?, deposit_status=?, deposit_notes=? "
               "WHERE id=? AND status='em_curso'",
               (now, now, g.current_user["id"], json.dumps(calc["extras"]), calc["extras"]["total"], st["retained"],
                st["to_return"], st["balance_due"], now, deposit_status, note, bid))
    if st["balance_due"]:
        db.execute("UPDATE bookings SET balance_status='pendente' WHERE id=?", (bid,))
    if f.get("save_rules") == "1" and g.current_user["role"] == "operador":
        save_rental_rules(db, booking["vehicle_owner_id"], calc["rules"])
    release_vehicle_if_idle(db, booking["vehicle_id"])
    booking_event(db, bid, "devolucao", note)
    charge_prepaid_commission(db, bid)
    db.commit()
    log_action(g.current_user["id"], "devolucao_checkin", f"reserva id={bid} extras={calc['extras']['total']}")
    lines = "; ".join(f"{x['label']}: MT {x['amount']:,.2f}".replace(",", " ") for x in calc["extras"]["lines"])
    notify(booking["user_id"], "Carro devolvido — contrato fechado",
           f"Reserva #{bid}: {('extras — ' + lines + '. ') if lines else 'sem extras. '}"
           f"Caução devolvida: MT {st['to_return']:,.2f}".replace(",", " ")
           + (f"; retida: MT {st['retained']:,.2f}".replace(",", " ") if st["retained"] else "")
           + (f". Valor ainda em falta: MT {st['balance_due']:,.2f}".replace(",", " ") if st["balance_due"] else "") + ".", "info")
    return jsonify({"ok": True, "status": "concluida", **calc})


@app.get("/api/customers/<int:cid>/damages")
@require_roles("admin", "operador")
def customer_damages(cid):
    """Danos registados a um cliente nesta frota (para a decisão de alugar de novo)."""
    db = get_db()
    scope = "" if g.current_user["role"] == "admin" else " AND v.owner_id=?"
    params = [cid] + ([] if g.current_user["role"] == "admin" else [fleet_owner_id()])
    rows = db.execute("SELECT d.description, d.amount, d.created_at, d.booking_id, v.name AS vehicle_name, v.plate FROM damages d "
                      f"JOIN vehicles v ON v.id=d.vehicle_id WHERE d.customer_id=?{scope} ORDER BY d.id DESC", params).fetchall()
    return jsonify([row_to_dict(r) for r in rows])

# ---------------------------------------------------------------------------
# Saldo pré-pago (services/credits.py): comissão das reservas vindas da RideMatch sem gateway de pagamentos.
# Só atua com a faturação ATIVA e o saldo pré-pago LIGADO pelo Admin. O saldo é sempre a soma do livro de movimentos.
# ---------------------------------------------------------------------------
def prepaid_active():
    return billing_active() and meta_get("prepaid_credit", "desligado") == "ligado"


def credit_balance(db, owner_id):
    return round(float(db.execute("SELECT COALESCE(SUM(amount),0) s FROM credit_ledger WHERE owner_id=?",
                                  (owner_id,)).fetchone()["s"] or 0), 2)


def credit_low_threshold():
    try:
        return float(meta_get("credit_low_balance", cr.DEFAULT_LOW_BALANCE))
    except (TypeError, ValueError):
        return float(cr.DEFAULT_LOW_BALANCE)


def prepaid_blocked(db, owner_id):
    if not prepaid_active() or not owner_id:
        return False
    owner = db.execute("SELECT role FROM users WHERE id=?", (owner_id,)).fetchone()
    return bool(owner and owner["role"] == "operador" and credit_balance(db, owner_id) <= 0)


def charge_prepaid_commission(db, bid):
    """Desconta do saldo a comissão de uma reserva concluída que veio da RideMatch (uma só vez). Não faz commit."""
    if not prepaid_active():
        return None
    b = db.execute("SELECT b.*, v.owner_id AS vehicle_owner_id FROM bookings b JOIN vehicles v ON v.id=b.vehicle_id "
                   "WHERE b.id=?", (bid,)).fetchone()
    if not b or b["status"] != "concluida":
        return None
    owner = db.execute("SELECT role FROM users WHERE id=?", (b["vehicle_owner_id"],)).fetchone()
    if not owner or owner["role"] != "operador":
        return None
    if db.execute("SELECT 1 FROM ledger_entries WHERE booking_id=? AND account_type='platform_fee'", (bid,)).fetchone():
        return None                                           # já pago pela plataforma: a comissão saiu do pagamento
    if db.execute("SELECT 1 FROM credit_ledger WHERE booking_id=? AND kind='comissao'", (bid,)).fetchone():
        return None
    since = (datetime.date.today() - datetime.timedelta(days=cr.ATTRIBUTION_DAYS)).isoformat()
    earlier = db.execute("SELECT 1 FROM bookings b2 JOIN vehicles v2 ON v2.id=b2.vehicle_id WHERE b2.user_id=? AND v2.owner_id=? "
                         "AND b2.id<>? AND COALESCE(b2.source,'online')='online' AND b2.status IN ('confirmada','em_curso','concluida') "
                         "AND b2.created_at >= ?", (b["user_id"], b["vehicle_owner_id"], bid, since)).fetchone()
    why = cr.attribution(row_to_dict(b), bool(earlier))
    if not why:
        return None
    rate = owner_commission_rate(db, b["vehicle_owner_id"])
    amount = cr.commission_amount(row_to_dict(b), rate)
    if amount <= 0:
        return None
    note = (f"Reserva #{bid} ({'veio da RideMatch' if why == 'online' else 'cliente trazido pela RideMatch'}): "
            f"{rate:g}% de MT {cr.commission_base(row_to_dict(b)):,.2f}".replace(",", " "))
    db.execute("INSERT INTO credit_ledger (owner_id, kind, amount, booking_id, note) VALUES (?,?,?,?,?)",
               (b["vehicle_owner_id"], "comissao", -amount, bid, note))
    bal = credit_balance(db, b["vehicle_owner_id"])
    state_ = cr.balance_state(bal, credit_low_threshold())
    if state_ != "ok":
        notify(b["vehicle_owner_id"], "Saldo RideMatch " + ("esgotado" if state_ == "esgotado" else "baixo"),
               f"O seu saldo é MT {bal:,.2f}.".replace(",", " ") + (" Os seus carros deixaram de receber pedidos novos pela "
               "RideMatch até carregar o saldo." if state_ == "esgotado" else " Carregue o saldo para continuar a receber pedidos."),
               "alerta")
    return amount


def _payment_details():
    try:
        return json.loads(meta_get("ridematch_payment_details", "{}") or "{}")
    except ValueError:
        return {}


@app.get("/api/owner/credit")
@require_roles("operador")
def owner_credit():
    db = get_db()
    oid = fleet_owner_id()
    bal = credit_balance(db, oid)
    ledger = db.execute("SELECT kind, amount, booking_id, note, created_at FROM credit_ledger WHERE owner_id=? "
                        "ORDER BY id DESC LIMIT 100", (oid,)).fetchall()
    topups = db.execute("SELECT id, amount, method, reference, status, reject_reason, created_at, reviewed_at FROM credit_topups "
                        "WHERE owner_id=? ORDER BY id DESC LIMIT 30", (oid,)).fetchall()
    return jsonify({"active": prepaid_active(), "billing_active": billing_active(), "balance": bal,
                    "state": cr.balance_state(bal, credit_low_threshold()), "low_balance": credit_low_threshold(),
                    "commission_rate": owner_commission_rate(db, oid), "methods": cr.TOPUP_METHODS,
                    "kind_labels": cr.KIND_LABELS, "payment_details": _payment_details() if prepaid_active() else {},
                    "ledger": [row_to_dict(r) for r in ledger], "topups": [row_to_dict(t) for t in topups],
                    "min_topup": cr.MIN_TOPUP, "can_topup": prepaid_active() and not team_context()["member"]})


@app.post("/api/owner/credit/topups")
@require_roles("operador")
def owner_credit_topup():
    """O Dono avisa que transferiu para a RideMatch. O saldo só muda quando um Admin confirmar no extrato."""
    if not prepaid_active():
        return jsonify({"error": "O saldo pré-pago ainda não está ativo na RideMatch."}), 409
    if team_context()["member"]:
        return jsonify({"error": "Só o responsável da conta pode carregar o saldo."}), 403
    data = request.get_json(force=True, silent=True) or {}
    amount = v_number(data.get("amount"), "amount", "o valor transferido (MT)", cr.MIN_TOPUP, cr.MAX_TOPUP)
    method = data.get("method")
    if method not in cr.TOPUP_METHODS:
        raise ValidationError("Escolha como transferiu.", "method")
    ref = re.sub(r"\s+", "", str(data.get("reference") or "")).upper()[:40]
    if len(ref) < 4:
        raise ValidationError("Indique a referência/código da transação (ex: o código do SMS do M-Pesa).", "reference")
    db = get_db()
    if db.execute("SELECT 1 FROM credit_topups WHERE method=? AND UPPER(reference)=? AND status<>'rejeitado'", (method, ref)).fetchone():
        raise ValidationError("Esta referência já foi registada.", "reference")
    pending = db.execute("SELECT COUNT(*) c FROM credit_topups WHERE owner_id=? AND status='pendente'", (g.current_user["id"],)).fetchone()["c"]
    if pending >= 5:
        return jsonify({"error": "Tem 5 carregamentos à espera de confirmação. Aguarde a verificação."}), 429
    try:
        cur = db.execute("INSERT INTO credit_topups (owner_id, amount, method, reference) VALUES (?,?,?,?)",
                         (g.current_user["id"], amount, method, ref))
        db.commit()
    except DB_INTEGRITY_ERROR:
        db.rollback()
        raise ValidationError("Esta referência já foi registada.", "reference")
    log_action(g.current_user["id"], "saldo_carregamento_pedido", f"MT {amount:.2f} {method} {ref}")
    for adm in db.execute("SELECT id FROM users WHERE role='admin' AND status='ativo'").fetchall():
        notify(adm["id"], "Carregamento de saldo por confirmar",
               f"{g.current_user['name']}: MT {amount:,.2f} por {cr.TOPUP_METHODS[method]} (ref. {ref}).".replace(",", " "), "alerta")
    return jsonify({"id": cur.lastrowid, "status": "pendente"}), 201


@app.get("/api/admin/credit")
@require_roles("admin")
def admin_credit():
    db = get_db()
    topups = db.execute("SELECT t.*, u.name AS owner_name, u.email AS owner_email FROM credit_topups t JOIN users u ON u.id=t.owner_id "
                        "ORDER BY CASE WHEN t.status='pendente' THEN 0 ELSE 1 END, t.id DESC LIMIT 100").fetchall()
    return jsonify({"enabled": meta_get("prepaid_credit", "desligado") == "ligado", "active": prepaid_active(),
                    "billing_active": billing_active(), "payment_details": _payment_details(), "low_balance": credit_low_threshold(),
                    "methods": cr.TOPUP_METHODS, "topups": [row_to_dict(t) for t in topups]})


@app.put("/api/admin/credit/settings")
@require_roles("admin")
def admin_credit_settings():
    data = request.get_json(force=True, silent=True) or {}
    db = get_db()
    if "enabled" in data:
        if data["enabled"] and not billing_active():
            return jsonify({"error": "O saldo pré-pago só pode ser ligado com a faturação ativa (depois da formalização)."}), 409
        meta_set("prepaid_credit", "ligado" if data["enabled"] else "desligado")
    if "payment_details" in data:
        pd = data["payment_details"] if isinstance(data["payment_details"], dict) else {}
        clean = {k: clean_text(str(pd.get(k) or ""), 120) for k in ("mpesa_number", "mpesa_name", "emola_number", "emola_name",
                                                                     "bank_name", "bank_account", "bank_nib", "bank_holder")}
        meta_set("ridematch_payment_details", json.dumps(clean))
    if "low_balance" in data:
        meta_set("credit_low_balance", str(v_number(data["low_balance"], "low_balance", "o saldo mínimo (MT)", 0, 100000)))
    db.commit()
    log_action(g.current_user["id"], "saldo_configuracao", json.dumps({k: data[k] for k in data if k != "payment_details"}))
    return jsonify({"ok": True, "enabled": meta_get("prepaid_credit", "desligado") == "ligado", "active": prepaid_active()})


@app.put("/api/admin/credit/topups/<int:tid>")
@require_roles("admin")
def admin_credit_topup_review(tid):
    """Confirmar (depois de ver o dinheiro no extrato) ou rejeitar um carregamento. Só uma vez."""
    data = request.get_json(force=True, silent=True) or {}
    decision = data.get("decision")
    if decision not in ("confirmar", "rejeitar"):
        raise ValidationError("Escolha confirmar ou rejeitar.", "decision")
    reason = clean_text(data.get("reason"), 200) or None
    if decision == "rejeitar" and not reason:
        raise ValidationError("Indique o motivo (ex: referência não encontrada no extrato).", "reason")
    db = get_db()
    t = db.execute("SELECT * FROM credit_topups WHERE id=?", (tid,)).fetchone()
    if not t:
        return jsonify({"error": "Carregamento não encontrado."}), 404
    now = datetime.datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
    db.lock(7202, tid) if hasattr(db, "lock") else None
    fresh = db.execute("SELECT status FROM credit_topups WHERE id=?", (tid,)).fetchone()
    if fresh["status"] != "pendente":
        db.rollback()
        return jsonify({"error": "Este carregamento já foi analisado."}), 409
    db.execute("UPDATE credit_topups SET status=?, reviewed_by=?, reviewed_at=?, reject_reason=? WHERE id=?",
               ("confirmado" if decision == "confirmar" else "rejeitado", g.current_user["id"], now, reason, tid))
    if decision == "confirmar":
        db.execute("INSERT INTO credit_ledger (owner_id, kind, amount, topup_id, note, created_by) VALUES (?,?,?,?,?,?)",
                   (t["owner_id"], "carregamento", t["amount"], tid, f"{cr.TOPUP_METHODS.get(t['method'], t['method'])} ref. {t['reference']}",
                    g.current_user["id"]))
        issue_topup_receipt(db, t)
    db.commit()
    log_action(g.current_user["id"], "saldo_carregamento_" + decision, f"id={tid} dono={t['owner_id']} MT {t['amount']:.2f}")
    if decision == "confirmar":
        notify(t["owner_id"], "Saldo carregado", f"Recebemos MT {t['amount']:,.2f} (ref. {t['reference']}). Saldo atual: "
               f"MT {credit_balance(db, t['owner_id']):,.2f}.".replace(",", " "), "sucesso")
    else:
        notify(t["owner_id"], "Carregamento não confirmado", f"O carregamento ref. {t['reference']} não foi confirmado: {reason}", "alerta")
    return jsonify({"ok": True, "status": "confirmado" if decision == "confirmar" else "rejeitado"})


@app.post("/api/admin/owners/<int:oid>/credit")
@require_roles("admin")
def admin_owner_credit(oid):
    """Bónus (ex: Parceiro Fundador, primeiro carregamento) ou ajuste/estorno, sempre com nota — fica no livro."""
    data = request.get_json(force=True, silent=True) or {}
    kind = data.get("kind")
    if kind not in ("bonus", "ajuste", "estorno"):
        raise ValidationError("Tipo inválido.", "kind")
    amount = v_number(data.get("amount"), "amount", "o valor (MT)", -500000, 500000)
    if amount == 0 or (kind in ("bonus", "estorno") and amount < 0):
        raise ValidationError("Valor inválido para este tipo.", "amount")
    note = clean_text(data.get("note"), 200)
    if len(note) < 5:
        raise ValidationError("Explique o motivo.", "note")
    db = get_db()
    if not db.execute("SELECT 1 FROM users WHERE id=? AND role='operador'", (oid,)).fetchone():
        return jsonify({"error": "Dono não encontrado."}), 404
    db.execute("INSERT INTO credit_ledger (owner_id, kind, amount, note, created_by) VALUES (?,?,?,?,?)",
               (oid, kind, amount, note, g.current_user["id"]))
    db.commit()
    log_action(g.current_user["id"], "saldo_" + kind, f"dono={oid} MT {amount:.2f}: {note}")
    notify(oid, "Saldo RideMatch atualizado", f"{cr.KIND_LABELS[kind]} de MT {amount:,.2f}: {note}".replace(",", " "), "info")
    return jsonify({"ok": True, "balance": credit_balance(db, oid)})


@app.get("/api/admin/owners/<int:oid>/credit")
@require_roles("admin")
def admin_owner_credit_get(oid):
    db = get_db()
    rows = db.execute("SELECT kind, amount, booking_id, note, created_at FROM credit_ledger WHERE owner_id=? ORDER BY id DESC LIMIT 200",
                      (oid,)).fetchall()
    return jsonify({"balance": credit_balance(db, oid), "ledger": [row_to_dict(r) for r in rows], "kind_labels": cr.KIND_LABELS})


def _csv_response(filename, header, rows):
    """CSV para Excel em português: separador ';', vírgula decimal e BOM UTF-8 (acentos corretos)."""
    import csv
    import io
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(header)
    fmt = lambda x: (f"{x:.2f}".replace(".", ",") if isinstance(x, float) else ("" if x is None else x))
    for r in rows:
        w.writerow([fmt(x) for x in r])
    resp = app.response_class("\ufeff" + buf.getvalue(), mimetype="text/csv; charset=utf-8")
    resp.headers["Content-Disposition"] = f'attachment; filename="{filename}"'
    return resp


@app.get("/api/owner/reports/bookings.csv")
@require_roles("admin", "operador")
@require_plan_feature("exportacao")
def report_bookings_csv():
    p_from, p_to = parse_period()
    scope, params = fleet_scope()
    q = (f"SELECT b.id, b.created_at, b.start_date, b.end_date, b.status, v.name, v.plate, u.name AS cliente, "
         f"b.with_driver, b.total_price, b.discount_amount, b.driver_fee_amount, b.delivery_fee, b.deposit_amount, "
         f"b.deposit_status, b.owner_decision, b.extras_amount, b.cancellation_fee FROM bookings b JOIN vehicles v ON v.id=b.vehicle_id "
         f"JOIN users u ON u.id=b.user_id WHERE b.start_date >= ? AND b.start_date <= ? {scope}")
    params = [p_from.isoformat(), p_to.isoformat()] + params
    if request.args.get("vehicle_id"):
        q += " AND v.id=?"
        params.append(int(request.args["vehicle_id"]))
    if request.args.get("status") in STATUS_LABEL_PT:
        q += " AND b.status=?"
        params.append(request.args["status"])
    rows = get_db().execute(q + " ORDER BY b.start_date", params).fetchall()
    return _csv_response(
        f"reservas_{p_from}_{p_to}.csv",
        ["Reserva", "Criada em", "Levantamento", "Devolução", "Estado", "Veículo", "Matrícula", "Cliente",
         "Com motorista", "Aluguer (MT)", "Desconto (MT)", "Motorista (MT)", "Entrega (MT)", "Caução (MT)",
         "Estado da caução", "Decisão do Dono", "Extras e seguro (MT)", "Taxa de cancelamento/falta (MT)"],
        [[r["id"], r["created_at"], r["start_date"], r["end_date"], STATUS_LABEL_PT.get(r["status"], r["status"]),
          r["name"], r["plate"], r["cliente"], "Sim" if r["with_driver"] else "Não", float(r["total_price"] or 0),
          float(r["discount_amount"] or 0), float(r["driver_fee_amount"] or 0), float(r["delivery_fee"] or 0),
          float(r["deposit_amount"] or 0), r["deposit_status"], r["owner_decision"] or "",
          float(r["extras_amount"] or 0), float(r["cancellation_fee"] or 0)] for r in rows])


def _report_owner_name():
    if g.current_user["role"] == "admin":
        return "Todas as frotas (Admin)"
    return company_display_name(fleet_owner_id()) or g.current_user["name"]


def _pdf_response(filename, data):
    resp = app.response_class(data, mimetype="application/pdf")
    resp.headers["Content-Disposition"] = f'attachment; filename="{filename}"'
    return resp


@app.get("/api/owner/reports/profitability.pdf")
@require_roles("admin", "operador")
@require_plan_feature("exportacao")
def report_profitability_pdf():
    p_from, p_to = parse_period()
    rows, tot = _fleet_profitability(get_db(), p_from, p_to)
    note = ("Estimativa de gestão com base nas reservas confirmadas, despesas e manutenções registadas na RideMatch. "
            + ("Nesta fase os pagamentos são feitos diretamente ao Dono e a RideMatch não cobra comissões: a comissão é só uma simulação."
               if not billing_active() else "Inclui as comissões cobradas pela plataforma."))
    log_action(g.current_user["id"], "relatorio_pdf", f"rentabilidade {p_from}..{p_to}")
    return _pdf_response(f"rentabilidade_{p_from}_{p_to}.pdf",
                         reports_pdf.profitability_pdf(_report_owner_name(), p_from, p_to, rows, tot, note, billing_active()))


@app.get("/api/owner/reports/bookings.pdf")
@require_roles("admin", "operador")
@require_plan_feature("exportacao")
def report_bookings_pdf():
    p_from, p_to = parse_period()
    scope, params = fleet_scope()
    rows = get_db().execute(
        f"SELECT b.id, b.start_date, b.end_date, b.status, b.with_driver, b.total_price, b.discount_amount, b.driver_fee_amount, "
        f"b.delivery_fee, b.extras_amount, v.name AS vehicle_name, v.marca, v.plate, u.name AS customer_name FROM bookings b "
        f"JOIN vehicles v ON v.id=b.vehicle_id JOIN users u ON u.id=b.user_id WHERE b.start_date >= ? AND b.start_date <= ? {scope} "
        f"ORDER BY b.start_date", [p_from.isoformat(), p_to.isoformat()] + params).fetchall()
    log_action(g.current_user["id"], "relatorio_pdf", f"reservas {p_from}..{p_to}")
    return _pdf_response(f"reservas_{p_from}_{p_to}.pdf",
                         reports_pdf.bookings_pdf(_report_owner_name(), p_from, p_to, [row_to_dict(r) for r in rows], STATUS_LABEL_PT))


@app.get("/api/owner/reports/profitability.csv")
@require_roles("admin", "operador")
@require_plan_feature("exportacao")
def report_profitability_csv():
    p_from, p_to = parse_period()
    rows, tot = _fleet_profitability(get_db(), p_from, p_to)
    line = lambda name, plate, r: [name, plate, r["available_days"], r["rented_days"], r["blocked_days"],
                                   r["utilization"] if r["utilization"] is not None else "", r["bookings"],
                                   float(r["gross"]), float(r["commission"]), float(r["commission_estimate"]), float(r["net"]), float(r["costs"]),
                                   float(r["result"])]
    return _csv_response(
        f"rentabilidade_{p_from}_{p_to}.csv",
        ["Veículo", "Matrícula", "Dias disponíveis", "Dias alugados", "Dias bloqueados", "Utilização (%)",
         "Reservas", "Receita bruta (MT)", "Comissão cobrada (MT)", "Comissão estimada, não cobrada (MT)",
         "Líquido do Dono (MT)", "Despesas (MT)",
         "Resultado estimado (MT)"],
        [line(f"{r['marca'] or ''} {r['name']}".strip(), r["plate"], r) for r in rows] + [line("TOTAL", "", tot)])


# ---------------------------------------------------------------------------
# RideMatch Trust — documentos do veículo, selos de confiança, reputação com dados reais,
# respostas e contestações, avaliação do cliente e contrato digital.
# Regras: nada de pontuações inventadas — cada número vem de reservas, avaliações e
# verificações reais; abaixo de REPUTATION_MIN_SAMPLE casos não se mostra percentagem.
# ---------------------------------------------------------------------------
VEHICLE_DOCUMENT_TYPES = {"livrete": "Livrete / título de registo de propriedade", "seguro": "Seguro do veículo",
                          "inspecao_periodica": "Inspeção periódica obrigatória"}
VEHICLE_DOCS_WITH_EXPIRY = ("seguro", "inspecao_periodica")
VERIFICATION_LABELS = {"pending": "Não verificado", "under_review": "Em análise", "verified": "Verificado",
                       "rejected": "Rejeitado", "suspended": "Suspenso", "expired": "Documentação expirada"}
REPUTATION_MIN_SAMPLE = int(os.environ.get("REPUTATION_MIN_SAMPLE", "3"))
DOC_EXPIRY_WARNING_DAYS = 30
ACCESSORIES = {"pneu_sobressalente": "Pneu sobressalente", "macaco": "Macaco e chave de rodas",
               "triangulo": "Triângulo de sinalização", "colete": "Colete refletor", "extintor": "Extintor",
               "documentos": "Documentos do veículo", "chave_extra": "Chave suplente", "radio": "Rádio / ecrã"}
APPEAL_KINDS = {"verificacao": "Decisão de verificação da conta", "documento": "Documento rejeitado",
                "avaliacao": "Avaliação recebida pelo veículo", "avaliacao_cliente": "Avaliação recebida como cliente",
                "caucao": "Caução retida"}
CONTRACT_LEGAL_NOTE = ("Modelo de referência gerado com os dados reais da reserva. A sua validade jurídica está "
                       "sujeita à legislação moçambicana aplicável; recomenda-se a revisão por um jurista.")
CONTRACT_FIELDS = ("contrato_numero", "data_contrato", "cliente_nome", "cliente_telefone", "cliente_email",
                   "condutor_carta", "dono_nome", "dono_tipo", "veiculo", "matricula", "categoria", "local_levantamento",
                   "local_devolucao", "data_inicio", "data_fim", "dias", "preco_dia", "valor_aluguer", "motorista",
                   "valor_motorista", "desconto", "taxa_entrega", "caucao", "total", "limite_km", "politica_combustivel",
                   "valor_extras", "condicoes_frota")
DEFAULT_CONTRACT_TITLE = "Contrato de aluguer de veículo"
DEFAULT_CONTRACT_BODY = """CONTRATO DE ALUGUER DE VEÍCULO N.º {{contrato_numero}}
Celebrado através da plataforma RideMatch em {{data_contrato}}.

1. PARTES
Locador: {{dono_nome}} ({{dono_tipo}}), proprietário do veículo identificado abaixo.
Locatário: {{cliente_nome}}, telefone {{cliente_telefone}}, email {{cliente_email}}.
Condutor: {{condutor_carta}}.

2. VEÍCULO
{{veiculo}} ({{categoria}}), matrícula {{matricula}}.

3. PERÍODO E LOCAIS
De {{data_inicio}} a {{data_fim}} ({{dias}} dias).
Levantamento: {{local_levantamento}}. Devolução: {{local_devolucao}}.

4. VALORES
Aluguer: MT {{preco_dia}} por dia, total MT {{valor_aluguer}}.
Motorista: {{motorista}} (MT {{valor_motorista}}).
Desconto: MT {{desconto}}. Entrega ao domicílio: MT {{taxa_entrega}}.
Caução reembolsável: MT {{caucao}}.
Total a pagar: MT {{total}}.
Limite de quilometragem: {{limite_km}}. Combustível: {{politica_combustivel}}.

5. ENTREGA E DEVOLUÇÃO
Na entrega e na devolução é feita uma inspeção registada na plataforma (quilometragem, combustível,
acessórios, danos e fotografias). O Locatário pode confirmar ou contestar cada inspeção na plataforma.

6. OBRIGAÇÕES DO LOCATÁRIO
Usar o veículo com cuidado e segundo o Código da Estrada; não o subalugar; devolvê-lo no local, data e
estado acordados; comunicar de imediato qualquer acidente, avaria, roubo ou multa.

7. OBRIGAÇÕES DO LOCADOR
Entregar o veículo em bom estado de funcionamento, com os documentos obrigatórios em dia e o seguro válido.

8. CAUÇÃO, DANOS E MULTAS
A caução é devolvida no fim do aluguer, salvo danos, falta de combustível ou multas do período do aluguer,
devidamente registados e justificados. O Locatário pode contestar a retenção na plataforma.

9. CANCELAMENTO
Aplicam-se as regras de cancelamento e reembolso da plataforma RideMatch em vigor na data da reserva.

10. LEI APLICÁVEL
Este contrato rege-se pela lei da República de Moçambique."""


def today_iso():
    return datetime.date.today().isoformat()


def document_state(doc):
    """Estado mostrado de um documento: o guardado, ou 'expired' quando a validade já passou."""
    if doc["status"] == "verified" and doc["expires_at"] and doc["expires_at"] < today_iso():
        return "expired"
    return doc["status"]


def _doc_out(d):
    out = {k: d[k] for k in ("id", "document_type", "document_number", "status", "expires_at", "rejection_reason",
                             "created_at", "verified_at") if k in d.keys()}
    out["state"] = document_state(d)
    out["state_label"] = VERIFICATION_LABELS.get(out["state"], out["state"])
    out["type_label"] = VEHICLE_DOCUMENT_TYPES.get(d["document_type"]) or DOCUMENT_TYPE_LABELS.get(d["document_type"], d["document_type"])
    return out


def _v_expiry(value, required):
    value = (value or "").strip()
    if not value:
        if required:
            raise ValidationError("Indique a data de validade do documento.", "expires_at")
        return None
    try:
        dt = datetime.date.fromisoformat(value)
    except ValueError:
        raise ValidationError("Data de validade inválida.", "expires_at")
    if dt < datetime.date.today():
        raise ValidationError("Este documento já está fora da validade — envie o documento renovado.", "expires_at")
    if dt > datetime.date.today() + datetime.timedelta(days=366 * 15):
        raise ValidationError("Data de validade improvável — confirme a data.", "expires_at")
    return dt.isoformat()


def _read_document_upload():
    if "file" not in request.files:
        raise ValidationError("Selecione a foto ou o PDF do documento.", "file")
    content = request.files["file"].read()
    ext = image_kind(content) or ("pdf" if content[:5] == b"%PDF-" else None)
    if not ext:
        raise ValidationError("Ficheiro inválido. Envie uma foto (JPG, PNG, WEBP) ou PDF do documento.", "file")
    if len(content) < 10 * 1024:
        raise ValidationError("O ficheiro é demasiado pequeno — envie uma foto legível do documento.", "file")
    stored_name = f"{uuid.uuid4().hex}.{ext}"
    store_file(os.path.join(DOCUMENTS_FOLDER, stored_name), content)
    return stored_name


def vehicle_trust(db, vehicle):
    """Selos públicos de um veículo — só booleanos e datas, nunca documentos ou números."""
    docs = db.execute("SELECT document_type, status, expires_at FROM documents WHERE vehicle_id=? AND status='verified'",
                      (vehicle["id"],)).fetchall()
    valid = {d["document_type"] for d in docs if document_state(d) == "verified"}
    expired = sorted({d["document_type"] for d in docs if document_state(d) == "expired"} - valid)
    owner = db.execute("SELECT owner_type FROM users WHERE id=?", (vehicle["owner_id"],)).fetchone()
    idv = db.execute("SELECT identity_verified_at FROM users WHERE id=?", (vehicle["owner_id"],)).fetchone() if vehicle["owner_id"] else None
    return {"owner_verified": bool(idv and idv["identity_verified_at"]) and owner_is_verified(db, vehicle["owner_id"]),
            "owner_type": owner["owner_type"] if owner else None,
            "plate_confirmed": "livrete" in valid, "insurance_valid": "seguro" in valid,
            "inspection_valid": "inspecao_periodica" in valid,
            "documents_verified": {"livrete", "seguro"} <= valid,
            "expired_documents": [VEHICLE_DOCUMENT_TYPES[t] for t in expired]}


def _rate(part, whole):
    return round(100.0 * part / whole, 0) if whole >= REPUTATION_MIN_SAMPLE else None


def _parse_ts(value):
    try:
        return datetime.datetime.fromisoformat(str(value)[:19].replace("T", " "))
    except (TypeError, ValueError):
        return None


def owner_reputation(db, owner_id):
    """Reputação de um Dono a partir das reservas e avaliações reais da sua frota."""
    rows = db.execute(
        """SELECT b.status, b.start_date, b.trip_started_at, b.created_at, b.owner_decision, b.owner_decided_at,
                  b.cancelled_by, b.cancelled_from
           FROM bookings b JOIN vehicles v ON v.id=b.vehicle_id WHERE v.owner_id=?""", (owner_id,)).fetchall()
    completed = sum(1 for r in rows if r["status"] == "concluida")
    owner_cancel = sum(1 for r in rows if r["cancelled_by"] == "dono" and r["cancelled_from"] in ("confirmada", "em_curso"))
    committed = sum(1 for r in rows if r["status"] in ("confirmada", "em_curso", "concluida")) + owner_cancel
    decided = [r for r in rows if r["owner_decision"] in ("aceite", "recusado")]
    accepted = sum(1 for r in decided if r["owner_decision"] == "aceite")
    hours = sorted(h for h in ((_parse_ts(r["owner_decided_at"]) - _parse_ts(r["created_at"])).total_seconds() / 3600
                               for r in decided if _parse_ts(r["owner_decided_at"]) and _parse_ts(r["created_at"])) if h >= 0)
    handovers = [r for r in rows if r["trip_started_at"]]
    on_time = sum(1 for r in handovers if str(r["trip_started_at"])[:10] <= r["start_date"])
    rating = db.execute("""SELECT ROUND(AVG(r.rating),1) a, COUNT(*) c FROM reviews r JOIN vehicles v ON v.id=r.vehicle_id
                           WHERE v.owner_id=? AND r.status='publicada'""", (owner_id,)).fetchone()
    since = db.execute("SELECT created_at FROM users WHERE id=?", (owner_id,)).fetchone()
    return {"completed_bookings": completed,
            "owner_cancellations": owner_cancel,
            "owner_cancellation_rate": _rate(owner_cancel, committed),
            "requests_decided": len(decided), "request_acceptance_rate": _rate(accepted, len(decided)),
            "median_response_hours": round(hours[len(hours) // 2], 1) if len(hours) >= REPUTATION_MIN_SAMPLE else None,
            "handovers": len(handovers), "on_time_handover_rate": _rate(on_time, len(handovers)),
            "rating": float(rating["a"]) if rating and rating["a"] is not None else None,
            "rating_count": rating["c"] if rating else 0,
            "member_since": str(since["created_at"])[:7] if since else None,
            "is_new": completed < REPUTATION_MIN_SAMPLE, "min_sample": REPUTATION_MIN_SAMPLE}


def customer_reputation(db, customer_id):
    rows = db.execute("SELECT status, end_date, trip_ended_at, deposit_status, cancelled_by, cancelled_from FROM bookings "
                      "WHERE user_id=?", (customer_id,)).fetchall()
    completed = [r for r in rows if r["status"] == "concluida"]
    returns = [r for r in completed if r["trip_ended_at"]]
    on_time = sum(1 for r in returns if str(r["trip_ended_at"])[:10] <= r["end_date"])
    late_cancel = sum(1 for r in rows if r["cancelled_by"] == "cliente" and r["cancelled_from"] in ("confirmada",))
    rating = db.execute("SELECT ROUND(AVG(rating),1) a, COUNT(*) c FROM customer_reviews WHERE customer_id=? "
                        "AND status='publicada'", (customer_id,)).fetchone()
    since = db.execute("SELECT created_at FROM users WHERE id=?", (customer_id,)).fetchone()
    return {"completed_bookings": len(completed),
            "on_time_return_rate": _rate(on_time, len(returns)), "returns": len(returns),
            "cancellations_after_payment": late_cancel,
            "deposits_retained": sum(1 for r in completed if r["deposit_status"] == "retida"),
            "rating": float(rating["a"]) if rating and rating["a"] is not None else None,
            "rating_count": rating["c"] if rating else 0,
            "member_since": str(since["created_at"])[:7] if since else None,
            "is_new": len(completed) < REPUTATION_MIN_SAMPLE, "min_sample": REPUTATION_MIN_SAMPLE}


def public_author(name):
    """Nas avaliações públicas mostra-se só o primeiro nome e a inicial do apelido."""
    parts = (name or "").split()
    if not parts:
        return "Cliente"
    return parts[0] + (f" {parts[-1][0]}." if len(parts) > 1 else "")


def public_reviews(db, vid, limit=20):
    rows = db.execute(
        """SELECT r.id, r.rating, r.comment, r.created_at, r.owner_reply, r.owner_replied_at, u.name FROM reviews r
           JOIN users u ON u.id=r.user_id WHERE r.vehicle_id=? AND r.status='publicada' ORDER BY r.id DESC LIMIT ?""",
        (vid, limit)).fetchall()
    return [{"id": r["id"], "rating": r["rating"], "comment": r["comment"], "created_at": r["created_at"],
             "customer_name": public_author(r["name"]), "owner_reply": r["owner_reply"],
             "owner_replied_at": r["owner_replied_at"], "verified_booking": True} for r in rows]


_last_doc_expiry_check = 0.0


def check_document_expiry(db, force=False):
    """Avisa os Donos 30 dias antes e no dia em que um documento verificado expira (no máximo 1x/hora)."""
    global _last_doc_expiry_check
    if not force and time.time() - _last_doc_expiry_check < 3600:
        return
    _last_doc_expiry_check = time.time()
    today = datetime.date.today()
    soon = (today + datetime.timedelta(days=DOC_EXPIRY_WARNING_DAYS)).isoformat()
    rows = db.execute(
        """SELECT d.id, d.owner_id, d.document_type, d.expires_at, d.expiry_notified, v.name AS vehicle_name, v.plate
           FROM documents d LEFT JOIN vehicles v ON v.id=d.vehicle_id
           WHERE d.status='verified' AND d.expires_at IS NOT NULL AND d.expires_at <= ?
             AND COALESCE(d.expiry_notified,'') != 'expired'""", (soon,)).fetchall()
    for d in rows:
        expired = d["expires_at"] < today.isoformat()
        stage = "expired" if expired else "30d"
        if d["expiry_notified"] == stage:
            continue
        label = VEHICLE_DOCUMENT_TYPES.get(d["document_type"]) or DOCUMENT_TYPE_LABELS.get(d["document_type"], "Documento")
        what = f"{label} de {d['vehicle_name']} ({d['plate']})" if d["plate"] else label
        if expired:
            notify_team(d["owner_id"], "Documento expirado",
                        f"{what} expirou em {d['expires_at']}. O selo deixou de aparecer no anúncio — envie o documento renovado.",
                        "alerta", roles=("admin_empresa", "gestor_frota"))
        else:
            notify_team(d["owner_id"], "Documento a expirar",
                        f"{what} expira em {d['expires_at']}. Envie o documento renovado para manter o selo de verificação.",
                        "alerta", roles=("admin_empresa", "gestor_frota"))
        db.execute("UPDATE documents SET expiry_notified=? WHERE id=?", (stage, d["id"]))
    if rows:
        db.commit()


def _vehicle_for_manager(db, vid):
    v = db.execute("SELECT * FROM vehicles WHERE id=?", (vid,)).fetchone()
    if not v:
        return None, (jsonify({"error": "Veículo não encontrado."}), 404)
    if not owns_vehicle(v, g.current_user):
        return None, (jsonify({"error": "Este veículo não é da sua frota."}), 403)
    return v, None


@app.post("/api/vehicles/<int:vid>/documents")
@require_roles("admin", "operador")
def upload_vehicle_document(vid):
    """Livrete, seguro e inspeção periódica: ficam privados (só a frota e o Admin) e são
    verificados por uma pessoa da RideMatch. Publicamente só aparece o selo."""
    db = get_db()
    v, err = _vehicle_for_manager(db, vid)
    if err:
        return err
    doc_type = request.form.get("document_type")
    if doc_type not in VEHICLE_DOCUMENT_TYPES:
        raise ValidationError("Escolha o tipo de documento.", "document_type")
    expires_at = _v_expiry(request.form.get("expires_at"), doc_type in VEHICLE_DOCS_WITH_EXPIRY)
    number = clean_text(request.form.get("document_number"), 40) or None
    stored = _read_document_upload()
    # o documento anterior do mesmo tipo fica no histórico, mas deixa de contar se este for verificado
    cur = db.execute("INSERT INTO documents (owner_id, vehicle_id, document_type, document_number, status, expires_at, "
                     "storage_reference) VALUES (?,?,?,?,?,?,?)",
                     (v["owner_id"], vid, doc_type, number, "pending", expires_at, stored))
    db.commit()
    log_action(g.current_user["id"], "documento_veiculo_enviado", f"veiculo id={vid} tipo={doc_type}")
    notify_role("admin", "Documento para verificar",
                f"{VEHICLE_DOCUMENT_TYPES[doc_type]} de {v['marca'] or ''} {v['name']} ({v['plate']}) aguarda verificação.")
    return jsonify({"id": cur.lastrowid, "status": "pending"}), 201


@app.get("/api/vehicles/<int:vid>/documents")
@require_roles("admin", "operador")
def list_vehicle_documents(vid):
    db = get_db()
    v, err = _vehicle_for_manager(db, vid)
    if err:
        return err
    check_document_expiry(db)
    rows = db.execute("SELECT * FROM documents WHERE vehicle_id=? ORDER BY id DESC", (vid,)).fetchall()
    return jsonify({"documents": [_doc_out(r) for r in rows], "trust": vehicle_trust(db, v),
                    "types": VEHICLE_DOCUMENT_TYPES, "with_expiry": list(VEHICLE_DOCS_WITH_EXPIRY)})


@app.get("/api/vehicles/<int:vid>/documents/<int:did>/file")
@require_roles("admin", "operador")
def get_vehicle_document_file(vid, did):
    db = get_db()
    v, err = _vehicle_for_manager(db, vid)
    if err:
        return err
    doc = db.execute("SELECT * FROM documents WHERE id=? AND vehicle_id=?", (did, vid)).fetchone()
    if not doc or not doc["storage_reference"]:
        return jsonify({"error": "Documento não encontrado."}), 404
    log_action(g.current_user["id"], "documento_acedido", f"documento id={did}")
    if not ensure_local_file(os.path.join(DOCUMENTS_FOLDER, os.path.basename(doc["storage_reference"]))):
        return jsonify({"error": "Ficheiro não encontrado."}), 404
    return send_from_directory(DOCUMENTS_FOLDER, doc["storage_reference"])


@app.get("/api/admin/documents")
@require_roles("admin")
def admin_list_documents():
    """Fila de verificação: documentos de Donos e de veículos (por defeito, os por verificar)."""
    status = request.args.get("status", "pending")
    if status not in ("pending", "under_review", "verified", "rejected", "all"):
        status = "pending"
    db = get_db()
    q = ("SELECT d.*, u.name AS owner_name, u.email AS owner_email, u.owner_type, v.name AS vehicle_name, v.marca, v.plate "
         "FROM documents d JOIN users u ON u.id=d.owner_id LEFT JOIN vehicles v ON v.id=d.vehicle_id")
    params = ()
    if status == "pending":
        q += " WHERE d.status IN ('pending','under_review')"
    elif status != "all":
        q += " WHERE d.status=?"
        params = (status,)
    rows = db.execute(q + " ORDER BY d.id ASC LIMIT 300", params).fetchall()
    out = []
    for r in rows:
        d = _doc_out(r)
        d.update({"owner_id": r["owner_id"], "owner_name": r["owner_name"], "owner_email": r["owner_email"],
                  "owner_type": r["owner_type"], "vehicle_id": r["vehicle_id"],
                  "vehicle": f"{r['marca'] or ''} {r['vehicle_name']}".strip() if r["vehicle_id"] else None,
                  "plate": r["plate"]})
        out.append(d)
    return jsonify(out)


@app.put("/api/admin/documents/<int:did>")
@require_roles("admin")
def admin_review_document(did):
    """O Admin verifica cada documento (nunca é automático) e o motivo da rejeição fica registado."""
    data = request.get_json(force=True, silent=True) or {}
    status = data.get("status")
    reason = clean_text(data.get("reason"), 300) or None
    if status not in ("verified", "rejected", "under_review"):
        raise ValidationError("Escolha verificar ou rejeitar.", "status")
    if status == "rejected" and not reason:
        raise ValidationError("Indique o motivo da rejeição — o Dono vai vê-lo.", "reason")
    db = get_db()
    doc = db.execute("SELECT d.*, v.name AS vehicle_name, v.plate FROM documents d LEFT JOIN vehicles v ON v.id=d.vehicle_id "
                     "WHERE d.id=?", (did,)).fetchone()
    if not doc:
        return jsonify({"error": "Documento não encontrado."}), 404
    if status == "verified" and doc["expires_at"] and doc["expires_at"] < today_iso():
        raise ValidationError("Este documento já expirou — não pode ser verificado.", "status")
    now_str = datetime.datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
    db.execute("UPDATE documents SET status=?, rejection_reason=?, verified_at=?, verified_by=?, expiry_notified=NULL, "
               "updated_at=? WHERE id=?", (status, reason if status == "rejected" else None,
                                           now_str if status == "verified" else None, g.current_user["id"], now_str, did))
    db.execute("INSERT INTO verification_audit_log (owner_id,actor_id,action,previous_status,new_status,reason) "
               "VALUES (?,?,?,?,?,?)", (doc["owner_id"], g.current_user["id"], f"documento_{doc['document_type']}",
                                        doc["status"], status, reason))
    db.commit()
    log_action(g.current_user["id"], "documento_revisto", f"documento id={did} {doc['status']}->{status}")
    label = VEHICLE_DOCUMENT_TYPES.get(doc["document_type"]) or DOCUMENT_TYPE_LABELS.get(doc["document_type"], "Documento")
    what = f"{label} de {doc['vehicle_name']} ({doc['plate']})" if doc["vehicle_id"] else label
    if status == "verified":
        notify(doc["owner_id"], "Documento verificado", f"{what} foi verificado pela equipa RideMatch.", "sucesso")
    elif status == "rejected":
        notify(doc["owner_id"], "Documento rejeitado",
               f"{what} foi rejeitado: {reason}. Envie um documento correto ou conteste a decisão.", "alerta")
    if status == "verified" and not doc["vehicle_id"] and doc["document_type"] in ("bi", "registo_empresa", "nuit_comprovativo"):
        db.execute("UPDATE users SET identity_verified_at=?, identity_verified_by=? WHERE id=? AND identity_verified_at IS NULL "
                   "AND verification_status='verified'", (now_str, g.current_user["id"], doc["owner_id"]))
        db.commit()
    review_owner_vehicles(db, doc["owner_id"])
    return jsonify({"ok": True, "status": status})


@app.get("/api/vehicles/<int:vid>/reviews")
def vehicle_public_reviews(vid):
    db = get_db()
    v = db.execute("SELECT id, approval_status FROM vehicles WHERE id=?", (vid,)).fetchone()
    if not v or v["approval_status"] != "approved":
        return jsonify({"error": "Veículo não encontrado."}), 404
    return jsonify(public_reviews(db, vid, 100))


@app.post("/api/reviews/<int:rid>/reply")
@require_roles("admin", "operador")
def reply_review(rid):
    """O Dono responde publicamente a uma avaliação (uma vez; a avaliação não é alterada)."""
    data = request.get_json(force=True, silent=True) or {}
    reply = clean_text(data.get("reply"), 1000)
    if not reply or len(reply) < 5:
        raise ValidationError("Escreva a resposta (pelo menos 5 caracteres).", "reply")
    db = get_db()
    r = db.execute("SELECT r.*, v.owner_id, v.name AS vehicle_name FROM reviews r JOIN vehicles v ON v.id=r.vehicle_id "
                   "WHERE r.id=?", (rid,)).fetchone()
    if not r:
        return jsonify({"error": "Avaliação não encontrada."}), 404
    if g.current_user["role"] != "admin" and r["owner_id"] != fleet_owner_id():
        return jsonify({"error": "Esta avaliação não é de um veículo seu."}), 403
    if r["owner_reply"]:
        return jsonify({"error": "Esta avaliação já tem resposta."}), 409
    db.execute("UPDATE reviews SET owner_reply=?, owner_replied_at=? WHERE id=?",
               (reply, datetime.datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"), rid))
    db.commit()
    log_action(g.current_user["id"], "avaliacao_respondida", f"avaliacao id={rid}")
    notify(r["user_id"], "Resposta à sua avaliação", f"O Dono de {r['vehicle_name']} respondeu à sua avaliação.")
    return jsonify({"ok": True})


@app.post("/api/bookings/<int:bid>/customer-review")
@require_roles("admin", "operador")
def create_customer_review(bid):
    """O Dono avalia o cliente depois de uma reserva concluída (visível para outros Donos e para o cliente)."""
    data = request.get_json(force=True, silent=True) or {}
    try:
        rating = int(data.get("rating"))
    except (TypeError, ValueError):
        rating = None
    if rating not in (1, 2, 3, 4, 5):
        raise ValidationError("Escolha uma classificação de 1 a 5.", "rating")
    comment = clean_text(data.get("comment"), 600) or None
    if rating <= 2 and (not comment or len(comment) < 10):
        raise ValidationError("Para uma classificação baixa, explique o que aconteceu (pelo menos 10 caracteres).", "comment")
    db = get_db()
    booking, err = _booking_for_viewer(db, bid)
    if err:
        return err
    if booking["status"] != "concluida":
        return jsonify({"error": "Só pode avaliar o cliente depois de a reserva estar concluída."}), 409
    if db.execute("SELECT 1 FROM customer_reviews WHERE booking_id=?", (bid,)).fetchone():
        return jsonify({"error": "Já avaliou o cliente desta reserva."}), 409
    db.execute("INSERT INTO customer_reviews (booking_id, owner_id, customer_id, rating, comment, created_by) "
               "VALUES (?,?,?,?,?,?)", (bid, booking["vehicle_owner_id"], booking["user_id"], rating, comment,
                                        g.current_user["id"]))
    db.commit()
    log_action(g.current_user["id"], "cliente_avaliado", f"reserva id={bid} nota={rating}")
    notify(booking["user_id"], "Foi avaliado pelo Dono",
           f"O Dono avaliou a reserva #{bid} com {rating}★. Pode ver e, se discordar, contestar em Perfil.")
    return jsonify({"ok": True}), 201


@app.get("/api/customers/<int:cid>/reputation")
@require_roles("admin", "operador")
def get_customer_reputation(cid):
    """Histórico real de um cliente — só para Donos com quem ele tem (ou teve) uma reserva."""
    db = get_db()
    if g.current_user["role"] != "admin":
        link = db.execute("SELECT 1 FROM bookings b JOIN vehicles v ON v.id=b.vehicle_id WHERE b.user_id=? AND v.owner_id=? "
                          "LIMIT 1", (cid, fleet_owner_id())).fetchone()
        if not link:
            return jsonify({"error": "Só pode ver o histórico de clientes que reservaram na sua frota."}), 403
    u = db.execute("SELECT name FROM users WHERE id=? AND role='cliente'", (cid,)).fetchone()
    if not u:
        return jsonify({"error": "Cliente não encontrado."}), 404
    rep = customer_reputation(db, cid)
    rep["name"] = u["name"]
    rep["reviews"] = [row_to_dict(r) for r in db.execute(
        "SELECT rating, comment, created_at FROM customer_reviews WHERE customer_id=? AND status='publicada' "
        "ORDER BY id DESC LIMIT 10", (cid,)).fetchall()]
    return jsonify(rep)


@app.get("/api/me/reputation")
@require_roles("cliente")
def my_reputation():
    """O cliente vê exatamente o mesmo histórico que os Donos veem sobre ele."""
    db = get_db()
    rep = customer_reputation(db, g.current_user["id"])
    rep["reviews"] = [row_to_dict(r) for r in db.execute(
        "SELECT id, booking_id, rating, comment, created_at FROM customer_reviews WHERE customer_id=? AND status='publicada' "
        "ORDER BY id DESC", (g.current_user["id"],)).fetchall()]
    return jsonify(rep)


def _appeal_target_ok(db, kind, target_id, user):
    """Confirma que quem contesta é a parte afetada pela decisão. Devolve (owner_id_afetado, erro)."""
    role = user["role"]
    if kind == "verificacao":
        if role != "operador" or team_context(user)["role"] != "dono" or target_id != user["id"]:
            return None, "Só o Dono pode contestar a verificação da sua conta."
        if user["verification_status"] not in ("rejected", "suspended"):
            return None, "Só pode contestar uma conta rejeitada ou suspensa."
        return user["id"], None
    if kind == "documento":
        if role != "operador" or not (has_perm("vehicles.manage") or has_perm("company_profile")):
            return None, "Sem permissão para contestar documentos."
        d = db.execute("SELECT owner_id, status FROM documents WHERE id=?", (target_id,)).fetchone()
        if not d or d["owner_id"] != fleet_owner_id(user):
            return None, "Documento não encontrado."
        if d["status"] != "rejected":
            return None, "Só pode contestar documentos rejeitados."
        return d["owner_id"], None
    if kind == "avaliacao":
        if role != "operador" or not has_perm("reviews"):
            return None, "Sem permissão para contestar avaliações."
        r = db.execute("SELECT v.owner_id, r.status FROM reviews r JOIN vehicles v ON v.id=r.vehicle_id WHERE r.id=?",
                       (target_id,)).fetchone()
        if not r or r["owner_id"] != fleet_owner_id(user) or r["status"] != "publicada":
            return None, "Avaliação não encontrada."
        return r["owner_id"], None
    if kind == "avaliacao_cliente":
        r = db.execute("SELECT customer_id, owner_id, status FROM customer_reviews WHERE id=?", (target_id,)).fetchone()
        if role != "cliente" or not r or r["customer_id"] != user["id"] or r["status"] != "publicada":
            return None, "Avaliação não encontrada."
        return r["owner_id"], None
    if kind == "caucao":
        b = db.execute("SELECT b.user_id, b.deposit_status, v.owner_id FROM bookings b JOIN vehicles v ON v.id=b.vehicle_id "
                       "WHERE b.id=?", (target_id,)).fetchone()
        if role != "cliente" or not b or b["user_id"] != user["id"]:
            return None, "Reserva não encontrada."
        if b["deposit_status"] != "retida":
            return None, "Só pode contestar uma caução retida."
        return b["owner_id"], None
    return None, "Tipo de contestação inválido."


@app.post("/api/appeals")
@require_roles("cliente", "operador")
def create_appeal():
    """Contestação de uma decisão (verificação, documento, avaliação ou caução): é sempre
    decidida por uma pessoa da equipa RideMatch, com resposta registada."""
    data = request.get_json(force=True, silent=True) or {}
    kind = data.get("kind")
    if kind not in APPEAL_KINDS:
        raise ValidationError("Tipo de contestação inválido.", "kind")
    try:
        target_id = int(data.get("target_id"))
    except (TypeError, ValueError):
        raise ValidationError("Indique o que está a contestar.", "target_id")
    reason = clean_text(data.get("reason"), 1500)
    if not reason or len(reason) < 20:
        raise ValidationError("Explique o motivo da contestação (pelo menos 20 caracteres).", "reason")
    db = get_db()
    _owner, error = _appeal_target_ok(db, kind, target_id, g.current_user)
    if error:
        return jsonify({"error": error}), 403
    if db.execute("SELECT 1 FROM appeals WHERE kind=? AND target_id=? AND status='aberta'", (kind, target_id)).fetchone():
        return jsonify({"error": "Já existe uma contestação em análise sobre isto."}), 409
    cur = db.execute("INSERT INTO appeals (user_id, kind, target_id, reason) VALUES (?,?,?,?)",
                     (g.current_user["id"], kind, target_id, reason))
    db.commit()
    log_action(g.current_user["id"], "contestacao_criada", f"{kind} id={target_id}")
    notify_role("admin", "Nova contestação", f"{g.current_user['name']} contestou: {APPEAL_KINDS[kind]}.", "alerta")
    return jsonify({"id": cur.lastrowid, "status": "aberta"}), 201


@app.get("/api/appeals")
@require_roles("cliente", "operador", "admin")
def list_appeals():
    db = get_db()
    if g.current_user["role"] == "admin":
        rows = db.execute("SELECT a.*, u.name AS user_name, u.email AS user_email, u.role AS user_role FROM appeals a "
                          "JOIN users u ON u.id=a.user_id ORDER BY CASE WHEN a.status='aberta' THEN 0 ELSE 1 END, a.id DESC "
                          "LIMIT 300").fetchall()
    else:
        rows = db.execute("SELECT * FROM appeals WHERE user_id=? ORDER BY id DESC", (g.current_user["id"],)).fetchall()
    out = []
    for r in rows:
        d = row_to_dict(r)
        d["kind_label"] = APPEAL_KINDS.get(r["kind"], r["kind"])
        if g.current_user["role"] == "admin":
            d["context"] = _appeal_context(db, r["kind"], r["target_id"])
        out.append(d)
    return jsonify(out)


def _appeal_context(db, kind, target_id):
    """Resumo do que está a ser contestado, para o Admin decidir sem procurar noutro sítio."""
    if kind == "verificacao":
        u = db.execute("SELECT name, verification_status FROM users WHERE id=?", (target_id,)).fetchone()
        last = db.execute("SELECT reason FROM verification_audit_log WHERE owner_id=? ORDER BY id DESC LIMIT 1",
                          (target_id,)).fetchone()
        return u and f"Conta de {u['name']} — estado {VERIFICATION_LABELS.get(u['verification_status'])}" + \
            (f". Motivo registado: {last['reason']}" if last and last["reason"] else "")
    if kind == "documento":
        d = db.execute("SELECT document_type, rejection_reason FROM documents WHERE id=?", (target_id,)).fetchone()
        return d and f"{VEHICLE_DOCUMENT_TYPES.get(d['document_type']) or DOCUMENT_TYPE_LABELS.get(d['document_type'])} " \
                     f"(documento #{target_id}) rejeitado: {d['rejection_reason'] or '—'}"
    if kind == "avaliacao":
        r = db.execute("SELECT rating, comment, booking_id FROM reviews WHERE id=?", (target_id,)).fetchone()
        return r and f"{r['rating']}★ na reserva #{r['booking_id']}: {r['comment'] or '(sem comentário)'}"
    if kind == "avaliacao_cliente":
        r = db.execute("SELECT rating, comment, booking_id FROM customer_reviews WHERE id=?", (target_id,)).fetchone()
        return r and f"{r['rating']}★ dada pelo Dono na reserva #{r['booking_id']}: {r['comment'] or '(sem comentário)'}"
    if kind == "caucao":
        b = db.execute("SELECT deposit_amount, deposit_notes FROM bookings WHERE id=?", (target_id,)).fetchone()
        return b and f"Reserva #{target_id}: caução de MT {b['deposit_amount']:,.2f} retida — motivo: {b['deposit_notes'] or '—'}"
    return None


@app.put("/api/admin/appeals/<int:aid>")
@require_roles("admin")
def resolve_appeal(aid):
    data = request.get_json(force=True, silent=True) or {}
    status = data.get("status")
    response = clean_text(data.get("response"), 1000)
    if status not in ("aceite", "recusada"):
        raise ValidationError("Escolha aceitar ou recusar a contestação.", "status")
    if not response or len(response) < 10:
        raise ValidationError("Escreva a resposta à contestação (pelo menos 10 caracteres).", "response")
    db = get_db()
    a = db.execute("SELECT * FROM appeals WHERE id=?", (aid,)).fetchone()
    if not a:
        return jsonify({"error": "Contestação não encontrada."}), 404
    if a["status"] != "aberta":
        return jsonify({"error": "Esta contestação já foi decidida."}), 409
    now_str = datetime.datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
    kind, tid = a["kind"], a["target_id"]
    if status == "aceite":
        if kind == "verificacao":
            prev = db.execute("SELECT verification_status FROM users WHERE id=?", (tid,)).fetchone()
            db.execute("UPDATE users SET verification_status='under_review' WHERE id=?", (tid,))
            db.execute("UPDATE companies SET verification_status='under_review' WHERE owner_id=?", (tid,))
            db.execute("INSERT INTO verification_audit_log (owner_id,actor_id,action,previous_status,new_status,reason) "
                       "VALUES (?,?,?,?,?,?)", (tid, g.current_user["id"], "contestacao_aceite",
                                                prev["verification_status"] if prev else None, "under_review", response))
        elif kind == "documento":
            db.execute("UPDATE documents SET status='under_review', rejection_reason=NULL, updated_at=? WHERE id=?",
                       (now_str, tid))
        elif kind == "avaliacao":
            db.execute("UPDATE reviews SET status='removida' WHERE id=?", (tid,))
        elif kind == "avaliacao_cliente":
            db.execute("UPDATE customer_reviews SET status='removida' WHERE id=?", (tid,))
        elif kind == "caucao":
            b = db.execute("SELECT deposit_notes, deposit_amount FROM bookings WHERE id=?", (tid,)).fetchone()
            db.execute("UPDATE bookings SET deposit_status='devolvida', deposit_notes=? WHERE id=?",
                       (f"{b['deposit_notes'] or ''} | Contestação aceite pela RideMatch: {response}".strip(" |"), tid))
            notify_role("admin", "Devolução de caução a processar",
                        f"Contestação aceite: devolva a caução da reserva #{tid} (MT {b['deposit_amount']:,.2f}).", "alerta")
    db.execute("UPDATE appeals SET status=?, response=?, resolved_by=?, resolved_at=? WHERE id=?",
               (status, response, g.current_user["id"], now_str, aid))
    db.commit()
    log_action(g.current_user["id"], "contestacao_decidida", f"id={aid} {kind} -> {status}")
    notify(a["user_id"], "Contestação " + ("aceite" if status == "aceite" else "recusada"),
           f"{APPEAL_KINDS[kind]}: {response}", "sucesso" if status == "aceite" else "alerta")
    if kind in ("avaliacao_cliente", "caucao") and status == "aceite":
        owner = _appeal_target_owner(db, kind, tid)
        if owner:
            notify_team(owner, "Contestação de cliente aceite", f"{APPEAL_KINDS[kind]} (#{tid}): {response}", "alerta")
    return jsonify({"ok": True, "status": status})


def _appeal_target_owner(db, kind, tid):
    if kind == "avaliacao_cliente":
        r = db.execute("SELECT owner_id FROM customer_reviews WHERE id=?", (tid,)).fetchone()
    else:
        r = db.execute("SELECT v.owner_id FROM bookings b JOIN vehicles v ON v.id=b.vehicle_id WHERE b.id=?", (tid,)).fetchone()
    return r["owner_id"] if r else None


# ---------- contrato digital ----------
def current_contract_template(db, version=None):
    if version:
        row = db.execute("SELECT * FROM contract_templates WHERE version=?", (version,)).fetchone()
        if row:
            return row
    return db.execute("SELECT * FROM contract_templates ORDER BY version DESC LIMIT 1").fetchone()


def ensure_contract_template(db):
    if not db.execute("SELECT 1 FROM contract_templates LIMIT 1").fetchone():
        db.execute("INSERT INTO contract_templates (version, title, body) VALUES (?,?,?)",
                   (1, DEFAULT_CONTRACT_TITLE, DEFAULT_CONTRACT_BODY))
        db.commit()


def _fmt_mt(value):
    return f"{float(value or 0):,.2f}".replace(",", " ").replace(".", ",")


def _hide_contact(b):
    """O Dono só vê o contacto do cliente depois de confirmar um pedido que veio da RideMatch (evita levar o
    negócio para fora da plataforma antes de o confirmar)."""
    u = g.get("current_user")
    return bool(u is not None and u["role"] == "operador" and b["status"] == "pendente"
                and (b["source"] or "online") == "online")


def contract_fields(db, booking_id):
    b = db.execute(
        """SELECT b.*, v.name AS vname, v.marca, v.year, v.plate, v.category, v.price_per_day, v.km_limit, v.fuel_policy,
                  v.owner_id, c.name AS cname, c.phone AS cphone, c.email AS cemail,
                  o.name AS oname, o.owner_type
           FROM bookings b JOIN vehicles v ON v.id=b.vehicle_id JOIN users c ON c.id=b.user_id
           JOIN users o ON o.id=v.owner_id WHERE b.id=?""", (booking_id,)).fetchone()
    start, end = datetime.date.fromisoformat(b["start_date"]), datetime.date.fromisoformat(b["end_date"])
    days = max(1, (end - start).days)
    total = b["total_price"] - b["discount_amount"] + b["delivery_fee"] + (b["driver_fee_amount"] or 0) + b["deposit_amount"] \
        + float(b["extras_amount"] or 0)
    signed = b["contract_accepted_at"] or b["created_at"]
    bx = db.execute("SELECT * FROM booking_extras WHERE booking_id=? ORDER BY kind, id", (booking_id,)).fetchall()
    pol = db.execute("SELECT * FROM rental_policies WHERE owner_id=?", (b["owner_id"],)).fetchone()
    cond = []
    if b["season_note"]:
        cond.append(f"Preço por época: {b['season_note']}.")
    for x in bx:
        cond.append(f"{'Seguro' if x['kind'] == 'seguro' else 'Extra'}: {x['name']} — MT {_fmt_mt(x['amount'])}"
                    + (f" (franquia MT {_fmt_mt(x['excess_amount'])})" if x["excess_amount"] is not None else "") + ".")
    cond += tariffs.policy_text(row_to_dict(pol) if pol else None)
    return {
        "contrato_numero": f"RM-{b['id']:06d}", "data_contrato": str(signed)[:10],
        "cliente_nome": b["cname"], "cliente_telefone": "(visível depois de confirmar o pedido)" if _hide_contact(b) else (b["cphone"] or "—"),
        "cliente_email": "(visível depois de confirmar o pedido)" if _hide_contact(b) else b["cemail"],
        "condutor_carta": "motorista fornecido pelo Locador" if b["with_driver"]
        else f"o Locatário ou condutor com carta n.º {b['driver_license_number'] or '—'}",
        "dono_nome": company_display_name(b["owner_id"]) or b["oname"],
        "dono_tipo": "empresa" if b["owner_type"] == "company" else "particular",
        "veiculo": f"{b['marca'] or ''} {b['vname']} {b['year'] or ''}".strip(), "matricula": b["plate"],
        "categoria": CAT_LABEL_PT.get(b["category"], b["category"]),
        "local_levantamento": b["pickup_location"] or "—",
        "local_devolucao": b["dropoff_location"] or b["pickup_location"] or "—",
        "data_inicio": b["start_date"], "data_fim": b["end_date"], "dias": str(days),
        "preco_dia": _fmt_mt(b["price_per_day"]), "valor_aluguer": _fmt_mt(b["total_price"]),
        "motorista": "incluído" if b["with_driver"] else "não incluído",
        "valor_motorista": _fmt_mt(b["driver_fee_amount"]), "desconto": _fmt_mt(b["discount_amount"]),
        "taxa_entrega": _fmt_mt(b["delivery_fee"]), "caucao": _fmt_mt(b["deposit_amount"]), "total": _fmt_mt(total),
        "limite_km": f"{b['km_limit']} km por dia" if b["km_limit"] else "sem limite",
        "politica_combustivel": b["fuel_policy"] or "devolver com o mesmo nível da entrega",
        "valor_extras": _fmt_mt(b["extras_amount"]),
        "condicoes_frota": ("CONDIÇÕES DA FROTA (extras, seguro e cancelamento)\n" + "\n".join("- " + c for c in cond)) if cond else "",
    }, b


def render_contract(body, fields):
    out = body
    for k, v in fields.items():
        out = out.replace("{{" + k + "}}", str(v))
    # modelos antigos não têm o campo: as condições da frota (Fase F) entram sempre no fim
    if fields.get("condicoes_frota") and "{{condicoes_frota}}" not in body:
        out = out.rstrip() + "\n\n" + fields["condicoes_frota"]
    return out


def operation_summary(db, booking_id):
    """Resumo digital da operação: compara a inspeção de entrega com a de devolução."""
    insp = {r["type"]: r for r in db.execute("SELECT * FROM inspections WHERE booking_id=? ORDER BY id ASC",
                                              (booking_id,)).fetchall()}
    ent, dev = insp.get("entrega"), insp.get("devolucao")

    def acc(r):
        try:
            return set(json.loads(r["accessories"] or "[]")) if r else set()
        except ValueError:
            return set()
    summary = {"delivery": None, "return": None}
    for key, r in (("delivery", ent), ("return", dev)):
        if r:
            summary[key] = {"date": r["created_at"], "odometer": r["odometer"], "fuel": FUEL_LEVELS.get(r["fuel_level"]),
                            "accessories": [ACCESSORIES[a] for a in sorted(acc(r)) if a in ACCESSORIES],
                            "damages": r["damages"], "notes": r["notes"],
                            "customer_response": r["customer_response"], "customer_note": r["customer_note"]}
    if ent and dev:
        summary["km_driven"] = (dev["odometer"] - ent["odometer"]) if ent["odometer"] is not None and dev["odometer"] is not None else None
        summary["missing_accessories"] = [ACCESSORIES[a] for a in sorted(acc(ent) - acc(dev)) if a in ACCESSORIES]
        levels = list(FUEL_LEVELS)
        if ent["fuel_level"] in levels and dev["fuel_level"] in levels:
            summary["fuel_change"] = levels.index(dev["fuel_level"]) - levels.index(ent["fuel_level"])
    return summary


CUSTOMER_RESPONSE_LABELS = {"confirmada": "Confirmada pelo cliente", "contestada": "Contestada pelo cliente"}


def _inspection_photo_path(url):
    """/uploads/inspections/<ficheiro> → caminho no disco (só ficheiros dessa pasta)."""
    name = os.path.basename(str(url or ""))
    path = os.path.join(UPLOAD_FOLDER, name)
    return path if name and ensure_local_file(path) else None


@app.get("/api/bookings/<int:bid>/document.pdf")
@require_roles("cliente", "admin", "operador")
def booking_document_pdf(bid):
    """Documento da reserva em PDF: contrato aceite + inspeções (com fotos) + comparação entrega/devolução.
    O PDF não dá validade jurídica por si só — a nota legal do contrato vai no documento."""
    db = get_db()
    booking, err = _booking_for_viewer(db, bid)
    if err:
        return err
    ensure_contract_template(db)
    fields, b = contract_fields(db, bid)
    t = current_contract_template(db, b["contract_version"])
    accepted = (f"Contrato (versão {t['version']}) aceite por {fields['cliente_nome']} em {fmt_dt_pt(b['contract_accepted_at'])}."
                if b["contract_accepted_at"] else f"Contrato (versão {t['version']}) ainda não aceite pelo cliente.")
    inspections = []
    for r in db.execute("SELECT * FROM inspections WHERE booking_id=? ORDER BY id ASC", (bid,)).fetchall():
        try:
            acc = json.loads(r["accessories"] or "[]")
        except ValueError:
            acc = []
        try:
            photos = json.loads(r["photos"] or "[]")
        except ValueError:
            photos = []
        inspections.append({
            "label": "Entrega do veículo" if r["type"] == "entrega" else "Devolução do veículo",
            "created_at": fmt_dt_pt(r["created_at"]), "odometer": r["odometer"], "fuel": FUEL_LEVELS.get(r["fuel_level"]),
            "accessories": [ACCESSORIES[a] for a in acc if a in ACCESSORIES], "damages": r["damages"], "notes": r["notes"],
            "customer_response": (CUSTOMER_RESPONSE_LABELS.get(r["customer_response"], r["customer_response"])
                                  + (f": {r['customer_note']}" if r["customer_note"] else "")) if r["customer_response"] else None,
            "photo_paths": [x for x in (_inspection_photo_path(u) for u in photos[:12]) if x]})
    pdf = reports_pdf.booking_document_pdf(
        fields["contrato_numero"], fields["dono_nome"], datetime.date.fromisoformat(str(b["start_date"])[:10]),
        datetime.date.fromisoformat(str(b["end_date"])[:10]), t["title"], render_contract(t["body"], fields),
        CONTRACT_LEGAL_NOTE, accepted, operation_summary(db, bid), inspections,
        signature_path=_signature_file(b["signature_path"]), signed_by=b["signed_by"],
        closing=_closing_summary(b), owner_logo=_logo_bytes(db, booking["vehicle_owner_id"]))
    log_action(g.current_user["id"], "documento_reserva_pdf", f"reserva id={bid}")
    return _pdf_response(f"reserva_{fields['contrato_numero']}.pdf", pdf)


SIGNATURES_FOLDER = os.path.join(os.path.dirname(DOCUMENTS_FOLDER), "signatures")


def _signature_file(ref):
    """Assinaturas novas ficam na pasta privada ("sig:<ficheiro>"); as antigas, se existirem, na pasta das vistorias."""
    if not ref:
        return None
    if str(ref).startswith("sig:"):
        path = os.path.join(SIGNATURES_FOLDER, os.path.basename(str(ref)[4:]))
        return path if ensure_local_file(path) else None
    return _inspection_photo_path(ref)


def _closing_summary(b):
    if not b["contract_closed_at"]:
        return None
    try:
        lines = json.loads(b["extras_json"] or "{}").get("lines", [])
    except ValueError:
        lines = []
    return {"lines": lines, "extras_total": b["extras_total"], "deposit": b["deposit_received"] or 0,
            "retained": b["deposit_retained"], "returned": b["deposit_returned"], "balance_due": b["balance_due"]}


def fmt_dt_pt(value):
    s = str(value or "")
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})(?:[ T](\d{2}):(\d{2}))?", s)
    if not m:
        return s or "—"
    out = f"{m.group(3)}/{m.group(2)}/{m.group(1)}"
    return out + (f" {m.group(4)}:{m.group(5)}" if m.group(4) else "")


@app.get("/api/vehicles/<int:vid>/inspections")
@require_roles("admin", "operador")
def vehicle_inspection_history(vid):
    """Histórico de inspeções de um veículo (todas as reservas), com km, combustível, danos e resposta do cliente."""
    db = get_db()
    vehicle, err = fleet_vehicle(db, vid)
    if err:
        return err
    rows = db.execute("SELECT i.*, b.start_date, b.end_date, b.status AS booking_status FROM inspections i "
                      "JOIN bookings b ON b.id=i.booking_id WHERE b.vehicle_id=? ORDER BY i.id DESC LIMIT 200", (vid,)).fetchall()
    out = []
    for r in rows:
        try:
            photos = json.loads(r["photos"] or "[]")
        except ValueError:
            photos = []
        out.append({"id": r["id"], "booking_id": r["booking_id"], "type": r["type"], "created_at": r["created_at"],
                    "start_date": r["start_date"], "end_date": r["end_date"], "odometer": r["odometer"],
                    "fuel": FUEL_LEVELS.get(r["fuel_level"]), "damages": r["damages"], "notes": r["notes"],
                    "customer_response": r["customer_response"], "customer_note": r["customer_note"],
                    "photos": photos})
    with_damage = sum(1 for x in out if x["damages"])
    contested = sum(1 for x in out if x["customer_response"] == "contestada")
    return jsonify({"vehicle": {"id": vehicle["id"], "name": vehicle["name"], "marca": vehicle["marca"],
                                "plate": vehicle["plate"], "odometer_km": vehicle["odometer_km"]},
                    "inspections": out, "with_damage": with_damage, "contested": contested})


@app.post("/api/owner/ai/listing-help")
@require_roles("admin", "operador")
def listing_help_endpoint():
    """Ajuda na publicação: dicas do que falta, categoria sugerida e descrição (IA, ou modelo base sem IA)."""
    data = request.get_json(force=True, silent=True) or {}
    db = get_db()
    photo_count = None
    if data.get("vehicle_id"):
        vehicle, err = fleet_vehicle(db, int(data["vehicle_id"]))
        if err:
            return err
        photo_count = db.execute("SELECT COUNT(*) c FROM vehicle_photos WHERE vehicle_id=?", (vehicle["id"],)).fetchone()["c"]
    fields = {k: data.get(k) for k in ("marca", "name", "year", "category", "seats", "doors", "transmission", "fuel_type",
                                       "traction", "cilindrada", "color", "air_conditioning", "luggage_capacity",
                                       "cargo_capacity_kg", "with_driver", "location", "provincia", "description")}
    fields = {k: (clean_text(str(v), 1000) if isinstance(v, str) else v) for k, v in fields.items()}
    if not (fields.get("name") and fields.get("marca")):
        raise ValidationError("Preencha pelo menos a marca e o modelo para gerar a descrição.", "name")
    cat, cat_reason = listing_help.suggest_category(fields)
    out = {"tips": listing_help.completeness(fields, photo_count),
           "category_suggestion": {"category": cat, "label": listing_help.CATEGORY_LABELS[cat], "reason": cat_reason} if cat else None}
    want_text = data.get("generate", True)
    if not want_text:
        return jsonify(out)
    user = g.current_user
    oid = fleet_owner_id() if user["role"] == "operador" else None
    quota = ai_usage_status(db, oid) if oid else {"allowed": True}
    if AI_ENABLED and quota["allowed"]:
        try:
            res = ai_provider.generate(listing_help.SYSTEM_PROMPT, listing_help.ai_user_prompt(fields), max_tokens=500,
                                       temperature=0.5)
            text = listing_help.clean_ai_description(res["text"])
            record_ai_usage(db, oid, user["id"], "anuncio", res["provider"], res["model"], res["input_tokens"],
                            res["output_tokens"], "ok" if text else "erro")
            if text:
                return jsonify({**out, "description": text, "source": "ia",
                                "quota": ai_usage_status(db, oid) if oid else None})
        except ai_provider.AIUnavailable as exc:
            log.warning("Ajuda na publicação sem IA (%s)", exc)
            record_ai_usage(db, oid, user["id"], "anuncio", ai_provider.provider(), ai_provider.model(), status="erro",
                            error=exc)
    notice = None
    if AI_ENABLED and not quota["allowed"]:
        notice = quota["reason"]
    elif not AI_ENABLED:
        notice = "Descrição base criada com os dados do formulário (a IA não está ligada). Reveja e complete."
    return jsonify({**out, "description": listing_help.template_description(fields), "source": "modelo", "notice": notice})


# --- Importação de veículos em massa (CSV) ---------------------------------
IMPORT_COLUMNS = [("marca", "marca", "Toyota"), ("modelo", "name", "Corolla"), ("matricula", "plate", "AAB-123-MP"),
                  ("categoria", "category", "sedan"), ("cor", "color", "Branco"), ("tracao", "traction", "2wd"),
                  ("transmissao", "transmission", "automatica"), ("combustivel", "fuel_type", "gasolina"),
                  ("cilindrada", "cilindrada", "1.8"), ("lugares", "seats", "5"), ("portas", "doors", "4"),
                  ("ano", "year", "2019"), ("preco_dia", "price_per_day", "3500"), ("provincia", "provincia", "Maputo Cidade"),
                  ("local", "location", "Sommerschield, Maputo"), ("malas", "luggage_capacity", "2"),
                  ("carga_kg", "cargo_capacity_kg", ""), ("com_motorista", "with_driver", "nao"),
                  ("preco_motorista_dia", "driver_fee_per_day", ""),
                  ("descricao", "description", "Corolla automático, limpo e revisto. Não é permitido fumar.")]
IMPORT_MAX_ROWS = 200


def _norm_key(v):
    import unicodedata
    v = unicodedata.normalize("NFKD", str(v or "")).encode("ascii", "ignore").decode().lower().strip()
    return re.sub(r"[^a-z0-9]+", "_", v).strip("_")


_IMPORT_CHOICES = {
    "category": {**{_norm_key(c): c for c in VALID_CATEGORIES}, **{_norm_key(l): c for c, l in listing_help.CATEGORY_LABELS.items()},
                 "pick_up": "pickup", "camiao": "camiao", "carrinha": "carrinha"},
    "traction": {"4x4": "4x4", "4wd": "4x4", "2wd": "2wd", "4x2": "2wd", "sem_tracao": "sem_tracao", "nenhuma": "sem_tracao"},
    "transmission": {"manual": "manual", "automatica": "automatica", "automatico": "automatica", "auto": "automatica"},
    "fuel_type": {"gasolina": "gasolina", "diesel": "diesel", "gasoleo": "diesel", "eletrico": "eletrico",
                  "hibrido": "hibrido"},
    "color": {_norm_key(c): c for c in VALID_COLORS},
}


def _import_row(raw):
    """Linha do CSV (cabeçalhos em português) → payload do formulário de veículo."""
    data = {}
    for col, field, _ex in IMPORT_COLUMNS:
        val = (raw.get(col) or "").strip()
        if field in _IMPORT_CHOICES and val:
            val = _IMPORT_CHOICES[field].get(_norm_key(val), val)
        if field == "with_driver":
            val = 1 if _norm_key(val) in ("sim", "s", "1", "yes") else 0
        if field == "provincia" and val:
            val = next((pv for pv in PROVINCIAS if _norm_key(pv) == _norm_key(val)), val)
        if field in ("price_per_day", "driver_fee_per_day") and isinstance(val, str):
            val = val.replace(" ", "").replace(",", ".")
        data[field] = val if val != "" else None
    return data


@app.get("/api/vehicles/import-template.csv")
@require_roles("admin", "operador")
def vehicle_import_template():
    return _csv_response("modelo_importacao_veiculos.csv", [c for c, _f, _e in IMPORT_COLUMNS],
                         [[e for _c, _f, e in IMPORT_COLUMNS]])


@app.post("/api/vehicles/import")
@require_roles("admin", "operador")
def vehicle_import():
    """Importa veículos de um CSV. confirm=0: só valida e mostra o resultado; confirm=1: cria os válidos.
    Os veículos importados ficam por publicar até terem fotos (a revisão automática de sempre)."""
    import csv
    import io
    f = request.files.get("file")
    if not f or not f.filename:
        raise ValidationError("Escolha o ficheiro CSV.", "file")
    raw = f.read()
    if len(raw) > 2 * 1024 * 1024:
        raise ValidationError("O ficheiro tem mais de 2 MB.", "file")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")
    first = text.splitlines()[0] if text.strip() else ""
    delim = ";" if first.count(";") >= first.count(",") else ","
    reader = csv.DictReader(io.StringIO(text), delimiter=delim)
    reader.fieldnames = [_norm_key(h) for h in (reader.fieldnames or [])]
    needed = {"marca", "modelo", "matricula", "preco_dia"}
    if not needed.issubset(set(reader.fieldnames)):
        raise ValidationError("O CSV tem de ter os cabeçalhos do modelo (descarregue o modelo e preencha-o).", "file")
    rows = list(reader)
    if not rows:
        raise ValidationError("O ficheiro não tem veículos.", "file")
    if len(rows) > IMPORT_MAX_ROWS:
        raise ValidationError(f"Importe no máximo {IMPORT_MAX_ROWS} veículos de cada vez.", "file")
    confirm = request.form.get("confirm") == "1"
    db = get_db()
    user = g.current_user
    owner_id = fleet_owner_id() if user["role"] == "operador" else user["id"]
    if user["role"] == "operador" and not owner_is_verified(db, owner_id):
        return jsonify({"error": "Complete primeiro o seu cadastro em Perfil / Cadastro antes de registar veículos."}), 403
    labels = {f: c for c, f, _e in IMPORT_COLUMNS}
    results, seen, valid = [], set(), []
    for i, r in enumerate(rows, start=2):
        payload = _import_row(r)
        item = {"line": i, "name": f"{payload.get('marca') or ''} {payload.get('name') or ''}".strip(), "plate": payload.get("plate")}
        try:
            clean = validate_vehicle_payload(payload)
            plate = v_document("matricula", payload.get("plate"), "plate")
            item["plate"] = plate
            if plate in seen:
                raise ValidationError("Matrícula repetida neste ficheiro.", "plate")
            if db.execute("SELECT 1 FROM vehicles WHERE plate=?", (plate,)).fetchone():
                raise ValidationError("Já existe um veículo registado com esta matrícula.", "plate")
            seen.add(plate)
            clean.update({"plate": plate, "owner_id": owner_id, "approval_status": "pending",
                          "approval_reason": f"Falta: envie pelo menos {MIN_VEHICLE_PHOTOS} fotos reais (tem 0)"})
            valid.append(clean)
            item["ok"] = True
        except ValidationError as exc:
            msg = exc.message if hasattr(exc, "message") else str(exc)
            accepted = {"category": VALID_CATEGORIES, "color": VALID_COLORS, "traction": VALID_TRACTIONS,
                        "transmission": ("manual", "automatica"), "fuel_type": ("gasolina", "diesel", "eletrico", "hibrido"),
                        "provincia": PROVINCIAS}.get(getattr(exc, "field", None))
            if accepted:
                msg += " Valores aceites: " + ", ".join(accepted) + "."
            item.update(ok=False, error=msg, column=labels.get(getattr(exc, "field", None)))
        results.append(item)
    if plans_enforced() and user["role"] == "operador":
        _, plan = owner_plan(db, owner_id)
        limit = plan and plan.get("vehicle_limit")
        have = db.execute("SELECT COUNT(*) c FROM vehicles WHERE owner_id=?", (owner_id,)).fetchone()["c"]
        if limit and have + len(valid) > limit:
            return jsonify({"error": f"O plano {plan['name']} permite até {limit} veículos (tem {have}).",
                            "upgrade_required": True}), 403
    created = 0
    if confirm and valid:
        for clean in valid:
            cols = list(clean)
            cur = db.execute(f"INSERT INTO vehicles ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                             [clean[c] for c in cols])
            clean["id"] = cur.lastrowid
        db.commit()
        created = len(valid)
        log_action(user["id"], "veiculos_importados", f"{created} veículo(s) por CSV")
        notify_team(owner_id, "Veículos importados",
                    f"{created} veículo(s) importado(s). Envie pelo menos {MIN_VEHICLE_PHOTOS} fotos de cada um para "
                    f"os publicar (Veículos → O que falta).", "info", roles=("admin_empresa", "gestor_frota"))
    return jsonify({"rows": results, "valid": len(valid), "invalid": len(results) - len(valid), "created": created,
                    "confirmed": confirm})


@app.get("/api/contract-template")
def public_contract_template():
    """Modelo em vigor (para o cliente ler antes de reservar)."""
    db = get_db()
    ensure_contract_template(db)
    t = current_contract_template(db)
    return jsonify({"version": t["version"], "title": t["title"], "body": t["body"], "legal_note": CONTRACT_LEGAL_NOTE})


@app.get("/api/bookings/<int:bid>/contract")
@require_roles("cliente", "admin", "operador")
def booking_contract(bid):
    db = get_db()
    booking, err = _booking_for_viewer(db, bid)
    if err:
        return err
    ensure_contract_template(db)
    fields, b = contract_fields(db, bid)
    t = current_contract_template(db, b["contract_version"])
    return jsonify({"booking_id": bid, "number": fields["contrato_numero"], "version": t["version"],
                    "title": t["title"], "text": render_contract(t["body"], fields),
                    "accepted_at": b["contract_accepted_at"], "accepted_by": fields["cliente_nome"] if b["contract_accepted_at"] else None,
                    "status": b["status"], "legal_note": CONTRACT_LEGAL_NOTE, "operation": operation_summary(db, bid)})


@app.get("/api/admin/contract-templates")
@require_roles("admin")
def admin_contract_templates():
    db = get_db()
    ensure_contract_template(db)
    rows = db.execute("SELECT * FROM contract_templates ORDER BY version DESC").fetchall()
    return jsonify({"templates": [row_to_dict(r) for r in rows], "fields": list(CONTRACT_FIELDS),
                    "legal_note": CONTRACT_LEGAL_NOTE})


@app.post("/api/admin/contract-templates")
@require_roles("admin")
def admin_create_contract_template():
    """Cada alteração cria uma versão nova: as reservas antigas continuam ligadas à versão que o cliente aceitou."""
    data = request.get_json(force=True, silent=True) or {}
    title = clean_text(data.get("title"), 120)
    body = (data.get("body") or "").replace("\r\n", "\n").strip()
    if not title or len(title) < 5:
        raise ValidationError("Indique o título do contrato.", "title")
    if len(body) < 200 or len(body) > 20000:
        raise ValidationError("O texto do contrato deve ter entre 200 e 20 000 caracteres.", "body")
    used = set(re.findall(r"\{\{(\w+)\}\}", body))
    unknown = used - set(CONTRACT_FIELDS)
    if unknown:
        raise ValidationError("Campos desconhecidos: " + ", ".join("{{" + u + "}}" for u in sorted(unknown)), "body")
    for needed in ("cliente_nome", "matricula", "data_inicio", "data_fim", "total"):
        if needed not in used:
            raise ValidationError(f"O contrato tem de incluir o campo {{{{{needed}}}}}.", "body")
    db = get_db()
    ensure_contract_template(db)
    version = db.execute("SELECT MAX(version) m FROM contract_templates").fetchone()["m"] + 1
    db.execute("INSERT INTO contract_templates (version, title, body, created_by) VALUES (?,?,?,?)",
               (version, title, body, g.current_user["id"]))
    db.commit()
    log_action(g.current_user["id"], "contrato_modelo_novo", f"versão {version}")
    return jsonify({"version": version}), 201


@app.put("/api/inspections/<int:iid>/response")
@require_roles("cliente")
def respond_inspection(iid):
    """O cliente confirma a inspeção ou contesta-a (com o motivo) — fica no histórico da reserva."""
    data = request.get_json(force=True, silent=True) or {}
    response = data.get("response")
    if response not in ("confirmada", "contestada"):
        raise ValidationError("Escolha confirmar ou contestar a inspeção.", "response")
    note = clean_text(data.get("note"), 1000) or None
    if response == "contestada" and (not note or len(note) < 10):
        raise ValidationError("Explique o que não está correto (pelo menos 10 caracteres).", "note")
    db = get_db()
    insp = db.execute("SELECT i.*, b.user_id, b.id AS bid, v.owner_id FROM inspections i JOIN bookings b ON b.id=i.booking_id "
                      "JOIN vehicles v ON v.id=b.vehicle_id WHERE i.id=?", (iid,)).fetchone()
    if not insp or insp["user_id"] != g.current_user["id"]:
        return jsonify({"error": "Inspeção não encontrada."}), 404
    if insp["customer_response"]:
        return jsonify({"error": "Já respondeu a esta inspeção."}), 409
    db.execute("UPDATE inspections SET customer_response=?, customer_note=?, customer_responded_at=? WHERE id=?",
               (response, note, datetime.datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"), iid))
    db.commit()
    log_action(g.current_user["id"], "inspecao_" + response, f"inspecao id={iid}")
    kind = "entrega" if insp["type"] == "entrega" else "devolução"
    if response == "contestada":
        notify_team(insp["owner_id"], "Inspeção contestada",
                    f"O cliente contestou a inspeção de {kind} da reserva #{insp['bid']}: {note}", "alerta")
        notify_role("admin", "Inspeção contestada", f"Reserva #{insp['bid']} ({kind}): {note}", "alerta")
    else:
        notify_team(insp["owner_id"], "Inspeção confirmada", f"O cliente confirmou a inspeção de {kind} da reserva #{insp['bid']}.")
    return jsonify({"ok": True})


# ---------------------------------------------------------------------------
# RideMatch GPS (Fase 5) — histórico de posições, dispositivos, Traccar, zonas e trajetos.
# Posições só chegam do telemóvel no carro ("Partilhar GPS") ou de um servidor Traccar; nunca se
# inventam. Coordenadas nunca são públicas: só a frota (com location.view), o Admin e o cliente da
# reserva (apenas os pontos da sua viagem). Corte remoto de motor: fora de âmbito (não existe).
# ---------------------------------------------------------------------------
TRACCAR_WEBHOOK_SECRET = os.environ.get("TRACCAR_WEBHOOK_SECRET", "").strip()
GPS_RETENTION_DAYS = int(os.environ.get("GPS_RETENTION_DAYS", "180"))
GPS_STALE_MINUTES = int(os.environ.get("GPS_STALE_MINUTES", "15"))
GPS_PROVIDERS = {"traccar": "Rastreador (Traccar)", "telemovel": "Telemóvel no carro (app Traccar Client)"}
OSMAND_PATH = "/api/gps/osmand"


def site_base_url():
    """Endereço público do site: PUBLIC_BASE_URL, ou o do próprio pedido se essa variável não estiver bem definida."""
    if PUBLIC_BASE_URL and "localhost" not in PUBLIC_BASE_URL or request.host.split(":")[0] in ("localhost", "127.0.0.1"):
        return PUBLIC_BASE_URL or request.host_url.rstrip("/")
    proto = request.headers.get("X-Forwarded-Proto", request.scheme)
    return f"{proto}://{request.host}"
GEOFENCE_ALERTS = {"saida": "ao sair", "entrada": "ao entrar", "ambos": "ao entrar e ao sair"}
_last_gps_purge = 0.0


def _gps_now():
    return datetime.datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")


def _purge_old_positions(db):
    """Privacidade: apaga posições com mais de GPS_RETENTION_DAYS (no máximo 1x por dia, por processo)."""
    global _last_gps_purge
    if time.time() - _last_gps_purge < 86400:
        return
    _last_gps_purge = time.time()
    cutoff = (datetime.datetime.utcnow() - datetime.timedelta(days=GPS_RETENTION_DAYS)).strftime("%Y-%m-%d %H:%M:%S")
    db.execute("DELETE FROM gps_positions WHERE recorded_at < ?", (cutoff,))


def _evaluate_geofences(db, vehicle, position_id, lat, lng, booking_id):
    fences = [row_to_dict(f) for f in db.execute(
        "SELECT * FROM geofences WHERE owner_id=? AND active=1 AND (vehicle_id IS NULL OR vehicle_id=?)",
        (vehicle["owner_id"], vehicle["id"])).fetchall()]
    if not fences:
        return
    states = {r["geofence_id"]: bool(r["inside"]) for r in db.execute(
        "SELECT geofence_id, inside FROM geofence_states WHERE vehicle_id=?", (vehicle["id"],)).fetchall()}
    names = {f["id"]: f["name"] for f in fences}
    for fid, event, inside in gps_geofence_transitions(fences, states, lat, lng):
        db.execute("INSERT INTO geofence_states (geofence_id, vehicle_id, inside, updated_at) VALUES (?,?,?,?) "
                   "ON CONFLICT (geofence_id, vehicle_id) DO UPDATE SET inside=EXCLUDED.inside, updated_at=EXCLUDED.updated_at",
                   (fid, vehicle["id"], 1 if inside else 0, _gps_now()))
        if event:
            db.execute("INSERT INTO geofence_events (geofence_id, vehicle_id, position_id, event, booking_id) VALUES (?,?,?,?,?)",
                       (fid, vehicle["id"], position_id, event, booking_id))
            verb = "saiu da" if event == "saida" else "entrou na"
            notify_team(vehicle["owner_id"], "Alerta de zona",
                        f"{vehicle['marca'] or ''} {vehicle['name']} ({vehicle['plate']}) {verb} zona \"{names[fid]}\""
                        + (f" durante a reserva #{booking_id}" if booking_id else "") + ".", "alerta",
                        roles=("admin_empresa", "gestor_frota"))


def record_position(db, vehicle, pos, source, device_id=None, user_id=None):
    """Guarda uma posição real (com filtro de repetidos), atualiza a última posição do veículo e avalia as zonas.
    Devolve o id da posição guardada, ou None quando era repetida/fora de ordem."""
    _purge_old_positions(db)
    last = db.execute("SELECT lat, lng, recorded_at FROM gps_positions WHERE vehicle_id=? ORDER BY recorded_at DESC, id DESC "
                      "LIMIT 1", (vehicle["id"],)).fetchone()
    newer = not last or pos["recorded_at"] >= str(last["recorded_at"])[:19]
    stored_id = None
    if gps_should_store(last, pos):
        trip = db.execute("SELECT id FROM bookings WHERE vehicle_id=? AND status='em_curso' ORDER BY id DESC LIMIT 1",
                          (vehicle["id"],)).fetchone()
        booking_id = trip["id"] if trip else None
        stored_id = db.execute(
            "INSERT INTO gps_positions (vehicle_id, device_id, source, lat, lng, speed_kmh, heading, accuracy_m, recorded_at, "
            "booking_id, reported_by) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (vehicle["id"], device_id, source, pos["lat"], pos["lng"], pos["speed_kmh"], pos["heading"], pos["accuracy_m"],
             pos["recorded_at"], booking_id, user_id)).lastrowid
        _evaluate_geofences(db, vehicle, stored_id, pos["lat"], pos["lng"], booking_id)
    if newer:
        db.execute("UPDATE vehicles SET lat=?, lng=?, last_location_update=? WHERE id=?",
                   (pos["lat"], pos["lng"], pos["recorded_at"], vehicle["id"]))
    if device_id:
        db.execute("UPDATE gps_devices SET last_seen_at=? WHERE id=?", (_gps_now(), device_id))
    db.commit()
    return stored_id


@app.post("/api/integrations/traccar/positions")
def traccar_positions():
    """Recebe as posições que o Traccar reencaminha (forward.url + forward.json=true). Protegido por um
    segredo partilhado (TRACCAR_WEBHOOK_SECRET); sem segredo configurado a integração está desligada."""
    if not TRACCAR_WEBHOOK_SECRET:
        return jsonify({"error": "Integração Traccar desligada."}), 404
    token = (request.headers.get("X-RideMatch-Token") or request.args.get("token") or
             (request.headers.get("Authorization") or "").removeprefix("Bearer ").strip())
    if not token or not hmac.compare_digest(token, TRACCAR_WEBHOOK_SECRET):
        log.warning("Traccar: pedido com token inválido de %s", request.remote_addr)
        return jsonify({"error": "Não autorizado."}), 401
    data = request.get_json(force=True, silent=True)
    items = data if isinstance(data, list) else [data or {}]
    db = get_db()
    stored = ignored = 0
    for item in items[:500]:
        unique_id, pos = gps_parse_traccar(item)
        if not unique_id or not pos:
            ignored += 1
            continue
        dev = db.execute("SELECT * FROM gps_devices WHERE provider='traccar' AND identifier=? AND status='ativo'",
                         (unique_id,)).fetchone()
        vehicle = dev and dev["vehicle_id"] and db.execute("SELECT * FROM vehicles WHERE id=?", (dev["vehicle_id"],)).fetchone()
        if not vehicle:
            ignored += 1
            if dev:
                db.execute("UPDATE gps_devices SET last_seen_at=? WHERE id=?", (_gps_now(), dev["id"]))
                db.commit()
            continue
        if record_position(db, vehicle, pos, "traccar", device_id=dev["id"]):
            stored += 1
    return jsonify({"ok": True, "stored": stored, "ignored": ignored})


# Últimos contactos da app (em memória, por processo) — só para diagnóstico: nunca guarda coordenadas.
_osmand_recent = collections.deque(maxlen=200)


def _osmand_note(dev_id, known, has_position, stored, test=False, problem=None):
    body_keys = sorted((request.get_json(silent=True) or {}).keys()) if request.is_json else []
    _osmand_recent.append({
        "at": _gps_now(), "identifier": dev_id, "known": known, "has_position": has_position, "stored": stored,
        "test": test, "problem": problem, "method": request.method,
        "content_type": (request.content_type or "")[:40], "user_agent": (request.user_agent.string or "")[:80],
        "fields": sorted(set(request.values.keys()) | set(body_keys))[:15]})
    if known:
        note = ("teste de ligação" if test else problem or ("posição guardada" if stored else "posição repetida (não guardada)"))
        get_db().execute("UPDATE gps_devices SET last_contact_at=?, last_contact_note=? WHERE provider='telemovel' AND identifier=?",
                         (_gps_now(), note, dev_id))
        get_db().commit()
    masked = (dev_id[:7] + "…") if dev_id else "(sem id)"
    log.warning("OsmAnd: id=%s conhecido=%s posição=%s guardada=%s teste=%s problema=%s", masked, known, has_position,
                stored, test, problem)


@app.route(OSMAND_PATH, methods=["GET", "POST"])
def gps_osmand():
    """Posições enviadas pela app gratuita "Traccar Client" instalada no telemóvel que fica no carro (protocolo
    OsmAnd). O identificador do dispositivo é gerado pela RideMatch (aleatório e longo) e funciona como chave:
    sem um identificador registado e ativo, a posição é ignorada. Funciona sem servidor Traccar.
    Com ?teste=1 só confirma a ligação e o identificador — não grava nenhuma posição."""
    body = request.get_json(silent=True) if request.is_json else None
    test = request.args.get("teste") == "1" or request.args.get("test") == "1"
    dev_id, pos = gps_parse_osmand(request.values.to_dict(), body)
    if not dev_id:
        _osmand_note(None, False, bool(pos), False, test, "sem identificador")
        return jsonify({"ok": False, "erro": "Falta o identificador do dispositivo (id)."}), 400
    db = get_db()
    dev = db.execute("SELECT * FROM gps_devices WHERE provider='telemovel' AND identifier=? AND status='ativo'",
                     (dev_id,)).fetchone()
    if not dev:
        _osmand_note(dev_id, False, bool(pos), False, test, "identificador desconhecido ou desativado")
        return jsonify({"ok": True, "stored": False,
                        "motivo": "Identificador desconhecido ou desativado — copie o código rm-… da RideMatch."}), 200
    vehicle = dev["vehicle_id"] and db.execute("SELECT * FROM vehicles WHERE id=?", (dev["vehicle_id"],)).fetchone()
    if test:
        _osmand_note(dev_id, True, bool(pos), False, True)
        return jsonify({"ok": True, "teste": True, "ligacao": "OK — a RideMatch reconhece este telemóvel.",
                        "veiculo": f"{vehicle['marca'] or ''} {vehicle['name']} ({vehicle['plate']})".strip() if vehicle else None,
                        "nota": "Teste sem posição: nada foi gravado. Agora ligue o serviço na app Traccar Client."}), 200
    if not pos or not vehicle:
        db.execute("UPDATE gps_devices SET last_seen_at=? WHERE id=?", (_gps_now(), dev["id"]))
        db.commit()
        _osmand_note(dev_id, True, False, False, problem="pedido sem posição GPS válida" if vehicle else "sem veículo")
        return jsonify({"ok": True, "stored": False}), 200
    stored = record_position(db, vehicle, pos, "telemovel", device_id=dev["id"])
    _osmand_note(dev_id, True, True, bool(stored))
    return jsonify({"ok": True, "stored": bool(stored)}), 200


@app.get("/api/gps/devices/<int:did>/diagnostics")
@require_roles("admin", "operador")
def gps_device_diagnostics(did):
    """O que a RideMatch recebeu deste telemóvel nos últimos minutos (para perceber porque está offline)."""
    db = get_db()
    d = db.execute("SELECT * FROM gps_devices WHERE id=?", (did,)).fetchone()
    if not d or (g.current_user["role"] != "admin" and d["owner_id"] != fleet_owner_id()):
        return jsonify({"error": "Dispositivo não encontrado."}), 404
    last = db.execute("SELECT recorded_at, received_at, accuracy_m FROM gps_positions WHERE device_id=? "
                      "ORDER BY id DESC LIMIT 1", (did,)).fetchone()
    contacts = [{k: c[k] for k in ("at", "has_position", "stored", "test", "problem", "method", "content_type", "user_agent", "fields")}
                for c in list(_osmand_recent) if c["identifier"] == d["identifier"]][-10:]
    out = _device_out(d)
    out.update({"contacts": contacts[::-1], "last_position": row_to_dict(last),
                "test_url": f"{site_base_url()}{OSMAND_PATH}?id={d['identifier']}&teste=1",
                "server_url": site_base_url() + OSMAND_PATH})
    if g.current_user["role"] == "admin":
        out["unknown_recent"] = [{"at": c["at"], "identifier": (c["identifier"] or "")[:7] + "…", "problem": c["problem"],
                                  "user_agent": c["user_agent"], "fields": c["fields"]}
                                 for c in list(_osmand_recent) if not c["known"]][-10:][::-1]
    return jsonify(out)


def _fleet_vehicle(db, vid):
    v = db.execute("SELECT * FROM vehicles WHERE id=?", (vid,)).fetchone()
    if not v:
        return None, (jsonify({"error": "Veículo não encontrado."}), 404)
    if not owns_vehicle(v, g.current_user):
        return None, (jsonify({"error": "Este veículo não é da sua frota."}), 403)
    return v, None


def _device_out(r):
    d = row_to_dict(r)
    d["provider_label"] = GPS_PROVIDERS.get(r["provider"], r["provider"])
    seen = r["last_seen_at"]
    d["online"] = bool(seen) and str(seen)[:19] >= (datetime.datetime.utcnow() - datetime.timedelta(
        minutes=GPS_STALE_MINUTES)).strftime("%Y-%m-%d %H:%M:%S")
    return d


@app.get("/api/gps/devices")
@require_roles("admin", "operador")
def list_gps_devices():
    db = get_db()
    q = ("SELECT d.*, v.name AS vehicle_name, v.marca, v.plate FROM gps_devices d LEFT JOIN vehicles v ON v.id=d.vehicle_id")
    rows = db.execute(q + " ORDER BY d.status, d.id DESC").fetchall() if g.current_user["role"] == "admin" else \
        db.execute(q + " WHERE d.owner_id=? ORDER BY d.status, d.id DESC", (fleet_owner_id(),)).fetchall()
    return jsonify({"devices": [_device_out(r) for r in rows], "providers": GPS_PROVIDERS,
                    "traccar_enabled": bool(TRACCAR_WEBHOOK_SECRET), "osmand_url": site_base_url() + OSMAND_PATH})


@app.post("/api/gps/devices")
@require_roles("admin", "operador")
def create_gps_device():
    """Associa um rastreador a um veículo da frota. O identificador é o do Traccar (IMEI / 'Identifier')."""
    data = request.get_json(force=True, silent=True) or {}
    provider = data.get("provider")
    if provider not in GPS_PROVIDERS:
        raise ValidationError("Escolha o tipo de dispositivo.", "provider")
    identifier = (data.get("identifier") or "").strip()
    if provider == "telemovel":
        identifier = "rm-" + secrets.token_hex(8)           # funciona como chave: aleatório e impossível de adivinhar
    elif not re.fullmatch(r"[A-Za-z0-9_.:-]{4,50}", identifier):
        raise ValidationError("Identificador inválido: use o IMEI ou o 'Identifier' do Traccar (4 a 50 letras/números).",
                              "identifier")
    try:
        vid = int(data.get("vehicle_id"))
    except (TypeError, ValueError):
        raise ValidationError("Escolha o veículo.", "vehicle_id")
    db = get_db()
    v, err = _fleet_vehicle(db, vid)
    if err:
        return err
    if db.execute("SELECT 1 FROM gps_devices WHERE provider=? AND identifier=?", (provider, identifier)).fetchone():
        raise ValidationError("Este dispositivo já está registado na RideMatch.", "identifier")
    if db.execute("SELECT 1 FROM gps_devices WHERE vehicle_id=? AND provider=? AND status='ativo'", (vid, provider)).fetchone():
        raise ValidationError("Este veículo já tem um dispositivo deste tipo ativo — desative-o primeiro.", "vehicle_id")
    cur = db.execute("INSERT INTO gps_devices (owner_id, vehicle_id, provider, identifier, name, created_by) VALUES (?,?,?,?,?,?)",
                     (v["owner_id"], vid, provider, identifier, clean_text(data.get("name"), 60) or None, g.current_user["id"]))
    db.commit()
    log_action(g.current_user["id"], "gps_dispositivo_criado", f"veiculo id={vid} {provider}")
    return jsonify({"id": cur.lastrowid, "identifier": identifier, "server_url": site_base_url() + OSMAND_PATH}), 201


@app.put("/api/gps/devices/<int:did>")
@require_roles("admin", "operador")
def update_gps_device(did):
    data = request.get_json(force=True, silent=True) or {}
    db = get_db()
    d = db.execute("SELECT * FROM gps_devices WHERE id=?", (did,)).fetchone()
    if not d or (g.current_user["role"] != "admin" and d["owner_id"] != fleet_owner_id()):
        return jsonify({"error": "Dispositivo não encontrado."}), 404
    status = data.get("status", d["status"])
    if status not in ("ativo", "inativo"):
        raise ValidationError("Estado inválido.", "status")
    vid = d["vehicle_id"]
    if "vehicle_id" in data:
        try:
            vid = int(data["vehicle_id"])
        except (TypeError, ValueError):
            raise ValidationError("Escolha o veículo.", "vehicle_id")
        v, err = _fleet_vehicle(db, vid)
        if err:
            return err
        if v["owner_id"] != d["owner_id"]:
            return jsonify({"error": "O veículo tem de ser da mesma frota."}), 403
    if status == "ativo" and db.execute("SELECT 1 FROM gps_devices WHERE vehicle_id=? AND provider=? AND status='ativo' AND id!=?",
                                        (vid, d["provider"], did)).fetchone():
        raise ValidationError("Este veículo já tem um dispositivo deste tipo ativo.", "vehicle_id")
    db.execute("UPDATE gps_devices SET status=?, vehicle_id=?, name=? WHERE id=?",
               (status, vid, clean_text(data.get("name"), 60) if "name" in data else d["name"], did))
    db.commit()
    log_action(g.current_user["id"], "gps_dispositivo_atualizado", f"id={did} estado={status} veiculo={vid}")
    return jsonify({"ok": True})


@app.get("/api/gps/fleet")
@require_roles("admin", "operador")
def gps_fleet():
    """Mapa da frota: última posição real de cada veículo autorizado, com fonte e se o sinal está atrasado."""
    db = get_db()
    q = """SELECT v.id, v.name, v.marca, v.plate, v.status, v.lat, v.lng, v.last_location_update, v.owner_id,
                  (SELECT p.source FROM gps_positions p WHERE p.vehicle_id=v.id ORDER BY p.recorded_at DESC, p.id DESC LIMIT 1) AS source,
                  (SELECT p.speed_kmh FROM gps_positions p WHERE p.vehicle_id=v.id ORDER BY p.recorded_at DESC, p.id DESC LIMIT 1) AS speed_kmh,
                  (SELECT p.accuracy_m FROM gps_positions p WHERE p.vehicle_id=v.id ORDER BY p.recorded_at DESC, p.id DESC LIMIT 1) AS accuracy_m,
                  (SELECT d.identifier FROM gps_devices d WHERE d.vehicle_id=v.id AND d.status='ativo' ORDER BY d.id DESC LIMIT 1) AS device
           FROM vehicles v"""
    if g.current_user["role"] == "admin":
        rows = db.execute(q + " ORDER BY v.name").fetchall()
    else:
        rows = [r for r in db.execute(q + " WHERE v.owner_id=? ORDER BY v.name", (fleet_owner_id(),)).fetchall()
                if driver_has_vehicle(db, g.current_user, r["id"])]
    limit = (datetime.datetime.utcnow() - datetime.timedelta(minutes=GPS_STALE_MINUTES)).strftime("%Y-%m-%d %H:%M:%S")
    out = []
    for r in rows:
        d = row_to_dict(r)
        d.pop("owner_id", None)
        d["stale"] = not r["last_location_update"] or str(r["last_location_update"])[:19] < limit
        d["source_label"] = GPS_PROVIDERS.get(r["source"]) if r["source"] else None
        out.append(d)
    return jsonify({"vehicles": out, "stale_minutes": GPS_STALE_MINUTES})


@app.get("/api/vehicles/<int:vid>/track")
@require_roles("admin", "operador", "cliente")
def vehicle_track(vid):
    """Trajeto real (pontos recebidos) num período. O cliente só vê os pontos da sua própria reserva."""
    db = get_db()
    user = g.current_user
    v = db.execute("SELECT id, owner_id FROM vehicles WHERE id=?", (vid,)).fetchone()
    if not v:
        return jsonify({"error": "Veículo não encontrado."}), 404
    now = datetime.datetime.utcnow()
    booking_filter, params = "", []
    if user["role"] == "cliente":
        bq, bp = "SELECT id FROM bookings WHERE vehicle_id=? AND user_id=? AND status IN ('em_curso','concluida')", [vid, user["id"]]
        if request.args.get("booking_id", "").isdigit():
            bq, bp = bq + " AND id=?", bp + [int(request.args["booking_id"])]
        b = db.execute(bq + " ORDER BY id DESC LIMIT 1", bp).fetchone()
        if not b:
            return jsonify({"error": "Só pode ver o trajeto da sua própria viagem."}), 403
        booking_filter, params = " AND booking_id=?", [b["id"]]
        start, end = now - datetime.timedelta(days=366), now + datetime.timedelta(minutes=10)   # tolera relógios adiantados
    else:
        if user["role"] == "operador" and not (owns_vehicle(v, user) and driver_has_vehicle(db, user, vid)):
            return jsonify({"error": "Este veículo não é da sua frota."}), 403
        if user["role"] == "operador" and is_team_driver(user):
            trip = db.execute("SELECT id FROM bookings WHERE vehicle_id=? AND assigned_driver_id=? AND status IN "
                              "('confirmada','em_curso') ORDER BY id DESC LIMIT 1", (vid, user["id"])).fetchone()
            booking_filter, params = " AND booking_id=?", [trip["id"] if trip else -1]
        try:
            start = datetime.datetime.fromisoformat(request.args["from"]) if request.args.get("from") else now - datetime.timedelta(hours=24)
            end = datetime.datetime.fromisoformat(request.args["to"]) if request.args.get("to") else now + datetime.timedelta(minutes=10)
        except ValueError:
            raise ValidationError("Datas inválidas.", "from")
        if len(request.args.get("to") or "") == 10:
            end += datetime.timedelta(days=1)
        if end <= start or (end - start).days > 31:
            raise ValidationError("Escolha um período de até 31 dias.", "from")
    rows = db.execute(
        "SELECT lat, lng, speed_kmh, recorded_at, source FROM gps_positions WHERE vehicle_id=? AND recorded_at>=? AND recorded_at<?"
        + booking_filter + " ORDER BY recorded_at ASC LIMIT 20000",
        [vid, start.strftime("%Y-%m-%d %H:%M:%S"), end.strftime("%Y-%m-%d %H:%M:%S"), *params]).fetchall()
    points = [row_to_dict(r) for r in rows]
    summary = gps_track_summary(points)
    if len(points) > 3000:                     # reduz para o mapa, mantendo o primeiro e o último ponto
        step = len(points) / 3000
        points = [points[int(i * step)] for i in range(3000)] + [points[-1]]
    return jsonify({"points": [{k: p[k] for k in ("lat", "lng", "speed_kmh", "recorded_at")} for p in points],
                    "summary": summary, "from": start.strftime("%Y-%m-%d %H:%M"), "to": end.strftime("%Y-%m-%d %H:%M")})


@app.get("/api/gps/geofences")
@require_roles("admin", "operador")
def list_geofences():
    db = get_db()
    q = "SELECT gf.*, v.name AS vehicle_name, v.plate FROM geofences gf LEFT JOIN vehicles v ON v.id=gf.vehicle_id WHERE gf.active=1"
    rows = db.execute(q + " ORDER BY gf.id DESC").fetchall() if g.current_user["role"] == "admin" else \
        db.execute(q + " AND gf.owner_id=? ORDER BY gf.id DESC", (fleet_owner_id(),)).fetchall()
    return jsonify({"geofences": [row_to_dict(r) | {"alert_label": GEOFENCE_ALERTS[r["alert_on"]]} for r in rows],
                    "alert_options": GEOFENCE_ALERTS})


@app.post("/api/gps/geofences")
@require_roles("admin", "operador")
def create_geofence():
    """Zona circular (centro + raio). Alerta a equipa quando um veículo entra/sai, com base em posições reais."""
    data = request.get_json(force=True, silent=True) or {}
    name = clean_text(data.get("name"), 60)
    if not name or len(name) < 3:
        raise ValidationError("Dê um nome à zona, ex: Cidade de Maputo.", "name")
    coords = gps_valid_coords(data.get("center_lat"), data.get("center_lng"))
    if not coords:
        raise ValidationError("Escolha o centro da zona no mapa.", "center_lat")
    radius = v_number(data.get("radius_m"), "radius_m", "o raio (metros)", 50, 500000, integer=True)
    alert_on = data.get("alert_on") or "saida"
    if alert_on not in GEOFENCE_ALERTS:
        raise ValidationError("Escolha quando avisar.", "alert_on")
    db = get_db()
    owner_id, vid = fleet_owner_id() if g.current_user["role"] != "admin" else None, None
    if data.get("vehicle_id"):
        v, err = _fleet_vehicle(db, int(data["vehicle_id"]))
        if err:
            return err
        vid, owner_id = v["id"], v["owner_id"]
    if owner_id is None:
        raise ValidationError("Escolha o veículo.", "vehicle_id")
    cur = db.execute("INSERT INTO geofences (owner_id, vehicle_id, name, center_lat, center_lng, radius_m, alert_on, created_by) "
                     "VALUES (?,?,?,?,?,?,?,?)", (owner_id, vid, name, coords[0], coords[1], radius, alert_on, g.current_user["id"]))
    db.commit()
    log_action(g.current_user["id"], "zona_criada", f"id={cur.lastrowid} raio={radius}")
    return jsonify({"id": cur.lastrowid}), 201


@app.delete("/api/gps/geofences/<int:gid>")
@require_roles("admin", "operador")
def delete_geofence(gid):
    db = get_db()
    gf = db.execute("SELECT * FROM geofences WHERE id=? AND active=1", (gid,)).fetchone()
    if not gf or (g.current_user["role"] != "admin" and gf["owner_id"] != fleet_owner_id()):
        return jsonify({"error": "Zona não encontrada."}), 404
    db.execute("UPDATE geofences SET active=0 WHERE id=?", (gid,))     # o histórico de alertas mantém-se
    db.commit()
    log_action(g.current_user["id"], "zona_removida", f"id={gid}")
    return jsonify({"ok": True})


@app.get("/api/gps/alerts")
@require_roles("admin", "operador")
def list_gps_alerts():
    db = get_db()
    q = ("SELECT e.id, e.event, e.created_at, e.booking_id, gf.name AS zone, v.name AS vehicle_name, v.plate "
         "FROM geofence_events e JOIN geofences gf ON gf.id=e.geofence_id JOIN vehicles v ON v.id=e.vehicle_id")
    rows = db.execute(q + " ORDER BY e.id DESC LIMIT 100").fetchall() if g.current_user["role"] == "admin" else \
        db.execute(q + " WHERE gf.owner_id=? ORDER BY e.id DESC LIMIT 100", (fleet_owner_id(),)).fetchall()
    return jsonify([row_to_dict(r) for r in rows])


@app.get("/api/admin/gps/setup")
@require_roles("admin")
def admin_gps_setup():
    """Instruções para ligar um servidor Traccar (sem nunca devolver o segredo)."""
    base = site_base_url()
    db = get_db()
    return jsonify({"traccar_enabled": bool(TRACCAR_WEBHOOK_SECRET),
                    "forward_url": f"{base}/api/integrations/traccar/positions?token=<TRACCAR_WEBHOOK_SECRET>",
                    "retention_days": GPS_RETENTION_DAYS, "stale_minutes": GPS_STALE_MINUTES,
                    "devices": db.execute("SELECT COUNT(*) c FROM gps_devices WHERE status='ativo'").fetchone()["c"],
                    "positions_24h": db.execute("SELECT COUNT(*) c FROM gps_positions WHERE received_at >= ?",
                                                ((datetime.datetime.utcnow() - datetime.timedelta(hours=24)).strftime(
                                                    "%Y-%m-%d %H:%M:%S"),)).fetchone()["c"]})


# ---------------------------------------------------------------------------
# RideMatch Business — gestão da equipa e atribuição de motoristas
# ---------------------------------------------------------------------------
def notify_team(owner_id, title, message, ntype="info", roles=("admin_empresa", "gestor_frota", "operador_reservas")):
    """Notifica o Dono e os funcionários ativos com as funções indicadas."""
    notify(owner_id, title, message, ntype)
    for m in get_db().execute(
            f"SELECT user_id FROM business_members WHERE owner_id=? AND status='ativo' "
            f"AND role IN ({','.join('?' * len(roles))})", (owner_id, *roles)).fetchall():
        notify(m["user_id"], title, message, ntype)


def _team_owner_or_error():
    """Só empresas têm equipa: devolve (owner, erro)."""
    owner = get_db().execute("SELECT * FROM users WHERE id=?", (fleet_owner_id(),)).fetchone()
    if not owner or owner["owner_type"] != "company":
        return None, (jsonify({"error": "A gestão de equipa está disponível para contas de empresa. "
                                        "Mude o tipo de conta em Perfil / Cadastro."}), 409)
    return owner, None


@app.get("/api/business/members")
@require_roles("operador")
def list_team_members():
    owner, err = _team_owner_or_error()
    if err:
        return err
    rows = get_db().execute(
        "SELECT bm.id, bm.role, bm.status, bm.created_at, bm.branch_id, br.name AS branch_name, u.id AS user_id, u.name, "
        "u.email, u.phone FROM business_members bm JOIN users u ON u.id=bm.user_id LEFT JOIN branches br ON br.id=bm.branch_id "
        "WHERE bm.owner_id=? ORDER BY bm.status, u.name", (owner["id"],)).fetchall()
    return jsonify({"company": company_display_name(owner["id"]), "members": [row_to_dict(r) for r in rows],
                    "roles": {k: v for k, v in TEAM_ROLE_LABELS.items() if k != "dono"}})


@app.post("/api/business/members")
@require_roles("operador")
def create_team_member():
    """Cria a conta de um funcionário com uma senha temporária que o responsável lhe entrega.
    A conta fica ligada só a esta empresa e só com as permissões da função escolhida."""
    owner, err = _team_owner_or_error()
    if err:
        return err
    data = request.get_json(force=True, silent=True) or {}
    role = data.get("role")
    if role not in ROLE_PERMISSIONS:
        raise ValidationError("Escolha a função do funcionário.", "role")
    if role == "admin_empresa" and team_context()["role"] != "dono":
        return jsonify({"error": "Só o Dono da empresa pode criar outros administradores."}), 403
    name = v_person_name(data.get("name"))
    email = v_email(data.get("email"))
    phone = v_phone(data.get("phone"))
    password = v_password(data.get("password"))
    db = get_db()
    if db.execute("SELECT 1 FROM users WHERE email=?", (email,)).fetchone():
        raise ValidationError("Já existe uma conta com este email. Use um email só para o trabalho na empresa.", "email")
    cur = db.execute("INSERT INTO users (name,email,password_hash,role,phone,verification_status) VALUES (?,?,?,?,?,?)",
                     (name, email, generate_password_hash(password), "operador", phone, "verified"))
    user_id = cur.lastrowid
    db.execute("INSERT INTO business_members (owner_id,user_id,role,invited_by) VALUES (?,?,?,?)",
               (owner["id"], user_id, role, g.current_user["id"]))
    db.commit()
    log_action(g.current_user["id"], "membro_criado", f"empresa={owner['id']} utilizador={user_id} função={role}")
    company = company_display_name(owner["id"])
    send_email(email, f"Acesso à equipa {company} na RideMatch",
               f"Olá {name},\n\n{g.current_user['name']} adicionou-o à equipa de {company} na RideMatch como "
               f"{TEAM_ROLE_LABELS[role]}.\nEntre com este email e a senha temporária que lhe foi entregue, "
               f"e altere-a em 'Esqueceu a senha?'.\n\n— Equipa RideMatch")
    return jsonify({"id": user_id, "role": role}), 201


@app.put("/api/business/members/<int:member_user_id>")
@require_roles("operador")
def update_team_member(member_user_id):
    owner, err = _team_owner_or_error()
    if err:
        return err
    data = request.get_json(force=True, silent=True) or {}
    db = get_db()
    m = db.execute("SELECT * FROM business_members WHERE user_id=? AND owner_id=?", (member_user_id, owner["id"])).fetchone()
    if not m:
        return jsonify({"error": "Funcionário não encontrado nesta empresa."}), 404
    if member_user_id == g.current_user["id"]:
        return jsonify({"error": "Não pode alterar a sua própria função ou acesso."}), 400
    me = team_context()
    if m["role"] == "admin_empresa" and me["role"] != "dono":
        return jsonify({"error": "Só o Dono da empresa pode alterar administradores."}), 403
    role = data.get("role", m["role"])
    status = data.get("status", m["status"])
    if role not in ROLE_PERMISSIONS or status not in ("ativo", "suspenso"):
        raise ValidationError("Função ou estado inválido.", "role")
    if role == "admin_empresa" and me["role"] != "dono":
        return jsonify({"error": "Só o Dono da empresa pode nomear administradores."}), 403
    branch_id = m["branch_id"]
    if "branch_id" in data:
        branch_id = _branch_of_fleet(db, data.get("branch_id"), owner["id"])
    db.execute("UPDATE business_members SET role=?, status=?, branch_id=? WHERE id=?", (role, status, branch_id, m["id"]))
    if status == "suspenso" or role != "motorista":
        # motorista suspenso ou que mudou de função deixa de ter viagens futuras atribuídas
        db.execute("UPDATE bookings SET assigned_driver_id=NULL WHERE assigned_driver_id=? AND status IN ('pendente','confirmada')",
                   (member_user_id,))
    db.commit()
    log_action(g.current_user["id"], "membro_atualizado", f"utilizador={member_user_id} função={role} estado={status}")
    notify(member_user_id, "Acesso à equipa atualizado",
           f"A sua função em {company_display_name(owner['id'])} é agora: {TEAM_ROLE_LABELS[role]}" + (" (acesso suspenso)." if status == "suspenso" else "."),
           "alerta" if status == "suspenso" else "info")
    return jsonify({"ok": True})


@app.get("/api/business/drivers")
@require_roles("admin", "operador")
def list_team_drivers():
    """Motoristas ativos da empresa (para atribuir a reservas com motorista)."""
    if g.current_user["role"] == "admin":
        return jsonify([])
    rows = get_db().execute(
        "SELECT u.id, u.name, u.phone FROM business_members bm JOIN users u ON u.id=bm.user_id "
        "WHERE bm.owner_id=? AND bm.role='motorista' AND bm.status='ativo' AND u.status='ativo' ORDER BY u.name",
        (fleet_owner_id(),)).fetchall()
    return jsonify([row_to_dict(r) for r in rows])


@app.put("/api/bookings/<int:bid>/driver")
@require_roles("admin", "operador")
def assign_driver(bid):
    """Atribui (ou retira) um motorista da equipa a uma reserva com motorista."""
    data = request.get_json(force=True, silent=True) or {}
    db = get_db()
    booking, err = _booking_for_viewer(db, bid)
    if err:
        return err
    if not booking["with_driver"]:
        return jsonify({"error": "Esta reserva é sem motorista."}), 409
    if booking["status"] not in ("pendente", "confirmada", "em_curso"):
        return jsonify({"error": "Já não é possível atribuir motorista a esta reserva."}), 409
    driver_id = data.get("driver_id")
    if driver_id in (None, "", 0):
        db.execute("UPDATE bookings SET assigned_driver_id=NULL WHERE id=?", (bid,))
        db.commit()
        log_action(g.current_user["id"], "motorista_retirado", f"reserva id={bid}")
        return jsonify({"ok": True, "driver": None})
    driver = db.execute(
        "SELECT u.id, u.name FROM business_members bm JOIN users u ON u.id=bm.user_id WHERE bm.user_id=? "
        "AND bm.owner_id=? AND bm.role='motorista' AND bm.status='ativo'", (int(driver_id), booking["vehicle_owner_id"])).fetchone()
    if not driver:
        raise ValidationError("Escolha um motorista ativo da sua equipa.", "driver_id")
    clash = db.execute(
        "SELECT id FROM bookings WHERE assigned_driver_id=? AND id != ? AND status IN ('pendente','confirmada','em_curso') "
        "AND start_date < ? AND end_date > ? LIMIT 1", (driver["id"], bid, booking["end_date"], booking["start_date"])).fetchone()
    if clash:
        return jsonify({"error": f"{driver['name']} já tem a reserva #{clash['id']} nessas datas."}), 409
    db.execute("UPDATE bookings SET assigned_driver_id=? WHERE id=?", (driver["id"], bid))
    db.commit()
    log_action(g.current_user["id"], "motorista_atribuido", f"reserva id={bid} motorista={driver['id']}")
    notify(driver["id"], "Nova viagem atribuída",
           f"Foi-lhe atribuída a reserva #{bid}: {booking['vehicle_name']} ({booking['plate']}), "
           f"de {booking['start_date']} a {booking['end_date']}. Veja os detalhes em Reservas.", "info")
    return jsonify({"ok": True, "driver": {"id": driver["id"], "name": driver["name"]}})


@app.get("/api/calendar")
@require_roles("admin", "operador")
def occupancy_calendar():
    """Calendário da frota. ?month=AAAA-MM (vista mensal) ou ?from=…&to=… (semana/dia, até 62 dias).
    Inclui reservas, bloqueios, estado do veículo e conflitos de disponibilidade (só da frota de quem pede)."""
    today = datetime.date.today()
    month = request.args.get("month")
    if request.args.get("from"):
        try:
            p_from = datetime.date.fromisoformat(request.args["from"])
            p_to = datetime.date.fromisoformat(request.args.get("to") or request.args["from"])
        except ValueError:
            raise ValidationError("Datas inválidas.", "from")
        if p_to < p_from or (p_to - p_from).days > 61:
            raise ValidationError("Escolha um intervalo de 1 a 62 dias.", "to")
        month = p_from.strftime("%Y-%m")
    else:
        if not month or not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month):
            month = today.strftime("%Y-%m")
        year, mon = map(int, month.split("-"))
        p_from = datetime.date(year, mon, 1)
        p_to = datetime.date(year, mon, calendar_module.monthrange(year, mon)[1])
    db = get_db()
    if g.current_user["role"] == "operador":
        vehicles = db.execute("SELECT id, name, marca, plate, category, status, approval_status FROM vehicles WHERE owner_id=? "
                              "ORDER BY name", (fleet_owner_id(),)).fetchall()
    else:
        vehicles = db.execute("SELECT id, name, marca, plate, category, status, approval_status FROM vehicles ORDER BY name").fetchall()
    f, t = p_from.isoformat(), p_to.isoformat()
    vids = [v["id"] for v in vehicles] or [0]
    marks = ",".join("?" * len(vids))
    bookings = db.execute(
        f"""SELECT b.id, b.vehicle_id, b.start_date, b.end_date, b.status, b.owner_decision, b.with_driver,
                   u.name AS customer_name, CASE WHEN b.status='pendente' AND COALESCE(b.source,'online')='online' THEN NULL ELSE u.phone END AS customer_phone
           FROM bookings b JOIN users u ON u.id=b.user_id
           WHERE b.vehicle_id IN ({marks}) AND b.status IN ('pendente','confirmada','em_curso','concluida')
             AND b.start_date <= ? AND b.end_date >= ?""", vids + [t, f]).fetchall()
    by_vehicle, blocks_by_vehicle = {}, {}
    for b in bookings:
        by_vehicle.setdefault(b["vehicle_id"], []).append(row_to_dict(b))
    for bl in db.execute(f"SELECT id, vehicle_id, start_date, end_date, reason, notes FROM vehicle_blocks "
                         f"WHERE vehicle_id IN ({marks}) AND start_date <= ? AND end_date >= ?", vids + [t, f]).fetchall():
        blocks_by_vehicle.setdefault(bl["vehicle_id"], []).append(row_to_dict(bl))
    out, conflicts = [], []
    for v in vehicles:
        vb, vbl = by_vehicle.get(v["id"], []), blocks_by_vehicle.get(v["id"], [])
        vc = fleet_find_conflicts(vb, vbl, v["status"], today)
        for c in vc:
            c.update({"vehicle_id": v["id"], "vehicle": f"{v['marca'] or ''} {v['name']}".strip(), "plate": v["plate"]})
        conflicts += vc
        out.append({"id": v["id"], "name": v["name"], "marca": v["marca"], "plate": v["plate"], "category": v["category"],
                    "status": v["status"], "published": v["approval_status"] == "approved",
                    "bookings": vb, "blocks": vbl, "conflicts": len(vc)})
    return jsonify({"month": month, "from": f, "to": t, "days_in_month": (p_to - p_from).days + 1 if request.args.get("from")
                    else calendar_module.monthrange(p_from.year, p_from.month)[1],
                    "today": today.isoformat(), "vehicles": out, "conflicts": conflicts})


# ---------------------------------------------------------------------------
# Fase C — Faturas (services/invoices.py). Sem gateway: o Dono fatura ao cliente com os SEUS dados de pagamento;
# a RideMatch (emissor 0) fatura às empresas a mensalidade e passa recibos dos carregamentos de saldo.
# ---------------------------------------------------------------------------
INVOICE_LOCK = 7303


def billing_profile(db, owner_id):
    row = db.execute("SELECT profile FROM owner_billing WHERE owner_id=?", (owner_id,)).fetchone()
    try:
        saved = json.loads(row["profile"]) if row else {}
    except ValueError:
        saved = {}
    prof = dict(inv_svc.default_profile(), **saved)
    prof["payment"] = dict(inv_svc.default_profile()["payment"], **(prof.get("payment") or {}))
    return prof


def owner_issuer(db, owner_id, profile=None):
    """Dados do emitente (Dono) como aparecem na fatura: firma, NUIT, morada e contactos."""
    r = db.execute("SELECT u.name, u.nuit, u.phone, u.email, u.address, u.city, c.legal_name, c.trade_name, "
                   "c.nuit AS company_nuit, c.address AS company_address, c.city AS company_city "
                   "FROM users u LEFT JOIN companies c ON c.owner_id=u.id WHERE u.id=?", (owner_id,)).fetchone()
    profile = profile or billing_profile(db, owner_id)
    name = (r["legal_name"] or r["name"]) if r else "—"
    if r and r["trade_name"] and r["legal_name"] and r["trade_name"] != r["legal_name"]:
        name = f"{r['legal_name']} ({r['trade_name']})"
    address = profile.get("address") or (r and (", ".join(x for x in (r["company_address"] or r["address"],
                                                                      r["company_city"] or r["city"]) if x))) or ""
    contact = " · ".join(x for x in ((r["phone"] if r else None),
                                      (r["email"] if r and not str(r["email"]).endswith("ridematch.invalid") else None)) if x)
    return {"name": name, "nuit": (r["company_nuit"] or r["nuit"]) if r else None, "address": address, "contact": contact}


def ridematch_issuer():
    try:
        d = json.loads(meta_get("ridematch_company", "{}") or "{}")
    except ValueError:
        d = {}
    return {"name": d.get("name") or "RideMatch", "nuit": d.get("nuit") or "", "address": d.get("address") or "",
            "contact": d.get("contact") or ""}


def _create_invoice(db, issuer_id, series, kind, customer, lines, vat_mode, vat_rate, payment, notes=None,
                    booking_id=None, period=None, topup_id=None, due_days=0, status="emitida", paid=None, issuer=None):
    """Numera e grava a fatura dentro de um bloqueio (dois pedidos ao mesmo tempo nunca têm o mesmo número).
    O chamador faz o commit."""
    today = _local_now().date()
    db.lock(INVOICE_LOCK, issuer_id)
    seq = db.execute("SELECT COALESCE(MAX(seq),0)+1 AS n FROM invoices WHERE issuer_id=? AND series=? AND year=?",
                     (issuer_id, series, today.year)).fetchone()["n"]
    tot = inv_svc.totals(lines, vat_mode, vat_rate)
    issuer = issuer or (ridematch_issuer() if issuer_id == inv_svc.RIDEMATCH_ISSUER else owner_issuer(db, issuer_id))
    paid = paid or {}
    cur = db.execute(
        "INSERT INTO invoices (issuer_id, series, year, seq, number, kind, booking_id, customer_id, customer_name, "
        "customer_nuit, customer_address, customer_contact, issuer_json, payment_json, lines_json, subtotal, vat_mode, "
        "vat_rate, vat_amount, total, issue_date, due_date, notes, period, topup_id, status, paid_at, paid_method, "
        "paid_reference, paid_by, created_by) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (issuer_id, series, today.year, seq, inv_svc.number(series, today.year, seq), kind, booking_id,
         customer.get("id"), customer["name"], customer.get("nuit") or None, customer.get("address") or None,
         customer.get("contact") or None, json.dumps(issuer), json.dumps(payment or {}), json.dumps(lines),
         tot["subtotal"], vat_mode if tot["vat_rate"] else "sem", tot["vat_rate"], tot["vat_amount"], tot["total"],
         today.isoformat(), inv_svc.due_date(today, due_days) if status != "paga" else None, notes, period, topup_id,
         status, paid.get("at"), paid.get("method"), paid.get("reference"), paid.get("by"),
         g.current_user["id"] if g.get("current_user") is not None else None))
    return cur.lastrowid, inv_svc.number(series, today.year, seq), tot["total"]


def invoice_dict(row):
    d = row_to_dict(row)
    for k, default in (("lines_json", []), ("issuer_json", {}), ("payment_json", {})):
        try:
            d[k[:-5]] = json.loads(d.pop(k) or "null") or default
        except ValueError:
            d[k[:-5]] = default
    d["title"] = inv_svc.SERIES_TITLES.get(d["series"], "Fatura")
    d["status_label"] = inv_svc.STATUS_LABELS.get(d["status"], d["status"])
    d["kind_label"] = inv_svc.KIND_LABELS.get(d["kind"], d["kind"])
    d["from_ridematch"] = d["issuer_id"] == inv_svc.RIDEMATCH_ISSUER
    d["overdue"] = d["status"] == "emitida" and bool(d.get("due_date")) and d["due_date"] < _local_now().date().isoformat()
    return d


def _invoice_for_viewer(db, iid):
    """Quem pode ver uma fatura: o Admin; a equipa do Dono que a emitiu (com a permissão de faturas); a empresa a
    quem a RideMatch faturou; o cliente a quem o Dono faturou. Nunca outra empresa ou outro cliente."""
    row = db.execute("SELECT * FROM invoices WHERE id=?", (iid,)).fetchone()
    if not row:
        return None, (jsonify({"error": "Fatura não encontrada."}), 404)
    user = g.current_user
    if user["role"] == "admin":
        return row, None
    if user["role"] == "operador":
        oid = fleet_owner_id()
        if row["issuer_id"] == oid and row["issuer_id"] != inv_svc.RIDEMATCH_ISSUER and has_perm("invoices"):
            return row, None
        if row["issuer_id"] == inv_svc.RIDEMATCH_ISSUER and row["customer_id"] == oid and has_perm("invoices"):
            return row, None
    if user["role"] == "cliente" and row["issuer_id"] != inv_svc.RIDEMATCH_ISSUER and row["customer_id"] == user["id"]:
        return row, None
    return None, (jsonify({"error": "Esta fatura não lhe pertence."}), 403)


def _inv_error(e):
    raise ValidationError(str(e), e.field)


@app.get("/api/owner/billing-profile")
@require_roles("operador")
def owner_billing_get():
    db = get_db()
    oid = fleet_owner_id()
    prof = billing_profile(db, oid)
    return jsonify({"profile": prof, "issuer": owner_issuer(db, oid, prof), "vat_modes": inv_svc.VAT_MODES,
                    "has_payment": inv_svc.has_payment(prof["payment"]),
                    "can_edit": not team_context()["member"]})


@app.put("/api/owner/billing-profile")
@require_roles("operador")
def owner_billing_set():
    """Dados de pagamento e regras das faturas. Só o responsável da conta muda para onde vai o dinheiro."""
    if team_context()["member"]:
        return jsonify({"error": "Só o responsável da conta pode mudar os dados de pagamento das faturas."}), 403
    data = request.get_json(force=True, silent=True) or {}
    db = get_db()
    oid = g.current_user["id"]
    try:
        prof = inv_svc.clean_profile(data, billing_profile(db, oid))
    except inv_svc.InvoiceError as e:
        _inv_error(e)
    db.execute("INSERT INTO owner_billing (owner_id, profile, updated_at) VALUES (?, ?, datetime('now')) "
               "ON CONFLICT (owner_id) DO UPDATE SET profile=EXCLUDED.profile, updated_at=EXCLUDED.updated_at",
               (oid, json.dumps(prof)))
    db.commit()
    log_action(oid, "faturacao_perfil", json.dumps({"vat_mode": prof["vat_mode"], "due_days": prof["due_days"],
                                                     "pagamento": inv_svc.has_payment(prof["payment"])}))
    return jsonify({"ok": True, "profile": prof, "has_payment": inv_svc.has_payment(prof["payment"])})


@app.get("/api/owner/invoices")
@require_roles("operador")
def owner_invoices():
    db = get_db()
    oid = fleet_owner_id()
    status = request.args.get("status")
    sql = ("SELECT i.*, (SELECT v.name FROM bookings b JOIN vehicles v ON v.id=b.vehicle_id WHERE b.id=i.booking_id) AS vehicle_name "
           "FROM invoices i WHERE i.issuer_id=? AND i.issuer_id<>0")
    args = [oid]
    if status in inv_svc.STATUS_LABELS:
        sql += " AND i.status=?"
        args.append(status)
    rows = [invoice_dict(r) for r in db.execute(sql + " ORDER BY i.id DESC LIMIT 300", tuple(args)).fetchall()]
    open_ = [r for r in rows if r["status"] in ("emitida", "pagamento_declarado")]
    requested = db.execute(
        "SELECT b.id, b.invoice_requested_at, b.invoice_name, u.name AS customer_name, v.name AS vehicle_name "
        "FROM bookings b JOIN vehicles v ON v.id=b.vehicle_id JOIN users u ON u.id=b.user_id "
        "WHERE v.owner_id=? AND b.invoice_requested_at IS NOT NULL AND NOT EXISTS (SELECT 1 FROM invoices i "
        "WHERE i.booking_id=b.id AND i.kind='aluguer' AND i.status<>'anulada') ORDER BY b.invoice_requested_at", (oid,)).fetchall()
    prof = billing_profile(db, oid)
    return jsonify({"invoices": rows, "status_labels": inv_svc.STATUS_LABELS, "pay_methods": inv_svc.PAY_METHODS,
                    "to_receive": round(sum(r["total"] for r in open_), 2), "open_count": len(open_),
                    "overdue_count": sum(1 for r in rows if r["overdue"]),
                    "requested": [row_to_dict(r) for r in requested], "has_payment": inv_svc.has_payment(prof["payment"])})


def _booking_invoice_customer(b, data=None):
    """Cliente da fatura: o que o cliente pediu (nome/NUIT/morada para a fatura) ou os dados da conta."""
    data = data or {}
    u = get_db().execute("SELECT name, nuit, address, city, phone, email FROM users WHERE id=?", (b["user_id"],)).fetchone()
    email = u["email"] if u and not str(u["email"]).endswith("ridematch.invalid") else None
    bc = get_db().execute("SELECT * FROM business_clients WHERE id=?", (b["business_client_id"],)).fetchone() \
        if b["business_client_id"] else None
    if bc:
        return {"id": b["user_id"], "name": data.get("name") or bc["name"],
                "nuit": data.get("nuit") if "nuit" in data else bc["nuit"],
                "address": data.get("address") if "address" in data else (bc["address"] or ""),
                "contact": " · ".join(x for x in (bc["contact_name"], bc["phone"], bc["email"]) if x),
                "business_client_id": bc["id"], "payment_terms_days": bc["payment_terms_days"]}
    return {"id": b["user_id"],
            "name": data.get("name") or b["invoice_name"] or (u["name"] if u else b["customer_name"]),
            "nuit": data.get("nuit") if "nuit" in data else (b["invoice_nuit"] or (u["nuit"] if u else None)),
            "address": data.get("address") if "address" in data else (b["invoice_address"] or (u and ", ".join(
                x for x in (u["address"], u["city"]) if x)) or ""),
            "contact": " · ".join(x for x in ((u["phone"] if u else None), email) if x)}


INVOICEABLE = ("confirmada", "em_curso", "concluida")


@app.get("/api/bookings/<int:bid>/invoice-draft")
@require_roles("operador")
def booking_invoice_draft(bid):
    """Fatura sugerida para uma reserva: linhas do aluguer + extras do fecho, cliente e dados de pagamento."""
    db = get_db()
    b, err = _booking_for_viewer(db, bid)
    if err:
        return err
    existing = db.execute("SELECT id, number FROM invoices WHERE booking_id=? AND kind='aluguer' AND status<>'anulada'",
                          (bid,)).fetchone()
    try:
        extras = json.loads(b["extras_json"] or "{}").get("lines", [])
    except ValueError:
        extras = []
    oid = fleet_owner_id()
    prof = billing_profile(db, oid)
    return jsonify({"existing": row_to_dict(existing) if existing else None, "allowed": b["status"] in INVOICEABLE,
                    "lines": inv_svc.booking_lines(b, f"{b['vehicle_name']} ({b['plate']})" if b["plate"] else b["vehicle_name"], extras,
                                                   [row_to_dict(x) for x in db.execute("SELECT * FROM booking_extras WHERE booking_id=? "
                                                                                     "ORDER BY kind, id", (bid,)).fetchall()]),
                    "customer": _booking_invoice_customer(b), "requested": bool(b["invoice_requested_at"]),
                    "profile": prof, "issuer": owner_issuer(db, oid, prof), "vat_modes": inv_svc.VAT_MODES,
                    "has_payment": inv_svc.has_payment(prof["payment"]),
                    "deposit_note": float(b["deposit_amount"] or 0) > 0})


@app.post("/api/bookings/<int:bid>/invoice")
@require_roles("operador")
def booking_invoice_create(bid):
    db = get_db()
    b, err = _booking_for_viewer(db, bid)
    if err:
        return err
    if b["status"] not in INVOICEABLE:
        return jsonify({"error": "Só se fatura uma reserva confirmada, em curso ou concluída."}), 409
    data = request.get_json(force=True, silent=True) or {}
    cust_in = data.get("customer") if isinstance(data.get("customer"), dict) else {}
    name = clean_text(cust_in.get("name"), 120)
    if len(name) < 2:
        raise ValidationError("Indique o nome do cliente na fatura.", "customer_name")
    nuit = v_document("nuit", cust_in.get("nuit"), "customer_nuit", required=False)
    customer = _booking_invoice_customer(b, {"name": name, "nuit": nuit, "address": clean_text(cust_in.get("address"), 160)})
    try:
        lines = inv_svc.clean_lines(data.get("lines"))
    except inv_svc.InvoiceError as e:
        _inv_error(e)
    oid = fleet_owner_id()
    prof = billing_profile(db, oid)
    tot = inv_svc.totals(lines, prof["vat_mode"], prof["vat_rate"])
    if tot["total"] <= 0:
        raise ValidationError("O total da fatura tem de ser maior que zero.", "lines")
    notes = "\n".join(x for x in (clean_text(data.get("notes"), 300), prof.get("note"),
                                  f"Reserva RM-{bid:06d}. A caução não está incluída nesta fatura." if float(b["deposit_amount"] or 0) > 0
                                  else f"Reserva RM-{bid:06d}.") if x)
    try:
        due = customer.get("payment_terms_days") if customer.get("business_client_id") else prof["due_days"]
        iid, number, total = _create_invoice(db, oid, "FT", "aluguer", customer, lines, prof["vat_mode"], prof["vat_rate"],
                                             prof["payment"], notes=notes, booking_id=bid, due_days=due)
        booking_event(db, bid, "fatura", f"Fatura {number} emitida (MT {total:.2f})")
        db.commit()
    except DB_INTEGRITY_ERROR:
        db.rollback()
        return jsonify({"error": "Esta reserva já tem uma fatura. Anule-a primeiro se precisar de emitir outra."}), 409
    log_action(g.current_user["id"], "fatura_emitida", f"{number} reserva={bid} MT {total:.2f}")
    notify(b["user_id"], f"Fatura {number}", f"{company_display_name(oid)} emitiu a fatura da sua reserva: "
           f"MT {total:,.2f}. Pode descarregá-la em Minhas reservas.".replace(",", " "), "info")
    return jsonify({"id": iid, "number": number, "total": total}), 201


@app.post("/api/invoices/<int:iid>/pay")
@require_roles("operador", "admin")
def invoice_mark_paid(iid):
    """Marcar como paga: o Dono nas suas faturas (dinheiro recebido por M-Pesa, numerário…); o Admin nas da RideMatch,
    depois de ver o valor no extrato."""
    db = get_db()
    row, err = _invoice_for_viewer(db, iid)
    if err:
        return err
    mine = g.current_user["role"] == "operador" and row["issuer_id"] == fleet_owner_id() and row["issuer_id"] != 0
    if not (mine or (g.current_user["role"] == "admin" and row["issuer_id"] == inv_svc.RIDEMATCH_ISSUER)):
        return jsonify({"error": "Só quem emitiu a fatura pode confirmar o pagamento."}), 403
    data = request.get_json(force=True, silent=True) or {}
    method = data.get("method") or row["declared_method"]
    if method not in inv_svc.PAY_METHODS:
        raise ValidationError("Escolha como recebeu o pagamento.", "method")
    ref = clean_text(data.get("reference") or row["declared_reference"] or "", 60) or None
    db.lock(INVOICE_LOCK + 1, iid)
    fresh = db.execute("SELECT status FROM invoices WHERE id=?", (iid,)).fetchone()
    if fresh["status"] not in ("emitida", "pagamento_declarado"):
        db.rollback()
        return jsonify({"error": "Esta fatura já está " + inv_svc.STATUS_LABELS.get(fresh["status"], "").lower() + "."}), 409
    now = datetime.datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
    db.execute("UPDATE invoices SET status='paga', paid_at=?, paid_method=?, paid_reference=?, paid_by=? WHERE id=?",
               (now, method, ref, g.current_user["id"], iid))
    if row["booking_id"]:
        booking_event(db, row["booking_id"], "fatura", f"Fatura {row['number']} paga ({inv_svc.PAY_METHODS[method]})")
    db.commit()
    log_action(g.current_user["id"], "fatura_paga", f"{row['number']} emissor={row['issuer_id']} {method} {ref or ''}")
    if row["issuer_id"] == inv_svc.RIDEMATCH_ISSUER and row["customer_id"]:
        notify(row["customer_id"], "Pagamento confirmado", f"A RideMatch confirmou o pagamento da {row['number']}. Obrigado!", "sucesso")
    return jsonify({"ok": True, "status": "paga"})


@app.post("/api/invoices/<int:iid>/cancel")
@require_roles("operador", "admin")
def invoice_cancel(iid):
    db = get_db()
    row, err = _invoice_for_viewer(db, iid)
    if err:
        return err
    mine = g.current_user["role"] == "operador" and row["issuer_id"] == fleet_owner_id() and row["issuer_id"] != 0
    if not (mine or (g.current_user["role"] == "admin" and row["issuer_id"] == inv_svc.RIDEMATCH_ISSUER)):
        return jsonify({"error": "Só quem emitiu a fatura a pode anular."}), 403
    if row["kind"] == "carregamento":
        return jsonify({"error": "Os recibos de carregamento não se anulam (use um ajuste no saldo)."}), 409
    reason = clean_text((request.get_json(force=True, silent=True) or {}).get("reason"), 200)
    if len(reason) < 3:
        raise ValidationError("Indique o motivo da anulação.", "reason")
    db.lock(INVOICE_LOCK + 1, iid)
    fresh = db.execute("SELECT status FROM invoices WHERE id=?", (iid,)).fetchone()
    if fresh["status"] == "paga":
        db.rollback()
        return jsonify({"error": "Uma fatura paga não se anula."}), 409
    if fresh["status"] == "anulada":
        db.rollback()
        return jsonify({"error": "Esta fatura já está anulada."}), 409
    db.execute("UPDATE invoices SET status='anulada', cancelled_at=?, cancel_reason=? WHERE id=?",
               (datetime.datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"), reason, iid))
    if row["booking_id"]:
        booking_event(db, row["booking_id"], "fatura", f"Fatura {row['number']} anulada: {reason}")
    db.commit()
    log_action(g.current_user["id"], "fatura_anulada", f"{row['number']} emissor={row['issuer_id']}: {reason}")
    if row["customer_id"]:
        notify(row["customer_id"], f"Fatura {row['number']} anulada", f"Motivo: {reason}", "info")
    return jsonify({"ok": True, "status": "anulada"})


@app.get("/api/invoices/<int:iid>/pdf")
@require_roles("operador", "admin", "cliente")
def invoice_pdf(iid):
    db = get_db()
    row, err = _invoice_for_viewer(db, iid)
    if err:
        return err
    d = invoice_dict(row)
    paid_info = None
    if d["status"] == "paga":
        paid_info = f"recebido em {fmt_dt_pt(d['paid_at'])[:10]} por {inv_svc.PAY_METHODS.get(d['paid_method'], d['paid_method'] or '—')}" \
                    + (f" (ref. {d['paid_reference']})" if d.get("paid_reference") else "")
    elif d["status"] == "anulada":
        paid_info = f"fatura anulada em {fmt_dt_pt(d['cancelled_at'])[:10]}: {d['cancel_reason']}"
    pdf = reports_pdf.invoice_pdf({
        "title": d["title"], "number": d["number"], "issue_date": fmt_dt_pt(d["issue_date"]),
        "due_date": fmt_dt_pt(d["due_date"]) if d.get("due_date") and d["status"] != "paga" else None,
        "status": d["status"], "status_label": d["status_label"], "issuer": d["issuer"],
        "customer": {"name": d["customer_name"], "nuit": d["customer_nuit"], "address": d["customer_address"],
                     "contact": d["customer_contact"]},
        "lines": d["lines"], "subtotal": d["subtotal"], "vat_rate": d["vat_rate"], "vat_amount": d["vat_amount"],
        "vat_mode_label": "Sem IVA." if d["vat_mode"] == "sem" else None, "total": d["total"], "payment": d["payment"],
        "notes": d.get("notes"), "ridematch": d["from_ridematch"], "paid_info": paid_info,
        "logo": None if d["from_ridematch"] else _logo_bytes(db, row["issuer_id"]),
        "footer": f"{d['title']} {d['number']} · " + ("RideMatch" if d["from_ridematch"]
                                                      else f"emitida por {d['issuer'].get('name')} através da RideMatch")})
    log_action(g.current_user["id"], "fatura_pdf", d["number"])
    return _pdf_response(f"{d['title'].lower()}_{d['number'].replace(' ', '_').replace('/', '-')}.pdf", pdf)


# --- cliente: pedir fatura e ver as suas faturas
@app.post("/api/bookings/<int:bid>/invoice-request")
@require_roles("cliente")
def booking_invoice_request(bid):
    db = get_db()
    b, err = _booking_for_viewer(db, bid)
    if err:
        return err
    if b["status"] not in INVOICEABLE:
        return jsonify({"error": "Pode pedir a fatura depois de a reserva estar confirmada."}), 409
    if db.execute("SELECT 1 FROM invoices WHERE booking_id=? AND kind='aluguer' AND status<>'anulada'", (bid,)).fetchone():
        return jsonify({"error": "A fatura desta reserva já foi emitida — está em Minhas reservas."}), 409
    data = request.get_json(force=True, silent=True) or {}
    name = clean_text(data.get("name"), 120) or None
    nuit = v_document("nuit", data.get("nuit"), "nuit", required=False)
    address = clean_text(data.get("address"), 160) or None
    first = not b["invoice_requested_at"]
    db.execute("UPDATE bookings SET invoice_requested_at=COALESCE(invoice_requested_at, ?), invoice_name=?, invoice_nuit=?, "
               "invoice_address=? WHERE id=?", (datetime.datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"), name, nuit, address, bid))
    booking_event(db, bid, "fatura", "Cliente pediu fatura" + (f" em nome de {name}" if name else "") + (f" (NUIT {nuit})" if nuit else ""))
    db.commit()
    if first:
        notify(b["vehicle_owner_id"], "Pedido de fatura", f"{b['customer_name']} pediu a fatura da reserva RM-{bid:06d} "
               f"({b['vehicle_name']}). Emita-a em Reservas → Mais → Emitir fatura.", "alerta")
    return jsonify({"ok": True})


@app.get("/api/my/invoices")
@require_roles("cliente")
def my_invoices():
    rows = get_db().execute("SELECT * FROM invoices WHERE customer_id=? AND issuer_id<>0 ORDER BY id DESC",
                            (g.current_user["id"],)).fetchall()
    return jsonify({"invoices": [invoice_dict(r) for r in rows]})


# --- RideMatch → empresas: faturas de mensalidade e recibos dos carregamentos
@app.get("/api/owner/ridematch-invoices")
@require_roles("operador")
def owner_ridematch_invoices():
    db = get_db()
    rows = db.execute("SELECT * FROM invoices WHERE issuer_id=0 AND customer_id=? ORDER BY id DESC LIMIT 100",
                      (fleet_owner_id(),)).fetchall()
    return jsonify({"invoices": [invoice_dict(r) for r in rows], "payment_details": _payment_details(),
                    "methods": cr.TOPUP_METHODS, "can_declare": not team_context()["member"]})


@app.post("/api/invoices/<int:iid>/declare")
@require_roles("operador")
def invoice_declare_payment(iid):
    """A empresa avisa que pagou a fatura da RideMatch (com a referência). Só fica paga quando um Admin confirmar."""
    if team_context()["member"]:
        return jsonify({"error": "Só o responsável da conta pode registar pagamentos à RideMatch."}), 403
    db = get_db()
    row, err = _invoice_for_viewer(db, iid)
    if err:
        return err
    if row["issuer_id"] != inv_svc.RIDEMATCH_ISSUER:
        return jsonify({"error": "Só as faturas da RideMatch se pagam por aqui."}), 409
    if row["status"] != "emitida":
        return jsonify({"error": "Esta fatura já não está por pagar."}), 409
    data = request.get_json(force=True, silent=True) or {}
    method = data.get("method")
    if method not in cr.TOPUP_METHODS:
        raise ValidationError("Escolha como pagou.", "method")
    ref = re.sub(r"\s+", "", str(data.get("reference") or "")).upper()[:40]
    if len(ref) < 4:
        raise ValidationError("Indique a referência/código da transação.", "reference")
    db.execute("UPDATE invoices SET status='pagamento_declarado', declared_at=?, declared_method=?, declared_reference=? "
               "WHERE id=? AND status='emitida'", (datetime.datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"), method, ref, iid))
    db.commit()
    log_action(g.current_user["id"], "fatura_pagamento_declarado", f"{row['number']} {method} {ref}")
    for adm in db.execute("SELECT id FROM users WHERE role='admin' AND status='ativo'").fetchall():
        notify(adm["id"], "Pagamento de fatura por confirmar", f"{g.current_user['name']}: {row['number']} — "
               f"MT {row['total']:,.2f} por {cr.TOPUP_METHODS[method]} (ref. {ref}).".replace(",", " "), "alerta")
    return jsonify({"ok": True, "status": "pagamento_declarado"})


def issue_topup_receipt(db, topup):
    """Recibo da RideMatch para um carregamento confirmado (já pago). Um só por carregamento."""
    if db.execute("SELECT 1 FROM invoices WHERE topup_id=? AND kind='carregamento'", (topup["id"],)).fetchone():
        return None
    u = db.execute("SELECT name FROM users WHERE id=?", (topup["owner_id"],)).fetchone()
    customer = {"id": topup["owner_id"], **{k: v for k, v in owner_issuer(db, topup["owner_id"]).items() if k != "name"},
                "name": company_display_name(topup["owner_id"]) or (u["name"] if u else "—")}
    method = cr.TOPUP_METHODS.get(topup["method"], topup["method"])
    lines = [{"description": f"Carregamento de saldo RideMatch ({method}, ref. {topup['reference']})", "qty": 1,
              "unit_price": round(float(topup["amount"]), 2), "amount": round(float(topup["amount"]), 2)}]
    iid, number, _ = _create_invoice(
        db, inv_svc.RIDEMATCH_ISSUER, "RC", "carregamento", customer, lines, "sem", 0, {}, topup_id=topup["id"],
        notes="Valor creditado no saldo pré-pago da RideMatch, usado para as comissões das reservas que vêm da plataforma.",
        status="paga", paid={"at": datetime.datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"), "method": topup["method"],
                             "reference": topup["reference"], "by": g.current_user["id"]})
    return number


def _plan_invoice_candidates(db, period):
    """Empresas com plano de mensalidade, frota, escalão e valor do mês (None = por definir) e se já foi faturado."""
    out = []
    for o in db.execute("SELECT u.id, u.name, u.owner_type, u.founding_partner FROM users u WHERE u.role='operador' "
                        "AND u.status='ativo' AND NOT EXISTS (SELECT 1 FROM business_members bm WHERE bm.user_id=u.id) "
                        "ORDER BY u.id").fetchall():
        _, plan = owner_plan(db, o["id"])
        if not plan or plan.get("billing_model") != "mensalidade":
            continue
        fleet = db.execute("SELECT COUNT(*) c FROM vehicles WHERE owner_id=? AND status<>'inativo'", (o["id"],)).fetchone()["c"]
        price, tier = plan_monthly_for(plan, fleet)
        done = db.execute("SELECT number, status FROM invoices WHERE customer_id=? AND period=? AND kind='mensalidade' "
                          "AND status<>'anulada'", (o["id"], period)).fetchone()
        out.append({"owner_id": o["id"], "name": company_display_name(o["id"]) or o["name"], "plan": plan["name"],
                    "fleet_size": fleet, "tier": tier, "price": price, "founding_partner": bool(o["founding_partner"]),
                    "invoice": row_to_dict(done) if done else None})
    return out


@app.get("/api/admin/invoices")
@require_roles("admin")
def admin_invoices():
    db = get_db()
    period = request.args.get("period") or _local_now().strftime("%Y-%m")
    try:
        period = inv_svc.clean_period(period)
    except inv_svc.InvoiceError as e:
        _inv_error(e)
    rows = db.execute("SELECT * FROM invoices WHERE issuer_id=0 ORDER BY CASE status WHEN 'pagamento_declarado' THEN 0 "
                      "WHEN 'emitida' THEN 1 ELSE 2 END, id DESC LIMIT 200").fetchall()
    return jsonify({"invoices": [invoice_dict(r) for r in rows], "billing_active": billing_active(), "period": period,
                    "period_label": inv_svc.period_label(period), "candidates": _plan_invoice_candidates(db, period),
                    "company": ridematch_issuer(), "payment_details": _payment_details(), "pay_methods": inv_svc.PAY_METHODS,
                    "status_labels": inv_svc.STATUS_LABELS})


@app.put("/api/admin/ridematch-company")
@require_roles("admin")
def admin_ridematch_company():
    data = request.get_json(force=True, silent=True) or {}
    nuit = v_document("nuit", data.get("nuit"), "nuit", required=False)
    clean = {"name": clean_text(data.get("name"), 120) or "RideMatch", "nuit": nuit or "",
             "address": clean_text(data.get("address"), 160), "contact": clean_text(data.get("contact"), 120)}
    meta_set("ridematch_company", json.dumps(clean))
    get_db().commit()
    log_action(g.current_user["id"], "ridematch_dados_faturacao", json.dumps(clean))
    return jsonify({"ok": True, "company": clean})


@app.post("/api/admin/plan-invoices")
@require_roles("admin")
def admin_plan_invoices():
    """Emitir as faturas de mensalidade de um mês. Só com a faturação ATIVA (cobranças autorizadas)."""
    if not billing_active():
        return jsonify({"error": "As faturas de mensalidade só podem ser emitidas com a faturação ativa."}), 409
    data = request.get_json(force=True, silent=True) or {}
    try:
        period = inv_svc.clean_period(data.get("period"))
    except inv_svc.InvoiceError as e:
        _inv_error(e)
    wanted = {int(x) for x in (data.get("owner_ids") or []) if str(x).isdigit()}
    if not wanted:
        raise ValidationError("Escolha pelo menos uma empresa.", "owner_ids")
    db = get_db()
    pay = _payment_details()
    try:
        due_days = int(data.get("due_days") if data.get("due_days") not in (None, "") else 10)
    except (TypeError, ValueError):
        due_days = 10
    due_days = min(max(due_days, 0), 60)
    issued, skipped = [], []
    for c in _plan_invoice_candidates(db, period):
        if c["owner_id"] not in wanted:
            continue
        if c["invoice"]:
            skipped.append(f"{c['name']}: já faturado ({c['invoice']['number']})")
            continue
        if not c["price"]:
            skipped.append(f"{c['name']}: mensalidade por definir para {c['tier'] or 'esta frota'}")
            continue
        customer = {"id": c["owner_id"], **{k: v for k, v in owner_issuer(db, c["owner_id"]).items() if k != "name"},
                    "name": c["name"]}
        lines = [{"description": f"Mensalidade do plano {c['plan']} — {inv_svc.period_label(period)} ({c['tier']})",
                  "qty": 1, "unit_price": float(c["price"]), "amount": float(c["price"])}]
        try:
            iid, number, total = _create_invoice(db, inv_svc.RIDEMATCH_ISSUER, "FT", "mensalidade", customer, lines, "sem", 0,
                                                 pay, period=period, due_days=due_days,
                                                 notes="Pague por M-Pesa, e-Mola ou transferência e registe a referência em "
                                                       "Faturas → Da RideMatch, para confirmarmos.")
            db.commit()
        except DB_INTEGRITY_ERROR:
            db.rollback()
            skipped.append(f"{c['name']}: já faturado")
            continue
        issued.append(number)
        notify(c["owner_id"], f"Fatura {number} da RideMatch", f"Mensalidade de {inv_svc.period_label(period)}: "
               f"MT {total:,.2f}. Veja como pagar em Faturas → Da RideMatch.".replace(",", " "), "alerta")
    log_action(g.current_user["id"], "faturas_mensalidade", f"{period}: {len(issued)} emitidas")
    return jsonify({"issued": issued, "skipped": skipped})


# ---------------------------------------------------------------------------
# Marketplace: saldo e payouts dos Donos
# ---------------------------------------------------------------------------

@app.get("/api/owner/profile")
@require_roles("operador")
def owner_profile_get():
    db = get_db()
    u = row_to_dict(g.current_user)
    for k in ("password_hash", "reset_token", "reset_token_expires"):
        u.pop(k, None)
    company = None
    if u["owner_type"] == "company":
        company = row_to_dict(db.execute("SELECT * FROM companies WHERE owner_id=?", (u["id"],)).fetchone())
    last = db.execute("SELECT new_status, reason, created_at FROM verification_audit_log WHERE owner_id=? "
                      "AND action IN ('revisao_admin','contestacao_aceite') ORDER BY id DESC LIMIT 1", (u["id"],)).fetchone()
    appeal = db.execute("SELECT status, response, created_at FROM appeals WHERE kind='verificacao' AND target_id=? "
                        "ORDER BY id DESC LIMIT 1", (u["id"],)).fetchone()
    return jsonify({"user": u, "company": company,
                    "verification": {"status": u["verification_status"],
                                     "label": VERIFICATION_LABELS.get(u["verification_status"], u["verification_status"]),
                                     "reason": last["reason"] if last else None,
                                     "decided_at": last["created_at"] if last else None,
                                     "appeal": row_to_dict(appeal)},
                    "reputation": owner_reputation(db, u["id"])})


@app.put("/api/owner/profile")
@require_roles("operador")
def owner_profile_update():
    """Cadastro/edição de particular ou empresa (Fase D/E). Só altera dados de
    identificação/documentos do próprio Dono — nunca aprova/rejeita (isso é Admin, Fase F).
    Uma edição depois de 'rejected' volta o estado para 'pending' para nova análise."""
    data = request.get_json(force=True)
    db = get_db()
    owner = g.current_user
    owner_type = data.get("owner_type")
    if owner_type not in ("individual", "company"):
        owner_type = owner["owner_type"] or "individual"

    phone = v_phone(data.get("phone"))
    city = v_place(data.get("city"), "city", "a cidade")
    details = validate_owner_details(data, owner_type)
    nuit, bi_number, province, address = details["nuit"], details["bi_number"], details["province"], details["address"]
    license_number = details["license_number"] or owner["license_number"]
    company = details["company"]

    changed_type = owner_type != owner["owner_type"]
    # Aprovação automática: com os dados completos e no formato oficial, um cadastro pendente
    # (ex: conta criada com Google) ou rejeitado passa a "verified". Contas suspensas ou em
    # análise pelo Admin não mudam sozinhas.
    new_status = "verified" if owner["verification_status"] in ("pending", "rejected") else owner["verification_status"]

    db.execute(
        "UPDATE users SET phone=?, city=?, owner_type=?, nuit=?, bi_number=?, license_number=?, province=?, address=?, "
        "verification_status=? WHERE id=?",
        (phone, city, owner_type, nuit, bi_number, license_number, province, address, new_status, owner["id"]),
    )

    if owner_type == "company":
        existing_company = db.execute("SELECT id FROM companies WHERE owner_id=?", (owner["id"],)).fetchone()
        values = (company["legal_name"], company["trade_name"], company["nuit"], company["registration_number"],
                  company["representative_name"], company["representative_contact"], company["province"],
                  company["city"], company["address"], new_status)
        if existing_company:
            db.execute(
                "UPDATE companies SET legal_name=?, trade_name=?, nuit=?, registration_number=?, "
                "representative_name=?, representative_contact=?, province=?, city=?, address=?, "
                "verification_status=?, updated_at=datetime('now') WHERE owner_id=?", values + (owner["id"],))
        else:
            db.execute(
                "INSERT INTO companies (legal_name,trade_name,nuit,registration_number,"
                "representative_name,representative_contact,province,city,address,verification_status,owner_id) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)", values + (owner["id"],))

    db.execute(
        "INSERT INTO verification_audit_log (owner_id,actor_id,action,previous_status,new_status,reason) "
        "VALUES (?,?,?,?,?,?)",
        (owner["id"], owner["id"], "cadastro_atualizado", owner["verification_status"], new_status,
         "empresa" if changed_type and owner_type == "company" else None),
    )
    db.commit()
    log_action(owner["id"], "cadastro_dono_atualizado", f"owner_type={owner_type}")
    review_owner_vehicles(db, owner["id"])

    updated = row_to_dict(db.execute("SELECT * FROM users WHERE id=?", (owner["id"],)).fetchone())
    updated.pop("password_hash")
    company_row = None
    if owner_type == "company":
        company_row = row_to_dict(db.execute("SELECT * FROM companies WHERE owner_id=?", (owner["id"],)).fetchone())
    return jsonify({"user": updated, "company": company_row})


DOCUMENT_TYPE_LABELS = {"bi": "BI", "carta_conducao": "Carta de condução", "nuit_comprovativo": "Comprovativo de NUIT",
                         "registo_empresa": "Registo/licença da empresa", "outro": "Outro documento"}
ALLOWED_DOCUMENT_EXTENSIONS = {"pdf", "png", "jpg", "jpeg", "webp"}


@app.post("/api/owner/documents")
@require_roles("operador")
def upload_owner_document():
    """Upload de documentos de identificação (BI, carta, etc.) — ficam fora de static/,
    nunca públicos; só o próprio Dono e o Admin (Fase F, KYC) podem aceder ao ficheiro."""
    document_type = request.form.get("document_type", "outro")
    if document_type not in DOCUMENT_TYPE_LABELS:
        return jsonify({"error": "Tipo de documento inválido."}), 400
    if "file" not in request.files:
        return jsonify({"error": "Selecione um ficheiro."}), 400
    file = request.files["file"]
    content = file.read()
    ext = image_kind(content) or ("pdf" if content[:5] == b"%PDF-" else None)
    if not ext:
        return jsonify({"error": "Ficheiro inválido. Envie uma foto (JPG, PNG, WEBP) ou PDF do documento."}), 400
    if len(content) < 10 * 1024:
        return jsonify({"error": "O ficheiro é demasiado pequeno — envie uma foto legível do documento."}), 400
    owner = g.current_user
    expires_at = _v_expiry(request.form.get("expires_at"), False)
    stored_name = f"{uuid.uuid4().hex}.{ext}"
    store_file(os.path.join(DOCUMENTS_FOLDER, stored_name), content)
    db = get_db()
    db.execute(
        "INSERT INTO documents (owner_id, document_type, status, storage_reference, expires_at) VALUES (?,?,?,?,?)",
        (owner["id"], document_type, "pending", stored_name, expires_at),
    )
    db.commit()
    log_action(owner["id"], "documento_enviado", document_type)
    review_owner_vehicles(db, owner["id"])
    return jsonify({"ok": True, "document_type": document_type}), 201


@app.get("/api/owner/documents")
@require_roles("operador")
def list_own_documents():
    db = get_db()
    check_document_expiry(db)
    rows = db.execute(
        "SELECT * FROM documents WHERE owner_id=? AND vehicle_id IS NULL ORDER BY id DESC",
        (g.current_user["id"],),
    ).fetchall()
    return jsonify([_doc_out(r) for r in rows])


@app.get("/api/admin/owners/<int:oid>/documents")
@require_roles("admin")
def list_owner_documents_admin(oid):
    db = get_db()
    rows = db.execute("SELECT * FROM documents WHERE owner_id=? ORDER BY id DESC", (oid,)).fetchall()
    return jsonify([_doc_out(r) | {"vehicle_id": r["vehicle_id"]} for r in rows])


@app.get("/api/documents/<int:did>/file")
@require_roles("admin", "operador")
def get_document_file(did):
    db = get_db()
    doc = db.execute("SELECT * FROM documents WHERE id=?", (did,)).fetchone()
    if not doc:
        return jsonify({"error": "Documento não encontrado."}), 404
    # só o próprio dono do documento ou um Admin pode aceder — nunca público
    if g.current_user["role"] != "admin" and doc["owner_id"] != g.current_user["id"]:
        return jsonify({"error": "Sem permissão para aceder a este documento."}), 403
    if not doc["storage_reference"]:
        return jsonify({"error": "Ficheiro não encontrado."}), 404
    log_action(g.current_user["id"], "documento_acedido", f"documento id={did}")
    if not ensure_local_file(os.path.join(DOCUMENTS_FOLDER, os.path.basename(doc["storage_reference"]))):
        return jsonify({"error": "Ficheiro não encontrado."}), 404
    return send_from_directory(DOCUMENTS_FOLDER, doc["storage_reference"])


@app.get("/api/owner/balance")
@require_roles("operador")
def owner_balance():
    db = get_db()
    owner_id = fleet_owner_id()
    balance = get_owner_balance(db, owner_id)
    pending_payouts = db.execute(
        "SELECT COALESCE(SUM(amount),0) s FROM payouts WHERE owner_id=? AND status='pendente'", (owner_id,)
    ).fetchone()["s"]
    rate = owner_commission_rate(db, owner_id)
    return jsonify({"balance": balance, "pending_payouts": float(pending_payouts),
                     "available": round(balance - float(pending_payouts), 2), "commission_rate": rate})


@app.get("/api/ledger")
@require_roles("operador")
def owner_ledger():
    db = get_db()
    rows = db.execute(
        """SELECT l.*, b.start_date, b.end_date FROM ledger_entries l
           LEFT JOIN bookings b ON b.id=l.booking_id
           WHERE l.owner_id=? AND l.account_type='owner_payable' ORDER BY l.id DESC LIMIT 100""",
        (fleet_owner_id(),),
    ).fetchall()
    return jsonify([row_to_dict(r) for r in rows])


@app.post("/api/payouts/request")
@require_roles("operador")
def request_payout():
    data = request.get_json(force=True)
    amount = data.get("amount")
    method = data.get("method")
    if method not in ("mpesa", "emola", "transferencia_bancaria"):
        return jsonify({"error": "Método de levantamento inválido."}), 400
    db = get_db()
    owner_id = fleet_owner_id()
    balance = get_owner_balance(db, owner_id)
    pending = db.execute(
        "SELECT COALESCE(SUM(amount),0) s FROM payouts WHERE owner_id=? AND status='pendente'", (owner_id,)
    ).fetchone()["s"]
    available = round(balance - float(pending), 2)
    amount = v_number(amount, "amount", "o valor a levantar (MT)", 100, 10000000)
    if amount <= 0:
        return jsonify({"error": "Indique um valor válido."}), 400
    if amount > available:
        return jsonify({"error": f"Saldo disponível insuficiente (MT {available:.2f})."}), 400
    cur = db.execute(
        "INSERT INTO payouts (owner_id,amount,method) VALUES (?,?,?)",
        (owner_id, amount, method),
    )
    db.commit()
    log_action(owner_id, "payout_pedido", f"MT {amount} via {method}")
    notify_role("admin", "Pedido de levantamento", f"{g.current_user['name']} pediu o levantamento de MT {amount:.2f}.")
    return jsonify({"id": cur.lastrowid, "status": "pendente"}), 201


@app.get("/api/payouts")
@require_roles("operador", "admin")
def list_payouts():
    db = get_db()
    if g.current_user["role"] == "operador":
        rows = db.execute("SELECT * FROM payouts WHERE owner_id=? ORDER BY id DESC", (fleet_owner_id(),)).fetchall()
    else:
        rows = db.execute(
            """SELECT p.*, u.name AS owner_name, u.email AS owner_email FROM payouts p
               JOIN users u ON u.id=p.owner_id ORDER BY p.id DESC"""
        ).fetchall()
    return jsonify([row_to_dict(r) for r in rows])


@app.put("/api/payouts/<int:pid>/settle")
@require_roles("admin")
def settle_payout(pid):
    data = request.get_json(force=True)
    reference = data.get("reference")
    notes = data.get("notes")
    db = get_db()
    payout = db.execute("SELECT * FROM payouts WHERE id=?", (pid,)).fetchone()
    if not payout:
        return jsonify({"error": "Pedido de levantamento não encontrado."}), 404
    if payout["status"] != "pendente":
        return jsonify({"error": "Este pedido já foi processado."}), 409
    now_str = datetime.datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
    db.execute(
        "UPDATE payouts SET status='pago', reference=?, notes=?, settled_at=?, settled_by=? WHERE id=?",
        (reference, notes, now_str, g.current_user["id"], pid),
    )
    db.execute(
        """INSERT INTO ledger_entries (account_type,owner_id,payout_id,direction,amount,notes,created_at)
           VALUES ('owner_payable',?,?,'debit',?,?,?)""",
        (payout["owner_id"], pid, payout["amount"], f"Levantamento #{pid} pago ({payout['method']})", now_str),
    )
    db.commit()
    log_action(g.current_user["id"], "payout_pago", f"id={pid} MT{payout['amount']}")
    notify(payout["owner_id"], "Levantamento pago",
           f"O seu levantamento de MT {payout['amount']:.2f} foi processado. Referência: {reference or '—'}.", "sucesso")
    owner = db.execute("SELECT name, email FROM users WHERE id=?", (payout["owner_id"],)).fetchone()
    if owner:
        send_email(owner["email"], "Levantamento processado — RideMatch",
                   f"Olá {owner['name']},\n\nO seu levantamento de MT {payout['amount']:.2f} via {payout['method'].upper()} "
                   f"foi processado.\nReferência: {reference or '—'}\n\n— Equipa RideMatch")
    return jsonify({"ok": True})


@app.put("/api/payouts/<int:pid>/reject")
@require_roles("admin")
def reject_payout(pid):
    data = request.get_json(force=True)
    notes = data.get("notes")
    db = get_db()
    payout = db.execute("SELECT * FROM payouts WHERE id=?", (pid,)).fetchone()
    if not payout:
        return jsonify({"error": "Pedido de levantamento não encontrado."}), 404
    if payout["status"] != "pendente":
        return jsonify({"error": "Este pedido já foi processado."}), 409
    db.execute("UPDATE payouts SET status='rejeitado', notes=? WHERE id=?", (notes, pid))
    db.commit()
    log_action(g.current_user["id"], "payout_rejeitado", f"id={pid}")
    notify(payout["owner_id"], "Levantamento rejeitado",
           f"O seu pedido de levantamento de MT {payout['amount']:.2f} foi rejeitado. {notes or ''}", "alerta")
    return jsonify({"ok": True})


# ---------------------------------------------------------------------------
# Admin
# ---------------------------------------------------------------------------

@app.get("/api/admin/stats")
@require_roles("admin", "operador")
def admin_stats():
    db = get_db()
    is_owner = g.current_user["role"] == "operador"
    owner_id = fleet_owner_id()
    # Um Dono só pode ver as ESTATÍSTICAS DA SUA PRÓPRIA frota — nunca a receita ou os
    # dados agregados de toda a plataforma (isso é informação confidencial do negócio,
    # só para o Admin).
    if is_owner:
        total_vehicles = db.execute("SELECT COUNT(*) c FROM vehicles WHERE owner_id=?", (owner_id,)).fetchone()["c"]
        active_bookings = db.execute(
            """SELECT COUNT(*) c FROM bookings b JOIN vehicles v ON v.id=b.vehicle_id
               WHERE v.owner_id=? AND b.status IN ('confirmada','em_curso')""", (owner_id,)
        ).fetchone()["c"]
        total_customers = db.execute(
            """SELECT COUNT(DISTINCT b.user_id) c FROM bookings b JOIN vehicles v ON v.id=b.vehicle_id
               WHERE v.owner_id=?""", (owner_id,)
        ).fetchone()["c"]
        revenue = db.execute(
            """SELECT COALESCE(SUM(b.total_price),0) r FROM bookings b JOIN vehicles v ON v.id=b.vehicle_id
               WHERE v.owner_id=? AND b.status IN ('confirmada','em_curso','concluida')""", (owner_id,)
        ).fetchone()["r"]
        pending_fines = db.execute(
            "SELECT COALESCE(SUM(amount),0) r FROM fines WHERE vehicle_id IN "
            "(SELECT id FROM vehicles WHERE owner_id=?) AND status='pendente'", (owner_id,)
        ).fetchone()["r"]
        all_bookings = db.execute(
            """SELECT b.created_at, b.total_price FROM bookings b JOIN vehicles v ON v.id=b.vehicle_id
               WHERE v.owner_id=? AND b.status IN ('confirmada','em_curso','concluida')""", (owner_id,)
        ).fetchall()
        by_method = db.execute(
            """SELECT p.method, COALESCE(SUM(p.amount),0) AS total, COUNT(*) AS n
               FROM payments p JOIN bookings b ON b.id=p.booking_id JOIN vehicles v ON v.id=b.vehicle_id
               WHERE v.owner_id=? AND p.status='concluido' GROUP BY p.method""", (owner_id,)
        ).fetchall()
    else:
        total_vehicles = db.execute("SELECT COUNT(*) c FROM vehicles").fetchone()["c"]
        active_bookings = db.execute(
            "SELECT COUNT(*) c FROM bookings WHERE status IN ('confirmada','em_curso')"
        ).fetchone()["c"]
        total_customers = db.execute("SELECT COUNT(*) c FROM users WHERE role='cliente'").fetchone()["c"]
        revenue = db.execute(
            "SELECT COALESCE(SUM(total_price),0) r FROM bookings WHERE status IN ('confirmada','em_curso','concluida')"
        ).fetchone()["r"]
        pending_fines = db.execute("SELECT COALESCE(SUM(amount),0) r FROM fines WHERE status='pendente'").fetchone()["r"]
        all_bookings = db.execute("SELECT created_at, total_price FROM bookings "
                                  "WHERE status IN ('confirmada','em_curso','concluida')").fetchall()
        by_method = db.execute(
            """SELECT method, COALESCE(SUM(amount),0) AS total, COUNT(*) AS n
               FROM payments WHERE status='concluido' GROUP BY method"""
        ).fetchall()
    # agrupamento por mês feito em Python (evita depender de funções de data específicas do SQLite/Postgres)
    monthly_totals = {}
    for b in all_bookings:
        ym = str(b["created_at"])[:7]
        monthly_totals[ym] = monthly_totals.get(ym, 0) + b["total_price"]
    monthly = [{"ym": ym, "total": total} for ym, total in sorted(monthly_totals.items())][-6:]
    return jsonify({
        "total_vehicles": total_vehicles,
        "active_bookings": active_bookings,
        "total_customers": total_customers,
        "revenue": revenue,
        "pending_fines": pending_fines,
        "monthly_revenue": monthly,
        "payments_by_method": [dict(m) for m in by_method],
    })


@app.get("/api/admin/users")
@require_roles("admin")
def admin_users():
    db = get_db()
    role = request.args.get("role")
    q = "SELECT id,name,email,role,phone,license_number,city,status,commission_rate,created_at FROM users"
    params = []
    if role:
        q += " WHERE role=?"
        params.append(role)
    rows = db.execute(q + " ORDER BY id DESC", params).fetchall()
    result = []
    for r in rows:
        d = row_to_dict(r)
        if d["role"] == "operador":
            d["balance"] = get_owner_balance(db, d["id"])
            d["vehicle_count"] = db.execute("SELECT COUNT(*) c FROM vehicles WHERE owner_id=?", (d["id"],)).fetchone()["c"]
        result.append(d)
    return jsonify(result)


@app.put("/api/admin/users/<int:uid>/commission")
@require_roles("admin")
def admin_update_commission(uid):
    data = request.get_json(force=True)
    rate = data.get("commission_rate")
    if rate is not None and not (MIN_COMMISSION_RATE <= float(rate) <= MAX_COMMISSION_RATE):
        return jsonify({"error": f"A comissão tem de estar entre {MIN_COMMISSION_RATE}% e {MAX_COMMISSION_RATE}%."}), 400
    db = get_db()
    db.execute("UPDATE users SET commission_rate=? WHERE id=?", (rate, uid))
    db.commit()
    log_action(g.current_user["id"], "comissao_atualizada", f"dono id={uid} -> {rate}%")
    return jsonify({"ok": True})


@app.put("/api/admin/users/<int:uid>/status")
@require_roles("admin")
def admin_update_user_status(uid):
    data = request.get_json(force=True)
    status = data.get("status")
    if status not in ("ativo", "suspenso"):
        return jsonify({"error": "Estado inválido."}), 400
    if uid == g.current_user["id"]:
        return jsonify({"error": "Não pode suspender a sua própria conta."}), 400
    db = get_db()
    db.execute("UPDATE users SET status=? WHERE id=?", (status, uid))
    db.commit()
    log_action(g.current_user["id"], "utilizador_estado", f"id={uid} -> {status}")
    return jsonify({"ok": True})


@app.get("/api/security/logs")
@require_roles("admin")
def security_logs():
    db = get_db()
    rows = db.execute(
        """SELECT s.*, u.name AS user_name FROM security_logs s
           LEFT JOIN users u ON u.id=s.user_id ORDER BY s.id DESC LIMIT 100"""
    ).fetchall()
    return jsonify([row_to_dict(r) for r in rows])


# ---------------------------------------------------------------------------
# Frontend estático
# ---------------------------------------------------------------------------

def _serve_index(admin_entry=False):
    if admin_entry:
        with open(os.path.join(app.static_folder, "index.html"), encoding="utf-8") as f:
            html = f.read()
        inject = ('<meta name="robots" content="noindex,nofollow">'
                  f'<script>window.__ADMIN_ENTRY="{ADMIN_ENTRY_TOKEN}";</script>')
        response = app.response_class(html.replace("<head>", "<head>" + inject, 1), mimetype="text/html")
        response.headers["X-Robots-Tag"] = "noindex, nofollow"
    else:
        response = send_from_directory(app.static_folder, "index.html")
    # nunca deixar o navegador guardar este ficheiro em cache — evita ficar preso
    # numa versão antiga da interface depois de uma atualização.
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"
    return response


@app.get("/")
def index():
    return _serve_index()


# ---------------------------------------------------------------------------
# PWA: instalar a RideMatch no ecrã inicial do telemóvel
# ---------------------------------------------------------------------------
@app.get("/manifest.webmanifest")
def pwa_manifest():
    resp = send_from_directory(app.static_folder, "manifest.webmanifest", mimetype="application/manifest+json")
    resp.headers["Cache-Control"] = "public, max-age=3600"
    return resp


@app.get("/sw.js")
def pwa_service_worker():
    resp = send_from_directory(app.static_folder, "sw.js", mimetype="application/javascript")
    resp.headers["Cache-Control"] = "no-cache"                 # o browser verifica sempre se há versão nova
    resp.headers["Service-Worker-Allowed"] = "/"
    return resp


app.add_url_rule("/" + ADMIN_PATH, "admin_entry", lambda: _serve_index(True), strict_slashes=False)


@app.after_request
def _security_headers(resp):
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "DENY")                       # impede embutir o site noutro (clickjacking)
    resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")   # o OpenStreetMap exige a origem
    resp.headers.setdefault("Permissions-Policy", "geolocation=(self), camera=(), microphone=()")
    if IS_PRODUCTION and request.headers.get("X-Forwarded-Proto", request.scheme) == "https":
        resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
    return resp


_check_endpoint_permissions()
init_db()
seed_data()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    print(f"RideMatch a correr em http://localhost:{port}")
    # o "reloader" do Flask arrancava a app 2 vezes (e repetia as verificações da base de dados);
    # só se liga com FLASK_RELOAD=1, para quem está a mexer no código.
    app.run(debug=not IS_PRODUCTION, port=port, threaded=True, use_reloader=os.environ.get("FLASK_RELOAD") == "1")
