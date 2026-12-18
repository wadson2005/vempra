"""Baixa dos atendimentos sem trabalho para a equipe.

O sistema presume que o cliente compareceu. Na virada do dia, todo atendimento do dia
anterior que ninguém marcou como falta (nem cancelou) vira "Concluído" sozinho, com a
marca `baixa_automatica`. A equipe só avisa a exceção: pelo botão "Faltou" na agenda ou
pelo link "Faltou" do resumo que o dono recebe por e-mail no fim do expediente.
"""

from __future__ import annotations

import logging
from datetime import datetime, time, timedelta

from sqlalchemy.orm import joinedload

from core.config import settings
from core.models import STATUS_ATIVOS, Agendamento, Empresa
from core.security import token_falta
from core.tempo import agora_local, agora_utc
from integrations.email_client import EmailError, email_configurado, enviar_email

from .agenda import horario_fechamento
from .configuracoes import obter_configuracao
from .metricas import JANELA_BAIXA_DIAS

logger = logging.getLogger(__name__)

# Até quantos dias depois do horário o link "Faltou" do resumo ainda funciona.
VALIDADE_LINK_FALTA_DIAS = 7


def concluir_atendimentos_passados(db, agora: datetime | None = None) -> int:
    """Conclui os atendimentos de dias anteriores que continuam como agendado ou confirmado.

    `agora` é um instante UTC. Cada empresa usa o próprio fuso para saber quando o dia virou. Olha só os
    últimos JANELA_BAIXA_DIAS dias, para não reescrever o histórico de antes do recurso existir.
    Idempotente: rodar de novo no mesmo dia não muda nada.
    """
    agora = agora or agora_utc()
    total = 0
    for empresa in db.query(Empresa).all():
        inicio_de_hoje = datetime.combine(agora_local(empresa, agora).date(), time.min)
        try:
            total += (
                db.query(Agendamento)
                .filter(
                    Agendamento.empresa_id == empresa.id,
                    Agendamento.status.in_(STATUS_ATIVOS),
                    Agendamento.data_hora < inicio_de_hoje,
                    Agendamento.data_hora >= inicio_de_hoje - timedelta(days=JANELA_BAIXA_DIAS),
                )
                .update({"status": "concluido", "baixa_automatica": True}, synchronize_session=False)
            )
            db.commit()
        except Exception:
            db.rollback()
            logger.exception("Falha na baixa automática da empresa %s", empresa.id)
    return total


def link_falta(agendamento_id: int) -> str:
    return f"{settings.public_base_url}/falta/{token_falta(agendamento_id, settings.session_secret_key)}"


def pode_marcar_falta_pelo_link(agendamento: Agendamento, agora_empresa: datetime) -> bool:
    """O horário já começou, faz no máximo 7 dias e o atendimento não foi cancelado."""
    return (
        agendamento.status != "cancelado"
        and agendamento.data_hora <= agora_empresa
        and agendamento.data_hora >= agora_empresa - timedelta(days=VALIDADE_LINK_FALTA_DIAS)
    )


def _resumo_pendente(empresa: Empresa, agora_empresa: datetime) -> bool:
    """Quer o resumo, ainda não recebeu o de hoje e o expediente já fechou."""
    if not (empresa.ativo and empresa.email and empresa.resumo_diario_email is not False):
        return False
    if empresa.resumo_diario_enviado_em == agora_empresa.date():
        return False
    return agora_empresa.time() >= horario_fechamento(empresa)


def atendimentos_do_dia(db, empresa: Empresa, dia) -> list[Agendamento]:
    """Atendimentos do dia que não foram cancelados nem marcados como falta, do primeiro ao último."""
    inicio = datetime.combine(dia, time.min)
    return (
        db.query(Agendamento)
        .options(joinedload(Agendamento.cliente_final), joinedload(Agendamento.servico), joinedload(Agendamento.profissional))
        .filter(
            Agendamento.empresa_id == empresa.id,
            Agendamento.status.in_((*STATUS_ATIVOS, "concluido")),
            Agendamento.data_hora >= inicio,
            Agendamento.data_hora < inicio + timedelta(days=1),
        )
        .order_by(Agendamento.data_hora.asc())
        .all()
    )


def texto_do_resumo(empresa: Empresa, atendimentos: list[Agendamento]) -> tuple[str, str]:
    total = len(atendimentos)
    plural = "atendimento" if total == 1 else "atendimentos"
    assunto = f"Resumo de hoje: {total} {plural}. Alguém faltou?"
    linhas = [
        f"Olá! Hoje a {empresa.nome} teve {total} {plural} na agenda.",
        "",
        'Alguém faltou? Toque em "Faltou" embaixo do nome. Não precisa marcar quem veio: '
        "à meia-noite, quem não tiver falta marcada conta como atendido.",
        "",
    ]
    for agendamento in atendimentos:
        cliente = agendamento.cliente_final
        detalhe = agendamento.servico.nome
        if agendamento.profissional:
            detalhe += f", com {agendamento.profissional.nome}"
        linhas.append(f"{agendamento.data_hora.strftime('%H:%M')} - {cliente.nome or cliente.telefone} ({detalhe})")
        linhas.append(f"Faltou: {link_falta(agendamento.id)}")
        linhas.append("")
    linhas.append(
        f"Para não receber este resumo, desligue em Minha agenda, Lembretes: {settings.public_base_url}/admin/configurar/lembretes"
    )
    return assunto, "\n".join(linhas)


async def _enviar_resumo_da_empresa(db, empresa: Empresa, agora_empresa: datetime) -> bool:
    """Manda o resumo de hoje, se já for a hora. Devolve True se um e-mail saiu."""
    if not _resumo_pendente(empresa, agora_empresa):
        return False
    atendimentos = atendimentos_do_dia(db, empresa, agora_empresa.date())
    # Atendimento marcado para depois do fechamento: espera ele começar, para entrar na lista.
    if any(a.data_hora > agora_empresa for a in atendimentos):
        return False
    enviou = False
    if atendimentos:
        assunto, corpo = texto_do_resumo(empresa, atendimentos)
        try:
            await enviar_email(empresa.email, assunto, corpo)
        except EmailError:
            logger.exception("Falha ao enviar o resumo do dia da empresa %s", empresa.id)
            return False
        enviou = True
    # Dia sem atendimento também fecha: não volta a procurar a cada volta do laço.
    empresa.resumo_diario_enviado_em = agora_empresa.date()
    db.commit()
    return enviou


async def enviar_resumos_do_dia(db, agora: datetime | None = None) -> int:
    """Envia, a cada empresa que quer, o resumo do dia depois do fechamento. Devolve quantos saíram.

    Uma empresa com problema não impede as outras: o erro vai para o log e o laço segue.
    """
    if not email_configurado(obter_configuracao(db)):
        return 0
    agora = agora or agora_utc()
    enviados = 0
    for empresa in db.query(Empresa).all():
        try:
            if await _enviar_resumo_da_empresa(db, empresa, agora_local(empresa, agora)):
                enviados += 1
        except Exception:
            db.rollback()
            logger.exception("Falha ao preparar o resumo do dia da empresa %s", empresa.id)
    return enviados
