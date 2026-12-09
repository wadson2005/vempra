"""Página pública de agendamento (/agendar/<slug>) e autoatendimento (/agendamento/<token>)."""

import importlib
from datetime import datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from conftest import preparar_ambiente


def carregar_app(monkeypatch, tmp_path: Path):
    preparar_ambiente(monkeypatch, tmp_path)
    main = importlib.import_module("main")
    models = importlib.import_module("core.models")
    agenda = importlib.import_module("services.agenda")
    main.ensure_schema()
    return main, models, agenda


def _seed(main, models, slug="barbearia-centro", ativo=True, profissionais=()):
    db = main.SessionLocal()
    try:
        empresa = models.Empresa(
            nome="Barbearia Centro",
            slug=slug,
            segmento="barbearia",
            telefone_whatsapp=f"55869{abs(hash(slug)) % 10**8:08d}",
            horario_abertura="08:00",
            horario_fechamento="18:00",
            dias_funcionamento="0,1,2,3,4,5,6",
            intervalo_entre_atendimentos_minutos=0,
            ativo=ativo,
        )
        db.add(empresa)
        db.flush()
        servico = models.Servico(empresa_id=empresa.id, nome="Corte", duracao_minutos=30, preco=35.0, ativo=True)
        db.add(servico)
        for nome in profissionais:
            db.add(models.Profissional(empresa_id=empresa.id, nome=nome, ativo=True))
        db.commit()
        return empresa.id, servico.id
    finally:
        db.close()


def _amanha_10h(agenda):
    amanha = (agenda._agora() + timedelta(days=1)).date()
    return datetime(amanha.year, amanha.month, amanha.day, 10, 0)


def _agendar(client, slug, servico_id, inicio, telefone="(86) 98888-7777", profissional="", **extra):
    dados = {
        "servico": servico_id,
        "profissional": profissional,
        "data": inicio.date().isoformat(),
        "horario": inicio.strftime("%H:%M"),
        "nome": "Maria Souza",
        "telefone": telefone,
        "email": "",
        **extra,
    }
    return client.post(f"/agendar/{slug}", data=dados, follow_redirects=False)


def test_pagina_lista_servicos_e_horarios(monkeypatch, tmp_path):
    main, models, agenda = carregar_app(monkeypatch, tmp_path)
    _, servico_id = _seed(main, models)
    inicio = _amanha_10h(agenda)

    with TestClient(main.app, base_url="https://testserver") as client:
        pagina = client.get("/agendar/barbearia-centro")
        assert pagina.status_code == 200
        assert "Corte" in pagina.text and "R$ 35,00" in pagina.text

        dia = client.get(f"/agendar/barbearia-centro?servico={servico_id}&data={inicio.date().isoformat()}")
        assert dia.status_code == 200
        assert "10:00" in dia.text


def test_empresa_inativa_ou_inexistente_mostra_agenda_indisponivel(monkeypatch, tmp_path):
    main, models, _ = carregar_app(monkeypatch, tmp_path)
    _seed(main, models, slug="fechada", ativo=False)

    with TestClient(main.app, base_url="https://testserver") as client:
        assert client.get("/agendar/fechada").status_code == 404
        assert client.get("/agendar/nao-existe").status_code == 404


def test_cliente_agenda_e_recebe_link_de_autoatendimento(monkeypatch, tmp_path):
    main, models, agenda = carregar_app(monkeypatch, tmp_path)
    _, servico_id = _seed(main, models)
    inicio = _amanha_10h(agenda)

    with TestClient(main.app, base_url="https://testserver") as client:
        resposta = _agendar(client, "barbearia-centro", servico_id, inicio)
        assert resposta.status_code == 303
        link = resposta.headers["location"]
        assert link.startswith("https://teste.exemplo.com/agendamento/")

        caminho = link.removeprefix("https://teste.exemplo.com")
        pagina = client.get(caminho)
        assert pagina.status_code == 200
        assert "Agendamento confirmado" in pagina.text
        assert pagina.headers["Referrer-Policy"] == "no-referrer"

    db = main.SessionLocal()
    try:
        agendamento = db.query(models.Agendamento).one()
        assert agendamento.origem == "online"
        assert agendamento.data_hora == inicio
        assert agendamento.cliente_final.telefone == "5586988887777"  # DDI 55 acrescentado
        assert agendamento.cliente_final.nome == "Maria Souza"
    finally:
        db.close()


def test_mesmo_horario_nao_pode_ser_agendado_duas_vezes(monkeypatch, tmp_path):
    main, models, agenda = carregar_app(monkeypatch, tmp_path)
    _, servico_id = _seed(main, models)
    inicio = _amanha_10h(agenda)

    with TestClient(main.app, base_url="https://testserver") as client:
        assert _agendar(client, "barbearia-centro", servico_id, inicio).status_code == 303
        segunda = _agendar(client, "barbearia-centro", servico_id, inicio, telefone="86977776666")
        assert segunda.status_code == 409
        assert "indisponível" in segunda.text

    db = main.SessionLocal()
    try:
        assert db.query(models.Agendamento).count() == 1
    finally:
        db.close()


def test_dados_invalidos_e_honeypot_nao_agendam(monkeypatch, tmp_path):
    main, models, agenda = carregar_app(monkeypatch, tmp_path)
    _, servico_id = _seed(main, models)
    inicio = _amanha_10h(agenda)

    with TestClient(main.app, base_url="https://testserver") as client:
        invalido = _agendar(client, "barbearia-centro", servico_id, inicio, telefone="123")
        assert invalido.status_code == 400
        assert "Informe um telefone com DDD" in invalido.text

        robo = _agendar(client, "barbearia-centro", servico_id, inicio, website="http://spam")
        assert robo.status_code == 400

    db = main.SessionLocal()
    try:
        assert db.query(models.Agendamento).count() == 0
    finally:
        db.close()


def test_limite_de_agendamentos_futuros_por_telefone(monkeypatch, tmp_path):
    main, models, agenda = carregar_app(monkeypatch, tmp_path)
    _, servico_id = _seed(main, models)
    inicio = _amanha_10h(agenda)

    with TestClient(main.app, base_url="https://testserver") as client:
        for hora in range(3):
            assert _agendar(client, "barbearia-centro", servico_id, inicio + timedelta(hours=hora)).status_code == 303
        quarta = _agendar(client, "barbearia-centro", servico_id, inicio + timedelta(hours=4))
        assert quarta.status_code == 400
        assert "já tem 3 agendamentos" in quarta.text


def test_cliente_remarca_e_cancela_pelo_link(monkeypatch, tmp_path):
    main, models, agenda = carregar_app(monkeypatch, tmp_path)
    _, servico_id = _seed(main, models)
    inicio = _amanha_10h(agenda)
    novo_inicio = inicio + timedelta(hours=3)

    with TestClient(main.app, base_url="https://testserver") as client:
        caminho = _agendar(client, "barbearia-centro", servico_id, inicio).headers["location"].removeprefix(
            "https://teste.exemplo.com"
        ).split("?")[0]

        tela = client.get(f"{caminho}/remarcar?data={novo_inicio.date().isoformat()}")
        assert tela.status_code == 200 and "13:00" in tela.text

        remarcado = client.post(
            f"{caminho}/remarcar",
            data={"data": novo_inicio.date().isoformat(), "horario": "13:00"},
            follow_redirects=False,
        )
        assert remarcado.status_code == 303

        cancelado = client.post(f"{caminho}/cancelar", follow_redirects=False)
        assert cancelado.status_code == 303
        assert "cancelado" in client.get(cancelado.headers["location"]).text

    db = main.SessionLocal()
    try:
        agendamento = db.query(models.Agendamento).one()
        assert agendamento.data_hora == novo_inicio
        assert agendamento.status == "cancelado"
    finally:
        db.close()


def test_token_adulterado_nao_da_acesso(monkeypatch, tmp_path):
    main, models, agenda = carregar_app(monkeypatch, tmp_path)
    _, servico_id = _seed(main, models)
    inicio = _amanha_10h(agenda)

    with TestClient(main.app, base_url="https://testserver") as client:
        caminho = _agendar(client, "barbearia-centro", servico_id, inicio).headers["location"].removeprefix(
            "https://teste.exemplo.com"
        ).split("?")[0]
        agendamento_id, assinatura = caminho.removeprefix("/agendamento/").split("-")
        outro = f"/agendamento/{int(agendamento_id) + 1}-{assinatura}"
        assert client.get(outro).status_code == 404
        assert client.post(f"{outro}/cancelar", follow_redirects=False).status_code == 404
        assert client.get("/agendamento/1-abc").status_code == 404


def test_com_profissionais_dois_clientes_no_mesmo_horario(monkeypatch, tmp_path):
    main, models, agenda = carregar_app(monkeypatch, tmp_path)
    _, servico_id = _seed(main, models, profissionais=("Ana", "Bruno"))
    inicio = _amanha_10h(agenda)

    with TestClient(main.app, base_url="https://testserver") as client:
        etapa = client.get(f"/agendar/barbearia-centro?servico={servico_id}")
        assert "Com quem você quer ser atendido" in etapa.text

        assert _agendar(client, "barbearia-centro", servico_id, inicio, telefone="86911110000", profissional="0").status_code == 303
        assert _agendar(client, "barbearia-centro", servico_id, inicio, telefone="86922220000", profissional="0").status_code == 303
        terceiro = _agendar(client, "barbearia-centro", servico_id, inicio, telefone="86933330000", profissional="0")
        assert terceiro.status_code == 409

    db = main.SessionLocal()
    try:
        profissionais = {a.profissional_id for a in db.query(models.Agendamento).all()}
        assert len(profissionais) == 2 and None not in profissionais
    finally:
        db.close()


def test_cabecalhos_de_seguranca_em_https(monkeypatch, tmp_path):
    main, *_ = carregar_app(monkeypatch, tmp_path)
    with TestClient(main.app, base_url="https://testserver") as client:
        resposta = client.get("/")
    assert resposta.headers["strict-transport-security"] == "max-age=31536000"
    assert resposta.headers["x-frame-options"] == "DENY"


def test_icone_do_site_existe_e_esta_ligado_nas_paginas(monkeypatch, tmp_path):
    main, models, _ = carregar_app(monkeypatch, tmp_path)
    _seed(main, models)

    with TestClient(main.app, base_url="https://testserver") as client:
        ico = client.get("/favicon.ico")
        assert ico.status_code == 200
        assert ico.headers["content-type"] == "image/x-icon"
        assert ico.content[:4] == b"\x00\x00\x01\x00"

        svg = client.get("/static/favicon.svg")
        assert svg.status_code == 200
        assert "image/svg+xml" in svg.headers["content-type"]

        for caminho in ("/", "/agendar/barbearia-centro", "/admin/login"):
            pagina = client.get(caminho)
            assert pagina.status_code == 200, caminho
            assert 'rel="icon" href="/static/favicon.svg"' in pagina.text, caminho
