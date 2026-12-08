import importlib
import re
from pathlib import Path

from fastapi.testclient import TestClient

from conftest import preparar_ambiente


def carregar_app(monkeypatch, tmp_path: Path):
    preparar_ambiente(monkeypatch, tmp_path)
    main = importlib.import_module("main")
    models = importlib.import_module("core.models")
    main.ensure_schema()
    return main, models


def _login_superadmin(client: TestClient):
    resposta = client.post(
        "/admin/login",
        data={"username": "admin", "password": "senha-super-segura-123"},
        follow_redirects=False,
    )
    assert resposta.status_code == 303


def _dados_empresa(**overrides):
    dados = {
        "nome": "Clínica Sorriso Feliz",
        "slug": "clinica-sorriso-feliz",
        "segmento": "clinica",
        "telefone_whatsapp": "5586999999999",
        "ativo": "on",
    }
    dados.update(overrides)
    return dados


def _empresas(main, models):
    db = main.SessionLocal()
    try:
        return db.query(models.Empresa).order_by(models.Empresa.id).all()
    finally:
        db.close()


def test_criar_empresa_grava_e_volta_para_a_lista(monkeypatch, tmp_path):
    main, models = carregar_app(monkeypatch, tmp_path)

    with TestClient(main.app, base_url="https://testserver") as client:
        _login_superadmin(client)
        resposta = client.post("/admin/empresas/nova", data=_dados_empresa(), follow_redirects=False)

    assert resposta.status_code == 303
    assert resposta.headers["location"].startswith("/admin/empresas?message=")
    (empresa,) = _empresas(main, models)
    assert empresa.slug == "clinica-sorriso-feliz"
    assert empresa.telefone_whatsapp == "5586999999999"
    assert empresa.ativo is True


def test_telefone_do_estabelecimento_e_opcional(monkeypatch, tmp_path):
    main, models = carregar_app(monkeypatch, tmp_path)

    with TestClient(main.app, base_url="https://testserver") as client:
        _login_superadmin(client)
        resposta = client.post("/admin/empresas/nova", data=_dados_empresa(telefone_whatsapp=""), follow_redirects=False)

    assert resposta.status_code == 303
    (empresa,) = _empresas(main, models)
    assert empresa.telefone_whatsapp is None


def test_telefone_invalido_e_recusado(monkeypatch, tmp_path):
    main, models = carregar_app(monkeypatch, tmp_path)

    with TestClient(main.app, base_url="https://testserver") as client:
        _login_superadmin(client)
        resposta = client.post("/admin/empresas/nova", data=_dados_empresa(telefone_whatsapp="1234"), follow_redirects=False)

    assert resposta.status_code == 400
    assert "telefone com DDD" in resposta.text
    assert _empresas(main, models) == []


def test_telefone_formatado_e_normalizado(monkeypatch, tmp_path):
    main, models = carregar_app(monkeypatch, tmp_path)

    with TestClient(main.app, base_url="https://testserver") as client:
        _login_superadmin(client)
        client.post("/admin/empresas/nova", data=_dados_empresa(telefone_whatsapp="(86) 99999-9999"), follow_redirects=False)

    (empresa,) = _empresas(main, models)
    assert empresa.telefone_whatsapp == "5586999999999"


def test_duas_empresas_podem_ter_o_mesmo_telefone_de_contato(monkeypatch, tmp_path):
    main, models = carregar_app(monkeypatch, tmp_path)

    with TestClient(main.app, base_url="https://testserver") as client:
        _login_superadmin(client)
        client.post("/admin/empresas/nova", data=_dados_empresa(), follow_redirects=False)
        segunda = client.post(
            "/admin/empresas/nova",
            data=_dados_empresa(slug="filial-centro", nome="Filial Centro"),
            follow_redirects=False,
        )

    assert segunda.status_code == 303
    assert len(_empresas(main, models)) == 2


def test_slug_repetido_e_recusado(monkeypatch, tmp_path):
    main, models = carregar_app(monkeypatch, tmp_path)

    with TestClient(main.app, base_url="https://testserver") as client:
        _login_superadmin(client)
        client.post("/admin/empresas/nova", data=_dados_empresa(), follow_redirects=False)
        segunda = client.post("/admin/empresas/nova", data=_dados_empresa(nome="Outra"), follow_redirects=False)

    assert segunda.status_code == 400
    assert "Já existe uma empresa com esse slug" in segunda.text
    assert len(_empresas(main, models)) == 1


def test_criar_empresa_sugere_slug_valido_quando_slug_tem_acento(monkeypatch, tmp_path):
    main, models = carregar_app(monkeypatch, tmp_path)

    with TestClient(main.app, base_url="https://testserver") as client:
        _login_superadmin(client)
        resposta = client.post(
            "/admin/empresas/nova",
            data=_dados_empresa(nome="Salão Aurora & Cia", slug="Salão Aurora"),
            follow_redirects=False,
        )

    assert resposta.status_code == 400
    assert "sugestão: salao-aurora" in resposta.text.lower()


def test_editar_empresa_troca_o_telefone_de_contato(monkeypatch, tmp_path):
    main, models = carregar_app(monkeypatch, tmp_path)

    with TestClient(main.app, base_url="https://testserver") as client:
        _login_superadmin(client)
        client.post("/admin/empresas/nova", data=_dados_empresa(), follow_redirects=False)
        (empresa,) = _empresas(main, models)
        resposta = client.post(
            f"/admin/empresas/{empresa.id}/editar",
            data=_dados_empresa(nome="Clínica Sorriso Feliz Ltda", telefone_whatsapp="(86) 98888-7777"),
            follow_redirects=False,
        )

    assert resposta.status_code == 303
    (atualizada,) = _empresas(main, models)
    assert atualizada.nome == "Clínica Sorriso Feliz Ltda"
    assert atualizada.telefone_whatsapp == "5586988887777"


def test_painel_nao_menciona_bot_nem_conexao_de_whatsapp(monkeypatch, tmp_path):
    main, models = carregar_app(monkeypatch, tmp_path)

    with TestClient(main.app, base_url="https://testserver") as client:
        _login_superadmin(client)
        client.post("/admin/empresas/nova", data=_dados_empresa(), follow_redirects=False)
        (empresa,) = _empresas(main, models)
        paginas = [
            client.get("/admin/empresas/nova").text,
            client.get(f"/admin/empresas/{empresa.id}/editar").text,
            client.get(f"/admin/configurar?empresa_id={empresa.id}").text,
            client.get(f"/admin/dashboard?empresa_id={empresa.id}").text,
            client.get("/admin/configuracoes").text,
        ]

    for html in paginas:
        texto = html.lower()
        assert "conectar whatsapp" not in texto
        assert "evolution" not in texto
        assert re.search(r"bot", texto) is None
        assert "qr code" not in texto


def test_rotas_do_atendimento_por_whatsapp_nao_existem_mais(monkeypatch, tmp_path):
    main, models = carregar_app(monkeypatch, tmp_path)

    with TestClient(main.app, base_url="https://testserver") as client:
        _login_superadmin(client)
        assert client.post("/webhook", json={}).status_code in (404, 405)
        assert client.get("/admin/conhecimento").status_code == 404
        assert client.get("/admin/solicitacoes-atendimento").status_code == 404
        assert client.get("/admin/empresas/1/conectar").status_code == 404
