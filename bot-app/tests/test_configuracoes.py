import importlib
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import ADMIN_PASSWORD, preparar_ambiente

ENV_OVERRIDES = {"EMAIL_FROM_ENDERECO": "env@exemplo.com", "EMAIL_FROM_NOME": "Nome do env"}


def carregar_app(monkeypatch, tmp_path: Path):
    preparar_ambiente(monkeypatch, tmp_path, ENV_OVERRIDES)
    main = importlib.import_module("main")
    models = importlib.import_module("core.models")
    configuracoes = importlib.import_module("services.configuracoes")
    lembretes = importlib.import_module("services.lembretes")
    main.ensure_schema()
    return main, models, configuracoes, lembretes


def _seed_empresa(main, models, slug: str, nome: str):
    db = main.SessionLocal()
    try:
        empresa = models.Empresa(
            nome=nome,
            slug=slug,
            segmento="clinica",
            telefone_whatsapp=f"5511999{sum(ord(c) for c in slug) % 1000000:06d}",
            horario_abertura="08:00",
            horario_fechamento="18:00",
            intervalo_entre_atendimentos_minutos=15,
            ativo=True,
            lembrete_canal_email=True,
        )
        db.add(empresa)
        db.commit()
        db.refresh(empresa)
        return empresa
    finally:
        db.close()


def _seed_servico(main, models, empresa, nome: str):
    db = main.SessionLocal()
    try:
        servico = models.Servico(empresa_id=empresa.id, nome=nome, duracao_minutos=30, ativo=True)
        db.add(servico)
        db.commit()
        db.refresh(servico)
        return servico
    finally:
        db.close()


def _seed_cliente(main, models, empresa, telefone: str, nome: str):
    db = main.SessionLocal()
    try:
        cliente = models.ClienteFinal(empresa_id=empresa.id, telefone=telefone, nome=nome)
        db.add(cliente)
        db.commit()
        db.refresh(cliente)
        return cliente
    finally:
        db.close()


def _seed_agendamento(main, models, empresa, cliente, servico, data_hora):
    db = main.SessionLocal()
    try:
        agendamento = models.Agendamento(
            empresa_id=empresa.id,
            cliente_final_id=cliente.id,
            servico_id=servico.id,
            data_hora=data_hora,
            duracao_minutos=servico.duracao_minutos,
            status="agendado",
        )
        db.add(agendamento)
        db.commit()
        db.refresh(agendamento)
        return agendamento
    finally:
        db.close()


# --- obter_configuracao / atualizar_configuracao -----------------------------------


def test_obter_configuracao_cria_linha_espelhando_o_env(monkeypatch, tmp_path):
    main, models, configuracoes, *_ = carregar_app(monkeypatch, tmp_path)

    db = main.SessionLocal()
    try:
        config = configuracoes.obter_configuracao(db)
    finally:
        db.close()

    assert config.email_from_endereco == "env@exemplo.com"
    assert config.email_from_nome == "Nome do env"

    db = main.SessionLocal()
    try:
        total = db.query(models.ConfiguracaoSistema).count()
    finally:
        db.close()
    assert total == 1


def test_obter_configuracao_e_idempotente(monkeypatch, tmp_path):
    main, models, configuracoes, *_ = carregar_app(monkeypatch, tmp_path)

    db = main.SessionLocal()
    try:
        primeira = configuracoes.obter_configuracao(db)
        segunda = configuracoes.obter_configuracao(db)
    finally:
        db.close()

    assert primeira.id == segunda.id


def test_obter_configuracao_preenche_campos_vazios_com_env_posterior(monkeypatch, tmp_path):
    main, models, configuracoes, *_ = carregar_app(monkeypatch, tmp_path)

    db = main.SessionLocal()
    try:
        configuracoes.atualizar_configuracao(db, resend_api_key=None, email_from_nome="Do painel")
    finally:
        db.close()

    # Chave adicionada ao .env depois de a linha de configuração já existir.
    monkeypatch.setattr(configuracoes.settings, "resend_api_key", "re_nova")
    monkeypatch.setattr(configuracoes.settings, "email_from_nome", "Outro do env")

    db = main.SessionLocal()
    try:
        config = configuracoes.obter_configuracao(db)
        assert config.resend_api_key == "re_nova"
        # Campos que não são a chave nunca são sobrescritos pelo .env.
        assert config.email_from_nome == "Do painel"
    finally:
        db.close()

    assert configuracoes.obter_configuracao_isolada().resend_api_key == "re_nova"


def test_atualizar_configuracao_persiste_mudancas(monkeypatch, tmp_path):
    main, models, configuracoes, *_ = carregar_app(monkeypatch, tmp_path)

    db = main.SessionLocal()
    try:
        configuracoes.atualizar_configuracao(db, email_from_nome="Novo nome", lembrete_antecedencia_horas=6)
    finally:
        db.close()

    db = main.SessionLocal()
    try:
        config = configuracoes.obter_configuracao(db)
        assert config.email_from_nome == "Novo nome"
        assert config.lembrete_antecedencia_horas == 6
    finally:
        db.close()


def test_atualizar_configuracao_rejeita_campo_desconhecido(monkeypatch, tmp_path):
    main, models, configuracoes, *_ = carregar_app(monkeypatch, tmp_path)

    db = main.SessionLocal()
    try:
        with pytest.raises(ValueError):
            configuracoes.atualizar_configuracao(db, database_url="tentativa-de-escapar-do-escopo")
    finally:
        db.close()


def test_obter_configuracao_isolada_reflete_atualizacoes(monkeypatch, tmp_path):
    main, models, configuracoes, *_ = carregar_app(monkeypatch, tmp_path)

    db = main.SessionLocal()
    try:
        configuracoes.atualizar_configuracao(db, email_from_endereco="isolado@exemplo.com")
    finally:
        db.close()

    snapshot = configuracoes.obter_configuracao_isolada()
    assert snapshot.email_from_endereco == "isolado@exemplo.com"


def test_obter_configuracao_isolada_cai_para_env_se_banco_falhar(monkeypatch, tmp_path):
    main, models, configuracoes, *_ = carregar_app(monkeypatch, tmp_path)

    def _levanta_erro():
        raise ConnectionError("banco indisponível")

    monkeypatch.setattr(configuracoes, "SessionLocal", _levanta_erro)

    snapshot = configuracoes.obter_configuracao_isolada()
    assert snapshot.email_from_endereco == "env@exemplo.com"


def test_painel_salva_configuracoes_e_limpa_campo_vazio(monkeypatch, tmp_path):
    main, models, configuracoes, *_ = carregar_app(monkeypatch, tmp_path)

    with TestClient(main.app, base_url="https://testserver") as client:
        login = client.post(
            "/admin/login",
            data={"username": "admin", "password": ADMIN_PASSWORD},
            follow_redirects=False,
        )
        assert login.status_code == 303

        resposta = client.post(
            "/admin/configuracoes",
            data={"email_from_nome": "", "lembrete_antecedencia_horas": "12"},
            follow_redirects=False,
        )

    assert resposta.status_code == 303
    db = main.SessionLocal()
    try:
        config = configuracoes.obter_configuracao(db)
        assert config.email_from_nome is None
        assert config.lembrete_antecedencia_horas == 12
    finally:
        db.close()


# --- lembretes.py: respeita antecedência vinda da configuração ---------------------


def test_lembretes_respeitam_antecedencia_configurada(monkeypatch, tmp_path):
    main, models, configuracoes, lembretes = carregar_app(monkeypatch, tmp_path)
    empresa = _seed_empresa(main, models, "clinica-a", "Clínica A")
    servico = _seed_servico(main, models, empresa, "Corte")
    cliente = _seed_cliente(main, models, empresa, "5511900000001", "Ana")
    agora = datetime.utcnow()
    _seed_agendamento(main, models, empresa, cliente, servico, agora + timedelta(hours=10))

    db = main.SessionLocal()
    try:
        configuracoes.atualizar_configuracao(db, lembrete_antecedencia_horas=2)
        # com 2h de antecedência, um agendamento daqui 10h não deveria ser elegível ainda
        pendentes_curto = lembretes.buscar_agendamentos_para_lembrete(db, agora=agora)
        assert pendentes_curto == []

        configuracoes.atualizar_configuracao(db, lembrete_antecedencia_horas=24)
        pendentes_longo = lembretes.buscar_agendamentos_para_lembrete(db, agora=agora)
        assert len(pendentes_longo) == 1
    finally:
        db.close()

