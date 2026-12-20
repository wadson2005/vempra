"""Relógio de retorno: ciclo por serviço e por cliente, tela "Quem deve voltar" e convite pelo WhatsApp."""

import importlib
from datetime import datetime, timedelta
from urllib.parse import unquote

from fastapi.testclient import TestClient

from test_agenda_painel import _login, _seed_empresa, carregar

# Quarta-feira, 16/12/2026, meio-dia no horário da empresa.
AGORA = datetime(2026, 12, 16, 12, 0)


def _preparar(monkeypatch, tmp_path):
    main, models, usuarios, agenda = carregar(monkeypatch, tmp_path)
    empresa_id, servico_id = _seed_empresa(main, models, usuarios, "barbearia-a", "dono@a.com")
    db = main.SessionLocal()
    try:
        servico = db.get(models.Servico, servico_id)
        servico.ciclo_retorno_dias = 21
        servico.preco = 40.0
        sem_ciclo = models.Servico(empresa_id=empresa_id, nome="Massagem", duracao_minutos=30, ativo=True, preco=90.0)
        barba = models.Servico(empresa_id=empresa_id, nome="Barba completa", duracao_minutos=30, ativo=True)
        junior = models.Profissional(empresa_id=empresa_id, nome="Júnior")
        db.add_all([sem_ciclo, barba, junior])
        db.commit()
        return main, models, usuarios, empresa_id, servico_id, sem_ciclo.id, barba.id, junior.id
    finally:
        db.close()


def _cliente(main, models, empresa_id, nome, telefone, visitas, servico_id, status="concluido", profissional_id=None):
    """Cria o cliente com um atendimento em cada data de `visitas`."""
    db = main.SessionLocal()
    try:
        cliente = models.ClienteFinal(empresa_id=empresa_id, telefone=telefone, nome=nome)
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
                    status=status,
                )
            )
        db.commit()
        return cliente.id
    finally:
        db.close()


def _dia(dias_atras, hora=10):
    return (AGORA - timedelta(days=dias_atras)).replace(hour=hora, minute=0)


def test_sugestao_de_ciclo_pelo_nome_do_servico(monkeypatch, tmp_path):
    carregar(monkeypatch, tmp_path)
    retorno = importlib.import_module("services.retorno")
    assert retorno.sugerir_ciclo("Corte masculino") == 21
    assert retorno.sugerir_ciclo("Barba completa") == 15
    assert retorno.sugerir_ciclo("Coloração") == 45
    assert retorno.sugerir_ciclo("Design de sobrancelha") == 20
    assert retorno.sugerir_ciclo("Corte e barba") == 15  # a barba volta antes
    assert retorno.sugerir_ciclo("Massagem relaxante") is None


def test_grupos_ritmo_proprio_e_quem_fica_de_fora(monkeypatch, tmp_path):
    main, models, usuarios, empresa_id, corte_id, massagem_id, _, junior_id = _preparar(monkeypatch, tmp_path)
    retorno = importlib.import_module("services.retorno")

    _cliente(main, models, empresa_id, "Atrasado", "5586900000001", [_dia(30)], corte_id)
    # Sábados de manhã com o Júnior, a cada 14 dias: o ritmo dele vale mais que os 21 do serviço.
    sabados = [datetime(2026, 10, 31, 9), datetime(2026, 11, 14, 9), datetime(2026, 11, 28, 9)]
    _cliente(main, models, empresa_id, "Ritmado", "5586900000002", sabados, corte_id, profissional_id=junior_id)
    _cliente(main, models, empresa_id, "Em breve", "5586900000003", [_dia(18)], corte_id)
    _cliente(main, models, empresa_id, "Sumido", "5586900000004", [_dia(60)], corte_id)
    _cliente(main, models, empresa_id, "Perdido", "5586900000005", [_dia(300)], corte_id)
    _cliente(main, models, empresa_id, "Faltoso", "5586900000006", [_dia(40)], corte_id, status="faltou")
    _cliente(main, models, empresa_id, "Sem ciclo", "5586900000007", [_dia(40)], massagem_id)
    marcado = _cliente(main, models, empresa_id, "Já marcou", "5586900000008", [_dia(30)], corte_id)
    db = main.SessionLocal()
    try:
        db.add(
            models.Agendamento(
                empresa_id=empresa_id,
                cliente_final_id=marcado,
                servico_id=corte_id,
                data_hora=AGORA + timedelta(days=2),
                duracao_minutos=30,
                status="agendado",
            )
        )
        db.commit()

        lista = retorno.quem_deve_voltar(db, db.get(models.Empresa, empresa_id), agora=AGORA)
        nomes = lambda grupo: [r.cliente.nome for r in grupo]  # noqa: E731
        assert nomes(lista.atrasado) == ["Atrasado", "Ritmado"]
        assert nomes(lista.em_breve) == ["Em breve"]
        assert nomes(lista.muito_atrasado) == ["Sumido"]
        assert lista.valor_em_risco == 120.0  # três cortes de R$ 40 atrasados

        ritmado = lista.atrasado[1]
        assert (ritmado.ciclo_dias, ritmado.ritmo_proprio, ritmado.dias_atraso) == (14, True, 4)
        assert ritmado.habito == "sábado de manhã, com Júnior"
        atrasado = lista.atrasado[0]
        assert (atrasado.ciclo_dias, atrasado.ritmo_proprio, atrasado.dias_atraso) == (21, False, 9)
    finally:
        db.close()


def test_tela_quem_deve_voltar_convite_e_atalho_do_ciclo(monkeypatch, tmp_path):
    main, models, usuarios, empresa_id, corte_id, massagem_id, barba_id, _ = _preparar(monkeypatch, tmp_path)
    _cliente(main, models, empresa_id, "Carlos Souza", "5586900000001", [importlib.import_module("services.agenda")._agora() - timedelta(days=30)], corte_id)

    with TestClient(main.app, base_url="https://testserver") as client:
        _login(client, "dono@a.com")
        tela = client.get("/admin/retorno")
        assert tela.status_code == 200
        assert "Carlos Souza" in tela.text and "Passaram da hora" in tela.text
        assert "https://wa.me/5586900000001?text=" in tela.text
        convite = unquote(tela.text.split("https://wa.me/5586900000001?text=")[1].split('"')[0])
        assert convite.startswith("Olá, Carlos! Aqui é Barbearia-A. Já faz 30 dias desde a sua última visita (Corte).")
        assert f"https://teste.exemplo.com/voltar/{corte_id}-" in convite
        assert "R$ 40,00" in tela.text

        # Serviços sem ciclo aparecem com a sugestão pelo nome; um clique aplica.
        assert "Massagem" in tela.text and "Barba completa" in tela.text
        assert 'aria-label="Acompanhar Barba completa a cada 15 dias"' in tela.text
        resposta = client.post(f"/admin/servicos/{barba_id}/ciclo", data={"dias": "15"}, follow_redirects=False)
        assert "a cada 15 dias" in unquote(resposta.headers["location"])
        assert (
            client.post(f"/admin/servicos/{barba_id}/ciclo", data={"dias": "2"}, follow_redirects=False).status_code
            == 303
        )

        inicio = client.get("/admin/dashboard")
        assert "1 cliente passou da hora de voltar" in inicio.text and "Ver quem deve voltar" in inicio.text

    db = main.SessionLocal()
    try:
        assert db.get(models.Servico, barba_id).ciclo_retorno_dias == 15
    finally:
        db.close()


def test_operador_ve_a_lista_mas_nao_muda_o_ciclo(monkeypatch, tmp_path):
    main, models, usuarios, empresa_id, corte_id, massagem_id, barba_id, _ = _preparar(monkeypatch, tmp_path)
    db = main.SessionLocal()
    try:
        usuarios.criar_usuario(
            db, nome="Op", email="op@a.com", senha="senha12345", papel="operador", empresa_id=empresa_id
        )
    finally:
        db.close()

    with TestClient(main.app, base_url="https://testserver") as client:
        _login(client, "op@a.com")
        tela = client.get("/admin/retorno")
        assert tela.status_code == 200 and "Acompanhar Barba completa" not in tela.text
        assert client.post(f"/admin/servicos/{barba_id}/ciclo", data={"dias": "15"}).status_code == 403


def test_formulario_do_servico_salva_e_valida_o_ciclo(monkeypatch, tmp_path):
    main, models, usuarios, empresa_id, corte_id, *_ = _preparar(monkeypatch, tmp_path)
    dados = {"empresa_id": empresa_id, "nome": "Corte", "duracao_minutos": "30", "ativo": "on"}

    with TestClient(main.app, base_url="https://testserver") as client:
        _login(client, "dono@a.com")
        assert 'id="campo-ciclo"' in client.get(f"/admin/servicos/{corte_id}/editar").text
        invalido = client.post(f"/admin/servicos/{corte_id}/editar", data={**dados, "ciclo_retorno_dias": "3"})
        assert invalido.status_code == 400 and "entre 7 e 365 dias" in invalido.text
        client.post(
            f"/admin/servicos/{corte_id}/editar", data={**dados, "ciclo_retorno_dias": "28"}, follow_redirects=False
        )
        db = main.SessionLocal()
        try:
            assert db.get(models.Servico, corte_id).ciclo_retorno_dias == 28
        finally:
            db.close()
        client.post(
            f"/admin/servicos/{corte_id}/editar", data={**dados, "ciclo_retorno_dias": ""}, follow_redirects=False
        )
        db = main.SessionLocal()
        try:
            assert db.get(models.Servico, corte_id).ciclo_retorno_dias is None
        finally:
            db.close()


def test_limites_dos_grupos_telefone_invalido_e_servico_inativo(monkeypatch, tmp_path):
    main, models, usuarios, empresa_id, corte_id, massagem_id, barba_id, _ = _preparar(monkeypatch, tmp_path)
    retorno = importlib.import_module("services.retorno")
    # Ciclo do corte: 21 dias. Atraso = dias desde a visita - 21.
    casos = {"Fora antes": 14, "Entra em breve": 15, "Atraso igual ao ciclo": 42, "Um a mais": 43, "Ultimo dia": 201, "Fora depois": 202}
    for i, (nome, dias) in enumerate(casos.items()):
        _cliente(main, models, empresa_id, nome, f"55869000001{i:02d}", [_dia(dias)], corte_id)
    sem_ddd = _cliente(main, models, empresa_id, "Sem DDD", "99990000", [_dia(30)], corte_id)
    db = main.SessionLocal()
    try:
        barba = db.get(models.Servico, barba_id)
        barba.ciclo_retorno_dias, barba.ativo = 15, False
        db.commit()
        _cliente(main, models, empresa_id, "Barba inativa", "5586900000199", [_dia(30)], barba_id)

        empresa = db.get(models.Empresa, empresa_id)
        lista = retorno.quem_deve_voltar(db, empresa, agora=AGORA)
        nomes = lambda grupo: {r.cliente.nome for r in grupo}  # noqa: E731
        assert nomes(lista.em_breve) == {"Entra em breve"}
        assert nomes(lista.atrasado) == {"Atraso igual ao ciclo", "Sem DDD"}
        assert nomes(lista.muito_atrasado) == {"Um a mais", "Ultimo dia"}

        sem_ddd_retorno = next(r for r in lista.atrasado if r.cliente.id == sem_ddd)
        assert retorno.link_convite_whatsapp(sem_ddd_retorno, empresa) is None
    finally:
        db.close()


def test_atalho_do_ciclo_respeita_empresa_e_servico_excluido(monkeypatch, tmp_path):
    main, models, usuarios, empresa_id, corte_id, massagem_id, barba_id, _ = _preparar(monkeypatch, tmp_path)
    outra_id, servico_outra = _seed_empresa(main, models, usuarios, "barbearia-b", "dono@b.com")
    db = main.SessionLocal()
    try:
        db.get(models.Servico, massagem_id).excluido_em = datetime(2026, 12, 1)
        db.commit()
    finally:
        db.close()

    with TestClient(main.app, base_url="https://testserver") as client:
        _login(client, "dono@a.com")
        assert client.post(f"/admin/servicos/{servico_outra}/ciclo", data={"dias": "21"}).status_code in (403, 404)
        assert client.post(f"/admin/servicos/{massagem_id}/ciclo", data={"dias": "21"}).status_code == 404
        erro = client.post(f"/admin/servicos/{barba_id}/ciclo", data={"dias": "2"}, follow_redirects=False)
        assert "entre 7 e 365 dias" in unquote(erro.headers["location"])

        # Editar o ciclo a partir de "Quem deve voltar" devolve para lá.
        formulario = client.get(f"/admin/servicos/{barba_id}/editar?voltar=retorno").text
        assert 'action="/admin/servicos/%d/editar?voltar=retorno"' % barba_id in formulario and "autofocus" in formulario
        dados = {"empresa_id": empresa_id, "nome": "Barba completa", "duracao_minutos": "30", "ativo": "on", "ciclo_retorno_dias": "15"}
        salvo = client.post(f"/admin/servicos/{barba_id}/editar?voltar=retorno", data=dados, follow_redirects=False)
        assert salvo.headers["location"].startswith("/admin/retorno?empresa_id=")
