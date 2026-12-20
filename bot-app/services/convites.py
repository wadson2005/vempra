"""Convites automáticos por e-mail: hora de voltar e vaga aberta em cima da hora.

Só para empresas que ligaram `convite_retorno_email` e clientes com e-mail que não pediram para
sair (`convites_recusados_em`). Cada convite enviado fica em `ConviteRetorno`, o que evita repetir:

- hora de voltar: no máximo dois por ciclo (no vencimento e `DIAS_ENTRE_CONVITES` depois), enviados
  dentro do horário de funcionamento da empresa, pelo laço de tarefas de fundo;
- vaga: quando um horário é cancelado com menos de `ANTECEDENCIA_VAGA` pela frente, até
  `CONVIDADOS_POR_VAGA` clientes que estão para voltar naquele serviço recebem o link com a vaga.
  A trava de `agendar_servico` garante que só um consegue marcar.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from urllib.parse import urlencode

from sqlalchemy.orm import joinedload

from core.config import settings
from core.database import SessionLocal
from core.models import Agendamento, ClienteFinal, ConviteRetorno, Empresa
from core.security import token_descadastro
from core.tempo import agora_local, agora_utc
from integrations.email_client import EmailError, email_configurado, enviar_email

from .agenda import dia_aberto, horario_abertura, horario_fechamento, obter_slots_disponiveis
from .configuracoes import obter_configuracao
from .retorno import DIAS_DA_SEMANA, Retorno, link_retorno, quem_deve_voltar

logger = logging.getLogger(__name__)

CONVITES_POR_CICLO = 2
DIAS_ENTRE_CONVITES = 7
ANTECEDENCIA_VAGA = timedelta(hours=48)
CONVIDADOS_POR_VAGA = 5


def link_descadastro(cliente_id: int) -> str:
    return f"{settings.public_base_url}/convites/sair/{token_descadastro(cliente_id, settings.session_secret_key)}"


def pode_receber_convite(cliente: ClienteFinal) -> bool:
    return bool(cliente.email) and cliente.convites_recusados_em is None


def _primeiro_nome(cliente: ClienteFinal) -> str:
    return (cliente.nome or "").split(" ")[0]


def _rodape(empresa: Empresa, cliente: ClienteFinal) -> str:
    return (
        f"\n\nVocê recebe este e-mail porque já foi atendido em {empresa.nome}. "
        f"Para não receber mais convites, use este link:\n{link_descadastro(cliente.id)}\n"
    )


def _convites_por_cliente(db, empresa_id: int, clientes_ids) -> dict[int, list[ConviteRetorno]]:
    convites: dict[int, list[ConviteRetorno]] = {}
    if not clientes_ids:
        return convites
    for convite in db.query(ConviteRetorno).filter(
        ConviteRetorno.empresa_id == empresa_id, ConviteRetorno.cliente_final_id.in_(list(clientes_ids))
    ):
        convites.setdefault(convite.cliente_final_id, []).append(convite)
    return convites


def precisa_de_convite(retorno: Retorno, convites: list[ConviteRetorno], agora: datetime) -> bool:
    """Venceu o ciclo e ainda cabe convite: até dois por ciclo, e nenhum convite (nem de vaga) nos últimos dias."""
    if retorno.dias_atraso < 0 or not pode_receber_convite(retorno.cliente):
        return False
    if any(c.enviado_em > agora - timedelta(days=DIAS_ENTRE_CONVITES) for c in convites):
        return False
    do_ciclo = [
        c for c in convites
        if c.tipo == "retorno" and c.servico_id == retorno.servico.id and c.ultima_visita == retorno.ultima_visita
    ]
    return len(do_ciclo) < CONVITES_POR_CICLO


def texto_convite_retorno(retorno: Retorno, empresa: Empresa) -> tuple[str, str]:
    cliente, servico = retorno.cliente, retorno.servico
    nome = _primeiro_nome(cliente)
    assunto = f"{empresa.nome}: hora de marcar {servico.nome}?"
    corpo = (
        f"Olá{', ' + nome if nome else ''}!\n\n"
        f"Já faz {retorno.dias_desde_ultima} dias desde a sua última visita ({servico.nome}) em {empresa.nome}. "
        f"Separamos horários parecidos com os que você costuma vir. Para marcar com um toque:\n"
        f"{link_retorno(cliente.id, servico.id)}"
        f"{_rodape(empresa, cliente)}"
    )
    return assunto, corpo


def _no_horario_de_envio(empresa: Empresa, agora_empresa: datetime) -> bool:
    """Convites saem em dia de atendimento, dentro do expediente: ninguém recebe convite de madrugada."""
    return dia_aberto(empresa, agora_empresa.date()) and (
        horario_abertura(empresa) <= agora_empresa.time() < horario_fechamento(empresa)
    )


async def _enviar(db, empresa: Empresa, cliente: ClienteFinal, assunto: str, corpo: str, convite: ConviteRetorno) -> bool:
    try:
        await enviar_email(cliente.email, assunto, corpo)
    except EmailError:
        logger.exception("Falha ao enviar convite '%s' ao cliente %s da empresa %s", convite.tipo, cliente.id, empresa.id)
        return False
    db.add(convite)
    db.commit()
    return True


async def enviar_convites_de_retorno(db, agora: datetime | None = None) -> int:
    """Convida por e-mail quem passou da hora de voltar, nas empresas que ligaram os convites. `agora` é UTC."""
    if not email_configurado(obter_configuracao(db)):
        return 0
    agora = agora or agora_utc()
    enviados = 0
    empresas = db.query(Empresa).filter(Empresa.ativo.is_(True), Empresa.convite_retorno_email.is_(True)).all()
    for empresa in empresas:
        agora_empresa = agora_local(empresa, agora)
        if not _no_horario_de_envio(empresa, agora_empresa):
            continue
        lista = quem_deve_voltar(db, empresa, agora_empresa)
        candidatos = [r for r in (*lista.atrasado, *lista.muito_atrasado, *lista.em_breve) if r.dias_atraso >= 0]
        convites = _convites_por_cliente(db, empresa.id, {r.cliente.id for r in candidatos})
        for retorno in candidatos:
            if not precisa_de_convite(retorno, convites.get(retorno.cliente.id, []), agora):
                continue
            assunto, corpo = texto_convite_retorno(retorno, empresa)
            convite = ConviteRetorno(
                empresa_id=empresa.id,
                cliente_final_id=retorno.cliente.id,
                servico_id=retorno.servico.id,
                tipo="retorno",
                ultima_visita=retorno.ultima_visita,
                enviado_em=agora,
            )
            if await _enviar(db, empresa, retorno.cliente, assunto, corpo, convite):
                enviados += 1
    return enviados


def link_vaga(cliente_id: int, agendamento: Agendamento) -> str:
    parametros = {"horario": agendamento.data_hora.isoformat(timespec="minutes")}
    if agendamento.profissional_id:
        parametros["profissional"] = agendamento.profissional_id
    return f"{link_retorno(cliente_id, agendamento.servico_id)}?{urlencode(parametros)}"


def texto_convite_vaga(cliente: ClienteFinal, agendamento: Agendamento) -> tuple[str, str]:
    empresa, inicio = agendamento.empresa, agendamento.data_hora
    quando = f"{DIAS_DA_SEMANA[inicio.weekday()]}, {inicio:%d/%m}, às {inicio:%H:%M}"
    com_quem = f", com {agendamento.profissional.nome}" if agendamento.profissional else ""
    nome = _primeiro_nome(cliente)
    assunto = f"Abriu um horário em {empresa.nome}: {quando}"
    corpo = (
        f"Olá{', ' + nome if nome else ''}!\n\n"
        f"Abriu uma vaga para {agendamento.servico.nome} {quando}{com_quem}. Como está chegando a hora de você voltar, "
        f"avisamos você antes. Quem confirmar primeiro fica com ela:\n"
        f"{link_vaga(cliente.id, agendamento)}"
        f"{_rodape(empresa, cliente)}"
    )
    return assunto, corpo


def _vaga_ainda_livre(db, agendamento: Agendamento) -> bool:
    livres = obter_slots_disponiveis(
        db,
        agendamento.empresa,
        agendamento.servico,
        inicio_busca=agendamento.data_hora,
        dias_busca=0,
        limite=500,
        profissional_id=agendamento.profissional_id,
    )
    return any(slot.inicio_em == agendamento.data_hora for slot in livres)


def convidados_para_vaga(db, agendamento: Agendamento, agora_empresa: datetime) -> list[Retorno]:
    """Quem está para voltar nesse serviço (atrasados primeiro) e combina com o profissional da vaga."""
    if agendamento.servico is None or agendamento.servico.excluido_em is not None or not agendamento.servico.ativo:
        return []
    lista = quem_deve_voltar(db, agendamento.empresa, agora_empresa)
    ja_convidados = {
        cliente_id
        for (cliente_id,) in db.query(ConviteRetorno.cliente_final_id).filter(
            ConviteRetorno.agendamento_vaga_id == agendamento.id
        )
    }
    escolhidos = []
    for retorno in (*lista.atrasado, *lista.em_breve, *lista.muito_atrasado):
        if (
            retorno.servico.id != agendamento.servico_id
            or retorno.cliente.id == agendamento.cliente_final_id
            or retorno.cliente.id in ja_convidados
            or not pode_receber_convite(retorno.cliente)
        ):
            continue
        if agendamento.profissional_id and retorno.profissional and retorno.profissional.id != agendamento.profissional_id:
            continue
        escolhidos.append(retorno)
        if len(escolhidos) >= CONVIDADOS_POR_VAGA:
            break
    return escolhidos


async def oferecer_vaga(agendamento_id: int) -> int:
    """Depois de um cancelamento, convida quem está para voltar. Roda em segundo plano com a própria sessão."""
    db = SessionLocal()
    try:
        agendamento = (
            db.query(Agendamento)
            .options(joinedload(Agendamento.empresa), joinedload(Agendamento.servico), joinedload(Agendamento.profissional))
            .filter(Agendamento.id == agendamento_id)
            .first()
        )
        if not agendamento or agendamento.status != "cancelado":
            return 0
        empresa = agendamento.empresa
        if not empresa.ativo or not empresa.convite_retorno_email or not email_configurado(obter_configuracao(db)):
            return 0
        agora_empresa = agora_local(empresa)
        if not agora_empresa < agendamento.data_hora <= agora_empresa + ANTECEDENCIA_VAGA:
            return 0
        if not _vaga_ainda_livre(db, agendamento):
            return 0

        enviados = 0
        for retorno in convidados_para_vaga(db, agendamento, agora_empresa):
            assunto, corpo = texto_convite_vaga(retorno.cliente, agendamento)
            convite = ConviteRetorno(
                empresa_id=empresa.id,
                cliente_final_id=retorno.cliente.id,
                servico_id=agendamento.servico_id,
                tipo="vaga",
                ultima_visita=retorno.ultima_visita,
                agendamento_vaga_id=agendamento.id,
            )
            if await _enviar(db, empresa, retorno.cliente, assunto, corpo, convite):
                enviados += 1
        return enviados
    except Exception:
        logger.exception("Falha ao oferecer a vaga do agendamento %s", agendamento_id)
        return 0
    finally:
        db.close()


def convites_enviados(db, empresa_id: int, desde: datetime) -> int:
    return (
        db.query(ConviteRetorno)
        .filter(ConviteRetorno.empresa_id == empresa_id, ConviteRetorno.enviado_em >= desde)
        .count()
    )
