"""Armazenamento chave-valor de curta duração: estado de conversa, cache da IA e rate limit.

Com `REDIS_URL` definido, usa o Redis. Sem ele, usa `MemoriaLocal`, um substituto em
memória do processo — suficiente para uma instalação pequena com **um único worker**
uvicorn (o padrão do deploy em deploy/). Com mais de um worker ou mais de um servidor,
configure o Redis: a memória local não é compartilhada entre processos.
"""

from __future__ import annotations

import fnmatch
import threading
import time

import redis

from .config import settings


class MemoriaLocal:
    """Subconjunto da API do cliente Redis usado pela aplicação, com expiração real."""

    def __init__(self):
        self._dados: dict[str, object] = {}
        self._expira: dict[str, float] = {}
        self._trava = threading.Lock()

    def _vivo(self, chave: str) -> bool:
        limite = self._expira.get(chave)
        if limite is not None and limite <= time.monotonic():
            self._dados.pop(chave, None)
            self._expira.pop(chave, None)
            return False
        return chave in self._dados

    def get(self, chave):
        with self._trava:
            return self._dados.get(chave) if self._vivo(chave) else None

    def set(self, chave, valor, ex=None):
        with self._trava:
            self._dados[chave] = valor
            if ex:
                self._expira[chave] = time.monotonic() + ex
            else:
                self._expira.pop(chave, None)

    def delete(self, *chaves):
        with self._trava:
            for chave in chaves:
                self._dados.pop(chave, None)
                self._expira.pop(chave, None)

    def incr(self, chave):
        with self._trava:
            atual = int(self._dados.get(chave, 0)) if self._vivo(chave) else 0
            self._dados[chave] = atual + 1
            return atual + 1

    def expire(self, chave, segundos):
        with self._trava:
            if chave in self._dados:
                self._expira[chave] = time.monotonic() + segundos

    def scan_iter(self, match=None):
        with self._trava:
            chaves = [chave for chave in list(self._dados) if self._vivo(chave)]
        return [chave for chave in chaves if match is None or fnmatch.fnmatchcase(chave, match)]

    def ping(self):
        return True


def _criar_cliente():
    if settings.redis_url:
        return redis.from_url(settings.redis_url, decode_responses=True, socket_connect_timeout=2, socket_timeout=2)
    return MemoriaLocal()


redis_cliente = _criar_cliente()
