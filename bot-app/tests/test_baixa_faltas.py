"""Situação "faltou", lista "Dar baixa" e indicadores de falta."""

import importlib
from datetime import timedelta
from urllib.parse import unquote

from fastapi.testclient import TestClient

from test_agenda_painel import _amanha, _login, _seed_empresa, carregar


def _criar_passado(main, models, empresa_id, servico_id, telefone, horas_atras=2, status="agendado", nome="Ana"):
    """Grava direto no banco: a agenda não deixa marcar horário que já passou."""
    agenda = importlib.import_module("services.agenda")
    db = main.SessionLocal()
    try:
        empresa = db.get(models.Empresa, empresa_id)
        cliente = models.ClienteFinal(empresa_id=empresa_id, telefone=telefone, nome=nome)
        db.add(cliente)
        db.flush()
        inicio = agenda._agora(empresa).replace(second=0, microsecond=0) - timedelta(hours=horas_atras)
        agendamento = models.Agendamento(
            empresa_id=empresa_id,
            cliente_final_id=cliente.id,
            servico_id=servico_id,
            data_hora=inicio,
            fim_em=inicio + timedelta(minutes=30),
            duracao_minutos=30,
            status=status,
        )
        db.add(agendamento)
        db.commit()
        return agendamento.id
    finally:
        db.close()


def test_dar_baixa_lista_marca_falta_e_some_da_lista(monkeypatch, tmp_path):
    main, models, usuarios, agenda = carregar(monkeypatch, tmp_path)
    empresa_id, servico_id = _seed_empresa(main, models, usuarios, "barbearia-a", "dono@a.com")
    faltou_id = _criar_passado(main, models, empresa_id, servico_id, "5586911111111", nome="Ana")
    veio_id = _criar_passado(main, models, empresa_id, servico_id, "5586922222222", horas_atras=3, nome="Bruno")
    _criar_passado(main, models, empresa_id, servico_id, "5586933333333", horas_atras=24 * 40, nome="Antigo")

    with TestClient(main.app, base_url="https://testserver") as client:
        _login(client, "dono@a.com")

        dashboard = client.get("/admin/dashboard")
        assert "2 atendimentos já passaram e estão sem baixa." in dashboard.text

        lista = client.get("/admin/agendamentos?periodo=baixa")
        assert "Dar baixa <span class=\"badge bg-white text-dark\">2<span class=\"visually-hidden\"> pendentes" in lista.text
        assert "Ana" in lista.text and "Bruno" in lista.text
        assert "Antigo" not in lista.text  # fora da janela de 30 dias
        assert 'aria-label="Faltou: Ana,' in lista.text

        voltar = "/admin/agendamentos?periodo=baixa&message=aviso-antigo"
        resposta = client.post(
            f"/admin/agendamentos/{faltou_id}/status",
            data={"status": "faltou", "voltar": voltar},
            follow_redirects=False,
        )
        destino = unquote(resposta.headers["location"])
        assert destino.startswith("/admin/agendamentos?periodo=baixa&message=")
        assert "aviso-antigo" not in destino
        assert "Ana: faltou." in destino

        client.post(f"/admin/agendamentos/{veio_id}/status", data={"status": "concluido"}, follow_redirects=False)

        lista = client.get("/admin/agendamentos?periodo=baixa")
        assert "esperando baixa" in lista.text
        assert "sem baixa" not in client.get("/admin/dashboard").text

        dashboard = client.get("/admin/dashboard")
        assert "1 falta entre os atendimentos com baixa" in dashboard.text and ">50%<" in dashboard.text

    db = main.SessionLocal()
    try:
        assert db.get(models.Agendamento, faltou_id).status == "faltou"
        assert db.get(models.Agendamento, veio_id).status == "concluido"
    finally:
        db.close()


def test_nao_marca_falta_nem_conclusao_antes_do_horario(monkeypatch, tmp_path):
    main, models, usuarios, agenda = carregar(monkeypatch, tmp_path)
    empresa_id, servico_id = _seed_empresa(main, models, usuarios, "barbearia-a", "dono@a.com")
    db = main.SessionLocal()
    try:
        empresa = db.get(models.Empresa, empresa_id)
        servico = db.get(models.Servico, servico_id)
        futuro, _ = agenda.agendar_servico(db, empresa, servico, "5586911111111", _amanha(agenda, 10))
        futuro_id = futuro.id
    finally:
        db.close()

    with TestClient(main.app, base_url="https://testserver") as client:
        _login(client, "dono@a.com")
        for status in ("faltou", "concluido"):
            resposta = client.post(
                f"/admin/agendamentos/{futuro_id}/status", data={"status": status}, follow_redirects=False
            )
            assert "depois do horário do atendimento" in unquote(resposta.headers["location"])
        assert client.post(f"/admin/agendamentos/{futuro_id}/status", data={"status": "inventado"}).status_code == 400

    db = main.SessionLocal()
    try:
        assert db.get(models.Agendamento, futuro_id).status == "agendado"
    finally:
        db.close()


def test_voltar_para_fora_do_painel_e_ignorado(monkeypatch, tmp_path):
    main, models, usuarios, agenda = carregar(monkeypatch, tmp_path)
    empresa_id, servico_id = _seed_empresa(main, models, usuarios, "barbearia-a", "dono@a.com")
    agendamento_id = _criar_passado(main, models, empresa_id, servico_id, "5586911111111")

    with TestClient(main.app, base_url="https://testserver") as client:
        _login(client, "dono@a.com")
        for voltar in ("https://malicioso.com/admin/x", "//malicioso.com/admin/x", "/publico"):
            resposta = client.post(
                f"/admin/agendamentos/{agendamento_id}/status",
                data={"status": "confirmado", "voltar": voltar},
                follow_redirects=False,
            )
            assert resposta.headers["location"].startswith("/admin/agendamentos?")


def test_baixa_isolada_por_empresa(monkeypatch, tmp_path):
    main, models, usuarios, agenda = carregar(monkeypatch, tmp_path)
    empresa_a, servico_a = _seed_empresa(main, models, usuarios, "barbearia-a", "dono@a.com")
    empresa_b, servico_b = _seed_empresa(main, models, usuarios, "barbearia-b", "dono@b.com")
    _criar_passado(main, models, empresa_a, servico_a, "5586911111111", nome="Cliente A")
    id_b = _criar_passado(main, models, empresa_b, servico_b, "5586922222222", nome="Cliente B")

    with TestClient(main.app, base_url="https://testserver") as client:
        _login(client, "dono@a.com")
        lista = client.get("/admin/agendamentos?periodo=baixa")
        assert "Cliente A" in lista.text and "Cliente B" not in lista.text
        assert "Dar baixa <span class=\"badge bg-white text-dark\">1<span" in lista.text
        assert client.post(f"/admin/agendamentos/{id_b}/status", data={"status": "faltou"}).status_code == 404


def test_metricas_contam_faltas_e_reativacao_deixa_de_ser_cancelamento(monkeypatch, tmp_path):
    main, models, usuarios, agenda = carregar(monkeypatch, tmp_path)
    metricas = importlib.import_module("services.metricas")
    empresa_id, servico_id = _seed_empresa(main, models, usuarios, "barbearia-a", "dono@a.com")
    for i, status in enumerate(("faltou", "concluido", "concluido", "concluido")):
        _criar_passado(main, models, empresa_id, servico_id, f"558691111111{i}", horas_atras=2 + i, status=status)

    db = main.SessionLocal()
    try:
        empresa = db.get(models.Empresa, empresa_id)
        servico = db.get(models.Servico, servico_id)
        agora = agenda._agora(empresa)
        resultado = metricas.calcular_metricas(db, empresa_id, agora - timedelta(days=1), agora)
        assert (resultado.faltas, resultado.concluidos) == (1, 3)
        assert resultado.taxa_falta == 0.25
        assert any(
            "1 cliente faltou nos últimos 30 dias (25% dos atendimentos com baixa)" in frase
            for frase in metricas.gerar_insights(db, empresa_id)
        )

        cancelado, _ = agenda.agendar_servico(db, empresa, servico, "5586999999999", _amanha(agenda, 11))
        agenda.cancelar_agendamento(db, cancelado)
        assert agenda.alterar_situacao(db, cancelado, "agendado") is None
        db.refresh(cancelado)
        assert cancelado.cancelado_em is None and cancelado.motivo_cancelamento is None
    finally:
        db.close()


def test_superadmin_precisa_escolher_empresa_para_dar_baixa(monkeypatch, tmp_path):
    main, models, usuarios, agenda = carregar(monkeypatch, tmp_path)
    from conftest import ADMIN_PASSWORD

    empresa_id, servico_id = _seed_empresa(main, models, usuarios, "barbearia-a", "dono@a.com")
    _criar_passado(main, models, empresa_id, servico_id, "5586911111111", nome="Cliente A")
    _seed_empresa(main, models, usuarios, "barbearia-b", "dono@b.com")  # com uma só, o painel já a escolhe

    with TestClient(main.app, base_url="https://testserver") as client:
        entrou = client.post("/admin/login", data={"username": "admin", "password": ADMIN_PASSWORD}, follow_redirects=False)
        assert entrou.status_code == 303

        sem_empresa = client.get("/admin/agendamentos?periodo=baixa")
        assert "escolha uma empresa nos filtros" in sem_empresa.text
        assert "Cliente A" not in sem_empresa.text

        com_empresa = client.get(f"/admin/agendamentos?periodo=baixa&empresa_id={empresa_id}")
        assert "Cliente A" in com_empresa.text


def test_falta_libera_o_horario_e_nao_conta_como_realizado(monkeypatch, tmp_path):
    main, models, usuarios, agenda = carregar(monkeypatch, tmp_path)
    metricas = importlib.import_module("services.metricas")
    empresa_id, servico_id = _seed_empresa(main, models, usuarios, "barbearia-a", "dono@a.com")
    faltou_id = _criar_passado(main, models, empresa_id, servico_id, "5586911111111", horas_atras=0, status="faltou")
    _criar_passado(main, models, empresa_id, servico_id, "5586922222222", horas_atras=3, status="concluido")

    db = main.SessionLocal()
    try:
        empresa = db.get(models.Empresa, empresa_id)
        faltou = db.get(models.Agendamento, faltou_id)
        agora = agenda._agora(empresa)
        resultado = metricas.calcular_metricas(db, empresa_id, agora - timedelta(days=1), agora + timedelta(hours=1))
        assert resultado.agendamentos_realizados == 1
        assert resultado.faltas == 1

        ocupados = agenda._agendamentos_em_janela(db, empresa_id, faltou.data_hora - timedelta(hours=1), faltou.data_hora + timedelta(hours=1))
        assert faltou_id not in {a.id for a in ocupados}
    finally:
        db.close()
