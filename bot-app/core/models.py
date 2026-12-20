from datetime import timedelta

from sqlalchemy import Boolean, Column, Date, DateTime, Float, ForeignKey, Index, Integer, String
from sqlalchemy.orm import relationship

from .database import Base
from .tempo import FUSO_PADRAO, agora_local, agora_utc


# Assinatura do Vempra (plano único). Ver services/assinatura.py.
DIAS_TESTE_GRATIS = 14
PRECO_MENSAL_CENTAVOS = 1990


def fim_do_teste_gratis():
    """Último dia do teste (inclusive), contando hoje no fuso padrão como o primeiro dos DIAS_TESTE_GRATIS."""
    return agora_local().date() + timedelta(days=DIAS_TESTE_GRATIS - 1)


class Empresa(Base):
    __tablename__ = "empresas"

    id = Column(Integer, primary_key=True)
    nome = Column(String, nullable=False)
    slug = Column(String, unique=True, nullable=False)
    segmento = Column(String, nullable=False)  # clinica, barbearia, restaurante
    telefone_whatsapp = Column(String)  # contato do estabelecimento, só dígitos (DDI+DDD+número); vira link wa.me na página
    email = Column(String)
    endereco = Column(String)
    descricao = Column(String)
    logo_url = Column(String)
    horario_abertura = Column(String, default="08:00")
    horario_fechamento = Column(String, default="18:00")
    horario_almoco_inicio = Column(String)
    horario_almoco_fim = Column(String)
    dias_funcionamento = Column(String, default="0,1,2,3,4,5")
    fuso_horario = Column(String, default=FUSO_PADRAO)  # IANA; horários de agenda são locais neste fuso
    intervalo_entre_atendimentos_minutos = Column(Integer, default=15)
    dias_indisponiveis = Column(String, default="")
    datas_indisponiveis = Column(String, default="")
    ativo = Column(Boolean, default=True)
    ativado_em = Column(DateTime, nullable=True)
    lembrete_canal_email = Column(Boolean, default=False)
    # Resumo do dia por e-mail para o dono, com o link "Faltou" em cada atendimento.
    resumo_diario_email = Column(Boolean, default=True)
    resumo_diario_enviado_em = Column(Date)  # dia local do último resumo enviado
    # Convites automáticos por e-mail para quem passou da hora de voltar e quando abre uma vaga em cima da hora.
    convite_retorno_email = Column(Boolean, default=False)
    # Últimos dias cobertos (inclusive): teste grátis e período pago da assinatura.
    teste_ate = Column(Date, default=fim_do_teste_gratis)
    assinatura_paga_ate = Column(Date)
    criado_em = Column(DateTime, default=agora_utc)

    servicos = relationship("Servico", back_populates="empresa")
    agendamentos = relationship("Agendamento", back_populates="empresa")
    clientes_finais = relationship("ClienteFinal")


class Servico(Base):
    __tablename__ = "servicos"

    id = Column(Integer, primary_key=True)
    empresa_id = Column(Integer, ForeignKey("empresas.id"), nullable=False, index=True)
    nome = Column(String, nullable=False)
    descricao = Column(String)
    duracao_minutos = Column(Integer, default=30)
    preco = Column(Float)
    # De quantos em quantos dias o cliente costuma voltar para este serviço; vazio: não acompanhar.
    ciclo_retorno_dias = Column(Integer)
    ordem_exibicao = Column(Integer, default=0)
    ativo = Column(Boolean, default=True)
    excluido_em = Column(DateTime)

    empresa = relationship("Empresa", back_populates="servicos")


class Profissional(Base):
    """Quem realiza o atendimento. Cada profissional atende um cliente por vez; uma
    empresa sem profissionais cadastrados funciona como uma agenda única."""

    __tablename__ = "profissionais"

    id = Column(Integer, primary_key=True)
    empresa_id = Column(Integer, ForeignKey("empresas.id"), nullable=False, index=True)
    nome = Column(String, nullable=False)
    ativo = Column(Boolean, default=True)
    criado_em = Column(DateTime, default=agora_utc)
    excluido_em = Column(DateTime)

    empresa = relationship("Empresa")


class ClienteFinal(Base):
    __tablename__ = "clientes_finais"
    __table_args__ = (Index("ix_clientes_finais_empresa_telefone", "empresa_id", "telefone"),)

    id = Column(Integer, primary_key=True)
    empresa_id = Column(Integer, ForeignKey("empresas.id"), nullable=False)
    telefone = Column(String, nullable=False)
    nome = Column(String)
    email = Column(String, nullable=True)
    # Pediu, pelo link do e-mail, para não receber mais convites desta empresa.
    convites_recusados_em = Column(DateTime)
    criado_em = Column(DateTime, default=agora_utc)

    agendamentos = relationship("Agendamento", back_populates="cliente_final")


class UsuarioPainel(Base):
    __tablename__ = "usuarios_painel"

    id = Column(Integer, primary_key=True)
    empresa_id = Column(Integer, ForeignKey("empresas.id"), nullable=True)
    nome = Column(String, nullable=False)
    email = Column(String, unique=True, nullable=False)
    senha_hash = Column(String, nullable=False)
    papel = Column(String, nullable=False, default="operador")
    ativo = Column(Boolean, default=True)
    criado_em = Column(DateTime, default=agora_utc)
    reset_token_hash = Column(String, nullable=True)
    reset_token_expira_em = Column(DateTime, nullable=True)

    empresa = relationship("Empresa")


ORIGENS_AGENDAMENTO = {"online": "Página de agendamento", "painel": "Painel", "retorno": "Convite de retorno"}

# Situações do agendamento, na ordem em que aparecem nos filtros e seletores.
STATUS_AGENDAMENTO = {
    "agendado": "Agendado",
    "confirmado": "Confirmado",
    "concluido": "Concluído",
    "faltou": "Faltou",
    "cancelado": "Cancelado",
}
# Ainda vão acontecer (ou aconteceram e estão sem baixa): ocupam o horário e recebem lembrete.
STATUS_ATIVOS = ("agendado", "confirmado")
# Não viram atendimento: ficam fora dos indicadores e não ocupam o horário.
STATUS_SEM_ATENDIMENTO = ("cancelado", "faltou")


class Agendamento(Base):
    __tablename__ = "agendamentos"
    __table_args__ = (Index("ix_agendamentos_empresa_data_hora", "empresa_id", "data_hora"),)

    id = Column(Integer, primary_key=True)
    empresa_id = Column(Integer, ForeignKey("empresas.id"), nullable=False)
    cliente_final_id = Column(Integer, ForeignKey("clientes_finais.id"), nullable=False)
    servico_id = Column(Integer, ForeignKey("servicos.id"), nullable=False)
    profissional_id = Column(Integer, ForeignKey("profissionais.id"), nullable=True)
    data_hora = Column(DateTime, nullable=False)
    fim_em = Column(DateTime)
    duracao_minutos = Column(Integer, default=30)
    status = Column(String, default="agendado")  # chaves de STATUS_AGENDAMENTO
    cancelado_em = Column(DateTime)
    motivo_cancelamento = Column(String)
    lembrete_email_enviado_em = Column(DateTime)
    # Concluído pelo sistema na virada do dia (ninguém marcou falta), e não pela equipe.
    baixa_automatica = Column(Boolean, default=False)
    origem = Column(String, default="painel")
    observacao = Column(String)
    criado_em = Column(DateTime, default=agora_utc)

    empresa = relationship("Empresa", back_populates="agendamentos")
    servico = relationship("Servico")
    profissional = relationship("Profissional")
    cliente_final = relationship("ClienteFinal")


TIPOS_CONVITE = {"retorno": "Hora de voltar", "vaga": "Vaga em cima da hora"}


class ConviteRetorno(Base):
    """Convite por e-mail já enviado, para não repetir.

    `ultima_visita` é a visita que originou o convite: identifica o ciclo (no máximo dois convites
    de retorno por ciclo). Em convite de vaga, `agendamento_vaga_id` é o agendamento cancelado.
    """

    __tablename__ = "convites_retorno"
    __table_args__ = (Index("ix_convites_retorno_empresa_cliente", "empresa_id", "cliente_final_id"),)

    id = Column(Integer, primary_key=True)
    empresa_id = Column(Integer, ForeignKey("empresas.id"), nullable=False)
    cliente_final_id = Column(Integer, ForeignKey("clientes_finais.id"), nullable=False)
    servico_id = Column(Integer, ForeignKey("servicos.id"), nullable=False)
    tipo = Column(String, nullable=False)  # chaves de TIPOS_CONVITE
    ultima_visita = Column(DateTime)
    agendamento_vaga_id = Column(Integer, ForeignKey("agendamentos.id"), index=True)
    enviado_em = Column(DateTime, default=agora_utc)


class PagamentoAssinatura(Base):
    """Pagamento da assinatura do Vempra, lançado à mão pelo superadmin ou, no futuro, pelo aviso do
    Mercado Pago. `referencia_externa` (id do pagamento no provedor) evita registrar o mesmo aviso duas vezes."""

    __tablename__ = "pagamentos_assinatura"

    id = Column(Integer, primary_key=True)
    empresa_id = Column(Integer, ForeignKey("empresas.id"), nullable=False, index=True)
    valor_centavos = Column(Integer, nullable=False)
    meio = Column(String, nullable=False)  # chaves de MEIOS_PAGAMENTO
    referencia_externa = Column(String, unique=True)
    periodo_inicio = Column(Date, nullable=False)
    periodo_fim = Column(Date, nullable=False)
    observacao = Column(String)
    registrado_em = Column(DateTime, default=agora_utc)

    empresa = relationship("Empresa")


MEIOS_PAGAMENTO = {"manual": "Registrado pela equipe Vempra", "mercadopago": "Mercado Pago"}


class ConfiguracaoSistema(Base):
    """Linha única (id=1) com as configurações operacionais editáveis pelo painel.

    Os valores do .env (config.py) só servem de valor inicial, copiado pra cá na
    primeira leitura — depois disso, esta tabela é a fonte viva.
    """

    __tablename__ = "configuracao_sistema"

    id = Column(Integer, primary_key=True)

    lembrete_antecedencia_horas = Column(Integer, default=24)
    lembrete_intervalo_minutos = Column(Integer, default=15)

    resend_api_key = Column(String)
    email_from_endereco = Column(String)
    email_from_nome = Column(String)

    # Para onde o cliente vai para assinar enquanto não há pagamento online (WhatsApp, e-mail ou link de pagamento).
    assinatura_link_contato = Column(String)

    atualizado_em = Column(DateTime, default=agora_utc, onupdate=agora_utc)