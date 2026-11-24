"""
RideMatch — camada de fornecedores de IA (independente do fornecedor).

O resto da aplicação só chama `generate(...)`: escolher o Gemini (Google) ou o Claude (Anthropic) é configuração,
não código. As chaves vêm SEMPRE de variáveis de ambiente do servidor — nunca do frontend nem do repositório.

    AI_PROVIDER     gemini | anthropic   (vazio = automático: Gemini se houver GEMINI_API_KEY, senão Claude)
    GEMINI_API_KEY  chave do Google AI Studio          GEMINI_MODEL  (por defeito gemini-2.5-flash)
    ANTHROPIC_API_KEY chave da Anthropic               AI_MODEL      (modelo do Claude)
    AI_DISABLED=1   desliga a IA sem afetar o resto da aplicação

Sem chave (ou com falha do fornecedor) a função lança AIUnavailable e quem chama usa a resposta de regras.
"""
import json
import os
import urllib.error
import urllib.request

GEMINI_DEFAULT_MODEL = "gemini-2.5-flash"
# se o modelo indicado deixar de existir (a Google retira modelos antigos), tenta-se o seguinte
GEMINI_FALLBACK_MODELS = ("gemini-flash-latest", "gemini-2.5-flash", "gemini-2.0-flash")
_working_gemini_model = None
GEMINI_API_URL = os.environ.get("GEMINI_API_URL", "https://generativelanguage.googleapis.com/v1beta").rstrip("/")
TIMEOUT = float(os.environ.get("AI_TIMEOUT_SECONDS", "25"))           # espera pela resposta
CONNECT_TIMEOUT = float(os.environ.get("AI_CONNECT_TIMEOUT_SECONDS", "6"))  # por endereço, ao ligar


class AIUnavailable(Exception):
    """IA desligada, sem chave, sem quota no fornecedor ou resposta inutilizável."""


def provider():
    if os.environ.get("AI_DISABLED") == "1":
        return None
    wanted = (os.environ.get("AI_PROVIDER") or "").strip().lower()
    has_gemini, has_claude = bool(os.environ.get("GEMINI_API_KEY")), bool(os.environ.get("ANTHROPIC_API_KEY"))
    if wanted == "gemini":
        return "gemini" if has_gemini else None
    if wanted == "anthropic":
        return "anthropic" if has_claude else None
    return "gemini" if has_gemini else ("anthropic" if has_claude else None)


def model():
    p = provider()
    if p == "gemini":
        return _working_gemini_model or os.environ.get("GEMINI_MODEL") or GEMINI_DEFAULT_MODEL
    if p == "anthropic":
        return os.environ.get("AI_MODEL", "claude-opus-5-5")
    return None


def status():
    p = provider()
    return {"enabled": p is not None, "provider": p, "model": model(),
            "label": {"gemini": "Google Gemini", "anthropic": "Anthropic Claude"}.get(p, "Desligada")}


def generate(system, user, json_schema=None, max_tokens=1500, temperature=0.3):
    """Devolve {"text", "input_tokens", "output_tokens", "provider", "model"} ou lança AIUnavailable.
    Com json_schema, o texto devolvido é um objeto JSON (validado depois por quem chama)."""
    p = provider()
    if p is None:
        raise AIUnavailable("IA desligada ou sem chave configurada")
    try:
        if p == "gemini":
            return _gemini(system, user, json_schema, max_tokens, temperature)
        return _anthropic(system, user, json_schema, max_tokens)
    except AIUnavailable:
        raise
    except Exception as exc:  # noqa: BLE001 — qualquer falha do fornecedor é tratada da mesma forma
        raise AIUnavailable(f"{p}: {type(exc).__name__}") from exc


def _gemini(system, user, json_schema, max_tokens, temperature):
    global _working_gemini_model
    first = _working_gemini_model or model()
    candidates = [first] + [x for x in GEMINI_FALLBACK_MODELS if x != first]
    last = None
    for m in candidates:
        try:
            out = _gemini_call(m, system, user, json_schema, max_tokens, temperature)
            _working_gemini_model = m
            return out
        except _ModelNotFound as exc:
            last = exc
            continue
    raise AIUnavailable(f"nenhum modelo do Gemini disponível ({last})")


class _ModelNotFound(Exception):
    pass


def _post_json(url, body, headers):
    """POST com diagnóstico por etapa (DNS, ligação, resposta). Liga primeiro por IPv4: em alguns servidores
    o IPv6 não tem saída e a ligação ficava presa até ao limite de tempo. Devolve (código HTTP, bytes)."""
    import http.client
    import socket
    import ssl
    import time
    from urllib.parse import urlsplit
    u = urlsplit(url)
    host, https = u.hostname, u.scheme == "https"
    port = u.port or (443 if https else 80)
    path = u.path + (f"?{u.query}" if u.query else "")
    data = json.dumps(body).encode("utf-8")
    if urllib.request.getproxies().get(u.scheme) and not urllib.request.proxy_bypass(host):
        # atrás de um proxy (ex: ambiente de desenvolvimento): deixa o urllib tratar do túnel
        req = urllib.request.Request(url, data=data, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read()
        except (urllib.error.URLError, TimeoutError) as exc:
            raise AIUnavailable(f"sem ligação ao Gemini ({getattr(exc, 'reason', exc)})") from exc
    t0 = time.monotonic()
    try:
        infos = socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)
    except OSError as exc:
        raise AIUnavailable(f"o servidor não encontrou o endereço do Gemini (DNS: {exc})") from exc
    infos.sort(key=lambda i: 0 if i[0] == socket.AF_INET else 1)            # IPv4 primeiro
    sock, tried = None, []
    for fam, typ, proto, _cn, addr in infos[:6]:
        s = socket.socket(fam, typ, proto)
        s.settimeout(CONNECT_TIMEOUT)
        try:
            s.connect(addr)
            sock = s
            break
        except OSError as exc:
            s.close()
            tried.append(f"{'IPv4' if fam == socket.AF_INET else 'IPv6'}: {type(exc).__name__}")
    if sock is None:
        raise AIUnavailable("o servidor não consegue ligar ao Gemini (" + "; ".join(tried) + ")")
    fam_used = "IPv4" if sock.family == socket.AF_INET else "IPv6"
    t_conn = time.monotonic() - t0
    sock.settimeout(TIMEOUT)
    try:
        if https:
            sock = ssl.create_default_context().wrap_socket(sock, server_hostname=host)
            conn = http.client.HTTPSConnection(host, port, timeout=TIMEOUT)
        else:
            conn = http.client.HTTPConnection(host, port, timeout=TIMEOUT)
        conn.sock = sock
        conn.request("POST", path, body=data, headers={**headers, "Content-Length": str(len(data))})
        resp = conn.getresponse()
        out = resp.status, resp.read()
        conn.close()
        return out
    except (TimeoutError, socket.timeout) as exc:
        raise AIUnavailable(f"o Gemini não respondeu em {TIMEOUT:.0f} s (ligação por {fam_used} feita em "
                            f"{t_conn * 1000:.0f} ms; o atraso é do lado da Google)") from exc
    except ssl.SSLError as exc:
        raise AIUnavailable(f"falha na ligação segura ao Gemini ({exc.reason})") from exc
    except OSError as exc:
        raise AIUnavailable(f"ligação ao Gemini interrompida ({type(exc).__name__})") from exc
    finally:
        try:
            sock.close()
        except Exception:  # noqa: BLE001
            pass


def _gemini_call(m, system, user, json_schema, max_tokens, temperature):
    sys_text = system
    cfg = {"maxOutputTokens": max_tokens, "temperature": temperature}
    if json_schema is not None:
        # o esquema vai como instrução: o "responseSchema" do Gemini só aceita um subconjunto do JSON Schema
        cfg["responseMimeType"] = "application/json"
        sys_text += ("\n\nResponde APENAS com um objeto JSON válido, sem texto à volta, que siga este JSON Schema:\n"
                     + json.dumps(json_schema, ensure_ascii=False))
    if "2.5-flash" in m:
        cfg["thinkingConfig"] = {"thinkingBudget": 0}       # respostas rápidas e mais baratas na quota gratuita
    else:
        cfg["maxOutputTokens"] = max(max_tokens, 2048)      # modelos que "pensam" gastam tokens antes de responder
    body = {"systemInstruction": {"parts": [{"text": sys_text}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": cfg}
    status, raw = _post_json(f"{GEMINI_API_URL}/models/{m}:generateContent", body,
                             {"Content-Type": "application/json", "x-goog-api-key": os.environ.get("GEMINI_API_KEY", "")})
    if status >= 400:
        try:
            google_msg = (json.loads(raw.decode("utf-8")).get("error") or {}).get("message") or ""
        except Exception:  # noqa: BLE001
            google_msg = ""
        raise _http_error(status, google_msg, m)
    data = json.loads(raw.decode("utf-8"))
    cands = data.get("candidates") or []
    if not cands:
        raise AIUnavailable("Gemini sem resposta (" + str((data.get("promptFeedback") or {}).get("blockReason")) + ")")
    c = cands[0]
    if c.get("finishReason") not in (None, "STOP", "MAX_TOKENS"):
        raise AIUnavailable(f"Gemini parou: {c.get('finishReason')}")
    text = "".join(part.get("text", "") for part in (c.get("content") or {}).get("parts", []) if not part.get("thought"))
    if not text.strip():
        raise AIUnavailable("Gemini sem texto")
    usage = data.get("usageMetadata") or {}
    return {"text": text.strip(), "input_tokens": usage.get("promptTokenCount"),
            "output_tokens": usage.get("candidatesTokenCount"), "provider": "gemini", "model": m}


def _anthropic(system, user, json_schema, max_tokens):
    import anthropic  # só quando é o fornecedor escolhido
    client = anthropic.Anthropic(api_key=os.environ.get("ANTHROPIC_API_KEY"), timeout=TIMEOUT, max_retries=1)
    kwargs = {}
    if json_schema is not None:
        kwargs["output_config"] = {"format": {"type": "json_schema", "schema": json_schema}}
    resp = client.messages.create(model=model(), max_tokens=max_tokens, system=system,
                                  messages=[{"role": "user", "content": user}], **kwargs)
    if resp.stop_reason in ("refusal",):
        raise AIUnavailable("Claude recusou")
    text = "".join(b.text for b in resp.content if getattr(b, "type", None) == "text")
    if not text.strip():
        raise AIUnavailable("Claude sem texto")
    return {"text": text.strip(), "input_tokens": getattr(resp.usage, "input_tokens", None),
            "output_tokens": getattr(resp.usage, "output_tokens", None), "provider": "anthropic", "model": model()}


def _http_error(code, google_msg, m):
    """Traduz o erro da Google numa mensagem que o Admin consegue resolver (nunca inclui a chave)."""
    low = google_msg.lower()
    if code == 404 or "is not found" in low or "not supported for generatecontent" in low:
        return _ModelNotFound(f"{m}: {google_msg[:120]}")
    if "api key not valid" in low or "api_key_invalid" in low or "api key expired" in low:
        reason = "a chave do Gemini não é válida — copie-a de novo do AI Studio, sem espaços"
    elif "location is not supported" in low:
        reason = "o Gemini não está disponível na região do servidor"
    elif code == 429 or "quota" in low or "resource_exhausted" in low:
        reason = "limite gratuito do Gemini atingido — tente mais tarde"
    elif code == 403 and ("has not been used" in low or "disabled" in low):
        reason = "a Generative Language API não está ativada no projeto Google desta chave"
    elif code == 403:
        reason = "a chave do Gemini não tem acesso (verifique o projeto e as restrições da chave)"
    else:
        reason = f"erro {code} do Gemini"
    return AIUnavailable(reason + (f" — {google_msg[:160]}" if google_msg else ""))


def test_connection():
    """Pedido mínimo para o Admin confirmar que a chave funciona. Devolve {ok, provider, model, detail}."""
    st = status()
    if not st["enabled"]:
        return {"ok": False, **st, "detail": "Nenhuma chave de IA configurada no servidor (GEMINI_API_KEY)."}
    try:
        r = generate("Responde apenas com a palavra OK.", "Teste de ligação da RideMatch.", max_tokens=20, temperature=0)
        return {"ok": True, **st, "model": r["model"], "detail": f"Ligação OK com {r['model']}."}
    except AIUnavailable as exc:
        return {"ok": False, **st, "detail": str(exc)}
