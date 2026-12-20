"""Link "marcar igual da última vez", origem "retorno" e valor recuperado pelo convite."""

import importlib
from datetime import datetime, timedelta

from fastapi.testclient import TestClient

from test_agenda_painel import _login, _seed_empresa, carregar


def _preparar(monkeypatch, tmp_path):
    main, models, usuarios, agenda = carregar(monkeypatch, tmp_path)
    empresa_id, servico_id = _seed_empresa(main, models, usuarios, "barbearia-a", "dono@a.com")
    db = main.SessionLocal()
    try:
        servico = db.get(models.Servico, servico_id)
        servico.ciclo_retorno_dias = 21
        servico.preco = 40.0
        junior = models.Profissional(empresa_id=empresa_id, nome="Júnior")
        db.add(junior)
        db.commit()
        return main, models, agenda, empresa_id, servico_id, junior.id
    finally:
        db.close()


def _cliente_com_visitas(main, models, empresa_id, servico_id, visitas, profissional_id=None, telefone="5586900000001"):
    db = main.SessionLocal()
    try:
        cliente = models.ClienteFinal(empresa_id=empresa_id, telefone=telefone, nome="Carlos Souza", email="carlos@ex.com")
        db.add(cliente)
        db.flush()
        for inicio in visitas:
            db.add(
                models.Agendamento(
                    empresa_id=empresa_id,
                    cliente_final_id=cliente.id,
                    servico_id=servico_id,
                    profissional_id=profissional_id,
                    data_hora=inicio,
                    fim_em=inicio + timedelta(minutes=30),
                    duracao_minutos=30,
                    status="concluido",
                )
            )
        db.commit()
        return cliente.id
    finally:
        db.close()


def _visitas_no_dia_da_semana(agenda, dia_semana, hora=9):
    """Três visitas passadas, a cada 14 dias, sempre no mesmo dia da semana e hora."""
    hoje = agenda._agora().date()
    ultima = hoje - timedelta(days=(hoje.weekday() - dia_semana) % 7 or 7)
    return [datetime.combine(ultima - timedelta(days=14 * n), datetime.min.time()).replace(hour=hora) for n in (2, 1, 0)]


def _token(cliente_id, servico_id):
    security = importlib.import_module("core.security")
    return security.token_retorno(cliente_id, servico_id, "0123456789abcdef0123456789abcdef")


def test_token_de_retorno_valida_cliente_e_servico(monkeypatch, tmp_path):
    carregar(monkeypatch, tmp_path)
    security = importlib.import_module("core.security")
    chave = "0123456789abcdef0123456789abcdef"
    token = security.token_retorno(7, 3, chave)
    assert security.ids_do_token_retorno(token, chave) == (7, 3)
    # Trocar o serviço do link invalida a assinatura.
    assert security.ids_do_token_retorno("4" + token[1:], chave) is None
    # Tokens de outras finalidades não servem.
    assert security.ids_do_token_retorno(security.token_gestao_agendamento(7, chave), chave) is None
    assert security.ids_do_token_retorno("", chave) is None
    assert security.ids_do_token_retorno("3-abc", chave) is None


def test_sugestoes_seguem_o_habito_um_horario_por_dia(monkeypatch, tmp_path):
    main, models, agenda, empresa_id, servico_id, junior_id = _preparar(monkeypatch, tmp_path)
    retorno = importlib.import_module("services.retorno")
    alvo = (agenda._agora().weekday() + 3) % 7
    cliente_id = _cliente_com_visitas(
        main, models, empresa_id, servico_id, _visitas_no_dia_da_semana(agenda, alvo), profissional_id=junior_id
    )

    db = main.SessionLocal()
    try:
        empresa = db.get(models.Empresa, empresa_id)
        servico = db.get(models.Servico, servico_id)
        habito = retorno.habito_do_cliente(db, empresa, cliente_id, servico_id)
        assert habito.dia_semana == alvo and habito.turno == "de manhã" and habito.profissional.id == junior_id
        assert retorno.profissional_do_habito(db, empresa, habito).id == junior_id

        sugestoes = retorno.horarios_sugeridos(db, empresa, servico, habito, junior_id)
        assert len(sugestoes) == 3
        assert all(s.inicio_em.weekday() == alvo and s.inicio_em.hour < 12 for s in sugestoes)
        assert len({s.inicio_em.date() for s in sugestoes}) == 3
        assert sugestoes == sorted(sugestoes, key=lambda s: s.inicio_em)

        # Profissional que saiu da empresa deixa de ser o de costume.
        db.get(models.Profissional, junior_id).ativo = False
        db.commit()
        assert retorno.profissional_do_habito(db, empresa, habito) is None
    finally:
        db.close()


def test_cliente_marca_com_um_toque_pelo_link(monkeypatch, tmp_path):
    main, models, agenda, empresa_id, servico_id, junior_id = _preparar(monkeypatch, tmp_path)
    alvo = (agenda._agora().weekday() + 3) % 7
    cliente_id = _cliente_com_visitas(
        main, models, empresa_id, servico_id, _visitas_no_dia_da_semana(agenda, alvo), profissional_id=junior_id
    )
    token = _token(cliente_id, servico_id)

    with TestClient(main.app, base_url="https://testserver") as client:
        pagina = client.get(f"/voltar/{token}")
        assert pagina.status_code == 200
        assert "Carlos, vamos marcar Corte?" in pagina.text
        assert "com Júnior" in pagina.text and "Toque para confirmar" in pagina.text
        assert f"/agendar/barbearia-a?servico={servico_id}&amp;profissional={junior_id}" in pagina.text
        horario = pagina.text.split('name="horario" value="')[1].split('"')[0]

        resposta = client.post(f"/voltar/{token}", data={"horario": horario, "profissional": str(junior_id)}, follow_redirects=False)
        assert resposta.status_code == 303 and "/agendamento/" in resposta.headers["location"]

        # Com horário marcado, o link leva direto para a página do agendamento.
        de_novo = client.get(f"/voltar/{token}", follow_redirects=False)
        assert de_novo.status_code == 303 and "/agendamento/" in de_novo.headers["location"]

    db = main.SessionLocal()
    try:
        novo = db.query(models.Agendamento).filter_by(cliente_final_id=cliente_id, status="agendado").one()
        assert novo.origem == "retorno" and novo.profissional_id == junior_id
        assert novo.data_hora == datetime.fromisoformat(horario)
        assert db.query(models.ClienteFinal).count() == 1
    finally:
        db.close()


def test_horario_tomado_e_entrada_invalida(monkeypatch, tmp_path):
    main, models, agenda, empresa_id, servico_id, _ = _preparar(monkeypatch, tmp_path)
    cliente_id = _cliente_com_visitas(main, models, empresa_id, servico_id, [agenda._agora() - timedelta(days=30)])
    outro_id = _cliente_com_visitas(main, models, empresa_id, servico_id, [], telefone="5586900000002")
    token = _token(cliente_id, servico_id)
    amanha = (agenda._agora() + timedelta(days=1)).replace(hour=10, minute=0, second=0, microsecond=0)

    db = main.SessionLocal()
    try:
        db.add(
            models.Agendamento(
                empresa_id=empresa_id, cliente_final_id=outro_id, servico_id=servico_id, data_hora=amanha,
                fim_em=amanha + timedelta(minutes=30), duracao_minutos=30, status="agendado",
            )
        )
        db.commit()
    finally:
        db.close()

    with TestClient(main.app, base_url="https://testserver") as client:
        tomado = client.post(f"/voltar/{token}", data={"horario": amanha.isoformat(timespec="minutes")})
        assert tomado.status_code == 409 and "acabou de ser preenchido" in tomado.text
        assert client.post(f"/voltar/{token}", data={"horario": "ontem"}).status_code == 400
        longe = (amanha + timedelta(days=90)).isoformat(timespec="minutes")
        assert client.post(f"/voltar/{token}", data={"horario": longe}).status_code == 400
        assert client.get("/voltar/1-1-0000").status_code == 404
        adulterado = token[:-1] + ("1" if token[-1] == "0" else "0")
        assert client.get(f"/voltar/{adulterado}").status_code == 404


def test_vaga_oferecida_aparece_primeiro_ou_avisa_que_foi_preenchida(monkeypatch, tmp_path):
    main, models, agenda, empresa_id, servico_id, junior_id = _preparar(monkeypatch, tmp_path)
    cliente_id = _cliente_com_visitas(main, models, empresa_id, servico_id, [agenda._agora() - timedelta(days=30)])
    token = _token(cliente_id, servico_id)
    vaga = (agenda._agora() + timedelta(days=1)).replace(hour=15, minute=0, second=0, microsecond=0)
    parametro = vaga.isoformat(timespec="minutes")

    with TestClient(main.app, base_url="https://testserver") as client:
        livre = client.get(f"/voltar/{token}?horario={parametro}&profissional={junior_id}")
        assert "Vaga que acabou de abrir" in livre.text and "Quem confirmar primeiro fica com ela" in livre.text
        assert livre.text.index("Vaga que acabou de abrir") < livre.text.index("Outros horários para você")

        db = main.SessionLocal()
        try:
            outro = models.ClienteFinal(empresa_id=empresa_id, telefone="5586900000009", nome="Outro")
            db.add(outro)
            db.flush()
            db.add(
                models.Agendamento(
                    empresa_id=empresa_id, cliente_final_id=outro.id, servico_id=servico_id, profissional_id=junior_id,
                    data_hora=vaga, fim_em=vaga + timedelta(minutes=30), duracao_minutos=30, status="agendado",
                )
            )
            db.commit()
        finally:
            db.close()

        preenchida = client.get(f"/voltar/{token}?horario={parametro}&profissional={junior_id}")
        assert "Essa vaga já foi preenchida" in preenchida.text and "Vaga que acabou de abrir" not in preenchida.text


def test_ver_outros_horarios_preenche_dados_e_conta_como_retorno(monkeypatch, tmp_path):
    main, models, agenda, empresa_id, servico_id, junior_id = _preparar(monkeypatch, tmp_path)
    cliente_id = _cliente_com_visitas(main, models, empresa_id, servico_id, [agenda._agora() - timedelta(days=30)])
    token = _token(cliente_id, servico_id)
    dia = (agenda._agora() + timedelta(days=2)).date().isoformat()
    escolha = {"servico": servico_id, "profissional": 0, "data": dia, "horario": "11:00"}

    with TestClient(main.app, base_url="https://testserver") as client:
        client.get(f"/voltar/{token}")
        dados = client.get("/agendar/barbearia-a", params=escolha)
        assert 'value="Carlos Souza"' in dados.text and 'value="5586900000001"' in dados.text

        resposta = client.post(
            "/agendar/barbearia-a", data={**escolha, "nome": "Carlos Souza", "telefone": "(86) 90000-0001"}, follow_redirects=False
        )
        assert resposta.status_code == 303

        # Depois de marcar, o fluxo normal volta a valer como agendamento comum.
        assert 'value="Carlos Souza"' not in client.get("/agendar/barbearia-a", params=escolha).text

    db = main.SessionLocal()
    try:
        novo = db.query(models.Agendamento).filter_by(cliente_final_id=cliente_id, status="agendado").one()
        assert novo.origem == "retorno"
    finally:
        db.close()


def test_outro_telefone_no_fluxo_normal_nao_conta_como_retorno(monkeypatch, tmp_path):
    main, models, agenda, empresa_id, servico_id, _ = _preparar(monkeypatch, tmp_path)
    cliente_id = _cliente_com_visitas(main, models, empresa_id, servico_id, [agenda._agora() - timedelta(days=30)])
    dia = (agenda._agora() + timedelta(days=2)).date().isoformat()
    escolha = {"servico": servico_id, "profissional": 0, "data": dia, "horario": "11:00"}

    with TestClient(main.app, base_url="https://testserver") as client:
        client.get(f"/voltar/{_token(cliente_id, servico_id)}")
        client.post("/agendar/barbearia-a", data={**escolha, "nome": "Maria", "telefone": "(86) 98888-7777"})

    db = main.SessionLocal()
    try:
        assert db.query(models.Agendamento).filter_by(status="agendado").one().origem == "online"
    finally:
        db.close()


def test_link_de_empresa_pausada_ou_servico_desativado(monkeypatch, tmp_path):
    main, models, agenda, empresa_id, servico_id, _ = _preparar(monkeypatch, tmp_path)
    cliente_id = _cliente_com_visitas(main, models, empresa_id, servico_id, [agenda._agora() - timedelta(days=30)])
    token = _token(cliente_id, servico_id)

    with TestClient(main.app, base_url="https://testserver") as client:
        db = main.SessionLocal()
        try:
            db.get(models.Servico, servico_id).ativo = False
            db.commit()
            desativado = client.get(f"/voltar/{token}", follow_redirects=False)
            assert desativado.status_code == 303 and desativado.headers["location"] == "/agendar/barbearia-a"

            db.get(models.Empresa, empresa_id).ativo = False
            db.commit()
            assert client.get(f"/voltar/{token}").status_code == 404
            assert client.post(f"/voltar/{token}", data={"horario": "2030-01-01T10:00"}).status_code == 404
        finally:
            db.close()


def test_valor_recuperado_no_inicio_insights_e_quem_deve_voltar(monkeypatch, tmp_path):
    main, models, agenda, empresa_id, servico_id, _ = _preparar(monkeypatch, tmp_path)
    metricas = importlib.import_module("services.metricas")
    cliente_id = _cliente_com_visitas(main, models, empresa_id, servico_id, [agenda._agora() - timedelta(days=40)])
    ontem = agenda._agora() - timedelta(days=1)

    db = main.SessionLocal()
    try:
        for status in ("concluido", "faltou"):
            db.add(
                models.Agendamento(
                    empresa_id=empresa_id, cliente_final_id=cliente_id, servico_id=servico_id, data_hora=ontem,
                    fim_em=ontem + timedelta(minutes=30), duracao_minutos=30, status=status, origem="retorno",
                )
            )
        db.commit()
        periodo = metricas.calcular_metricas(db, empresa_id, ontem - timedelta(days=1), agenda._agora())
        assert periodo.retornos_recuperados == 1 and periodo.valor_recuperado == 40.0
        assert any("1 cliente voltou pelo convite de retorno" in frase and "R$ 40,00" in frase for frase in metricas.gerar_insights(db, empresa_id))
    finally:
        db.close()

    with TestClient(main.app, base_url="https://testserver") as client:
        _login(client, "dono@a.com")
        assert "Voltaram pelo convite" in client.get("/admin/dashboard").text
        tela = client.get("/admin/retorno").text
        assert "Voltaram pelo convite nos últimos 30 dias" in tela and "R$ 40,00 em atendimentos concluídos" in tela
