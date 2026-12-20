from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import func

from core.models import STATUS_ATIVOS, STATUS_SEM_ATENDIMENTO, Agendamento, ClienteFinal, Empresa, Servico
from core.tempo import agora_local, agora_utc

from .agenda import PERIODOS
from .assinatura import valor_em_reais

DIAS_SEMANA_PT = ("Segunda-feira", "Terça-feira", "Quarta-feira", "Quinta-feira", "Sexta-feira", "Sábado", "Domingo")
HORA_INICIO_TARDE = PERIODOS["tarde"][0].hour


def _filtro_empresa(coluna, empresa_id: int | None):
    return [coluna == empresa_id] if empresa_id else []


@dataclass
class MetricasPeriodo:
    data_inicio: datetime
    data_fim: datetime
    agendamentos_realizados: int = 0
    cancelamentos: int = 0
    concluidos: int = 0
    faltas: int = 0
    clientes_novos: int = 0
    clientes_recorrentes: int = 0
    servico_mais_solicitado: str | None = None
    servico_mais_solicitado_percentual: float = 0.0
    horario_mais_solicitado: str | None = None
    periodo_tarde_percentual: float = 0.0
    dia_semana_mais_movimentado: str | None = None
    # Atendimentos concluídos que vieram de um convite de retorno, e quanto valeram pelo preço do serviço.
    retornos_recuperados: int = 0
    valor_recuperado: float = 0.0

    @property
    def taxa_cancelamento(self) -> float:
        total_tentado = self.agendamentos_realizados + self.cancelamentos
        if not total_tentado:
            return 0.0
        return self.cancelamentos / total_tentado

    @property
    def taxa_falta(self) -> float:
        """Faltas entre os atendimentos que já receberam baixa (compareceu ou faltou)."""
        com_baixa = self.concluidos + self.faltas
        if not com_baixa:
            return 0.0
        return self.faltas / com_baixa


def calcular_metricas(db, empresa_id: int | None, data_inicio: datetime, data_fim: datetime) -> MetricasPeriodo:
    agendamentos_realizados = db.query(func.count(Agendamento.id)).filter(
        Agendamento.data_hora >= data_inicio,
        Agendamento.data_hora <= data_fim,
        Agendamento.status.notin_(STATUS_SEM_ATENDIMENTO),
        *_filtro_empresa(Agendamento.empresa_id, empresa_id),
    ).scalar() or 0

    cancelamentos = db.query(func.count(Agendamento.id)).filter(
        Agendamento.cancelado_em.isnot(None),
        Agendamento.cancelado_em >= data_inicio,
        Agendamento.cancelado_em <= data_fim,
        *_filtro_empresa(Agendamento.empresa_id, empresa_id),
    ).scalar() or 0

    contagem_por_status = dict(
        db.query(Agendamento.status, func.count(Agendamento.id))
        .filter(
            Agendamento.data_hora >= data_inicio,
            Agendamento.data_hora <= data_fim,
            Agendamento.status.in_(("concluido", "faltou")),
            *_filtro_empresa(Agendamento.empresa_id, empresa_id),
        )
        .group_by(Agendamento.status)
        .all()
    )

    clientes_novos = db.query(func.count(ClienteFinal.id)).filter(
        ClienteFinal.criado_em >= data_inicio,
        ClienteFinal.criado_em <= data_fim,
        *_filtro_empresa(ClienteFinal.empresa_id, empresa_id),
    ).scalar() or 0

    clientes_recorrentes = _contar_clientes_recorrentes(db, empresa_id, data_inicio, data_fim)

    retornos_recuperados, valor_recuperado = (
        db.query(func.count(Agendamento.id), func.coalesce(func.sum(Servico.preco), 0))
        .join(Servico, Agendamento.servico_id == Servico.id)
        .filter(
            Agendamento.data_hora >= data_inicio,
            Agendamento.data_hora <= data_fim,
            Agendamento.origem == "retorno",
            Agendamento.status == "concluido",
            *_filtro_empresa(Agendamento.empresa_id, empresa_id),
        )
        .one()
    )

    servico_mais_solicitado = None
    servico_mais_solicitado_percentual = 0.0
    horario_mais_solicitado = None
    periodo_tarde_percentual = 0.0
    dia_semana_mais_movimentado = None

    linhas = (
        db.query(Agendamento.data_hora, Servico.nome)
        .join(Servico, Agendamento.servico_id == Servico.id)
        .filter(
            Agendamento.data_hora >= data_inicio,
            Agendamento.data_hora <= data_fim,
            Agendamento.status.notin_(STATUS_SEM_ATENDIMENTO),
            *_filtro_empresa(Agendamento.empresa_id, empresa_id),
        )
        .all()
    )

    if linhas:
        total_linhas = len(linhas)

        contagem_servicos = Counter(nome for _, nome in linhas)
        servico_mais_solicitado, qtd_servico = contagem_servicos.most_common(1)[0]
        servico_mais_solicitado_percentual = round(100 * qtd_servico / total_linhas, 1)

        contagem_horarios = Counter(data_hora.hour for data_hora, _ in linhas)
        hora_top = contagem_horarios.most_common(1)[0][0]
        horario_mais_solicitado = f"{hora_top:02d}h"

        qtd_tarde = sum(1 for data_hora, _ in linhas if data_hora.hour >= HORA_INICIO_TARDE)
        periodo_tarde_percentual = round(100 * qtd_tarde / total_linhas, 1)

        contagem_dias = Counter(data_hora.weekday() for data_hora, _ in linhas)
        dia_top = contagem_dias.most_common(1)[0][0]
        dia_semana_mais_movimentado = DIAS_SEMANA_PT[dia_top]

    return MetricasPeriodo(
        data_inicio=data_inicio,
        data_fim=data_fim,
        agendamentos_realizados=agendamentos_realizados,
        cancelamentos=cancelamentos,
        concluidos=contagem_por_status.get("concluido", 0),
        faltas=contagem_por_status.get("faltou", 0),
        clientes_novos=clientes_novos,
        clientes_recorrentes=clientes_recorrentes,
        servico_mais_solicitado=servico_mais_solicitado,
        servico_mais_solicitado_percentual=servico_mais_solicitado_percentual,
        horario_mais_solicitado=horario_mais_solicitado,
        periodo_tarde_percentual=periodo_tarde_percentual,
        dia_semana_mais_movimentado=dia_semana_mais_movimentado,
        retornos_recuperados=retornos_recuperados or 0,
        valor_recuperado=float(valor_recuperado or 0),
    )


def _contar_clientes_recorrentes(db, empresa_id: int | None, data_inicio: datetime, data_fim: datetime) -> int:
    """Recorrente = cliente atendido no período que já tinha mais de 1 atendimento (sem cancelados nem faltas)."""
    cliente_ids_periodo = [
        cid
        for (cid,) in db.query(Agendamento.cliente_final_id)
        .filter(
            Agendamento.data_hora >= data_inicio,
            Agendamento.data_hora <= data_fim,
            Agendamento.status.notin_(STATUS_SEM_ATENDIMENTO),
            *_filtro_empresa(Agendamento.empresa_id, empresa_id),
        )
        .distinct()
        .all()
    ]
    if not cliente_ids_periodo:
        return 0

    contagens = (
        db.query(Agendamento.cliente_final_id, func.count(Agendamento.id))
        .filter(Agendamento.cliente_final_id.in_(cliente_ids_periodo), Agendamento.status.notin_(STATUS_SEM_ATENDIMENTO))
        .group_by(Agendamento.cliente_final_id)
        .all()
    )
    return sum(1 for _, total in contagens if total > 1)


def listar_clientes_inativos(db, empresa_id: int | None, dias: int) -> list[dict]:
    corte = agora_utc() - timedelta(days=dias)

    query = (
        db.query(
            ClienteFinal,
            Empresa.nome.label("empresa_nome"),
            func.max(Agendamento.data_hora).label("ultimo_atendimento"),
            func.count(Agendamento.id).label("agendamentos_count"),
        )
        .join(Empresa, ClienteFinal.empresa_id == Empresa.id)
        .outerjoin(Agendamento, Agendamento.cliente_final_id == ClienteFinal.id)
        .filter(*_filtro_empresa(ClienteFinal.empresa_id, empresa_id))
        .group_by(ClienteFinal.id, Empresa.nome)
    )

    resultado = []
    for cliente, empresa_nome, ultimo_atendimento, agendamentos_count in query.all():
        ultima_interacao = ultimo_atendimento or cliente.criado_em
        if ultima_interacao and ultima_interacao < corte:
            resultado.append(
                {
                    "id": cliente.id,
                    "empresa_id": cliente.empresa_id,
                    "empresa_nome": empresa_nome,
                    "nome": cliente.nome,
                    "telefone": cliente.telefone,
                    "ultimo_atendimento": ultimo_atendimento,
                    "agendamentos_count": agendamentos_count,
                }
            )

    resultado.sort(key=lambda item: item["ultimo_atendimento"] or datetime.min)
    return resultado


# Atendimentos mais antigos que isso sem baixa não aparecem em "Marcar faltas": a lista
# serve para o dia a dia, não para acertar o histórico de antes do recurso existir.
JANELA_BAIXA_DIAS = 30


def filtros_sem_baixa(empresa) -> list:
    """Atendimentos cujo horário já começou e que continuam como agendado/confirmado."""
    agora = agora_local(empresa)
    return [
        Agendamento.status.in_(STATUS_ATIVOS),
        Agendamento.data_hora <= agora,
        Agendamento.data_hora >= agora - timedelta(days=JANELA_BAIXA_DIAS),
    ]


DIAS_INATIVIDADE_INSIGHT = 90


def gerar_insights(db, empresa_id: int | None) -> list[str]:
    """Frases geradas só a partir de números já calculados — nunca texto ou dado inventado."""
    agora = agora_utc()
    metricas_30d = calcular_metricas(db, empresa_id, agora - timedelta(days=30), agora)

    insights: list[str] = []

    if metricas_30d.servico_mais_solicitado and metricas_30d.agendamentos_realizados:
        insights.append(
            f"O serviço {metricas_30d.servico_mais_solicitado} representa "
            f"{metricas_30d.servico_mais_solicitado_percentual:.0f}% dos agendamentos dos últimos 30 dias."
        )

    if metricas_30d.agendamentos_realizados:
        if metricas_30d.periodo_tarde_percentual >= 50:
            insights.append(f"O período da tarde concentra {metricas_30d.periodo_tarde_percentual:.0f}% dos atendimentos.")
        else:
            insights.append(f"O período da manhã concentra {100 - metricas_30d.periodo_tarde_percentual:.0f}% dos atendimentos.")

    if metricas_30d.faltas:
        insights.append(
            f"{metricas_30d.faltas} {'cliente faltou' if metricas_30d.faltas == 1 else 'clientes faltaram'} nos últimos 30 dias "
            f"({100 * metricas_30d.taxa_falta:.0f}% dos horários que já passaram)."
        )

    if metricas_30d.retornos_recuperados:
        quantidade = metricas_30d.retornos_recuperados
        texto = f"{quantidade} {'cliente voltou' if quantidade == 1 else 'clientes voltaram'} pelo convite de retorno nos últimos 30 dias"
        if metricas_30d.valor_recuperado:
            texto += f", somando {valor_em_reais(round(metricas_30d.valor_recuperado * 100))}"
        insights.append(texto + ".")

    clientes_inativos = listar_clientes_inativos(db, empresa_id, DIAS_INATIVIDADE_INSIGHT)
    if clientes_inativos:
        insights.append(f"{len(clientes_inativos)} clientes não retornam há mais de {DIAS_INATIVIDADE_INSIGHT} dias.")

    metricas_semana_atual = calcular_metricas(db, empresa_id, agora - timedelta(days=7), agora)
    metricas_semana_anterior = calcular_metricas(db, empresa_id, agora - timedelta(days=14), agora - timedelta(days=7))
    if metricas_semana_atual.taxa_cancelamento > 0 or metricas_semana_anterior.taxa_cancelamento > 0:
        if metricas_semana_atual.taxa_cancelamento > metricas_semana_anterior.taxa_cancelamento:
            insights.append("O índice de cancelamento aumentou nesta semana em relação à semana anterior.")
        elif metricas_semana_atual.taxa_cancelamento < metricas_semana_anterior.taxa_cancelamento:
            insights.append("O índice de cancelamento diminuiu nesta semana em relação à semana anterior.")

    return insights
