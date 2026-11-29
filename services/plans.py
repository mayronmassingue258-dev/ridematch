"""
RideMatch — planos comerciais (Básico, Profissional e outros que o Admin crie).

Fase atual (validação): os planos EXISTEM e são configuráveis, mas nada é cobrado e nenhuma funcionalidade é
bloqueada por falta de pagamento. O controlo de funcionalidades por plano só tem efeito quando, ao mesmo tempo,
a faturação global está "ativa" e o Admin ligou a aplicação dos planos — as duas coisas exigem decisão expressa.

Modelo comercial (híbrido):
  - PARTICULARES → só percentagem por reserva concluída (plano Básico), sem mensalidade;
  - EMPRESAS → mensalidade por tamanho da frota (escalões) + uma percentagem pequena nas reservas que vêm da
    RideMatch (plano Empresa); uma empresa pequena pode escolher ficar só com a percentagem (Básico).
Valores, escalões e limites NÃO estão fixados no código: vivem na tabela `plans` / `app_meta` e mudam no Admin.
Os valores abaixo só servem para criar os planos na primeira vez (preço vazio = "a definir").
"""

# Catálogo de funcionalidades (código → nome mostrado). Os planos guardam a lista de códigos que incluem.
FEATURES = {
    # Básico
    "publicacao": "Publicação de veículos",
    "anuncios": "Gestão de anúncios",
    "reservas": "Receção e gestão de reservas",
    "disponibilidade": "Gestão de disponibilidade",
    "calendario": "Calendário da frota",
    "clientes": "Gestão básica de clientes",
    "historico": "Histórico de reservas",
    "indicadores_basicos": "Indicadores básicos",
    "alertas_essenciais": "Alertas essenciais",
    # Profissional
    "painel_avancado": "Painel de desempenho avançado",
    "relatorios_financeiros": "Relatórios financeiros e rentabilidade por veículo",
    "relatorios_periodo": "Relatórios por período",
    "exportacao": "Exportação de relatórios (CSV e PDF)",
    "assistente_ia": "Assistente RideMatch AI",
    "recomendacoes_preco": "Recomendações de preços",
    "alertas_inteligentes": "Alertas inteligentes",
    "resumos_semanais": "Resumos semanais",
    "otimizacao_frota": "Ferramentas de otimização da frota",
}
BASIC_FEATURES = ["publicacao", "anuncios", "reservas", "disponibilidade", "calendario", "clientes", "historico",
                  "indicadores_basicos", "alertas_essenciais"]
PRO_FEATURES = BASIC_FEATURES + ["painel_avancado", "relatorios_financeiros", "relatorios_periodo", "exportacao",
                                 "assistente_ia", "recomendacoes_preco", "alertas_inteligentes", "resumos_semanais",
                                 "otimizacao_frota"]

DEFAULT_PLAN = "basico"           # particulares (e empresas que escolham só percentagem)
COMPANY_PLAN = "profissional"     # empresas: mensalidade por frota + percentagem pequena
FOUNDER_PLAN = COMPANY_PLAN       # plano dado por defeito a um Parceiro Fundador

BILLING_MODELS = {"percentagem": "Percentagem por reserva", "mensalidade": "Mensalidade + percentagem"}
AUDIENCES = {"particular": "Particulares", "empresa": "Empresas", "todos": "Particulares e empresas"}
DEFAULT_TIERS = [{"up_to": 5, "price": None}, {"up_to": 20, "price": None}, {"up_to": None, "price": None}]
DEFAULT_PARTICULAR_MAX_VEHICLES = 4

# (code, name, description, commission_rate, features, ai_daily, ai_monthly, vehicle_limit, sort,
#  billing_model, audience, price_tiers)
DEFAULT_PLANS = [
    ("basico", "Básico", "Só percentagem por reserva concluída, sem mensalidade. Para particulares e para empresas "
     "pequenas que preferem pagar apenas quando alugam.",
     None, BASIC_FEATURES, 5, 50, None, 1, "percentagem", "todos", None),
    ("profissional", "Empresa", "Para empresas Rent-a-Car: mensalidade conforme o tamanho da frota e uma percentagem "
     "pequena só nas reservas que vêm da RideMatch. Inclui todas as ferramentas de gestão e a RideMatch AI.",
     4, PRO_FEATURES, 30, 600, None, 2, "mensalidade", "empresa", DEFAULT_TIERS),
]
# textos antigos: são substituídos só se o Admin ainda não os tiver alterado
OLD_DESCRIPTIONS = {
    "basico": ("Para particulares e pequenas empresas que estão a começar na RideMatch. "
               "Sem mensalidade; no futuro, comissão normal por reserva concluída.",),
    "profissional": ("Para empresas Rent-a-Car que querem gerir melhor a frota e aumentar a rentabilidade. "
                     "No futuro: mensalidade e comissão reduzida por reserva concluída.",),
}
OLD_NAMES = {"profissional": "Profissional"}

FOUNDER_BENEFIT = ("Parceiro Fundador: usa o plano Empresa sem qualquer cobrança durante a fase de validação. "
                   "As condições (mensalidade e percentagem) para quando a monetização for ativada serão comunicadas "
                   "antes de qualquer cobrança.")


def default_plan_for(owner_type):
    return COMPANY_PLAN if owner_type == "company" else DEFAULT_PLAN


def audience_allows(audience, owner_type):
    """Que planos cada tipo de conta pode ter: um particular não pode ter um plano só de empresas, e vice-versa."""
    who = "empresa" if owner_type == "company" else "particular"
    return audience in (None, "", "todos", who)


def clean_tiers(tiers):
    """Escalões da mensalidade: [{up_to: nº máx. de veículos ou None (sem limite), price: MT/mês ou None}].
    Ordenados, com o último sem limite. Levanta ValueError com uma mensagem para o Admin."""
    if not isinstance(tiers, list) or not 1 <= len(tiers) <= 6:
        raise ValueError("Indique entre 1 e 6 escalões de frota.")
    out = []
    for t in tiers:
        up = t.get("up_to") if isinstance(t, dict) else None
        price = t.get("price") if isinstance(t, dict) else None
        up = None if up in (None, "") else int(up)
        price = None if price in (None, "") else round(float(price), 2)
        if up is not None and not 1 <= up <= 10000:
            raise ValueError("O nº de veículos de cada escalão deve estar entre 1 e 10 000.")
        if price is not None and not 0 <= price <= 1_000_000:
            raise ValueError("A mensalidade de cada escalão deve estar entre 0 e 1 000 000 MT.")
        out.append({"up_to": up, "price": price})
    limited = [t["up_to"] for t in out if t["up_to"] is not None]
    if limited != sorted(set(limited)) or (out[-1]["up_to"] is not None) or sum(t["up_to"] is None for t in out) != 1:
        raise ValueError("Os escalões têm de ser crescentes e o último tem de ser \"sem limite\".")
    return out


def tier_for(tiers, fleet_size):
    """Escalão aplicável a uma frota com N veículos (o primeiro cujo limite cabe)."""
    for t in tiers or []:
        if t["up_to"] is None or fleet_size <= t["up_to"]:
            return t
    return None


def tier_label(tiers, t):
    if t is None:
        return ""
    i = tiers.index(t)
    lo = 1 if i == 0 else (tiers[i - 1]["up_to"] or 0) + 1
    return f"{lo} a {t['up_to']} veículos" if t["up_to"] is not None else f"{lo} ou mais veículos"


MAX_PLAN_COMMISSION = 30.0


def clean_features(codes):
    """Só códigos conhecidos, sem repetidos, pela ordem do catálogo."""
    wanted = set(codes or [])
    return [c for c in FEATURES if c in wanted]


def enforcement_on(billing_active, enforcement_setting):
    """Os planos só limitam funcionalidades com a faturação ATIVA e a aplicação dos planos ligada pelo Admin."""
    return bool(billing_active) and enforcement_setting == "ligada"


def allows(plan_features, feature, enforced):
    if not enforced:
        return True            # fase de validação: tudo disponível, nada é bloqueado por pagamentos inexistentes
    return feature in (plan_features or [])


def effective_commission(user_rate, plan_rate, default_rate):
    """Taxa usada nas estimativas (e, no futuro, na cobrança): a individual do Dono, senão a do plano,
    senão a geral."""
    for r in (user_rate, plan_rate):
        if r not in (None, ""):
            return float(r)
    return float(default_rate)


def ai_quota(daily_limit, monthly_limit, used_today, used_month):
    """Limites de IA por plano. None = sem limite; 0 = IA desligada para o plano."""
    def left(limit, used):
        return None if limit is None else max(0, int(limit) - int(used))
    d_left, m_left = left(daily_limit, used_today), left(monthly_limit, used_month)
    allowed = (d_left is None or d_left > 0) and (m_left is None or m_left > 0)
    reason = None
    if not allowed:
        reason = ("Atingiu o limite diário de pedidos à RideMatch AI do seu plano. Volte a tentar amanhã."
                  if d_left == 0 else "Atingiu o limite mensal de pedidos à RideMatch AI do seu plano.")
    return {"allowed": allowed, "daily_limit": daily_limit, "monthly_limit": monthly_limit,
            "used_today": int(used_today), "used_month": int(used_month),
            "remaining_today": d_left, "remaining_month": m_left, "reason": reason}
