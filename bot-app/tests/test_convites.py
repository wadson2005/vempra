"""Convites automáticos por e-mail: hora de voltar, vaga cancelada em cima da hora e descadastro."""

import asyncio
import importlib
from datetime import datetime, timedelta

from fastapi.testclient import TestClient

from test_agenda_painel import _login, _seed_empresa, carregar

# Quarta-feira, 16/12/2026, 10h em São Paulo (13h em UTC).
AGORA_LOCAL = datetime(2026, 12, 16, 10, 0)
AGORA_UTC = AGORA_LOCAL + timedelta(hours=3)


def _preparar(monkeypatch, tmp_path, convites_ligados=True):
    main, models, usuarios, agenda = carregar(monkeypatch, tmp_path)
    empresa_id, servico_id = _seed_empresa(main, models, usuarios, "barbearia-a", "dono@a.com")
    convites = importlib.import_module("services.convites")
    enviados = []

    async def falso_enviar(destinatario, assunto, corpo):
        enviados.append((destinatario, assunto, corpo))

    monkeypatch.setattr(convites, "email_configurado", lambda config=None: True)
    monkeypatch.setattr(convites, "enviar_email", falso_enviar)

    db = main.SessionLocal()
    try:
        empresa = db.get(models.Empresa, empresa_id)
        empresa.convite_retorno_email = convites_ligados
        servico = db.get(models.Servico, servico_id)
        servico.ciclo_retorno_dias = 21
        servico.preco = 40.0
        junior = models.Profissional(empresa_id=empresa_id, nome="Júnior")
        pedro = models.Profissional(empresa_id=empresa_id, nome="Pedro")
        db.add_all([junior, pedro])
        db.commit()
        return main, models, agenda, convites, enviados, empresa_id, servico_id, junior.id, pedro.id
    finally:
        db.close()


def _cliente(main, models, empresa_id, servico_id, telefone, visitas, email=None, profissional_id=None, nome="Cliente Teste"):
    db = main.SessionLocal()
    try:
        cliente = models.ClienteFinal(empresa_id=empresa_id, telefone=telefone, nome=nome, email=email)
        db.add(cliente)
        db.flush()
        for inicio in visitas:
            db.add(
                models.Agendamento(
                    empresa_id=empresa_id, cliente_final_id=cliente.id, servico_id=servico_id, profissional_id=profissional_id,
                    data_hora=inicio, fim_em=inicio + timedelta(minutes=30), duracao_minutos=30, status="concluido",
                )
            )
        db.commit()
        return cliente.id
    finally:
        db.close()


def _rodar(main, convites, agora_utc):
    db = main.SessionLocal()
    try:
        return asyncio.run(convites.enviar_convites_de_retorno(db, agora_utc))
    finally:
        db.close()


def test_convite_de_retorno_dois_por_ciclo_no_horario_de_atendimento(monkeypatch, tmp_path):
    main, models, agenda, convites, enviados, empresa_id, servico_id, *_ = _preparar(monkeypatch, tmp_path)
    atrasado = _cliente(main, models, empresa_id, servico_id, "5586900000001", [AGORA_LOCAL - timedelta(days=30)], email="ana@ex.com", nome="Ana Lima")
    _cliente(main, models, empresa_id, servico_id, "5586900000002", [AGORA_LOCAL - timedelta(days=30)])  # sem e-mail
    _cliente(main, models, empresa_id, servico_id, "5586900000003", [AGORA_LOCAL - timedelta(days=18)], email="cedo@ex.com")  # vence em 3 dias
    recusou = _cliente(main, models, empresa_id, servico_id, "5586900000004", [AGORA_LOCAL - timedelta(days=30)], email="nao@ex.com")
    db = main.SessionLocal()
    try:
        db.get(models.ClienteFinal, recusou).convites_recusados_em = AGORA_UTC
        db.commit()
    finally:
        db.close()

    # Antes de abrir (8h) não sai nada; dentro do expediente, só para quem venceu, tem e-mail e não saiu da lista.
    assert _rodar(main, convites, AGORA_UTC.replace(hour=10)) == 0
    assert _rodar(main, convites, AGORA_UTC) == 1
    destinatario, assunto, corpo = enviados[0]
    assert destinatario == "ana@ex.com" and assunto == "Barbearia-A: hora de marcar Corte?"
    assert corpo.startswith("Olá, Ana!") and "30 dias desde a sua última visita (Corte)" in corpo
    assert f"https://teste.exemplo.com/voltar/{servico_id}-{atrasado}-" in corpo
    assert "https://teste.exemplo.com/convites/sair/" in corpo

    # Mesmo dia: nada repetido. Quem vencia em 3 dias recebe o primeiro quando vence; sete dias depois
    # do primeiro, cada um recebe o segundo e último convite do ciclo.
    assert _rodar(main, convites, AGORA_UTC + timedelta(hours=2)) == 0
    assert _rodar(main, convites, AGORA_UTC + timedelta(days=4)) == 1
    assert enviados[-1][0] == "cedo@ex.com"
    assert _rodar(main, convites, AGORA_UTC + timedelta(days=6)) == 0
    assert _rodar(main, convites, AGORA_UTC + timedelta(days=7)) == 1
    assert enviados[-1][0] == "ana@ex.com"
    assert _rodar(main, convites, AGORA_UTC + timedelta(days=11)) == 1
    assert enviados[-1][0] == "cedo@ex.com"
    assert _rodar(main, convites, AGORA_UTC + timedelta(days=30)) == 0

    db = main.SessionLocal()
    try:
        assert db.query(models.ConviteRetorno).filter_by(tipo="retorno").count() == 4
    finally:
        db.close()


def test_sem_convites_quando_desligado_sem_email_configurado_ou_dia_fechado(monkeypatch, tmp_path):
    main, models, agenda, convites, enviados, empresa_id, servico_id, *_ = _preparar(monkeypatch, tmp_path, convites_ligados=False)
    _cliente(main, models, empresa_id, servico_id, "5586900000001", [AGORA_LOCAL - timedelta(days=30)], email="ana@ex.com")
    assert _rodar(main, convites, AGORA_UTC) == 0

    db = main.SessionLocal()
    try:
        empresa = db.get(models.Empresa, empresa_id)
        empresa.convite_retorno_email = True
        empresa.dias_funcionamento = "0,1,3,4,5"  # quarta fechada
        db.commit()
    finally:
        db.close()
    assert _rodar(main, convites, AGORA_UTC) == 0

    monkeypatch.setattr(convites, "email_configurado", lambda config=None: False)
    assert _rodar(main, convites, AGORA_UTC + timedelta(days=1)) == 0
    assert enviados == []


def _vaga_cancelada(main, models, agenda, empresa_id, servico_id, profissional_id, dias=1, hora=15):
    inicio = (agenda._agora() + timedelta(days=dias)).replace(hour=hora, minute=0, second=0, microsecond=0)
    dono = _cliente(main, models, empresa_id, servico_id, "5586911111111", [])
    db = main.SessionLocal()
    try:
        agendamento = models.Agendamento(
            empresa_id=empresa_id, cliente_final_id=dono, servico_id=servico_id, profissional_id=profissional_id,
            data_hora=inicio, fim_em=inicio + timedelta(minutes=30), duracao_minutos=30, status="cancelado",
        )
        db.add(agendamento)
        db.commit()
        return agendamento.id, inicio
    finally:
        db.close()


def test_vaga_cancelada_vai_para_quem_esta_para_voltar(monkeypatch, tmp_path):
    main, models, agenda, convites, enviados, empresa_id, servico_id, junior_id, pedro_id = _preparar(monkeypatch, tmp_path)
    ha_30_dias = [agenda._agora() - timedelta(days=30)]
    _cliente(main, models, empresa_id, servico_id, "5586900000001", ha_30_dias, email="junior@ex.com", profissional_id=junior_id, nome="Bia")
    _cliente(main, models, empresa_id, servico_id, "5586900000002", ha_30_dias, email="qualquer@ex.com")
    _cliente(main, models, empresa_id, servico_id, "5586900000003", ha_30_dias, email="pedro@ex.com", profissional_id=pedro_id)
    _cliente(main, models, empresa_id, servico_id, "5586900000004", ha_30_dias)  # sem e-mail
    agendamento_id, inicio = _vaga_cancelada(main, models, agenda, empresa_id, servico_id, junior_id)

    assert asyncio.run(convites.oferecer_vaga(agendamento_id)) == 2
    assert {d for d, _, _ in enviados} == {"junior@ex.com", "qualquer@ex.com"}
    corpo = next(c for d, _, c in enviados if d == "junior@ex.com")
    assert corpo.startswith("Olá, Bia!") and "com Júnior" in corpo and "Quem confirmar primeiro fica com ela" in corpo
    assert f"?horario={inicio.isoformat(timespec='minutes').replace(':', '%3A')}&profissional={junior_id}" in corpo
    assert "/convites/sair/" in corpo

    # Ninguém é convidado duas vezes para a mesma vaga.
    assert asyncio.run(convites.oferecer_vaga(agendamento_id)) == 0

    db = main.SessionLocal()
    try:
        assert db.query(models.ConviteRetorno).filter_by(tipo="vaga", agendamento_vaga_id=agendamento_id).count() == 2
    finally:
        db.close()


def test_vaga_sem_convite_quando_longe_ocupada_ou_desligado(monkeypatch, tmp_path):
    main, models, agenda, convites, enviados, empresa_id, servico_id, junior_id, _ = _preparar(monkeypatch, tmp_path)
    _cliente(main, models, empresa_id, servico_id, "5586900000001", [agenda._agora() - timedelta(days=30)], email="ana@ex.com")

    longe_id, _ = _vaga_cancelada(main, models, agenda, empresa_id, servico_id, None, dias=5)
    assert asyncio.run(convites.oferecer_vaga(longe_id)) == 0

    ocupada_id, inicio = _vaga_cancelada(main, models, agenda, empresa_id, servico_id, None)
    outro = _cliente(main, models, empresa_id, servico_id, "5586922222222", [])
    db = main.SessionLocal()
    try:
        # Agenda única (sem profissional na vaga): outro cliente marcado no mesmo horário com cada profissional.
        for profissional_id in (junior_id, None):
            db.add(
                models.Agendamento(
                    empresa_id=empresa_id, cliente_final_id=outro, servico_id=servico_id, profissional_id=profissional_id,
                    data_hora=inicio, fim_em=inicio + timedelta(minutes=30), duracao_minutos=30, status="agendado",
                )
            )
        db.add(
            models.Agendamento(
                empresa_id=empresa_id, cliente_final_id=outro, servico_id=servico_id,
                profissional_id=db.query(models.Profissional).filter_by(nome="Pedro").one().id,
                data_hora=inicio, fim_em=inicio + timedelta(minutes=30), duracao_minutos=30, status="agendado",
            )
        )
        db.commit()
    finally:
        db.close()
    assert asyncio.run(convites.oferecer_vaga(ocupada_id)) == 0

    livre_id, _ = _vaga_cancelada(main, models, agenda, empresa_id, servico_id, None, hora=9)
    db = main.SessionLocal()
    try:
        db.get(models.Empresa, empresa_id).convite_retorno_email = False
        db.commit()
    finally:
        db.close()
    assert asyncio.run(convites.oferecer_vaga(livre_id)) == 0
    assert enviados == []


def test_cancelar_pelo_painel_ou_pelo_link_oferece_a_vaga(monkeypatch, tmp_path):
    main, models, agenda, convites, enviados, empresa_id, servico_id, *_ = _preparar(monkeypatch, tmp_path)
    _cliente(main, models, empresa_id, servico_id, "5586900000001", [agenda._agora() - timedelta(days=30)], email="ana@ex.com")
    notificacoes = importlib.import_module("services.notificacoes")
    security = importlib.import_module("core.security")
    dono = _cliente(main, models, empresa_id, servico_id, "5586911111111", [])
    db = main.SessionLocal()
    try:
        ids = []
        for hora in (15, 16):
            inicio = (agenda._agora() + timedelta(days=1)).replace(hour=hora, minute=0, second=0, microsecond=0)
            agendamento = models.Agendamento(
                empresa_id=empresa_id, cliente_final_id=dono, servico_id=servico_id, data_hora=inicio,
                fim_em=inicio + timedelta(minutes=30), duracao_minutos=30, status="agendado",
            )
            db.add(agendamento)
            db.flush()
            ids.append(agendamento.id)
        db.commit()
    finally:
        db.close()
    monkeypatch.setattr(notificacoes, "email_configurado", lambda config=None: False)

    with TestClient(main.app, base_url="https://testserver") as client:
        _login(client, "dono@a.com")
        client.post(f"/admin/agendamentos/{ids[0]}/status", data={"status": "cancelado"}, follow_redirects=False)
        assert [d for d, _, _ in enviados] == ["ana@ex.com"]

        token = security.token_gestao_agendamento(ids[1], "0123456789abcdef0123456789abcdef")
        client.post(f"/agendamento/{token}/cancelar", follow_redirects=False)
        assert [d for d, _, _ in enviados] == ["ana@ex.com", "ana@ex.com"]


def test_descadastro_e_volta_pelo_link(monkeypatch, tmp_path):
    main, models, agenda, convites, enviados, empresa_id, servico_id, *_ = _preparar(monkeypatch, tmp_path)
    cliente_id = _cliente(main, models, empresa_id, servico_id, "5586900000001", [AGORA_LOCAL - timedelta(days=30)], email="ana@ex.com")
    caminho = convites.link_descadastro(cliente_id).replace("https://teste.exemplo.com", "")

    with TestClient(main.app, base_url="https://testserver") as client:
        pagina = client.get(caminho)
        assert pagina.status_code == 200 and "Não quero mais receber convites" in pagina.text
        saiu = client.post(caminho, data={"acao": "sair"}, follow_redirects=True)
        assert "não vai mais receber convites de Barbearia-A" in saiu.text and "Voltar a receber convites" in saiu.text
        assert _rodar(main, convites, AGORA_UTC) == 0

        voltou = client.post(caminho, data={"acao": "voltar"}, follow_redirects=True)
        assert "voltou a receber" in voltou.text
        assert _rodar(main, convites, AGORA_UTC) == 1

        assert client.get("/convites/sair/1-0000").status_code == 404
        # O link de gestão do agendamento não serve para descadastro.
        security = importlib.import_module("core.security")
        assert client.get(f"/convites/sair/{security.token_gestao_agendamento(cliente_id, '0123456789abcdef0123456789abcdef')}").status_code == 404


def test_painel_liga_convites_pela_tela_e_pela_configuracao(monkeypatch, tmp_path):
    main, models, agenda, convites, enviados, empresa_id, servico_id, *_ = _preparar(monkeypatch, tmp_path, convites_ligados=False)
    usuarios = importlib.import_module("services.usuarios")
    db = main.SessionLocal()
    try:
        usuarios.criar_usuario(db, nome="Op", email="op@a.com", senha="senha12345", papel="operador", empresa_id=empresa_id)
    finally:
        db.close()

    with TestClient(main.app, base_url="https://testserver") as client:
        _login(client, "op@a.com")
        tela = client.get("/admin/retorno").text
        assert "Convide sem precisar lembrar" in tela and "Ligar convites automáticos" not in tela
        assert client.post("/admin/retorno/convites").status_code == 403

    with TestClient(main.app, base_url="https://testserver") as client:
        _login(client, "dono@a.com")
        assert "Ligar convites automáticos" in client.get("/admin/retorno").text
        assert client.post("/admin/retorno/convites", follow_redirects=False).status_code == 303
        tela = client.get("/admin/retorno").text
        assert "Convites automáticos por e-mail ligados" in tela and "0 convites enviados" in tela

        assert 'name="convite_retorno_email"' in client.get("/admin/configurar/lembretes").text
        client.post("/admin/configurar/lembretes", data={"lembrete_canal_email": "on"})

    db = main.SessionLocal()
    try:
        empresa = db.get(models.Empresa, empresa_id)
        assert empresa.convite_retorno_email is False and empresa.lembrete_canal_email is True
    finally:
        db.close()


def test_excluir_empresa_apaga_os_convites(monkeypatch, tmp_path):
    main, models, agenda, convites, enviados, empresa_id, servico_id, *_ = _preparar(monkeypatch, tmp_path)
    _cliente(main, models, empresa_id, servico_id, "5586900000001", [AGORA_LOCAL - timedelta(days=30)], email="ana@ex.com")
    assert _rodar(main, convites, AGORA_UTC) == 1
    admin = importlib.import_module("admin")
    db = main.SessionLocal()
    try:
        admin._excluir_empresa_em_cascata(db, db.get(models.Empresa, empresa_id))
        assert db.query(models.ConviteRetorno).count() == 0
    finally:
        db.close()
