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
GEMINI_API_URL = os.environ.get("GEMINI_API_URL", "https://generativelanguage.googleapis.com/v1beta").rstrip("/")
TIMEOUT = float(os.environ.get("AI_TIMEOUT_SECONDS", "25"))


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
        return os.environ.get("GEMINI_MODEL") or GEMINI_DEFAULT_MODEL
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
    m = model()
    sys_text = system
    cfg = {"maxOutputTokens": max_tokens, "temperature": temperature}
    if json_schema is not None:
        # o esquema vai como instrução: o "responseSchema" do Gemini só aceita um subconjunto do JSON Schema
        cfg["responseMimeType"] = "application/json"
        sys_text += ("\n\nResponde APENAS com um objeto JSON válido, sem texto à volta, que siga este JSON Schema:\n"
                     + json.dumps(json_schema, ensure_ascii=False))
    if "2.5-flash" in m:
        cfg["thinkingConfig"] = {"thinkingBudget": 0}       # respostas rápidas e mais baratas na quota gratuita
    body = {"systemInstruction": {"parts": [{"text": sys_text}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": cfg}
    req = urllib.request.Request(f"{GEMINI_API_URL}/models/{m}:generateContent", data=json.dumps(body).encode("utf-8"),
                                 headers={"Content-Type": "application/json",
                                          "x-goog-api-key": os.environ.get("GEMINI_API_KEY", "")}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        code = exc.code
        reason = {429: "quota do Gemini esgotada (limite gratuito)", 400: "pedido recusado pelo Gemini",
                  403: "chave do Gemini inválida ou sem acesso"}.get(code, f"erro HTTP {code} do Gemini")
        raise AIUnavailable(reason) from exc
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
