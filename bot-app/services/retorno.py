"""Relógio de retorno: quando cada cliente costuma voltar e quem já passou da hora.

O ritmo vem dos atendimentos realizados (concluídos, ou de hoje que já começaram; faltas e
cancelamentos não contam). Com pelo menos 3 visitas no mesmo serviço, vale o ritmo do próprio
cliente: o valor do meio dos intervalos, que uma visita fora do comum quase não mexe. Com menos,
vale o ciclo do serviço (`Servico.ciclo_retorno_dias`). Serviço sem ciclo não é acompanhado.
"""

from __future__ import annotations

import re
import statistics
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from urllib.parse import quote

from sqlalchemy import or_
from sqlalchemy.orm import contains_eager, joinedload

from core.config import settings
from core.models import STATUS_ATIVOS, Agendamento, ClienteFinal, Empresa, Profissional, Servico
from core.security import token_retorno
from core.tempo import agora_local

from .agenda import SlotDisponivel, obter_slots_disponiveis, profissionais_ativos
from .texto_utils import normalizar_telefone, telefone_valido

# Visitas no mesmo serviço a partir das quais o ritmo do próprio cliente substitui o do serviço.
VISITAS_PARA_RITMO_PROPRIO = 3
# O ritmo calculado fica dentro destes limites, para um retorno de garantia ou uma pausa longa não distorcer.
CICLO_MINIMO_DIAS = 7
CICLO_MAXIMO_DIAS = 365
# Quem venceu há mais tempo que isso sai da lista: já não é retorno, é cliente perdido.
ATRASO_MAXIMO_DIAS = 180
# O ritmo próprio usa só os intervalos mais recentes: hábito antigo não deve pesar para sempre.
INTERVALOS_RECENTES = 6
# "Vence esta semana": vence hoje ou nos próximos dias.
DIAS_VENCE_EM_BREVE = 7
# Horários sugeridos no link "marcar igual da última vez": quantos e até quantos dias à frente.
SUGESTOES_POR_LINK = 3
DIAS_BUSCA_SUGESTOES = 21

DIAS_DA_SEMANA = ("segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo")

# Ciclos comuns, sugeridos a partir do nome do serviço. A primeira palavra que bater vale; por isso
# "Corte e barba" fica com o ciclo da barba e "Corte com pezinho" com o do corte.
SUGESTOES_CICLO = (
    ("barba", 15),
    ("sobrancelha", 20),
    ("manicure", 15),
    ("pedicure", 15),
    ("unha", 15),
    ("progressiva", 90),
    ("botox", 60),
    ("coloracao", 45),
    ("tintura", 45),
    ("luzes", 60),
    ("mechas", 60),
    ("raiz", 30),
    ("depilacao", 30),
    ("limpeza de pele", 30),
    ("corte", 21),
    ("design", 20),
    ("hidratacao", 30),
    ("pezinho", 10),
)


def _sem_acento(texto: str) -> str:
    return unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode().lower()


def sugerir_ciclo(nome_servico: str) -> int | None:
    """Ciclo típico para o serviço pelo nome (ex.: "Corte masculino" dá 21 dias), ou None."""
    nome = _sem_acento(nome_servico or "")
    for palavra, dias in SUGESTOES_CICLO:
        if re.search(rf"\b{palavra}", nome):
            return dias
    return None


@dataclass
class Retorno:
    cliente: ClienteFinal
    servico: Servico
    ultima_visita: datetime
    visitas: int
    ciclo_dias: int
    ritmo_proprio: bool
    vencimento: date
    dias_atraso: int  # negativo: faltam tantos dias para vencer
    dias_desde_ultima: int
    dia_semana: int | None = None
    turno: str | None = None
    profissional: Profissional | None = None

    @property
    def grupo(self) -> str:
        if self.dias_atraso <= 0:
            return "em_breve"
        if self.dias_atraso <= self.ciclo_dias:
            return "atrasado"
        return "muito_atrasado"

    @property
    def habito(self) -> str | None:
        """Ex.: "sábado de manhã, com Júnior"."""
        partes = []
        if self.dia_semana is not None:
            partes.append(DIAS_DA_SEMANA[self.dia_semana] + (f" {self.turno}" if self.turno else ""))
        elif self.turno:
            partes.append(self.turno)
        if self.profissional:
            partes.append(f"com {self.profissional.nome}")
        return ", ".join(partes) or None


@dataclass
class QuemDeveVoltar:
    em_breve: list[Retorno] = field(default_factory=list)
    atrasado: list[Retorno] = field(default_factory=list)
    muito_atrasado: list[Retorno] = field(default_factory=list)

    @property
    def total(self) -> int:
        return len(self.em_breve) + len(self.atrasado) + len(self.muito_atrasado)

    @property
    def valor_em_risco(self) -> float:
        """Soma do preço dos serviços de quem já passou da hora de voltar."""
        return sum(r.servico.preco or 0 for r in (*self.atrasado, *self.muito_atrasado))


def _turno(momento: datetime) -> str:
    if momento.hour < 12:
        return "de manhã"
    if momento.hour < 18:
        return "à tarde"
    return "à noite"


def _mais_comum(valores):
    valores = [v for v in valores if v is not None]
    return Counter(valores).most_common(1)[0][0] if valores else None


def _ciclo(visitas: list[datetime], servico: Servico) -> tuple[int, bool]:
    """(dias, ritmo_proprio). Intervalos de menos de um dia (duas visitas no mesmo dia) não contam."""
    dias = [d for d in ((b.date() - a.date()).days for a, b in zip(visitas, visitas[1:])) if d >= 1][-INTERVALOS_RECENTES:]
    if len(dias) >= VISITAS_PARA_RITMO_PROPRIO - 1:
        mediana = round(statistics.median(dias))
        return min(max(mediana, CICLO_MINIMO_DIAS), CICLO_MAXIMO_DIAS), True
    return servico.ciclo_retorno_dias, False


def montar_retorno(cliente, servico, agendamentos: list[Agendamento], hoje: date) -> Retorno:
    """Retorno de um cliente num serviço, a partir dos atendimentos realizados, do mais antigo ao mais novo."""
    visitas = [a.data_hora for a in agendamentos]
    ciclo, proprio = _ciclo(visitas, servico)
    ultima = visitas[-1]
    vencimento = date.fromordinal(ultima.date().toordinal() + ciclo)
    return Retorno(
        cliente=cliente,
        servico=servico,
        ultima_visita=ultima,
        visitas=len(visitas),
        ciclo_dias=ciclo,
        ritmo_proprio=proprio,
        vencimento=vencimento,
        dias_atraso=(hoje - vencimento).days,
        dias_desde_ultima=(hoje - ultima.date()).days,
        dia_semana=_mais_comum(v.weekday() for v in visitas),
        turno=_mais_comum(_turno(v) for v in visitas),
        profissional=_mais_comum(a.profissional for a in agendamentos),
    )


def _realizados(db, empresa: Empresa, agora: datetime, *filtros) -> list[Agendamento]:
    """Atendimentos realizados de serviços ativos da empresa, do mais antigo ao mais novo."""
    return (
        db.query(Agendamento)
        .join(Servico, Agendamento.servico_id == Servico.id)
        .options(
            joinedload(Agendamento.cliente_final), contains_eager(Agendamento.servico), joinedload(Agendamento.profissional)
        )
        .filter(
            Agendamento.empresa_id == empresa.id,
            # Mais antigo que isso não entra em nenhum grupo: ciclo máximo mais atraso máximo.
            Agendamento.data_hora >= agora - timedelta(days=CICLO_MAXIMO_DIAS + ATRASO_MAXIMO_DIAS),
            Servico.ativo.is_(True),
            Servico.excluido_em.is_(None),
            *filtros,
            or_(
                Agendamento.status == "concluido",
                Agendamento.status.in_(STATUS_ATIVOS) & (Agendamento.data_hora <= agora),
            ),
        )
        .order_by(Agendamento.data_hora.asc())
        .all()
    )


def quem_deve_voltar(db, empresa: Empresa, agora: datetime | None = None) -> QuemDeveVoltar:
    """Clientes da empresa que vencem o ciclo nesta semana ou já passaram dele, sem nada marcado à frente.

    Um cliente aparece uma vez só, pelo serviço mais atrasado. `agora` é o horário local da empresa.
    """
    agora = agora or agora_local(empresa)
    hoje = agora.date()
    realizados = _realizados(db, empresa, agora, Servico.ciclo_retorno_dias.isnot(None))
    com_horario_marcado = {
        cliente_id
        for (cliente_id,) in db.query(Agendamento.cliente_final_id).filter(
            Agendamento.empresa_id == empresa.id,
            Agendamento.status.in_(STATUS_ATIVOS),
            Agendamento.data_hora > agora,
        )
    }

    por_par: dict[tuple[int, int], list[Agendamento]] = defaultdict(list)
    for agendamento in realizados:
        if agendamento.cliente_final_id not in com_horario_marcado:
            por_par[(agendamento.cliente_final_id, agendamento.servico_id)].append(agendamento)

    mais_atrasado: dict[int, Retorno] = {}
    for (cliente_id, _), agendamentos in por_par.items():
        primeiro = agendamentos[0]
        retorno = montar_retorno(primeiro.cliente_final, primeiro.servico, agendamentos, hoje)
        if not -DIAS_VENCE_EM_BREVE < retorno.dias_atraso <= ATRASO_MAXIMO_DIAS:
            continue
        atual = mais_atrasado.get(cliente_id)
        if atual is None or retorno.dias_atraso > atual.dias_atraso:
            mais_atrasado[cliente_id] = retorno

    resultado = QuemDeveVoltar()
    for retorno in sorted(mais_atrasado.values(), key=lambda r: r.dias_atraso, reverse=True):
        getattr(resultado, retorno.grupo).append(retorno)
    return resultado


def servicos_sem_ciclo(db, empresa: Empresa) -> list[tuple[Servico, int | None]]:
    """Serviços ativos que ainda não são acompanhados, com o ciclo sugerido pelo nome."""
    servicos = (
        db.query(Servico)
        .filter(
            Servico.empresa_id == empresa.id,
            Servico.ativo.is_(True),
            Servico.excluido_em.is_(None),
            Servico.ciclo_retorno_dias.is_(None),
        )
        .order_by(Servico.ordem_exibicao, Servico.nome)
        .all()
    )
    return [(servico, sugerir_ciclo(servico.nome)) for servico in servicos]


@dataclass
class Habito:
    """Como o cliente costuma vir para um serviço: dia da semana, turno e profissional mais frequentes."""

    dia_semana: int | None = None
    turno: str | None = None
    profissional: Profissional | None = None


def habito_do_cliente(db, empresa: Empresa, cliente_id: int, servico_id: int, agora: datetime | None = None) -> Habito:
    """Hábito tirado dos atendimentos realizados do cliente nesse serviço; vazio para quem nunca fez."""
    agora = agora or agora_local(empresa)
    visitas = _realizados(db, empresa, agora, Agendamento.cliente_final_id == cliente_id, Agendamento.servico_id == servico_id)
    return Habito(
        dia_semana=_mais_comum(a.data_hora.weekday() for a in visitas),
        turno=_mais_comum(_turno(a.data_hora) for a in visitas),
        profissional=_mais_comum(a.profissional for a in visitas),
    )


def profissional_do_habito(db, empresa: Empresa, habito: Habito) -> Profissional | None:
    """O profissional de costume, se ainda atende na empresa."""
    if habito.profissional is None:
        return None
    return next((p for p in profissionais_ativos(db, empresa.id) if p.id == habito.profissional.id), None)


def horarios_sugeridos(
    db, empresa: Empresa, servico: Servico, habito: Habito, profissional_id: int | None = None, limite: int = SUGESTOES_POR_LINK
) -> list[SlotDisponivel]:
    """Até `limite` horários livres, um por dia, dando preferência ao dia da semana e ao turno de costume.

    Entre horários igualmente parecidos com o hábito, vence o mais próximo. Devolve em ordem de data.
    """
    livres = obter_slots_disponiveis(
        db, empresa, servico, dias_busca=DIAS_BUSCA_SUGESTOES, limite=2000, profissional_id=profissional_id
    )

    def distancia_do_habito(slot: SlotDisponivel) -> int:
        distancia = 0
        if habito.dia_semana is not None and slot.inicio_em.weekday() != habito.dia_semana:
            distancia += 2
        if habito.turno and _turno(slot.inicio_em) != habito.turno:
            distancia += 1
        return distancia

    escolhidos: list[SlotDisponivel] = []
    dias_usados: set[date] = set()
    for slot in sorted(livres, key=lambda s: (distancia_do_habito(s), s.inicio_em)):
        if slot.inicio_em.date() in dias_usados:
            continue
        escolhidos.append(slot)
        dias_usados.add(slot.inicio_em.date())
        if len(escolhidos) >= limite:
            break
    return sorted(escolhidos, key=lambda s: s.inicio_em)


def link_retorno(cliente_id: int, servico_id: int) -> str:
    """Link "marcar igual da última vez": abre horários parecidos com o hábito do cliente nesse serviço."""
    return f"{settings.public_base_url}/voltar/{token_retorno(cliente_id, servico_id, settings.session_secret_key)}"


def mensagem_convite(retorno: Retorno, empresa: Empresa, link: str) -> str:
    primeiro_nome = (retorno.cliente.nome or "").split(" ")[0]
    saudacao = f"Olá, {primeiro_nome}!" if primeiro_nome else "Olá!"
    return (
        f"{saudacao} Aqui é {empresa.nome}. Já faz {retorno.dias_desde_ultima} dias desde a sua última visita "
        f"({retorno.servico.nome}). Que tal marcar o próximo horário? É só escolher aqui: {link}"
    )


def link_convite_whatsapp(retorno: Retorno, empresa: Empresa) -> str | None:
    """Abre o WhatsApp de quem clicou com a mensagem pronta para o cliente. Quem envia é a pessoa.

    O link da mensagem já abre horários parecidos com os de costume do cliente.
    None quando o telefone não forma um número internacional válido (sem DDD, por exemplo).
    """
    numero = normalizar_telefone(retorno.cliente.telefone)
    if not telefone_valido(numero):
        return None
    texto = mensagem_convite(retorno, empresa, link_retorno(retorno.cliente.id, retorno.servico.id))
    return f"https://wa.me/{numero}?text={quote(texto)}"
