from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=BASE_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = Field(validation_alias="DATABASE_URL")
    public_base_url: str = Field(validation_alias="PUBLIC_BASE_URL")
    admin_username: str = Field(default="admin", validation_alias="ADMIN_USERNAME")
    admin_password: str = Field(validation_alias="ADMIN_PASSWORD")
    session_secret_key: str = Field(validation_alias="SESSION_SECRET_KEY")
    lembrete_antecedencia_horas: int = Field(default=24, validation_alias="LEMBRETE_ANTECEDENCIA_HORAS")
    lembrete_intervalo_minutos: int = Field(default=15, validation_alias="LEMBRETE_INTERVALO_MINUTOS")
    # Laço de fundo (lembretes, baixa automática, resumo do dia). Desligado só nos testes.
    tarefas_automaticas: bool = Field(default=True, validation_alias="TAREFAS_AUTOMATICAS")
    resend_api_key: str | None = Field(default=None, validation_alias="RESEND_API_KEY")
    email_from_endereco: str | None = Field(default=None, validation_alias="EMAIL_FROM_ENDERECO")
    email_from_nome: str | None = Field(default=None, validation_alias="EMAIL_FROM_NOME")

    @field_validator("admin_password")
    @classmethod
    def validar_admin_password(cls, value: str) -> str:
        if not value or value == "admin123":
            raise ValueError("ADMIN_PASSWORD deve ser definido com um valor forte")
        return value

    @field_validator("session_secret_key")
    @classmethod
    def validar_session_secret_key(cls, value: str) -> str:
        if not value or value == "change-me-in-production" or len(value) < 16:
            raise ValueError("SESSION_SECRET_KEY deve ser definido com um valor forte de pelo menos 16 caracteres")
        return value

    @field_validator("public_base_url")
    @classmethod
    def validar_public_base_url(cls, value: str) -> str:
        valor = (value or "").strip().rstrip("/")
        if not valor or not valor.startswith(("http://", "https://")):
            raise ValueError("PUBLIC_BASE_URL deve ser uma URL completa (ex.: https://seu-dominio.com)")
        return valor



@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()