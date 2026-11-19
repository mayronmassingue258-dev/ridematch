"""
RideMatch — planos comerciais (Básico, Profissional e outros que o Admin crie).

Fase atual (validação): os planos EXISTEM e são configuráveis, mas nada é cobrado e nenhuma funcionalidade é
bloqueada por falta de pagamento. O controlo de funcionalidades por plano só tem efeito quando, ao mesmo tempo,
a faturação global está "ativa" e o Admin ligou a aplicação dos planos — as duas coisas exigem decisão expressa.

Os preços e as comissões NÃO estão fixados no código: vivem na tabela `plans` e mudam no Admin. Os valores
abaixo só servem para criar os dois planos na primeira vez (preço "a definir" = NULL).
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

DEFAULT_PLAN = "basico"
FOUNDER_PLAN = "profissional"     # plano dado por defeito a um Parceiro Fundador

# (code, name, description, monthly_price, commission_rate, features, ai_daily, ai_monthly, vehicle_limit, sort)
DEFAULT_PLANS = [
    ("basico", "Básico", "Para particulares e pequenas empresas que estão a começar na RideMatch. "
     "Sem mensalidade; no futuro, comissão normal por reserva concluída.",
     0, None, BASIC_FEATURES, 5, 50, None, 1),
    ("profissional", "Profissional", "Para empresas Rent-a-Car que querem gerir melhor a frota e aumentar a "
     "rentabilidade. No futuro: mensalidade e comissão reduzida por reserva concluída.",
     None, None, PRO_FEATURES, 30, 600, None, 2),
]

SUBSCRIPTION_STATUSES = {
    "sem_subscricao": "Sem subscrição (fase de validação)",
    "ativa": "Ativa",
    "suspensa": "Suspensa",
    "cancelada": "Cancelada",
}

FOUNDER_BENEFIT = ("Parceiro Fundador: usa o plano Profissional sem custo durante a fase de validação. "
                   "As condições para quando a monetização for ativada serão comunicadas antes de qualquer cobrança.")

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
