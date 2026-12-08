"""Seed da página de demonstração."""

import importlib

from fastapi.testclient import TestClient

from conftest import preparar_ambiente


def test_seed_cria_demonstracao_publica_e_e_idempotente(monkeypatch, tmp_path):
    preparar_ambiente(monkeypatch, tmp_path)
    main = importlib.import_module("main")
    seed = importlib.import_module("scripts.seed")
    models = importlib.import_module("core.models")

    primeira = seed.criar_demonstracao()
    segunda = seed.criar_demonstracao()
    assert primeira.id == segunda.id

    db = main.SessionLocal()
    try:
        assert db.query(models.Servico).filter_by(empresa_id=primeira.id).count() == len(seed.SERVICOS)
        assert db.query(models.Profissional).filter_by(empresa_id=primeira.id).count() == len(seed.PROFISSIONAIS)
        assert db.query(models.UsuarioPainel).filter_by(empresa_id=primeira.id).count() == 0
    finally:
        db.close()

    with TestClient(main.app, base_url="https://testserver") as client:
        pagina = client.get("/agendar/demonstracao")
    assert pagina.status_code == 200
    assert "Corte + barba" in pagina.text
