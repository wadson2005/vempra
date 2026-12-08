"""Substituto em memória do Redis (instalação sem REDIS_URL)."""

import importlib
import time

from conftest import preparar_ambiente


def test_sem_redis_url_usa_memoria_local_com_expiracao(monkeypatch, tmp_path):
    preparar_ambiente(monkeypatch, tmp_path, {"REDIS_URL": ""})
    import sys

    sys.modules.pop("core.redis_client", None)
    modulo = importlib.import_module("core.redis_client")
    cliente = modulo.redis_cliente
    assert isinstance(cliente, modulo.MemoriaLocal)

    cliente.set("conversa:1:5586", "x", ex=1)
    assert cliente.get("conversa:1:5586") == "x"
    assert cliente.scan_iter(match="conversa:1:*") == ["conversa:1:5586"]

    assert cliente.incr("ratelimit:a") == 1
    assert cliente.incr("ratelimit:a") == 2
    cliente.expire("ratelimit:a", 1)

    original = time.monotonic
    monkeypatch.setattr(modulo.time, "monotonic", lambda: original() + 5)
    assert cliente.get("conversa:1:5586") is None
    assert cliente.incr("ratelimit:a") == 1  # janela expirou, contagem recomeça
    cliente.delete("ratelimit:a")
    assert cliente.get("ratelimit:a") is None
