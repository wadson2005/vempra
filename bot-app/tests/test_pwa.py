"""Aplicativo instalável (PWA): manifestos, service worker e página sem conexão."""

from fastapi.testclient import TestClient

from test_publico import _seed, carregar_app


def test_manifesto_do_painel_e_service_worker(monkeypatch, tmp_path):
    main, models, agenda = carregar_app(monkeypatch, tmp_path)

    with TestClient(main.app, base_url="https://testserver") as client:
        manifesto = client.get("/painel.webmanifest")
        assert manifesto.status_code == 200
        assert manifesto.headers["content-type"].startswith("application/manifest+json")
        dados = manifesto.json()
        assert dados["start_url"] == "/admin/dashboard" and dados["scope"] == "/admin/"
        assert dados["display"] == "standalone"
        tamanhos = {icone["sizes"] for icone in dados["icons"]}
        assert {"192x192", "512x512"} <= tamanhos
        assert any(icone.get("purpose") == "maskable" for icone in dados["icons"])
        for icone in dados["icons"]:
            assert client.get(icone["src"]).status_code == 200

        sw = client.get("/sw.js")
        assert sw.status_code == 200
        assert sw.headers["content-type"].startswith("application/javascript")
        assert sw.headers["cache-control"] == "no-cache"

        offline = client.get("/offline")
        assert offline.status_code == 200 and "Sem conexão" in offline.text

        login = client.get("/admin/login")
        assert 'rel="manifest" href="/painel.webmanifest"' in login.text
        assert 'navigator.serviceWorker.register("/sw.js")' in login.text


def test_manifesto_da_pagina_de_agendamento_por_estabelecimento(monkeypatch, tmp_path):
    main, models, agenda = carregar_app(monkeypatch, tmp_path)
    _seed(main, models)

    with TestClient(main.app, base_url="https://testserver") as client:
        pagina = client.get("/agendar/barbearia-centro")
        assert 'rel="manifest" href="/agendar/barbearia-centro/manifest.webmanifest"' in pagina.text

        dados = client.get("/agendar/barbearia-centro/manifest.webmanifest").json()
        assert dados["name"] == "Barbearia Centro"
        assert dados["short_name"] == "Barbearia Ce"
        assert dados["start_url"] == dados["scope"] == "/agendar/barbearia-centro"

        assert client.get("/agendar/nao-existe/manifest.webmanifest").status_code == 404
