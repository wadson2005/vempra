from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

from sqlalchemy.orm import joinedload

from core.models import STATUS_AGENDAMENTO, STATUS_ATIVOS, STATUS_SEM_ATENDIMENTO, Agendamento, ClienteFinal, Empresa, Profissional, Servico
from core.tempo import agora_local, agora_utc

DEFAULT_HORARIO_ABERTURA = time(8, 0)
DEFAULT_HORARIO_FECHAMENTO = time(18, 0)
DEFAULT_INTERVALO_MINUTOS = 15
LOOKAHEAD_PADRAO_DIAS = 14
PERIODOS = {
    "manha": (time(8, 0), time(12, 0)),
    "tarde": (time(12, 0), time(18, 0)),
}


def _agora(empresa: Empresa | None = None) -> datetime:
    """Agora no horário local da empresa — mesma referência de `Agendamento.data_hora`."""
    return agora_local(empresa)


@dataclass(frozen=True)
class SlotDisponivel:
    inicio_em: datetime
    fim_em: datetime

    @property
    def id(self) -> str:
        return self.inicio_em.isoformat(timespec="minutes")

    @property
    def titulo(self) -> str:
        return self.inicio_em.strftime("%d/%m %H:%M")

    @property
    def descricao(self) -> str:
        return self.fim_em.strftime("até %H:%M")


@dataclass
class ValidacaoAgendamento:
    ok: bool
    mensagem: str
    sugestoes: list[SlotDisponivel] = field(default_factory=list)
    # Profissional que vai atender (escolhido pelo cliente ou o mais livre do dia); None = agenda única.
    profissional_id: int | None = None


# Marcador de "manter o profissional atual" em reagendar_agendamento.
MANTER_PROFISSIONAL = object()


def _primeiro_texto(valor, padrao: str) -> str:
    texto = (valor or "").strip()
    return texto if texto else padrao


def _primeiro_inteiro(valor, padrao: int) -> int:
    try:
        if valor is None:
            raise ValueError
        return int(valor)
    except (TypeError, ValueError):
        return padrao


def _parse_lista_inteiros(valor) -> set[int]:
    texto = (valor or "").strip()
    if not texto:
        return set()
    itens = set()
    for parte in texto.split(","):
        parte = parte.strip()
        if not parte:
            continue
        try:
            itens.add(int(parte))
        except ValueError:
            continue
    return itens


def _parse_lista_datas(valor) -> set[date]:
    texto = (valor or "").strip()
    if not texto:
        return set()
    itens = set()
    for parte in texto.split(","):
        parte = parte.strip()
        if not parte:
            continue
        try:
            itens.add(date.fromisoformat(parte))
        except ValueError:
            continue
    return itens


def _parse_hora(valor, padrao: time) -> time:
    texto = _primeiro_texto(valor, padrao.strftime("%H:%M"))
    try:
        hora_texto, minuto_texto = texto.split(":")
        return time(int(hora_texto), int(minuto_texto))
    except ValueError:
        return padrao


def horario_abertura(empresa: Empresa) -> time:
    return _parse_hora(empresa.horario_abertura, DEFAULT_HORARIO_ABERTURA)


def horario_fechamento(empresa: Empresa) -> time:
    return _parse_hora(empresa.horario_fechamento, DEFAULT_HORARIO_FECHAMENTO)


def intervalo_entre_atendimentos(empresa: Empresa) -> int:
    return max(_primeiro_inteiro(empresa.intervalo_entre_atendimentos_minutos, DEFAULT_INTERVALO_MINUTOS), 0)


def duracao_servico(servico: Servico) -> int:
    return max(_primeiro_inteiro(servico.duracao_minutos, 30), 1)


def dias_indisponiveis(empresa: Empresa) -> set[int]:
    return _parse_lista_inteiros(empresa.dias_indisponiveis)


def dias_funcionamento(empresa: Empresa) -> set[int]:
    dias = _parse_lista_inteiros(empresa.dias_funcionamento)
    return dias if dias else {0, 1, 2, 3, 4, 5}


def datas_indisponiveis(empresa: Empresa) -> set[date]:
    return _parse_lista_datas(empresa.datas_indisponiveis)


def _horario_almoco(empresa: Empresa) -> tuple[time, time] | None:
    inicio = empresa.horario_almoco_inicio
    fim = empresa.horario_almoco_fim
    if not inicio or not fim:
        return None
    try:
        hora_inicio = _parse_hora(inicio, DEFAULT_HORARIO_ABERTURA)
        hora_fim = _parse_hora(fim, DEFAULT_HORARIO_FECHAMENTO)
    except Exception:
        return None
    if hora_inicio >= hora_fim:
        return None
    return hora_inicio, hora_fim


def _faixa_periodo(periodo: str | None) -> tuple[time, time] | None:
    if not periodo:
        return None
    chave = periodo.strip().lower()
    return PERIODOS.get(chave)


def _data_disponivel(empresa: Empresa, dia: date) -> bool:
    if dia in datas_indisponiveis(empresa):
        return False
    if dia.weekday() in dias_indisponiveis(empresa):
        return False
    return dia.weekday() in dias_funcionamento(empresa)


def _cruza_almoco(inicio: datetime, fim: datetime, empresa: Empresa) -> bool:
    faixa = _horario_almoco(empresa)
    if not faixa:
        return False
    almoco_inicio, almoco_fim = faixa
    almoco_inicio_dt = datetime.combine(inicio.date(), almoco_inicio)
    almoco_fim_dt = datetime.combine(inicio.date(), almoco_fim)
    return not (fim <= almoco_inicio_dt or inicio >= almoco_fim_dt)


def _intervalo_agendamento(agendamento: Agendamento, servico: Servico | None = None) -> tuple[datetime, datetime]:
    inicio = agendamento.data_hora
    duracao = agendamento.duracao_minutos or (servico.duracao_minutos if servico else 30)
    fim = agendamento.fim_em or (inicio + timedelta(minutes=duracao))
    return inicio, fim


def _conflicta(
    inicio: datetime, fim: datetime, bloqueio_inicio: datetime, bloqueio_fim: datetime, buffer_minutos: int
) -> bool:
    margem = timedelta(minutes=buffer_minutos)
    return not (fim <= bloqueio_inicio - margem or inicio >= bloqueio_fim + margem)


def _agendamentos_em_janela(
    db, empresa_id: int, inicio: datetime, fim: datetime, ignorar_agendamento_id: int | None = None
) -> list[Agendamento]:
    query = (
        db.query(Agendamento)
        .options(joinedload(Agendamento.servico))
        .filter(
            Agendamento.empresa_id == empresa_id,
            Agendamento.status.notin_(STATUS_SEM_ATENDIMENTO),
            Agendamento.data_hora < fim,
            Agendamento.data_hora >= inicio,
        )
    )
    if ignorar_agendamento_id:
        query = query.filter(Agendamento.id != ignorar_agendamento_id)
    return query.all()


def passo_da_grade(duracao_minutos: int, buffer_minutos: int) -> int:
    """De quanto em quanto tempo os horários são oferecidos.

    Acompanha a duração do serviço mais o intervalo (um corte de 30 min vira
    08:00, 08:30, 09:00...), limitado entre 15 e 30 minutos: nem uma lista de
    horários de 5 em 5 minutos, nem buracos grandes para serviços longos.
    """
    return max(15, min(30, duracao_minutos + buffer_minutos))


def profissionais_ativos(db, empresa_id: int) -> list[Profissional]:
    return (
        db.query(Profissional)
        .filter(
            Profissional.empresa_id == empresa_id,
            Profissional.ativo.is_(True),
            Profissional.excluido_em.is_(None),
        )
        .order_by(Profissional.nome.asc(), Profissional.id.asc())
        .all()
    )


def _profissionais_livres(
    inicio: datetime,
    fim: datetime,
    agendamentos: list[Agendamento],
    buffer_minutos: int,
    profissionais: list[Profissional],
    profissional_id: int | None = None,
) -> list[int | None]:
    """Quem pode atender no intervalo. `[None]` = agenda única livre; `[]` = ninguém.

    Sem profissionais cadastrados, a empresa é uma agenda única (um atendimento por
    vez). Com profissionais, cada um atende um cliente por vez; agendamentos antigos
    sem profissional ocupam "alguém" e reduzem a capacidade do horário.
    """
    conflitantes = [
        agendamento
        for agendamento in agendamentos
        if _conflicta(inicio, fim, *_intervalo_agendamento(agendamento, agendamento.servico), buffer_minutos)
    ]
    if not profissionais:
        return [] if conflitantes else [None]

    ocupados = {agendamento.profissional_id for agendamento in conflitantes if agendamento.profissional_id}
    sem_profissional = sum(1 for agendamento in conflitantes if agendamento.profissional_id is None)
    livres = [profissional.id for profissional in profissionais if profissional.id not in ocupados]
    if len(livres) <= sem_profissional:
        return []
    if profissional_id is not None:
        return [profissional_id] if profissional_id in livres else []
    return livres


def _escolher_profissional(livres: list[int | None], agendamentos: list[Agendamento], dia: date) -> int | None:
    """Sem preferência do cliente, distribui: quem tem menos atendimentos no dia."""
    if livres == [None]:
        return None
    carga = {
        pid: sum(1 for a in agendamentos if a.profissional_id == pid and a.data_hora.date() == dia) for pid in livres
    }
    return min(livres, key=lambda pid: (carga[pid], livres.index(pid)))


def obter_slots_disponiveis(
    db,
    empresa: Empresa,
    servico: Servico,
    periodo: str | None = None,
    inicio_busca: datetime | None = None,
    dias_busca: int = LOOKAHEAD_PADRAO_DIAS,
    limite: int = 12,
    ignorar_agendamento_id: int | None = None,
    profissional_id: int | None = None,
) -> list[SlotDisponivel]:
    abertura = horario_abertura(empresa)
    fechamento = horario_fechamento(empresa)
    buffer_minutos = intervalo_entre_atendimentos(empresa)
    duracao = timedelta(minutes=duracao_servico(servico))
    passo = timedelta(minutes=passo_da_grade(duracao_servico(servico), buffer_minutos))
    agora = _agora(empresa)
    inicio_base = max(inicio_busca or agora, agora)
    periodo_faixa = _faixa_periodo(periodo)
    profissionais = profissionais_ativos(db, empresa.id)
    agendamentos = _agendamentos_em_janela(
        db,
        empresa.id,
        inicio_base - timedelta(days=1),
        inicio_base + timedelta(days=dias_busca + 1),
        ignorar_agendamento_id=ignorar_agendamento_id,
    )

    slots: list[SlotDisponivel] = []
    data_corrente = inicio_base.date()
    for offset in range(dias_busca + 1):
        dia = data_corrente + timedelta(days=offset)
        if not _data_disponivel(empresa, dia):
            continue

        inicio_dia = datetime.combine(dia, abertura)
        fim_dia = datetime.combine(dia, fechamento)

        if periodo_faixa:
            periodo_inicio, periodo_fim = periodo_faixa
            inicio_dia = max(inicio_dia, datetime.combine(dia, periodo_inicio))
            fim_dia = min(fim_dia, datetime.combine(dia, periodo_fim))

        cursor = inicio_dia
        while cursor + duracao <= fim_dia:
            if cursor < inicio_base:
                cursor += passo
                continue

            fim_slot = cursor + duracao
            if _cruza_almoco(cursor, fim_slot, empresa):
                cursor += passo
                continue

            if _profissionais_livres(cursor, fim_slot, agendamentos, buffer_minutos, profissionais, profissional_id):
                slots.append(SlotDisponivel(cursor, fim_slot))
                if len(slots) >= limite:
                    return slots

            cursor += passo

    return slots


def validar_agendamento(
    db,
    empresa: Empresa,
    servico: Servico,
    inicio_em: datetime,
    ignorar_agendamento_id: int | None = None,
    profissional_id: int | None = None,
    pelo_painel: bool = False,
) -> ValidacaoAgendamento:
    """Confere se o horário pode ser agendado e decide quem atende.

    `pelo_painel=True` (equipe lançando um agendamento) dispensa só a exigência de
    agenda aberta (`Empresa.ativo`); expediente, almoço, folgas e conflitos continuam valendo.
    """

    def sugestoes(a_partir_de: datetime) -> list[SlotDisponivel]:
        return obter_slots_disponiveis(
            db,
            empresa,
            servico,
            inicio_busca=a_partir_de,
            ignorar_agendamento_id=ignorar_agendamento_id,
            profissional_id=profissional_id,
        )

    if not empresa.ativo and not pelo_painel:
        return ValidacaoAgendamento(False, "Esta empresa não está recebendo agendamentos no momento.")

    if servico.empresa_id != empresa.id or not servico.ativo or servico.excluido_em is not None:
        return ValidacaoAgendamento(False, "Este serviço está indisponível no momento.")

    profissionais = profissionais_ativos(db, empresa.id)
    if profissional_id is not None and profissional_id not in {p.id for p in profissionais}:
        return ValidacaoAgendamento(False, "Este profissional não está disponível. Escolha outro.")

    if not _data_disponivel(empresa, inicio_em.date()):
        return ValidacaoAgendamento(
            False, "Este dia está indisponível para atendimento. Escolha outra data.", sugestoes(inicio_em)
        )

    abertura = horario_abertura(empresa)
    fechamento = horario_fechamento(empresa)
    buffer_minutos = intervalo_entre_atendimentos(empresa)
    duracao = timedelta(minutes=duracao_servico(servico))
    inicio_dia = datetime.combine(inicio_em.date(), abertura)
    fim_dia = datetime.combine(inicio_em.date(), fechamento)
    fim_em = inicio_em + duracao

    if inicio_em < _agora(empresa):
        return ValidacaoAgendamento(
            False, "Esse horário já passou. Escolha um horário futuro.", sugestoes(_agora(empresa))
        )

    if inicio_em < inicio_dia or fim_em > fim_dia:
        return ValidacaoAgendamento(
            False,
            f"Fora do horário de funcionamento. Atendemos entre {abertura.strftime('%H:%M')} e {fechamento.strftime('%H:%M')}",
            sugestoes(inicio_em),
        )

    if _cruza_almoco(inicio_em, fim_em, empresa):
        return ValidacaoAgendamento(
            False, "Esse horário cai no intervalo de almoço. Escolha outro horário.", sugestoes(inicio_em)
        )

    agendamentos = _agendamentos_em_janela(
        db,
        empresa.id,
        inicio_em - timedelta(days=1),
        fim_em + timedelta(days=1),
        ignorar_agendamento_id=ignorar_agendamento_id,
    )
    livres = _profissionais_livres(inicio_em, fim_em, agendamentos, buffer_minutos, profissionais, profissional_id)
    if not livres:
        return ValidacaoAgendamento(False, "Esse horário já está ocupado. Escolha outro horário.", sugestoes(inicio_em))

    escolhido = _escolher_profissional(livres, agendamentos, inicio_em.date())
    return ValidacaoAgendamento(True, "Horário disponível.", profissional_id=escolhido)


def parsear_data_hora_texto(texto: str, base: datetime | None = None) -> datetime | None:
    base = base or _agora()
    bruto = texto.strip().lower()
    bruto = bruto.replace("às", " ")
    bruto = bruto.replace("hs", "h")
    bruto = bruto.replace("horas", "h")
    bruto = re.sub(r"\b(\d{1,2})h\b", r"\1:00", bruto)
    bruto = re.sub(r"\b(\d{1,2})h(\d{2})\b", r"\1:\2", bruto)

    amanha = "amanha" in bruto or "amanhã" in bruto
    hoje = "hoje" in bruto
    bruto = bruto.replace("amanha", "").replace("amanhã", "").replace("hoje", "")
    bruto = re.sub(r"\s+", " ", bruto).strip()

    data_texto = None
    data_match = re.search(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{4}))?\b", bruto)
    if data_match:
        data_texto = data_match.group(0)
        bruto = re.sub(rf"\b{re.escape(data_texto)}\b", "", bruto).strip()

    hora_match = re.search(r"\b(\d{1,2})(?::(\d{2}))?\b", bruto)
    if not hora_match:
        return None

    hora = int(hora_match.group(1))
    minuto = int(hora_match.group(2) or 0)

    # Data/hora impossível digitada pelo cliente ("31/02", "25h") vira "não entendi", nunca um 500.
    try:
        if data_match:
            dia = int(data_match.group(1))
            mes = int(data_match.group(2))
            ano = int(data_match.group(3) or base.year)
            parsed = datetime(ano, mes, dia, hora, minuto)
            if data_match.group(3) is None and parsed < base and not hoje and not amanha:
                parsed = parsed.replace(year=base.year + 1)
            return parsed

        if amanha or hoje:
            dia_base = base.date() + timedelta(days=1 if amanha else 0)
            return datetime(dia_base.year, dia_base.month, dia_base.day, hora, minuto)
    except ValueError:
        return None

    return None


def formatar_data_hora(dt: datetime) -> str:
    return dt.strftime("%d/%m/%Y às %H:%M")


def _travar_empresa_para_escrita(db, empresa: Empresa) -> None:
    """Serializa concorrência: trava a linha da empresa até o commit/rollback da
    transação atual. Sem isso, duas mensagens simultâneas pedindo o mesmo horário
    podem passar juntas por `validar_agendamento` (nenhuma vê o agendamento da
    outra ainda) e as duas seriam gravadas — overbooking. No Postgres (produção)
    a segunda chamada bloqueia aqui até a primeira liberar a trava; no SQLite
    (testes/dev) `with_for_update()` é ignorado, então a garantia de exclusão
    mútua real só vale em produção.
    """
    db.query(Empresa).filter(Empresa.id == empresa.id).with_for_update().first()


def agendar_servico(
    db,
    empresa: Empresa,
    servico: Servico,
    numero: str,
    inicio_em: datetime,
    *,
    profissional_id: int | None = None,
    nome: str | None = None,
    email: str | None = None,
    origem: str = "painel",
    observacao: str | None = None,
    pelo_painel: bool = False,
) -> tuple[Agendamento | None, ValidacaoAgendamento]:
    """Valida e grava o agendamento, criando o cliente pelo telefone se for novo."""
    argumentos = {"profissional_id": profissional_id, "pelo_painel": pelo_painel}
    validacao = validar_agendamento(db, empresa, servico, inicio_em, **argumentos)
    if not validacao.ok:
        return None, validacao

    _travar_empresa_para_escrita(db, empresa)
    validacao = validar_agendamento(db, empresa, servico, inicio_em, **argumentos)
    if not validacao.ok:
        db.rollback()
        return None, validacao

    numero_limpo = numero.split("@")[0]
    cliente = db.query(ClienteFinal).filter_by(empresa_id=empresa.id, telefone=numero_limpo).first()
    if not cliente:
        cliente = ClienteFinal(empresa_id=empresa.id, telefone=numero_limpo)
        db.add(cliente)
    if nome:
        cliente.nome = nome
    if email:
        cliente.email = email
    db.flush()

    duracao = duracao_servico(servico)
    agendamento = Agendamento(
        empresa_id=empresa.id,
        cliente_final_id=cliente.id,
        servico_id=servico.id,
        profissional_id=validacao.profissional_id,
        data_hora=inicio_em,
        fim_em=inicio_em + timedelta(minutes=duracao),
        duracao_minutos=duracao,
        status="agendado",
        origem=origem,
        observacao=observacao,
    )
    db.add(agendamento)
    db.commit()
    db.refresh(agendamento)
    return agendamento, validacao


def reagendar_agendamento(
    db,
    empresa: Empresa,
    agendamento: Agendamento,
    inicio_em: datetime,
    profissional_id=MANTER_PROFISSIONAL,
    pelo_painel: bool = False,
) -> tuple[Agendamento | None, ValidacaoAgendamento]:
    """Move o agendamento. Por padrão mantém o mesmo profissional (se ainda ativo)."""
    servico = agendamento.servico
    if profissional_id is MANTER_PROFISSIONAL:
        ativos = {p.id for p in profissionais_ativos(db, empresa.id)}
        profissional_id = agendamento.profissional_id if agendamento.profissional_id in ativos else None

    argumentos = {
        "ignorar_agendamento_id": agendamento.id,
        "profissional_id": profissional_id,
        "pelo_painel": pelo_painel,
    }
    validacao = validar_agendamento(db, empresa, servico, inicio_em, **argumentos)
    if not validacao.ok:
        return None, validacao

    _travar_empresa_para_escrita(db, empresa)
    validacao = validar_agendamento(db, empresa, servico, inicio_em, **argumentos)
    if not validacao.ok:
        db.rollback()
        return None, validacao

    duracao = duracao_servico(servico)
    agendamento.data_hora = inicio_em
    agendamento.fim_em = inicio_em + timedelta(minutes=duracao)
    agendamento.duracao_minutos = duracao
    agendamento.profissional_id = validacao.profissional_id
    agendamento.status = "agendado"
    agendamento.cancelado_em = None
    agendamento.motivo_cancelamento = None
    agendamento.lembrete_email_enviado_em = None
    db.commit()
    db.refresh(agendamento)
    return agendamento, validacao


def cancelar_agendamento(db, agendamento: Agendamento, motivo: str | None = None) -> Agendamento:
    agendamento.status = "cancelado"
    agendamento.cancelado_em = agora_utc()
    agendamento.motivo_cancelamento = motivo
    db.commit()
    db.refresh(agendamento)
    return agendamento


def alterar_situacao(
    db, agendamento: Agendamento, status: str, motivo_cancelamento: str = "Cancelado pela equipe"
) -> str | None:
    """Muda a situação de um agendamento pelo painel. Devolve a mensagem de erro, ou None se gravou.

    - "faltou" e "concluido" só depois que o horário começou (não dá para faltar no futuro);
    - reativar um cancelado não pode criar dois clientes no mesmo horário e deixa de contar como cancelamento.
    """
    if status not in STATUS_AGENDAMENTO:
        return "Situação inválida."
    if status == agendamento.status:
        return None

    agora = _agora(agendamento.empresa)
    if status in ("faltou", "concluido") and agendamento.data_hora > agora:
        rotulo = STATUS_AGENDAMENTO[status].lower()
        return f"Só dá para marcar como {rotulo} depois do horário do atendimento."

    reativando = agendamento.status == "cancelado"
    if reativando and status in STATUS_ATIVOS and agendamento.data_hora > agora:
        validacao = validar_agendamento(
            db,
            agendamento.empresa,
            agendamento.servico,
            agendamento.data_hora,
            ignorar_agendamento_id=agendamento.id,
            profissional_id=agendamento.profissional_id,
            pelo_painel=True,
        )
        if not validacao.ok:
            return f"Não dá para reativar: {validacao.mensagem}"

    agendamento.status = status
    agendamento.baixa_automatica = False
    if status == "cancelado":
        agendamento.cancelado_em = agora_utc()
        agendamento.motivo_cancelamento = agendamento.motivo_cancelamento or motivo_cancelamento
    elif reativando:
        agendamento.cancelado_em = None
        agendamento.motivo_cancelamento = None
    db.commit()
    return None


def dia_aberto(empresa: Empresa, dia: date) -> bool:
    """O estabelecimento atende nesse dia (dia da semana de funcionamento e sem folga marcada)."""
    return _data_disponivel(empresa, dia)
