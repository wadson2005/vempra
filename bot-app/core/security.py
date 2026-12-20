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


def _token_assinado(finalidade: str, registro_id: int, chave: str) -> str:
    """Token de link público: o id seguido de um HMAC do id com a finalidade do link.

    Não precisa ser guardado (o e-mail consegue gerar o mesmo link) e não pode ser
    adivinhado sem a chave do servidor. A finalidade impede usar o link de uma coisa
    para outra (o do cliente não serve para marcar falta, por exemplo).
    """
    assinatura = hmac.new(chave.encode("utf-8"), f"{finalidade}:{registro_id}".encode(), hashlib.sha256)
    return f"{registro_id}-{assinatura.hexdigest()[:32]}"


def _id_do_token(finalidade: str, token: str, chave: str) -> int | None:
    id_texto, _, _ = (token or "").partition("-")
    if not id_texto.isdigit() or len(token) > 64:
        return None
    esperado = _token_assinado(finalidade, int(id_texto), chave)
    return int(id_texto) if hmac.compare_digest(esperado, token) else None


def token_gestao_agendamento(agendamento_id: int, chave: str) -> str:
    """Token do link em que o cliente cancela, remarca ou confirma o próprio agendamento."""
    return _token_assinado("agendamento", agendamento_id, chave)


def id_do_token_gestao(token: str, chave: str) -> int | None:
    """Id do agendamento se o token for válido; None caso contrário."""
    return _id_do_token("agendamento", token, chave)


def token_falta(agendamento_id: int, chave: str) -> str:
    """Token do link "Faltou" do resumo do dia, que o dono usa sem entrar no painel."""
    return _token_assinado("falta", agendamento_id, chave)


def id_do_token_falta(token: str, chave: str) -> int | None:
    return _id_do_token("falta", token, chave)


def token_retorno(cliente_id: int, servico_id: int, chave: str) -> str:
    """Token do link "marcar igual da última vez": o serviço seguido do token assinado do cliente.

    O serviço entra na finalidade, então trocar o número do serviço no link invalida a assinatura.
    """
    return f"{servico_id}-{_token_assinado(f'retorno:{servico_id}', cliente_id, chave)}"


def ids_do_token_retorno(token: str, chave: str) -> tuple[int, int] | None:
    """(cliente_id, servico_id) se o token for válido; None caso contrário."""
    servico_texto, _, resto = (token or "").partition("-")
    if not servico_texto.isdigit() or len(token) > 80:
        return None
    cliente_id = _id_do_token(f"retorno:{servico_texto}", resto, chave)
    return (cliente_id, int(servico_texto)) if cliente_id is not None else None


def token_descadastro(cliente_id: int, chave: str) -> str:
    """Token do link "não quero mais receber convites", presente em todo convite por e-mail."""
    return _token_assinado("descadastro", cliente_id, chave)


def id_do_token_descadastro(token: str, chave: str) -> int | None:
    return _id_do_token("descadastro", token, chave)
