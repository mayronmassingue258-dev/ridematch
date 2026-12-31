"""Fase H — definições da frota: filiais, modelos de mensagens (WhatsApp) e registo de atividade da equipa.

Funções puras: o app.py trata da base de dados e das permissões.
"""
import re


class SettingsError(ValueError):
    def __init__(self, msg, field=None):
        super().__init__(msg)
        self.field = field


def _txt(v, n):
    return re.sub(r"\s+", " ", str(v or "")).strip()[:n]


# ---------------------------------------------------------------- filiais
def clean_branch(data):
    name = _txt(data.get("name"), 60)
    if len(name) < 2:
        raise SettingsError("Dê um nome à filial (ex: Maputo — Aeroporto).", "name")
    city = _txt(data.get("city"), 60)
    if len(city) < 2:
        raise SettingsError("Indique a cidade da filial.", "city")
    address = _txt(data.get("address"), 200) or None
    phone = _txt(data.get("phone"), 30) or None
    if phone and len(re.sub(r"\D", "", phone)) < 9:
        raise SettingsError("O telefone da filial não parece completo.", "phone")
    return {"name": name, "city": city, "address": address, "phone": phone}


# ---------------------------------------------------------------- modelos de mensagens
PLACEHOLDERS = {
    "cliente": "primeiro nome do cliente", "carro": "carro e matrícula", "reserva": "n.º da reserva",
    "levantamento": "dia e hora do levantamento", "devolucao": "dia e hora da devolução",
    "local_levantamento": "local de levantamento", "local_devolucao": "local de devolução", "empresa": "nome da sua empresa",
}
TEMPLATES = {
    "confirmada": {"label": "Reserva confirmada", "when": "reserva confirmada, antes do levantamento",
                   "default": "Olá {cliente}, a sua reserva #{reserva} do {carro} está confirmada. Levantamento: {levantamento} "
                              "em {local_levantamento}. Devolução: {devolucao}. Traga o BI e a carta de condução. Até breve! — {empresa}"},
    "lembrete_devolucao": {"label": "Lembrete de devolução", "when": "viagem em curso",
                           "default": "Olá {cliente}, lembrete: a devolução do {carro} está marcada para {devolucao} em "
                                      "{local_devolucao}. Boa viagem! — {empresa}"},
    "atraso": {"label": "Devolução atrasada", "when": "a data de devolução já passou",
               "default": "Olá {cliente}, a devolução do {carro} estava prevista para {devolucao}. Pode dizer-nos a que horas "
                          "consegue devolver? Obrigado. — {empresa}"},
    "obrigado": {"label": "Agradecimento", "when": "reserva concluída",
                 "default": "Olá {cliente}, obrigado por alugar o {carro}! Se puder, deixe a sua avaliação na RideMatch — ajuda "
                            "muito. Até à próxima! — {empresa}"},
}
_PH_RE = re.compile(r"\{([a-z_]+)\}")


def clean_template(key, body):
    if key not in TEMPLATES:
        raise SettingsError("Modelo desconhecido.", "key")
    body = re.sub(r"[ \t]+", " ", str(body or "")).strip()[:700]
    if not body:
        return None          # vazio = volta ao texto da RideMatch
    if len(body) < 15:
        raise SettingsError("A mensagem está muito curta.", key)
    unknown = sorted({m for m in _PH_RE.findall(body) if m not in PLACEHOLDERS})
    if unknown:
        raise SettingsError("Campo desconhecido: " + ", ".join("{" + u + "}" for u in unknown)
                            + ". Use só os campos da lista.", key)
    if "{cliente}" not in body:
        raise SettingsError("Comece por cumprimentar o cliente com {cliente}.", key)
    return body


def render(body, data):
    return _PH_RE.sub(lambda m: str(data.get(m.group(1)) or ""), body)


# ---------------------------------------------------------------- registo de atividade
# Só ações de trabalho da equipa; downloads e tentativas técnicas ficam de fora para a lista ser legível.
ACTIONS = {
    "login": "Entrou na plataforma", "login_falhado": "Tentativa de entrada falhada",
    "veiculo_criado": "Criou um veículo", "veiculo_atualizado": "Editou um veículo", "veiculos_importados": "Importou veículos",
    "fotos_veiculo_adicionadas": "Adicionou fotos", "foto_veiculo_removida": "Removeu uma foto",
    "bloqueio_criado": "Bloqueou datas", "bloqueio_removido": "Desbloqueou datas",
    "reserva_manual": "Criou uma reserva", "pedido_respondido": "Respondeu a um pedido", "reserva_cancelada": "Cancelou uma reserva",
    "reserva_periodo": "Alterou datas de uma reserva", "reserva_troca_carro": "Trocou o carro de uma reserva",
    "reserva_no_show": "Marcou \"Não compareceu\"", "reserva_atualizada": "Atualizou uma reserva",
    "entrega_checkout": "Entregou um carro", "devolucao_checkin": "Recebeu um carro", "caucao_atualizada": "Atualizou uma caução",
    "motorista_atribuido": "Atribuiu um motorista", "motorista_retirado": "Retirou um motorista",
    "inspecao_criada": "Registou uma inspeção", "dano_registado": "Registou um dano", "dano_atualizado": "Atualizou um dano",
    "manutencao_registada": "Registou uma manutenção", "plano_manutencao": "Criou um plano de manutenção",
    "plano_manutencao_parado": "Parou um plano de manutenção", "despesa_registada": "Registou uma despesa",
    "despesa_removida": "Apagou uma despesa", "multa_emitida": "Registou uma multa", "multa_paga": "Registou o pagamento de uma multa",
    "multa_anulada": "Anulou uma multa", "multa_manter": "Manteve uma multa contestada", "acerto_valor": "Acertou um valor em dívida",
    "fatura_emitida": "Emitiu uma fatura", "fatura_paga": "Marcou uma fatura como paga", "fatura_anulada": "Anulou uma fatura",
    "faturacao_perfil": "Alterou os dados de faturação", "cliente_lista_negra": "Mudou a lista negra",
    "cliente_avaliado": "Avaliou um cliente", "nota_cliente_apagada": "Apagou uma nota de cliente",
    "empresa_cliente_criada": "Criou uma empresa cliente", "empresa_cliente_alterada": "Alterou uma empresa cliente",
    "avaliacao_respondida": "Respondeu a uma avaliação", "epoca_criada": "Criou uma época", "epoca_editada": "Editou uma época",
    "extra_criado": "Criou um extra/seguro", "extra_editado": "Editou um extra/seguro", "politica_aluguer": "Alterou as regras do aluguer",
    "regras_devolucao": "Alterou as regras de devolução", "membro_criado": "Adicionou um funcionário",
    "membro_atualizado": "Alterou um funcionário", "zona_criada": "Criou uma zona GPS", "zona_removida": "Removeu uma zona GPS",
    "gps_dispositivo_criado": "Ligou um rastreador", "gps_dispositivo_atualizado": "Alterou um rastreador",
    "filial_criada": "Criou uma filial", "filial_editada": "Editou uma filial", "logotipo": "Mudou o logótipo",
    "modelo_mensagem": "Editou um modelo de mensagem", "cadastro_dono_atualizado": "Atualizou o cadastro",
    "perfil_atualizado": "Atualizou o perfil", "senha_reposta": "Mudou a senha",
}


def action_label(action):
    return ACTIONS.get(action)


ROLE_WORDS = {"admin_empresa": "Administrador", "gestor_frota": "Gestor de frota", "operador_reservas": "Operador de reservas",
              "motorista": "Motorista", "mecanico": "Mecânico", "ativo": "ativo", "suspenso": "suspenso"}
_KEY_WORDS = {"reserva": "reserva", "veiculo": "veículo", "dano": "dano", "multa": "multa", "fatura": "fatura", "tipo": "tipo",
              "filial": "filial", "estado": "estado", "valor": "valor"}
_SILENT = ("bem-sucedido", "bytes")          # pormenores técnicos que não dizem nada a quem lê


def clean_detail(detail, plates=None):
    """Torna o pormenor legível: sem e-mails, sem códigos internos (empresa=, utilizador=), funções com nome.
    plates: {id do veículo: matrícula} da própria frota, para mostrar a matrícula em vez do número interno."""
    d = re.sub(r"[\w.+-]+@[\w-]+\.[\w.]+", "", str(detail or ""))
    if any(w in d for w in _SILENT):
        return ""
    d = re.sub(r"\bveiculo id=(\d+)", lambda m: (plates or {}).get(int(m.group(1)), "veículo"), d)
    d = re.sub(r"\breserva id=(\d+)", lambda m: "reserva RM-%06d" % int(m.group(1)), d)
    d = re.sub(r"\b(dano|multa|fatura|filial) id=(\d+)", r"\1", d)
    d = re.sub(r"\bid=\d+", "", d)
    parts = []
    for tok in d.split():
        if "=" in tok:
            k, _, v = tok.partition("=")
            if k in ("empresa", "utilizador", "user", "owner", "id") or not v or v == "None":
                continue
            v = ROLE_WORDS.get(v, v)
            if k in ("funcao", "função", "role"):
                parts.append(v)
            elif k in ("tipo", "estado"):
                parts.append(v.replace("_", " "))
            elif k in _KEY_WORDS:
                parts.append(f"{_KEY_WORDS[k]} #{v}" if v.isdigit() else f"{_KEY_WORDS[k]} {v}")
            else:
                parts.append(v.replace("_", " "))
        else:
            parts.append(ROLE_WORDS.get(tok, tok))
    return " ".join(p for p in parts if p).replace(" ,", ",")[:160]
