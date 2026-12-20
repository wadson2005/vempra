import logging

from sqlalchemy import inspect, text

from . import models  # noqa: F401
from .database import Base, engine
from .db_compat import sql_bool
from .models import fim_do_teste_gratis
from .tempo import FUSO_PADRAO

logger = logging.getLogger(__name__)


def _add_column_if_missing(conn, table_name: str, column_ddl: str):
    column_name = column_ddl.split()[0]
    existing_columns = {column["name"] for column in inspect(conn).get_columns(table_name)}
    if column_name not in existing_columns:
        conn.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {column_ddl}"))


def ensure_schema():
    Base.metadata.create_all(bind=engine)

    with engine.begin() as conn:
        _add_column_if_missing(conn, "empresas", "email VARCHAR")
        _add_column_if_missing(conn, "empresas", "endereco VARCHAR")
        _add_column_if_missing(conn, "empresas", "descricao VARCHAR")
        _add_column_if_missing(conn, "empresas", "logo_url VARCHAR")
        _add_column_if_missing(conn, "empresas", "horario_abertura VARCHAR(5) DEFAULT '08:00'")
        _add_column_if_missing(conn, "empresas", "horario_fechamento VARCHAR(5) DEFAULT '18:00'")
        _add_column_if_missing(conn, "empresas", "horario_almoco_inicio VARCHAR(5)")
        _add_column_if_missing(conn, "empresas", "horario_almoco_fim VARCHAR(5)")
        _add_column_if_missing(conn, "empresas", "dias_funcionamento VARCHAR DEFAULT '0,1,2,3,4,5'")
        _add_column_if_missing(conn, "empresas", "intervalo_entre_atendimentos_minutos INTEGER DEFAULT 15")
        _add_column_if_missing(conn, "empresas", "dias_indisponiveis VARCHAR DEFAULT ''")
        _add_column_if_missing(conn, "empresas", "datas_indisponiveis VARCHAR DEFAULT ''")
        _add_column_if_missing(conn, "servicos", "descricao VARCHAR")
        _add_column_if_missing(conn, "servicos", "ordem_exibicao INTEGER DEFAULT 0")
        _add_column_if_missing(conn, "servicos", "excluido_em TIMESTAMP")
        _add_column_if_missing(conn, "agendamentos", "fim_em TIMESTAMP")
        _add_column_if_missing(conn, "agendamentos", "duracao_minutos INTEGER DEFAULT 30")
        _add_column_if_missing(conn, "agendamentos", "cancelado_em TIMESTAMP")
        _add_column_if_missing(conn, "agendamentos", "motivo_cancelamento VARCHAR")
        _add_column_if_missing(conn, "agendamentos", "lembrete_email_enviado_em TIMESTAMP")
        _add_column_if_missing(conn, "usuarios_painel", "reset_token_hash VARCHAR")
        _add_column_if_missing(conn, "usuarios_painel", "reset_token_expira_em TIMESTAMP")
        _add_column_if_missing(conn, "empresas", "ativado_em TIMESTAMP")
        _add_column_if_missing(
            conn, "empresas", f"lembrete_canal_email BOOLEAN DEFAULT {sql_bool(False)}"
        )
        _add_column_if_missing(conn, "clientes_finais", "email VARCHAR")
        _add_column_if_missing(conn, "configuracao_sistema", "resend_api_key VARCHAR")
        _add_column_if_missing(conn, "configuracao_sistema", "email_from_endereco VARCHAR")
        _add_column_if_missing(conn, "configuracao_sistema", "email_from_nome VARCHAR")
        _add_column_if_missing(conn, "empresas", f"fuso_horario VARCHAR DEFAULT '{FUSO_PADRAO}'")
        _add_column_if_missing(conn, "agendamentos", "profissional_id INTEGER REFERENCES profissionais(id)")
        _add_column_if_missing(conn, "agendamentos", "origem VARCHAR DEFAULT 'painel'")
        _add_column_if_missing(conn, "agendamentos", "observacao VARCHAR")
        _add_column_if_missing(conn, "agendamentos", "criado_em TIMESTAMP")
        _add_column_if_missing(conn, "empresas", "teste_ate DATE")
        _add_column_if_missing(conn, "empresas", f"resumo_diario_email BOOLEAN DEFAULT {sql_bool(True)}")
        _add_column_if_missing(conn, "empresas", "resumo_diario_enviado_em DATE")
        _add_column_if_missing(conn, "agendamentos", f"baixa_automatica BOOLEAN DEFAULT {sql_bool(False)}")
        _add_column_if_missing(conn, "servicos", "ciclo_retorno_dias INTEGER")
        _add_column_if_missing(conn, "empresas", "assinatura_paga_ate DATE")
        _add_column_if_missing(conn, "configuracao_sistema", "assinatura_link_contato VARCHAR")
        _add_column_if_missing(conn, "empresas", f"convite_retorno_email BOOLEAN DEFAULT {sql_bool(False)}")
        _add_column_if_missing(conn, "clientes_finais", "convites_recusados_em TIMESTAMP")
        _criar_indices(conn)
        _backfill_ativado_em(conn)
        _backfill_teste_gratis(conn)
        _permitir_usuario_sem_empresa(conn)
        _remover_estruturas_do_whatsapp(conn)


INDICES = (
    "CREATE INDEX IF NOT EXISTS ix_agendamentos_empresa_data_hora ON agendamentos (empresa_id, data_hora)",
    "CREATE INDEX IF NOT EXISTS ix_clientes_finais_empresa_telefone ON clientes_finais (empresa_id, telefone)",
    "CREATE INDEX IF NOT EXISTS ix_servicos_empresa_id ON servicos (empresa_id)",
    "CREATE INDEX IF NOT EXISTS ix_profissionais_empresa_id ON profissionais (empresa_id)",
)


def _criar_indices(conn):
    """Índices das consultas frequentes (agenda por empresa/dia, cliente por telefone).

    `create_all` só cria índices junto com tabelas novas; bancos já existentes
    recebem os índices aqui. `IF NOT EXISTS` funciona em PostgreSQL e SQLite.
    """
    for ddl in INDICES:
        conn.execute(text(ddl))


def _backfill_ativado_em(conn):
    """Preenche `ativado_em` pra empresas que já estavam ativas antes desse campo existir.

    Sem isso, uma empresa que já estava no ar (ex.: em produção antes desse
    deploy) ficaria com `ativado_em=NULL` — e a primeira vez que fosse pausada
    pareceria "nunca configurada" em vez de "pausada". Idempotente: só afeta
    linhas com `ativado_em` ainda nulo, então rodar de novo não faz nada.
    """
    conn.execute(
        text("UPDATE empresas SET ativado_em = criado_em WHERE ativo = :ativo AND ativado_em IS NULL"),
        {"ativo": True},
    )


def _backfill_teste_gratis(conn):
    """Empresas de antes da assinatura ganham o teste grátis a partir de hoje. Idempotente: só linhas sem data."""
    conn.execute(text("UPDATE empresas SET teste_ate = :fim WHERE teste_ate IS NULL"), {"fim": fim_do_teste_gratis()})


def _permitir_usuario_sem_empresa(conn):
    """Remove o NOT NULL de usuarios_painel.empresa_id em bancos já existentes.

    Necessário para o fluxo de conta separada de empresa (usuário se cadastra
    antes de ter uma empresa). SQLite não suporta ALTER COLUMN — mas bancos
    SQLite (sempre recriados do zero nos testes) já nascem com a coluna
    nullable a partir do modelo atual, então essa migration só faz sentido
    (e só é aplicada) em PostgreSQL.
    """
    if conn.dialect.name != "postgresql":
        return
    conn.execute(text("ALTER TABLE usuarios_painel ALTER COLUMN empresa_id DROP NOT NULL"))


COLUNAS_REMOVIDAS = {
    "empresas": (
        "evolution_instance_name",
        "palavra_ativacao",
        "atendimento_automatico_ativo",
        "permitir_atendimento_humano",
        "horario_resposta_inicio",
        "horario_resposta_fim",
        "mensagem_fora_horario",
        "tempo_max_conversa_minutos",
        "tempo_expiracao_contexto_minutos",
        "mensagem_boas_vindas",
        "mensagem_encerramento",
        "mensagem_atendimento_humano",
        "mensagem_sem_horarios",
        "mensagem_confirmacao",
        "estado_conexao_whatsapp",
        "estado_conexao_atualizado_em",
    ),
    "configuracao_sistema": (
        "meta_token",
        "meta_phone_number_id",
        "meta_business_id",
        "ai_enabled",
        "ai_provider",
        "ai_api_key",
        "ai_model",
        "ai_timeout_segundos",
        "ai_cache_ttl_segundos",
    ),
}
TABELAS_REMOVIDAS = ("solicitacoes_atendimento", "empresa_conhecimento", "conversas_iniciadas")


def _remover_estruturas_do_whatsapp(conn):
    """Remove tabelas, colunas e a constraint do atendimento por WhatsApp/IA, que saiu do produto.

    Idempotente (IF EXISTS). Só em PostgreSQL: bancos SQLite (testes) já nascem
    do modelo atual, sem essas estruturas.
    """
    if conn.dialect.name != "postgresql":
        return
    conn.execute(text("ALTER TABLE empresas DROP CONSTRAINT IF EXISTS uq_empresas_telefone_whatsapp"))
    conn.execute(text("ALTER TABLE agendamentos ALTER COLUMN origem SET DEFAULT 'painel'"))
    for tabela in TABELAS_REMOVIDAS:
        conn.execute(text(f"DROP TABLE IF EXISTS {tabela}"))
    for tabela, colunas in COLUNAS_REMOVIDAS.items():
        for coluna in colunas:
            conn.execute(text(f"ALTER TABLE {tabela} DROP COLUMN IF EXISTS {coluna}"))
