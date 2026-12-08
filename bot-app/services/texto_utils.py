from __future__ import annotations

import re
import unicodedata


def normalizar_texto(texto: str) -> str:
    bruto = unicodedata.normalize("NFKD", texto)
    sem_acentos = "".join(ch for ch in bruto if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", sem_acentos.lower()).strip()


def gerar_slug(texto: str) -> str:
    """Converte um texto livre (com acentos, espaços, símbolos) num slug válido.

    Usado para sugerir automaticamente o identificador da empresa a partir do
    nome digitado — o slug em si continua restrito a `a-z0-9-` (é usado como
    nome de instância na Evolution API e em URLs, não pode ter acento/símbolo).
    """
    normalizado = normalizar_texto(texto)
    com_hifens = re.sub(r"[^a-z0-9]+", "-", normalizado)
    return com_hifens.strip("-")


def normalizar_telefone(telefone: str | None) -> str:
    """Só dígitos, no formato do WhatsApp (DDI + DDD + número).

    Números brasileiros digitados sem o DDI ("(86) 99999-0000") ganham o 55, para o
    mesmo cliente não virar dois cadastros: um vindo do WhatsApp e outro da página.
    """
    digitos = re.sub(r"\D", "", telefone or "").lstrip("0")
    if len(digitos) in (10, 11):
        digitos = "55" + digitos
    return digitos


def telefone_valido(telefone: str) -> bool:
    """Depois de `normalizar_telefone`: DDI + número com 10 a 15 dígitos no total."""
    return 12 <= len(telefone) <= 15
