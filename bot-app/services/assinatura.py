"""Assinatura do Vempra: plano único, teste grátis e registro de pagamentos.

Situação da empresa, calculada no dia local dela:
- "teste": dentro do teste grátis e sem período pago;
- "ativa": há período pago cobrindo hoje;
- "vencida": acabou o teste e não há pagamento cobrindo hoje.

Por enquanto nada é bloqueado por falta de pagamento. Os pagamentos são lançados à mão pelo
superadmin (`meio="manual"`). O pagamento online vai chamar `registrar_pagamento` com
`meio="mercadopago"` e o id do pagamento em `referencia_externa`, que impede registro duplicado
quando o provedor reenvia o mesmo aviso.
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy.exc import IntegrityError

from core.models import MEIOS_PAGAMENTO, PRECO_MENSAL_CENTAVOS, Empresa, PagamentoAssinatura
from core.tempo import agora_local

AVISAR_FIM_DO_TESTE_COM_DIAS = 7
MAXIMO_MESES_POR_PAGAMENTO = 12


@dataclass(frozen=True)
class SituacaoAssinatura:
    codigo: str  # teste, ativa, vencida
    ate: date | None  # último dia coberto (teste ou pago); na vencida, o último dia que esteve coberto
    dias_restantes: int  # dias de cobertura a partir de hoje, contando hoje; 0 na vencida

    @property
    def rotulo(self) -> str:
        return {"teste": "Teste grátis", "ativa": "Ativa", "vencida": "Vencida"}[self.codigo]

    @property
    def avisar(self) -> bool:
        """Vale lembrar o dono: teste perto do fim ou assinatura vencida."""
        return self.codigo == "vencida" or (
            self.codigo == "teste" and self.dias_restantes <= AVISAR_FIM_DO_TESTE_COM_DIAS
        )


def hoje_da_empresa(empresa: Empresa) -> date:
    return agora_local(empresa).date()


def situacao_assinatura(empresa: Empresa, hoje: date | None = None) -> SituacaoAssinatura:
    hoje = hoje or hoje_da_empresa(empresa)
    paga_ate = empresa.assinatura_paga_ate
    teste_ate = empresa.teste_ate
    if paga_ate and paga_ate >= hoje:
        return SituacaoAssinatura("ativa", paga_ate, (paga_ate - hoje).days + 1)
    if teste_ate and teste_ate >= hoje:
        return SituacaoAssinatura("teste", teste_ate, (teste_ate - hoje).days + 1)
    ultimo_dia = max((d for d in (paga_ate, teste_ate) if d), default=None)
    return SituacaoAssinatura("vencida", ultimo_dia, 0)


def somar_meses(dia: date, meses: int) -> date:
    """Mesmo dia `meses` depois; se o mês não tiver esse dia (31/01 + 1), cai no último dia do mês."""
    indice = dia.month - 1 + meses
    ano, mes = dia.year + indice // 12, indice % 12 + 1
    return date(ano, mes, min(dia.day, calendar.monthrange(ano, mes)[1]))


def periodo_do_proximo_pagamento(empresa: Empresa, meses: int, hoje: date | None = None) -> tuple[date, date]:
    """O período pago começa depois do que já está coberto (teste ou pagamento anterior), para o
    cliente não perder dias por pagar antes da hora."""
    hoje = hoje or hoje_da_empresa(empresa)
    inicio = hoje
    for coberto_ate in (empresa.teste_ate, empresa.assinatura_paga_ate):
        if coberto_ate and coberto_ate >= inicio:
            inicio = coberto_ate + timedelta(days=1)
    return inicio, somar_meses(inicio, meses) - timedelta(days=1)


def registrar_pagamento(
    db,
    empresa: Empresa,
    valor_centavos: int,
    meio: str,
    meses: int = 1,
    referencia_externa: str | None = None,
    observacao: str | None = None,
    hoje: date | None = None,
) -> PagamentoAssinatura:
    """Registra o pagamento e estende a assinatura. Com `referencia_externa` já registrada, devolve o
    registro existente sem estender de novo (aviso repetido do provedor)."""
    if meio not in MEIOS_PAGAMENTO:
        raise ValueError(f"meio de pagamento inválido: {meio}")
    if not 1 <= meses <= MAXIMO_MESES_POR_PAGAMENTO:
        raise ValueError(f"meses deve estar entre 1 e {MAXIMO_MESES_POR_PAGAMENTO}")
    if valor_centavos <= 0:
        raise ValueError("valor deve ser positivo")
    if referencia_externa:
        existente = _pagamento_por_referencia(db, empresa, referencia_externa)
        if existente:
            return existente

    # Trava a linha da empresa (PostgreSQL): dois registros ao mesmo tempo não calculam o mesmo período.
    empresa = db.query(Empresa).filter_by(id=empresa.id).with_for_update().one()
    inicio, fim = periodo_do_proximo_pagamento(empresa, meses, hoje)
    pagamento = PagamentoAssinatura(
        empresa_id=empresa.id,
        valor_centavos=valor_centavos,
        meio=meio,
        referencia_externa=referencia_externa,
        periodo_inicio=inicio,
        periodo_fim=fim,
        observacao=observacao,
    )
    empresa.assinatura_paga_ate = fim
    db.add(pagamento)
    try:
        db.commit()
    except IntegrityError:
        # O mesmo aviso chegou duas vezes ao mesmo tempo: o outro já gravou.
        db.rollback()
        existente = _pagamento_por_referencia(db, empresa, referencia_externa) if referencia_externa else None
        if not existente:
            raise
        return existente
    db.refresh(pagamento)
    return pagamento


def _pagamento_por_referencia(db, empresa: Empresa, referencia_externa: str) -> PagamentoAssinatura | None:
    existente = db.query(PagamentoAssinatura).filter_by(referencia_externa=referencia_externa).first()
    if existente and existente.empresa_id != empresa.id:
        raise ValueError("referência de pagamento já usada por outra empresa")
    return existente


def listar_pagamentos(db, empresa_id: int) -> list[PagamentoAssinatura]:
    return (
        db.query(PagamentoAssinatura)
        .filter(PagamentoAssinatura.empresa_id == empresa_id)
        .order_by(PagamentoAssinatura.registrado_em.desc(), PagamentoAssinatura.id.desc())
        .all()
    )


def valor_em_reais(centavos: int) -> str:
    reais, resto = divmod(centavos, 100)
    return f"R$ {reais:,}".replace(",", ".") + f",{resto:02d}"


PRECO_MENSAL_FORMATADO = valor_em_reais(PRECO_MENSAL_CENTAVOS)
