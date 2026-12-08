from __future__ import annotations

import hashlib
import hmac
import secrets

_ALGORITMO = "sha256"
_ITERACOES = 260_000


def hash_senha(senha: str) -> str:
    salt = secrets.token_hex(16)
    derivado = hashlib.pbkdf2_hmac(_ALGORITMO, senha.encode("utf-8"), bytes.fromhex(salt), _ITERACOES)
    return f"{salt}${derivado.hex()}"


def verificar_senha(senha: str, hash_armazenado: str) -> bool:
    try:
        salt, derivado_hex = hash_armazenado.split("$", 1)
    except ValueError:
        return False
    calculado = hashlib.pbkdf2_hmac(_ALGORITMO, senha.encode("utf-8"), bytes.fromhex(salt), _ITERACOES)
    return hmac.compare_digest(calculado.hex(), derivado_hex)


def token_gestao_agendamento(agendamento_id: int, chave: str) -> str:
    """Token do link em que o cliente cancela ou remarca o próprio agendamento.

    Derivado por HMAC do id: não precisa ser guardado (o lembrete por e-mail consegue
    gerar o mesmo link) e não pode ser adivinhado sem a chave do servidor.
    """
    assinatura = hmac.new(chave.encode("utf-8"), f"agendamento:{agendamento_id}".encode(), hashlib.sha256)
    return f"{agendamento_id}-{assinatura.hexdigest()[:32]}"


def id_do_token_gestao(token: str, chave: str) -> int | None:
    """Id do agendamento se o token for válido; None caso contrário."""
    id_texto, _, _ = (token or "").partition("-")
    if not id_texto.isdigit() or len(token) > 64:
        return None
    esperado = token_gestao_agendamento(int(id_texto), chave)
    return int(id_texto) if hmac.compare_digest(esperado, token) else None
