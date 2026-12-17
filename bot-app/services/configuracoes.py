from __future__ import annotations

import logging
from types import SimpleNamespace

from core.config import settings
from core.database import SessionLocal
from core.models import ConfiguracaoSistema
from core.tempo import agora_utc

logger = logging.getLogger(__name__)

CONFIGURACAO_ID = 1

_CAMPOS_EDITAVEIS = (
    "lembrete_antecedencia_horas",
    "lembrete_intervalo_minutos",
    "resend_api_key",
    "email_from_endereco",
    "email_from_nome",
    "assinatura_link_contato",
)


_CHAVES_HERDADAS_DO_ENV = ("resend_api_key",)


def _valores_padrao_do_env() -> dict:
    return {
        "lembrete_antecedencia_horas": settings.lembrete_antecedencia_horas,
        "lembrete_intervalo_minutos": settings.lembrete_intervalo_minutos,
        "resend_api_key": settings.resend_api_key,
        "email_from_endereco": settings.email_from_endereco,
        "email_from_nome": settings.email_from_nome,
        "assinatura_link_contato": None,
    }


def obter_configuracao(db) -> ConfiguracaoSistema:
    """Busca a linha única de configuração, criando com os valores do .env se ainda não existir."""
    config = db.query(ConfiguracaoSistema).filter_by(id=CONFIGURACAO_ID).first()
    if not config:
        config = ConfiguracaoSistema(id=CONFIGURACAO_ID, **_valores_padrao_do_env())
        db.add(config)
        db.commit()
        db.refresh(config)
        return config

    # A chave do Resend vazia no banco herda o .env: uma chave adicionada ao .env
    # depois do primeiro boot passa a valer sem precisar passar pelo painel.
    # Só vale para a chave porque o painel nunca a apaga (campo em branco = manter);
    # os demais campos podem ser limpos de propósito e não devem voltar sozinhos.
    alterou = False
    valores_env = _valores_padrao_do_env()
    for campo in _CHAVES_HERDADAS_DO_ENV:
        valor_env = valores_env[campo]
        if valor_env and not getattr(config, campo):
            setattr(config, campo, valor_env)
            alterou = True
    if alterou:
        db.commit()
        db.refresh(config)
    return config


def atualizar_configuracao(db, **campos) -> ConfiguracaoSistema:
    config = obter_configuracao(db)
    for campo, valor in campos.items():
        if campo not in _CAMPOS_EDITAVEIS:
            raise ValueError(f"Campo de configuração desconhecido: {campo}")
        setattr(config, campo, valor)
    config.atualizado_em = agora_utc()
    db.commit()
    db.refresh(config)
    return config


def _snapshot_do_env() -> SimpleNamespace:
    return SimpleNamespace(**_valores_padrao_do_env())


def obter_configuracao_isolada() -> SimpleNamespace:
    """Versão sem sessão externa — para módulos sem uma sessão de request em mãos (email_client.py).

    Abre e fecha a própria sessão a cada chamada (custo desprezível: um SELECT por
    chave primária). Se o banco estiver inacessível, cai para os valores do .env em
    vez de propagar exceção — configuração indisponível nunca deve derrubar o envio
    de mensagem.
    """
    try:
        db = SessionLocal()
    except Exception:
        logger.exception("Falha ao abrir conexão para ler configuração; usando valores do .env")
        return _snapshot_do_env()

    try:
        config = obter_configuracao(db)
        return SimpleNamespace(**{campo: getattr(config, campo) for campo in _CAMPOS_EDITAVEIS})
    except Exception:
        logger.exception("Falha ao ler configuração do banco; usando valores do .env")
        return _snapshot_do_env()
    finally:
        db.close()
