"""Links públicos e avisos por e-mail de agendamentos feitos ou alterados pelo cliente.

Os e-mails são opcionais: sem Resend configurado (`email_configurado`), nada é enviado
e o agendamento segue normalmente. Rodam em segundo plano (BackgroundTasks), com a
própria sessão de banco, depois que a resposta já foi entregue ao cliente.
"""

from __future__ import annotations

import logging

from sqlalchemy.orm import joinedload

from core.config import settings
from core.database import SessionLocal
from core.models import Agendamento
from core.security import token_gestao_agendamento
from integrations.email_client import EmailError, email_configurado, enviar_email

from .agenda import formatar_data_hora
from .calendario import link_google_agenda
from .configuracoes import obter_configuracao

logger = logging.getLogger(__name__)

EVENTOS = {
    "novo": ("Agendamento confirmado", "Novo agendamento"),
    "remarcado": ("Agendamento remarcado", "Agendamento remarcado pelo cliente"),
    "cancelado": ("Agendamento cancelado", "Agendamento cancelado pelo cliente"),
}


def link_agenda(empresa) -> str:
    return f"{settings.public_base_url}/agendar/{empresa.slug}"


def link_gestao(agendamento_id: int) -> str:
    return f"{settings.public_base_url}/agendamento/{token_gestao_agendamento(agendamento_id, settings.session_secret_key)}"


def _resumo(agendamento: Agendamento) -> str:
    linhas = [
        f"Serviço: {agendamento.servico.nome}",
        f"Data: {formatar_data_hora(agendamento.data_hora)}",
    ]
    if agendamento.profissional:
        linhas.append(f"Profissional: {agendamento.profissional.nome}")
    return "\n".join(linhas)


async def avisar_agendamento(agendamento_id: int, evento: str) -> None:
    """Envia ao cliente (se tiver e-mail) e à empresa (se tiver e-mail) o aviso do evento."""
    assunto_cliente, assunto_empresa = EVENTOS[evento]
    db = SessionLocal()
    try:
        if not email_configurado(obter_configuracao(db)):
            return
        agendamento = (
            db.query(Agendamento)
            .options(
                joinedload(Agendamento.empresa),
                joinedload(Agendamento.servico),
                joinedload(Agendamento.cliente_final),
                joinedload(Agendamento.profissional),
            )
            .filter(Agendamento.id == agendamento_id)
            .first()
        )
        if not agendamento:
            return
        empresa = agendamento.empresa
        cliente = agendamento.cliente_final
        resumo = _resumo(agendamento)

        envios = []
        if cliente.email:
            corpo = f"Olá {cliente.nome or ''}!\n\n{assunto_cliente} na {empresa.nome}.\n\n{resumo}\n\n"
            if evento != "cancelado":
                gestao = link_gestao(agendamento.id)
                corpo += (
                    f"Para remarcar ou cancelar, use este link:\n{gestao}\n\n"
                    f"Adicione à agenda do celular para receber o aviso:\n"
                    f"Google Agenda: {link_google_agenda(agendamento, gestao)}\n"
                    f"iPhone e outros calendários: {gestao}/calendario.ics\n"
                )
            envios.append((cliente.email, f"{assunto_cliente} - {empresa.nome}", corpo))
        if empresa.email:
            corpo = (
                f"{assunto_empresa} pela página de agendamento.\n\n"
                f"Cliente: {cliente.nome or '-'} ({cliente.telefone})\n{resumo}\n\n"
                f"Veja a agenda: {settings.public_base_url}/admin/agendamentos\n"
            )
            envios.append((empresa.email, f"{assunto_empresa}: {cliente.nome or cliente.telefone}", corpo))

        for destinatario, assunto, corpo in envios:
            try:
                await enviar_email(destinatario, assunto, corpo)
            except EmailError:
                logger.exception("Falha ao enviar aviso '%s' do agendamento %s", evento, agendamento_id)
    except Exception:
        logger.exception("Falha ao preparar aviso '%s' do agendamento %s", evento, agendamento_id)
    finally:
        db.close()
