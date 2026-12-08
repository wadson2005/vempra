from __future__ import annotations

import threading
import time

# Contadores em memória do processo. Suficiente para o deploy com um único worker
# uvicorn (deploy/vempra.service); com vários workers, cada um conta à parte.
_contadores: dict[str, tuple[int, float]] = {}
_trava = threading.Lock()


def excedeu_limite(chave: str, limite: int, janela_segundos: int) -> bool:
    """True se a chave já bateu o limite de tentativas dentro da janela."""
    agora = time.monotonic()
    with _trava:
        contagem, expira_em = _contadores.get(chave, (0, 0.0))
        if expira_em <= agora:
            contagem, expira_em = 0, agora + janela_segundos
            if len(_contadores) > 10_000:
                for antiga in [k for k, (_, exp) in _contadores.items() if exp <= agora]:
                    del _contadores[antiga]
        contagem += 1
        _contadores[chave] = (contagem, expira_em)
    return contagem > limite


def limpar_contadores() -> None:
    """Zera todos os contadores (usado nos testes)."""
    with _trava:
        _contadores.clear()


def ip_do_cliente(request) -> str:
    return request.client.host if request.client else "desconhecido"
