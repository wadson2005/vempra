from sqlalchemy import Boolean, Column, DateTime, Float, ForeignKey, Index, Integer, String
from sqlalchemy.orm import relationship

from .database import Base
from .tempo import FUSO_PADRAO, agora_utc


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


ORIGENS_AGENDAMENTO = {"online": "Página de agendamento", "painel": "Painel"}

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
    origem = Column(String, default="painel")
    observacao = Column(String)
    criado_em = Column(DateTime, default=agora_utc)

    empresa = relationship("Empresa", back_populates="agendamentos")
    servico = relationship("Servico")
    profissional = relationship("Profissional")
    cliente_final = relationship("ClienteFinal")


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

    atualizado_em = Column(DateTime, default=agora_utc, onupdate=agora_utc)