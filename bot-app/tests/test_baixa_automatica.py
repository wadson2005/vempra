"""Baixa automática, resumo do dia com o link "Faltou" e confirmação de presença pelo cliente."""

import asyncio
import importlib
from datetime import datetime, timedelta

from fastapi.testclient import TestClient

from test_agenda_painel import _amanha, _login, _seed_empresa, carregar

# Quarta-feira, 16/12/2026. São Paulo fica 3 horas atrás de UTC.
DIA = datetime(2026, 12, 16)


def _utc(dia_local: datetime) -> datetime:
    return dia_local + timedelta(hours=3)


def _criar(
    main, models, empresa_id, servico_id, inicio, status="agendado", nome="Ana", telefone="5586911111111", email=None
):
    db = main.SessionLocal()
    try:
        cliente = models.ClienteFinal(empresa_id=empresa_id, telefone=telefone, nome=nome, email=email)
        db.add(cliente)
        db.flush()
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


def _status(main, models, agendamento_id):
    db = main.SessionLocal()
    try:
        agendamento = db.get(models.Agendamento, agendamento_id)
        return agendamento.status, agendamento.baixa_automatica
    finally:
        db.close()


def test_virada_do_dia_conclui_so_o_que_ninguem_marcou(monkeypatch, tmp_path):
    main, models, usuarios, agenda = carregar(monkeypatch, tmp_path)
    baixa = importlib.import_module("services.baixa")
    empresa_id, servico_id = _seed_empresa(main, models, usuarios, "barbearia-a", "dono@a.com")
    ontem = _criar(main, models, empresa_id, servico_id, DIA.replace(hour=10))
    confirmado = _criar(
        main, models, empresa_id, servico_id, DIA.replace(hour=11), status="confirmado", telefone="5586900000002"
    )
    faltou = _criar(
        main, models, empresa_id, servico_id, DIA.replace(hour=12), status="faltou", telefone="5586900000003"
    )
    cancelado = _criar(
        main, models, empresa_id, servico_id, DIA.replace(hour=13), status="cancelado", telefone="5586900000004"
    )
    hoje = _criar(
        main, models, empresa_id, servico_id, DIA.replace(hour=10) + timedelta(days=1), telefone="5586900000005"
    )

    db = main.SessionLocal()
    try:
        # 23h50 do dia 16 em São Paulo: o dia ainda não virou.
        assert baixa.concluir_atendimentos_passados(db, _utc(DIA.replace(hour=23, minute=50))) == 0
        # 00h10 do dia 17: os atendimentos do dia 16 sem falta viram concluídos; o de hoje não.
        assert baixa.concluir_atendimentos_passados(db, _utc(DIA.replace(hour=0, minute=10) + timedelta(days=1))) == 2
        assert baixa.concluir_atendimentos_passados(db, _utc(DIA.replace(hour=1) + timedelta(days=1))) == 0
    finally:
        db.close()

    assert _status(main, models, ontem) == ("concluido", True)
    assert _status(main, models, confirmado) == ("concluido", True)
    assert _status(main, models, faltou)[0] == "faltou"
    assert _status(main, models, cancelado)[0] == "cancelado"
    assert _status(main, models, hoje)[0] == "agendado"

    db = main.SessionLocal()
    try:
        agendamento = db.get(models.Agendamento, ontem)
        assert agenda.alterar_situacao(db, agendamento, "faltou") is None
    finally:
        db.close()
    assert _status(main, models, ontem) == ("faltou", False)


def _preparar_resumo(monkeypatch, tmp_path):
    main, models, usuarios, agenda = carregar(monkeypatch, tmp_path)
    baixa = importlib.import_module("services.baixa")
    empresa_id, servico_id = _seed_empresa(main, models, usuarios, "barbearia-a", "dono@a.com")
    db = main.SessionLocal()
    try:
        db.get(models.Empresa, empresa_id).email = "contato@barbearia.com"
        db.commit()
    finally:
        db.close()
    enviados = []

    async def falso_enviar(destinatario, assunto, corpo):
        enviados.append((destinatario, assunto, corpo))

    monkeypatch.setattr(baixa, "email_configurado", lambda config=None: True)
    monkeypatch.setattr(baixa, "enviar_email", falso_enviar)
    return main, models, baixa, empresa_id, servico_id, enviados


def test_resumo_do_dia_sai_uma_vez_depois_do_fechamento(monkeypatch, tmp_path):
    main, models, baixa, empresa_id, servico_id, enviados = _preparar_resumo(monkeypatch, tmp_path)
    veio = _criar(main, models, empresa_id, servico_id, DIA.replace(hour=10), nome="Ana")
    _criar(
        main,
        models,
        empresa_id,
        servico_id,
        DIA.replace(hour=11),
        status="cancelado",
        nome="Cancelou",
        telefone="5586900000002",
    )
    _criar(main, models, empresa_id, servico_id, DIA.replace(hour=19), nome="Depois", telefone="5586900000003")

    db = main.SessionLocal()
    try:
        assert asyncio.run(baixa.enviar_resumos_do_dia(db, _utc(DIA.replace(hour=17, minute=59)))) == 0
        # Fechou às 18h, mas há um atendimento às 19h: espera ele começar para incluir na lista.
        assert asyncio.run(baixa.enviar_resumos_do_dia(db, _utc(DIA.replace(hour=18, minute=5)))) == 0
        assert asyncio.run(baixa.enviar_resumos_do_dia(db, _utc(DIA.replace(hour=19, minute=5)))) == 1
        assert asyncio.run(baixa.enviar_resumos_do_dia(db, _utc(DIA.replace(hour=20)))) == 0
    finally:
        db.close()

    assert len(enviados) == 1
    destinatario, assunto, corpo = enviados[0]
    assert destinatario == "contato@barbearia.com"
    assert assunto == "Resumo de hoje: 2 atendimentos. Alguém faltou?"
    assert "10:00 - Ana (Corte)" in corpo and "19:00 - Depois (Corte)" in corpo
    assert f"Faltou: {baixa.link_falta(veio)}" in corpo
    assert "Cancelou" not in corpo


def test_empresa_com_erro_nao_impede_o_resumo_das_outras(monkeypatch, tmp_path):
    main, models, baixa, empresa_id, servico_id, enviados = _preparar_resumo(monkeypatch, tmp_path)
    usuarios = importlib.import_module("services.usuarios")
    outra_id, outro_servico = _seed_empresa(main, models, usuarios, "barbearia-b", "dono@b.com")
    db = main.SessionLocal()
    try:
        db.get(models.Empresa, outra_id).email = "contato@b.com"
        db.commit()
    finally:
        db.close()
    _criar(main, models, empresa_id, servico_id, DIA.replace(hour=10), nome="Ana")
    _criar(main, models, outra_id, outro_servico, DIA.replace(hour=10), nome="Bia", telefone="5586900000009")

    original = baixa.texto_do_resumo

    def texto_que_falha_na_primeira(empresa, atendimentos):
        if empresa.id == empresa_id:
            raise RuntimeError("dado quebrado")
        return original(empresa, atendimentos)

    monkeypatch.setattr(baixa, "texto_do_resumo", texto_que_falha_na_primeira)
    db = main.SessionLocal()
    try:
        assert asyncio.run(baixa.enviar_resumos_do_dia(db, _utc(DIA.replace(hour=19)))) == 1
    finally:
        db.close()
    assert [destinatario for destinatario, _, _ in enviados] == ["contato@b.com"]


def test_resumo_respeita_quem_desligou_e_dia_sem_atendimento(monkeypatch, tmp_path):
    main, models, baixa, empresa_id, servico_id, enviados = _preparar_resumo(monkeypatch, tmp_path)

    db = main.SessionLocal()
    try:
        # Dia sem atendimentos: não manda nada, mas não tenta de novo a cada volta do laço.
        assert asyncio.run(baixa.enviar_resumos_do_dia(db, _utc(DIA.replace(hour=19)))) == 0
        assert db.get(models.Empresa, empresa_id).resumo_diario_enviado_em == DIA.date()

        _criar(main, models, empresa_id, servico_id, DIA.replace(hour=10) + timedelta(days=1))
        db.get(models.Empresa, empresa_id).resumo_diario_email = False
        db.commit()
        assert asyncio.run(baixa.enviar_resumos_do_dia(db, _utc(DIA.replace(hour=19) + timedelta(days=1)))) == 0
    finally:
        db.close()
    assert enviados == []


def test_link_faltou_pede_confirmacao_marca_e_desfaz(monkeypatch, tmp_path):
    main, models, usuarios, agenda = carregar(monkeypatch, tmp_path)
    baixa = importlib.import_module("services.baixa")
    security = importlib.import_module("core.security")
    empresa_id, servico_id = _seed_empresa(main, models, usuarios, "barbearia-a", "dono@a.com")
    inicio = agenda._agora().replace(second=0, microsecond=0) - timedelta(hours=1)
    agendamento_id = _criar(main, models, empresa_id, servico_id, inicio, nome="Ana")
    antigo_id = _criar(
        main, models, empresa_id, servico_id, inicio - timedelta(days=8), nome="Velho", telefone="5586900000002"
    )
    caminho = baixa.link_falta(agendamento_id).removeprefix("https://teste.exemplo.com")

    with TestClient(main.app, base_url="https://testserver") as client:
        pagina = client.get(caminho)
        assert pagina.status_code == 200 and "Marcar que Ana faltou" in pagina.text
        assert _status(main, models, agendamento_id)[0] == "agendado"  # abrir o link não grava nada

        marcado = client.post(caminho, follow_redirects=True)
        assert "Ana ficou marcado como falta" in marcado.text and "Desfazer a falta" in marcado.text
        assert _status(main, models, agendamento_id)[0] == "faltou"

        desfeito = client.post(caminho, data={"acao": "desfazer"}, follow_redirects=True)
        assert "Falta desfeita" in desfeito.text
        assert _status(main, models, agendamento_id) == ("concluido", False)

        # O link do cliente não serve para marcar falta, e link adulterado não abre nada.
        token_cliente = security.token_gestao_agendamento(agendamento_id, "0123456789abcdef0123456789abcdef")
        assert client.get(f"/falta/{token_cliente}").status_code == 404
        assert client.get(f"/falta/{agendamento_id}-adulterado").status_code == 404

        # Mais de 7 dias depois, o link não muda mais a situação.
        antigo = baixa.link_falta(antigo_id).removeprefix("https://teste.exemplo.com")
        assert "não serve mais" in client.get(antigo).text
        client.post(antigo)
    assert _status(main, models, antigo_id)[0] == "agendado"


def test_cliente_confirma_presenca_e_lembrete_traz_as_respostas(monkeypatch, tmp_path):
    main, models, usuarios, agenda = carregar(monkeypatch, tmp_path)
    lembretes = importlib.import_module("services.lembretes")
    notificacoes = importlib.import_module("services.notificacoes")
    empresa_id, servico_id = _seed_empresa(main, models, usuarios, "barbearia-a", "dono@a.com")
    agendamento_id = _criar(main, models, empresa_id, servico_id, _amanha(agenda, 10), email="ana@exemplo.com")
    gestao = notificacoes.link_gestao(agendamento_id)
    caminho = gestao.removeprefix("https://teste.exemplo.com")

    corpos = []

    async def falso_enviar(destinatario, assunto, corpo):
        corpos.append(corpo)

    monkeypatch.setattr(lembretes, "enviar_email", falso_enviar)
    db = main.SessionLocal()
    try:
        assert asyncio.run(lembretes._enviar_lembrete_email(db, db.get(models.Agendamento, agendamento_id)))
    finally:
        db.close()
    assert f"Confirmo: {gestao}?resposta=confirmo" in corpos[0]
    assert f"Não vou conseguir ir: {gestao}?resposta=nao-vou" in corpos[0]

    with TestClient(main.app, base_url="https://testserver") as client:
        pagina = client.get(f"{caminho}?resposta=confirmo")
        assert "Vai comparecer?" in pagina.text and "Confirmo presença" in pagina.text

        nao_vou = client.get(f"{caminho}?resposta=nao-vou")
        assert 'id="titulo-cancelar"' in nao_vou.text and "Vou comparecer, voltar" in nao_vou.text
        assert nao_vou.text.count("Sim, cancelar") == 1 and "Vai comparecer?" not in nao_vou.text

        confirmado = client.post(f"{caminho}/confirmar", follow_redirects=True)
        assert "Presença confirmada" in confirmado.text and "Vai comparecer?" not in confirmado.text
        assert "<title>Presença confirmada - " in confirmado.text
    assert _status(main, models, agendamento_id)[0] == "confirmado"


def test_dono_liga_e_desliga_o_resumo(monkeypatch, tmp_path):
    main, models, usuarios, agenda = carregar(monkeypatch, tmp_path)
    empresa_id, _ = _seed_empresa(main, models, usuarios, "barbearia-a", "dono@a.com")

    with TestClient(main.app, base_url="https://testserver") as client:
        _login(client, "dono@a.com")
        tela = client.get("/admin/configurar/lembretes")
        assert 'id="resumo-diario"' in tela.text and "checked" in tela.text.split('id="resumo-diario"')[1].split(">")[0]
        assert "cadastre o e-mail do negócio" in tela.text

        client.post("/admin/configurar/lembretes", data={}, follow_redirects=False)
        db = main.SessionLocal()
        try:
            assert db.get(models.Empresa, empresa_id).resumo_diario_email is False
        finally:
            db.close()

        client.post("/admin/configurar/lembretes", data={"resumo_diario_email": "on"}, follow_redirects=False)
        db = main.SessionLocal()
        try:
            assert db.get(models.Empresa, empresa_id).resumo_diario_email is True
        finally:
            db.close()
