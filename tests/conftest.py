import datetime
import os
import re
import sys

import pytest

# permite "from services... import" e "import app" a partir da raiz do projeto
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

TEST_DB = os.environ.get("TEST_DATABASE_URL")


@pytest.fixture(scope="session")
def client():
    """App ligada a uma base de TESTE, apagada e recriada com os dados de demonstração.
    Só aceita bases cujo nome contenha 'test' (nunca a de produção)."""
    if not TEST_DB:
        pytest.skip("defina TEST_DATABASE_URL para correr os testes de integração")
    if not re.search(r"/[^/]*test[^/]*$", TEST_DB.split("?")[0]):
        pytest.exit("TEST_DATABASE_URL tem de apontar para uma base cujo nome contenha 'test'.", returncode=2)
    import psycopg2
    conn = psycopg2.connect(TEST_DB)
    conn.autocommit = True
    conn.cursor().execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
    conn.close()
    os.environ.update({"DATABASE_URL": TEST_DB, "RIDEMATCH_ENV": "development", "ADMIN_PATH": "admin",
                       "PAYMENT_MODE": "simulado", "SEED_DEMO_DATA": "1"})
    sys.modules.pop("app", None)
    import app as app_module
    app_module.app.testing = True
    # Os testes que pagam reservas pela plataforma correspondem à fase com faturação ATIVA (futura).
    # A fase atual (faturação desligada) tem os seus próprios testes (test_billing.py), que mudam o estado.
    set_billing(app_module, "ativa")
    with app_module.app.test_client() as c:
        c.app_module = app_module
        yield c


def set_billing(app_module, status):
    db = app_module._raw_connect()
    db.executescript(f"INSERT INTO app_meta (key, value) VALUES ('billing_status', '{status}') "
                     "ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value")
    db.close()


def d(n):
    return (datetime.date.today() + datetime.timedelta(days=n)).isoformat()


def login(c, email, pwd, role):
    headers = {"X-Admin-Entry": c.app_module.ADMIN_ENTRY_TOKEN} if role == "admin" else {}
    r = c.post("/api/auth/login", json={"email": email, "password": pwd, "role": role}, headers=headers)
    assert r.status_code == 200, r.get_json()
    return {"Authorization": "Bearer " + r.get_json()["token"]}
