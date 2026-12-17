"""Arquivo de calendário (.ics) e link do Google Agenda de um agendamento.

O cliente toca em "Adicionar à agenda" e o próprio celular passa a lembrar do horário,
sem depender de e-mail. Os horários de agenda são locais da empresa; aqui viram UTC
(sufixo Z), que qualquer aplicativo de calendário converte para o fuso do aparelho.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode

from core.models import Agendamento
from core.tempo import agora_utc, fuso_da_empresa

ALARME_ANTECEDENCIA = timedelta(hours=2)
_FORMATO_UTC = "%Y%m%dT%H%M%SZ"


def _intervalo_utc(agendamento: Agendamento) -> tuple[datetime, datetime]:
    fuso = fuso_da_empresa(agendamento.empresa)
    inicio = agendamento.data_hora
    fim = agendamento.fim_em or inicio + timedelta(minutes=agendamento.duracao_minutos or 30)
    return (
        inicio.replace(tzinfo=fuso).astimezone(UTC),
        fim.replace(tzinfo=fuso).astimezone(UTC),
    )


def _titulo(agendamento: Agendamento) -> str:
    return f"{agendamento.servico.nome} - {agendamento.empresa.nome}"


def _descricao(agendamento: Agendamento, link_gestao: str) -> str:
    linhas = [f"Serviço: {agendamento.servico.nome}"]
    if agendamento.profissional:
        linhas.append(f"Profissional: {agendamento.profissional.nome}")
    linhas.append(f"Para remarcar ou cancelar: {link_gestao}")
    return "\n".join(linhas)


def _escapar(texto: str) -> str:
    """Escapa texto conforme a RFC 5545 (barra, ponto e vírgula, vírgula e quebra de linha)."""
    return (
        texto.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\\n")
    )


def _dobrar(linha: str) -> str:
    """Quebra linhas acima de 75 bytes (RFC 5545), sem partir caracteres acentuados."""
    partes, atual = [], ""
    for caractere in linha:
        limite = 75 if not partes else 74  # as continuações começam com um espaço
        if len((atual + caractere).encode("utf-8")) > limite:
            partes.append(atual)
            atual = caractere
        else:
            atual += caractere
    partes.append(atual)
    return "\r\n ".join(partes)


def gerar_ics(agendamento: Agendamento, link_gestao: str, dominio: str) -> str:
    inicio, fim = _intervalo_utc(agendamento)
    agora = agora_utc()
    linhas = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Vempra//Agenda online//PT-BR",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        "BEGIN:VEVENT",
        f"UID:agendamento-{agendamento.id}@{dominio}",
        f"DTSTAMP:{agora.strftime(_FORMATO_UTC)}",
        # Sempre maior que a versão baixada antes: depois de uma remarcação, o calendário troca o evento.
        f"SEQUENCE:{int(agora.replace(tzinfo=UTC).timestamp())}",
        f"DTSTART:{inicio.strftime(_FORMATO_UTC)}",
        f"DTEND:{fim.strftime(_FORMATO_UTC)}",
        f"SUMMARY:{_escapar(_titulo(agendamento))}",
        f"DESCRIPTION:{_escapar(_descricao(agendamento, link_gestao))}",
    ]
    if agendamento.empresa.endereco:
        linhas.append(f"LOCATION:{_escapar(agendamento.empresa.endereco)}")
    linhas += [
        f"URL:{link_gestao}",
        "BEGIN:VALARM",
        "ACTION:DISPLAY",
        f"DESCRIPTION:{_escapar(_titulo(agendamento))}",
        f"TRIGGER:-PT{int(ALARME_ANTECEDENCIA.total_seconds() // 3600)}H",
        "END:VALARM",
        "END:VEVENT",
        "END:VCALENDAR",
    ]
    return "\r\n".join(_dobrar(linha) for linha in linhas) + "\r\n"


def link_google_agenda(agendamento: Agendamento, link_gestao: str) -> str:
    inicio, fim = _intervalo_utc(agendamento)
    parametros = {
        "action": "TEMPLATE",
        "text": _titulo(agendamento),
        "dates": f"{inicio.strftime(_FORMATO_UTC)}/{fim.strftime(_FORMATO_UTC)}",
        "details": _descricao(agendamento, link_gestao),
    }
    if agendamento.empresa.endereco:
        parametros["location"] = agendamento.empresa.endereco
    return "https://calendar.google.com/calendar/render?" + urlencode(parametros)
