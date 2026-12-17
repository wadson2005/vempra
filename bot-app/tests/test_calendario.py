"""Adicionar o agendamento à agenda do celular: arquivo .ics, link do Google Agenda e e-mail."""

import asyncio
import importlib
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient

from test_publico import _agendar, _amanha_10h, _seed, carregar_app


def test_pagina_do_agendamento_oferece_calendario_em_utc(monkeypatch, tmp_path):
    main, models, agenda = carregar_app(monkeypatch, tmp_path)
    _, servico_id = _seed(main, models)
    inicio = _amanha_10h(agenda)
    dia = inicio.strftime("%Y%m%d")

    with TestClient(main.app, base_url="https://testserver") as client:
        criado = _agendar(client, "barbearia-centro", servico_id, inicio)
        gestao = urlsplit(criado.headers["location"]).path

        pagina = client.get(gestao)
        assert "Adicionar à agenda do celular" in pagina.text
        assert f'href="{gestao}/calendario.ics"' in pagina.text

        db = main.SessionLocal()
        try:
            agendamento = db.query(models.Agendamento).one()
            calendario = importlib.import_module("services.calendario")
            link = calendario.link_google_agenda(agendamento, "https://teste.exemplo.com/x")
        finally:
            db.close()
        parametros = parse_qs(urlsplit(link).query)
        # 10:00 em Brasília (UTC−3) = 13:00 UTC; serviço de 30 minutos.
        assert parametros["dates"] == [f"{dia}T130000Z/{dia}T133000Z"]
        assert parametros["text"] == ["Corte - Barbearia Centro"]

        ics = client.get(f"{gestao}/calendario.ics")
        assert ics.status_code == 200
        assert ics.headers["content-type"].startswith("text/calendar")
        assert "attachment" in ics.headers["content-disposition"]
        assert ics.headers["referrer-policy"] == "no-referrer"
        corpo = ics.text
        assert "\r\n" in corpo
        assert f"DTSTART:{dia}T130000Z" in corpo and f"DTEND:{dia}T133000Z" in corpo
        assert "TRIGGER:-PT2H" in corpo
        assert "\r\nSEQUENCE:" in corpo
        assert "SUMMARY:Corte - Barbearia Centro" in corpo


def test_cancelado_ou_token_invalido_nao_gera_calendario(monkeypatch, tmp_path):
    main, models, agenda = carregar_app(monkeypatch, tmp_path)
    _, servico_id = _seed(main, models)

    with TestClient(main.app, base_url="https://testserver") as client:
        criado = _agendar(client, "barbearia-centro", servico_id, _amanha_10h(agenda))
        gestao = urlsplit(criado.headers["location"]).path

        client.post(f"{gestao}/cancelar", follow_redirects=False)
        assert client.get(f"{gestao}/calendario.ics").status_code == 404
        assert "Adicionar à agenda do celular" not in client.get(gestao).text

        assert client.get("/agendamento/1-assinaturafalsa/calendario.ics").status_code == 404


def test_texto_escapado_e_linhas_longas_dobradas(monkeypatch, tmp_path):
    carregar_app(monkeypatch, tmp_path)
    calendario = importlib.import_module("services.calendario")

    assert calendario._escapar("Corte, barba; acabamento\\fino\nok") == "Corte\\, barba\\; acabamento\\\\fino\\nok"
    assert calendario._escapar("Rua A\rSala 2") == "Rua A\\nSala 2"

    linha = "DESCRIPTION:" + "Coloração e hidratação " * 10
    dobrada = calendario._dobrar(linha)
    partes = dobrada.split("\r\n")
    assert len(partes) > 1
    assert all(len(parte.encode("utf-8")) <= 75 for parte in partes)
    assert dobrada.replace("\r\n ", "") == linha


def test_email_de_confirmacao_traz_links_de_calendario(monkeypatch, tmp_path):
    main, models, agenda = carregar_app(monkeypatch, tmp_path)
    _, servico_id = _seed(main, models)
    notificacoes = importlib.import_module("services.notificacoes")
    enviados = []

    async def falso_enviar(destinatario, assunto, corpo):
        enviados.append((destinatario, corpo))

    monkeypatch.setattr(notificacoes, "email_configurado", lambda config: True)
    monkeypatch.setattr(notificacoes, "enviar_email", falso_enviar)
    monkeypatch.setattr(importlib.import_module("publico"), "avisar_agendamento", lambda *args: None)

    with TestClient(main.app, base_url="https://testserver") as client:
        _agendar(client, "barbearia-centro", servico_id, _amanha_10h(agenda), email="maria@exemplo.com")

    db = main.SessionLocal()
    try:
        agendamento_id = db.query(models.Agendamento).one().id
    finally:
        db.close()
    asyncio.run(notificacoes.avisar_agendamento(agendamento_id, "novo"))

    corpo_cliente = next(corpo for destinatario, corpo in enviados if destinatario == "maria@exemplo.com")
    assert "https://calendar.google.com/calendar/render?" in corpo_cliente
    assert "/calendario.ics" in corpo_cliente
