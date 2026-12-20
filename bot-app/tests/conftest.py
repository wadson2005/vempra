import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]

BOOTSTRAP_ENV = {
    "PUBLIC_BASE_URL": "https://teste.exemplo.com",
    "ADMIN_USERNAME": "admin",
    "ADMIN_PASSWORD": "senha-super-segura-123",
    "SESSION_SECRET_KEY": "0123456789abcdef0123456789abcdef",
    # Sem o laço de fundo: os testes chamam lembretes, baixa e resumo diretamente.
    "TAREFAS_AUTOMATICAS": "false",
}

ADMIN_PASSWORD = BOOTSTRAP_ENV["ADMIN_PASSWORD"]

# Módulos da aplicação que precisam ser recarregados a cada teste: cada um lê
# `config.settings` (ou algo que depende dela) na importação, então o cache do
# Python em sys.modules mascararia as variáveis de ambiente definidas pelo teste
# anterior se não for limpo antes de cada `importlib.import_module`.
APP_MODULES = [
    "main",
    "admin",
    "publico",
    "scripts.seed",
    "core",
    "core.config",
    "core.database",
    "core.db_compat",
    "core.models",
    "core.rate_limit",
    "core.schema",
    "core.security",
    "core.tempo",
    "services",
    "services.agenda",
    "services.assinatura",
    "services.baixa",
    "services.calendario",
    "services.configuracoes",
    "services.convites",
    "services.lembretes",
    "services.metricas",
    "services.notificacoes",
    "services.retorno",
    "services.texto_utils",
    "services.usuarios",
    "integrations",
    "integrations.email_client",
]


def preparar_ambiente(monkeypatch, tmp_path: Path, env_overrides: dict | None = None):
    """Aponta a aplicação para um SQLite temporário e força reimport com env isolado."""
    project_root = str(PROJECT_ROOT)
    if project_root not in sys.path:
        sys.path.insert(0, project_root)

    database_path = tmp_path / "bot-app.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{database_path}")
    for chave, valor in {**BOOTSTRAP_ENV, **(env_overrides or {})}.items():
        monkeypatch.setenv(chave, valor)

    for modulo in APP_MODULES:
        sys.modules.pop(modulo, None)
