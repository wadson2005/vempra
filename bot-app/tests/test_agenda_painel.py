"""Painel: equipe, agendamento lançado pela equipe, remarcação, status e fluxo sem WhatsApp."""

import importlib
from datetime import datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from conftest import preparar_ambiente

SEM_WHATSAPP = {"EVOLUTION_API_KEY": "", "WEBHOOK_SECRET": ""}


def carregar(monkeypatch, tmp_path: Path, env=None):
    preparar_ambiente(monkeypatch, tmp_path, env)
    main = importlib.import_module("main")
    models = importlib.import_module("core.models")
    usuarios = importlib.import_module("services.usuarios")
    agenda = importlib.import_module("services.agenda")
    main.ensure_schema()
    return main, models, usuarios, agenda


def _seed_empresa(main, models, usuarios, slug, email, papel="admin"):
    db = main.SessionLocal()
    try:
        empresa = models.Empresa(
            nome=slug.title(),
            slug=slug,
            segmento="barbearia",
            telefone_whatsapp=f"55869{abs(hash(slug)) % 10**8:08d}",
            dias_funcionamento="0,1,2,3,4,5,6",
            intervalo_entre_atendimentos_minutos=0,
            ativo=True,
        )
        db.add(empresa)
        db.flush()
        servico = models.Servico(empresa_id=empresa.id, nome="Corte", duracao_minutos=30, ativo=True)
        db.add(servico)
        db.commit()
        usuarios.criar_usuario(db, nome="Dono", email=email, senha="senha12345", papel=papel, empresa_id=empresa.id)
        return empresa.id, servico.id
    finally:
        db.close()


def _login(client, email):
    resposta = client.post("/admin/login", data={"username": email, "password": "senha12345"}, follow_redirects=False)
    assert resposta.status_code == 303


def _amanha(agenda, hora=10):
    dia = (agenda._agora() + timedelta(days=1)).date()
    return datetime(dia.year, dia.month, dia.day, hora, 0)


def test_equipe_cadastra_e_agenda_por_telefone(monkeypatch, tmp_path):
    main, models, usuarios, agenda = carregar(monkeypatch, tmp_path)
    empresa_id, servico_id = _seed_empresa(main, models, usuarios, "barbearia-a", "dono@a.com")
    inicio = _amanha(agenda)

    with TestClient(main.app, base_url="https://testserver") as client:
        _login(client, "dono@a.com")
        assert client.post("/admin/profissionais/novo", data={"nome": "Carlos"}, follow_redirects=False).status_code == 303
        assert "Carlos" in client.get("/admin/profissionais").text

        tela = client.get(f"/admin/agendamentos/novo?servico_id={servico_id}&data={inicio.date().isoformat()}")
        assert tela.status_code == 200 and "10:00" in tela.text

        criado = client.post(
            "/admin/agendamentos/novo",
            data={
                "servico_id": servico_id,
                "profissional_id": "",
                "data": inicio.date().isoformat(),
                "horario": "10:00",
                "telefone": "(86) 97777-1111",
                "nome": "João",
            },
            follow_redirects=False,
        )
        assert criado.status_code == 303

        conflito = client.post(
            "/admin/agendamentos/novo",
            data={"servico_id": servico_id, "data": inicio.date().isoformat(), "horario": "10:00", "telefone": "86977772222"},
        )
        assert conflito.status_code == 409

        agenda_dia = client.get(f"/admin/agendamentos?data={inicio.date().isoformat()}")
        assert "João" in agenda_dia.text and "com Carlos" in agenda_dia.text and "Painel" in agenda_dia.text

    db = main.SessionLocal()
    try:
        agendamento = db.query(models.Agendamento).one()
        assert agendamento.origem == "painel"
        assert agendamento.cliente_final.telefone == "5586977771111"
    finally:
        db.close()


def test_remarcar_e_reativar_cancelado_respeitam_conflito(monkeypatch, tmp_path):
    main, models, usuarios, agenda = carregar(monkeypatch, tmp_path)
    empresa_id, servico_id = _seed_empresa(main, models, usuarios, "barbearia-a", "dono@a.com")
    db = main.SessionLocal()
    try:
        empresa = db.get(models.Empresa, empresa_id)
        servico = db.get(models.Servico, servico_id)
        primeiro, _ = agenda.agendar_servico(db, empresa, servico, "5586911111111", _amanha(agenda, 10))
        agenda.cancelar_agendamento(db, primeiro)
        segundo, _ = agenda.agendar_servico(db, empresa, servico, "5586922222222", _amanha(agenda, 10))
        primeiro_id, segundo_id = primeiro.id, segundo.id
    finally:
        db.close()

    with TestClient(main.app, base_url="https://testserver") as client:
        _login(client, "dono@a.com")
        reativar = client.post(f"/admin/agendamentos/{primeiro_id}/status", data={"status": "agendado"}, follow_redirects=False)
        assert "error=" in reativar.headers["location"]

        remarcar = client.post(
            f"/admin/agendamentos/{segundo_id}/remarcar",
            data={"data": _amanha(agenda).date().isoformat(), "horario": "15:00"},
            follow_redirects=False,
        )
        assert remarcar.status_code == 303

        reativar = client.post(f"/admin/agendamentos/{primeiro_id}/status", data={"status": "confirmado"}, follow_redirects=False)
        assert "message=" in reativar.headers["location"]

    db = main.SessionLocal()
    try:
        assert db.get(models.Agendamento, segundo_id).data_hora == _amanha(agenda, 15)
        assert db.get(models.Agendamento, primeiro_id).status == "confirmado"
    finally:
        db.close()


def test_isolamento_entre_empresas_na_agenda_e_equipe(monkeypatch, tmp_path):
    main, models, usuarios, agenda = carregar(monkeypatch, tmp_path)
    _seed_empresa(main, models, usuarios, "barbearia-a", "dono@a.com")
    empresa_b, servico_b = _seed_empresa(main, models, usuarios, "barbearia-b", "dono@b.com")
    db = main.SessionLocal()
    try:
        profissional = models.Profissional(empresa_id=empresa_b, nome="Bia", ativo=True)
        db.add(profissional)
        db.commit()
        agendamento_b, _ = agenda.agendar_servico(
            db, db.get(models.Empresa, empresa_b), db.get(models.Servico, servico_b), "5586933333333", _amanha(agenda)
        )
        profissional_id, agendamento_id = profissional.id, agendamento_b.id
    finally:
        db.close()

    with TestClient(main.app, base_url="https://testserver") as client:
        _login(client, "dono@a.com")
        assert client.post(f"/admin/profissionais/{profissional_id}/excluir").status_code == 404
        assert client.get(f"/admin/agendamentos/{agendamento_id}/remarcar").status_code == 404
        assert "Bia" not in client.get("/admin/profissionais?empresa_id=" + str(empresa_b)).text
        lista = client.get(f"/admin/agendamentos?empresa_id={empresa_b}&periodo=todos")
        assert "5586933333333" not in lista.text


def test_usuario_desativado_perde_acesso_na_hora(monkeypatch, tmp_path):
    main, models, usuarios, agenda = carregar(monkeypatch, tmp_path)
    _seed_empresa(main, models, usuarios, "barbearia-a", "dono@a.com")

    with TestClient(main.app, base_url="https://testserver") as client:
        _login(client, "dono@a.com")
        assert client.get("/admin/agendamentos").status_code == 200

        db = main.SessionLocal()
        try:
            db.query(models.UsuarioPainel).filter_by(email="dono@a.com").update({"ativo": False})
            db.commit()
        finally:
            db.close()

        resposta = client.get("/admin/agendamentos", follow_redirects=False)
        assert resposta.status_code == 303 and resposta.headers["location"] == "/admin/login"


def test_rebaixado_para_operador_perde_acesso_admin_na_hora(monkeypatch, tmp_path):
    main, models, usuarios, agenda = carregar(monkeypatch, tmp_path)
    _seed_empresa(main, models, usuarios, "barbearia-a", "dono@a.com")

    with TestClient(main.app, base_url="https://testserver") as client:
        _login(client, "dono@a.com")
        assert client.get("/admin/usuarios").status_code == 200
        db = main.SessionLocal()
        try:
            db.query(models.UsuarioPainel).filter_by(email="dono@a.com").update({"papel": "operador"})
            db.commit()
        finally:
            db.close()
        assert client.get("/admin/usuarios").status_code == 403


def test_fluxo_completo_sem_whatsapp(monkeypatch, tmp_path):
    """Instalação sem Evolution API: conta → empresa → serviço → abrir agenda → cliente agenda pelo link."""
    main, models, usuarios, agenda = carregar(monkeypatch, tmp_path, SEM_WHATSAPP)
    assert main.settings.whatsapp_habilitado is False
    inicio = _amanha(agenda)

    with TestClient(main.app, base_url="https://testserver") as client:
        client.post("/onboarding", data={"nome": "Ana", "email": "ana@salao.com", "senha": "senha12345"})
        cadastro = client.post(
            "/admin/empresas/cadastrar",
            data={"nome": "Salão da Ana", "slug": "salao-da-ana", "segmento": "salão", "telefone_whatsapp": "(86) 99999-1234"},
            follow_redirects=False,
        )
        assert cadastro.status_code == 303
        assert cadastro.headers["location"].startswith("/admin/configurar-bot")

        hub = client.get("/admin/configurar-bot")
        assert "Conectar WhatsApp" not in hub.text

        db = main.SessionLocal()
        try:
            empresa = db.query(models.Empresa).filter_by(slug="salao-da-ana").one()
            assert empresa.evolution_instance_name is None
            assert empresa.telefone_whatsapp == "5586999991234"
            empresa.dias_funcionamento = "0,1,2,3,4,5,6"
            db.commit()
            empresa_id = empresa.id
        finally:
            db.close()

        client.post("/admin/servicos/novo", data={"nome": "Escova", "duracao_minutos": "45", "preco": "50,00", "ativo": "on"})
        assert client.post(f"/admin/empresas/{empresa_id}/ativar", follow_redirects=False).status_code == 303
        assert "/agendar/salao-da-ana" in client.get("/admin/configurar-bot").text
        assert client.get(f"/admin/empresas/{empresa_id}/conectar", follow_redirects=False).status_code == 303

        db = main.SessionLocal()
        try:
            servico_id = db.query(models.Servico).filter_by(empresa_id=empresa_id).one().id
        finally:
            db.close()

    with TestClient(main.app, base_url="https://testserver") as visitante:
        resposta = visitante.post(
            "/agendar/salao-da-ana",
            data={
                "servico": servico_id,
                "data": inicio.date().isoformat(),
                "horario": "10:00",
                "nome": "Cliente",
                "telefone": "86988880000",
            },
            follow_redirects=False,
        )
        assert resposta.status_code == 303
        assert visitante.post("/webhook?token=qualquer", json={}).status_code == 404
        pronto = visitante.get("/readyz").json()
        assert pronto["whatsapp"] is False


def test_servico_invalido_nao_e_salvo(monkeypatch, tmp_path):
    main, models, usuarios, agenda = carregar(monkeypatch, tmp_path)
    _seed_empresa(main, models, usuarios, "barbearia-a", "dono@a.com")

    with TestClient(main.app, base_url="https://testserver") as client:
        _login(client, "dono@a.com")
        assert client.post("/admin/servicos/novo", data={"nome": "", "duracao_minutos": "30"}).status_code == 400
        assert client.post("/admin/servicos/novo", data={"nome": "Barba", "duracao_minutos": "0"}).status_code == 400
        assert client.post("/admin/servicos/novo", data={"nome": "Barba", "duracao_minutos": "abc", "preco": "-5"}).status_code == 400
        ok = client.post("/admin/servicos/novo", data={"nome": "Barba", "duracao_minutos": "20", "preco": "1.234,50", "ativo": "on"}, follow_redirects=False)
        assert ok.status_code == 303

    db = main.SessionLocal()
    try:
        barba = db.query(models.Servico).filter_by(nome="Barba").one()
        assert barba.preco == 1234.50
    finally:
        db.close()
