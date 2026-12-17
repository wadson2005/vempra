"""Assinatura do Vempra: teste grátis, situação, pagamentos lançados pelo superadmin e telas."""

import importlib
from datetime import date, timedelta
from types import SimpleNamespace
from urllib.parse import unquote

import pytest
from fastapi.testclient import TestClient

from conftest import ADMIN_PASSWORD
from test_agenda_painel import _login, _seed_empresa, carregar


def _empresa(teste_ate=None, paga_ate=None):
    return SimpleNamespace(teste_ate=teste_ate, assinatura_paga_ate=paga_ate)


def _servico(monkeypatch, tmp_path):
    carregar(monkeypatch, tmp_path)
    return importlib.import_module("services.assinatura")


def test_situacao_teste_ativa_e_vencida(monkeypatch, tmp_path):
    assinatura = _servico(monkeypatch, tmp_path)
    hoje = date(2027, 1, 10)

    teste = assinatura.situacao_assinatura(_empresa(teste_ate=date(2027, 1, 16)), hoje)
    assert (teste.codigo, teste.dias_restantes, teste.avisar) == ("teste", 7, True)
    assert assinatura.situacao_assinatura(_empresa(teste_ate=date(2027, 1, 17)), hoje).avisar is False

    ultimo_dia = assinatura.situacao_assinatura(_empresa(teste_ate=hoje), hoje)
    assert (ultimo_dia.codigo, ultimo_dia.dias_restantes) == ("teste", 1)

    ativa = assinatura.situacao_assinatura(_empresa(teste_ate=date(2027, 1, 1), paga_ate=date(2027, 2, 1)), hoje)
    assert (ativa.codigo, ativa.ate, ativa.avisar) == ("ativa", date(2027, 2, 1), False)

    vencida = assinatura.situacao_assinatura(_empresa(teste_ate=date(2026, 12, 1), paga_ate=date(2027, 1, 9)), hoje)
    assert (vencida.codigo, vencida.ate, vencida.dias_restantes, vencida.avisar) == (
        "vencida",
        date(2027, 1, 9),
        0,
        True,
    )


def test_somar_meses_e_periodo_comeca_depois_do_que_ja_esta_coberto(monkeypatch, tmp_path):
    assinatura = _servico(monkeypatch, tmp_path)
    assert assinatura.somar_meses(date(2027, 1, 31), 1) == date(2027, 2, 28)
    assert assinatura.somar_meses(date(2027, 11, 15), 3) == date(2028, 2, 15)

    hoje = date(2027, 1, 10)
    # Ainda no teste: o pago começa no dia seguinte ao fim do teste.
    assert assinatura.periodo_do_proximo_pagamento(_empresa(teste_ate=date(2027, 1, 20)), 1, hoje) == (
        date(2027, 1, 21),
        date(2027, 2, 20),
    )
    # Vencida: começa hoje.
    assert assinatura.periodo_do_proximo_pagamento(_empresa(teste_ate=date(2027, 1, 1)), 2, hoje) == (
        hoje,
        date(2027, 3, 9),
    )
    # Renovando antes do fim: emenda no período pago.
    assert assinatura.periodo_do_proximo_pagamento(_empresa(paga_ate=date(2027, 1, 31)), 1, hoje) == (
        date(2027, 2, 1),
        date(2027, 2, 28),
    )


def test_registrar_pagamento_estende_e_ignora_aviso_repetido(monkeypatch, tmp_path):
    main, models, usuarios, _ = carregar(monkeypatch, tmp_path)
    assinatura = importlib.import_module("services.assinatura")
    empresa_id, _ = _seed_empresa(main, models, usuarios, "barbearia-a", "dono@a.com")
    hoje = date(2027, 1, 10)

    db = main.SessionLocal()
    try:
        empresa = db.get(models.Empresa, empresa_id)
        empresa.teste_ate = date(2027, 1, 5)
        primeiro = assinatura.registrar_pagamento(
            db, empresa, 1990, "mercadopago", referencia_externa="mp-1", hoje=hoje
        )
        assert (primeiro.periodo_inicio, primeiro.periodo_fim) == (hoje, date(2027, 2, 9))
        repetido = assinatura.registrar_pagamento(
            db, empresa, 1990, "mercadopago", referencia_externa="mp-1", hoje=hoje
        )
        assert repetido.id == primeiro.id
        assert empresa.assinatura_paga_ate == date(2027, 2, 9)
        assert len(assinatura.listar_pagamentos(db, empresa_id)) == 1

        outra_id, _ = _seed_empresa(main, models, usuarios, "barbearia-b", "dono@b.com")
        with pytest.raises(ValueError):
            assinatura.registrar_pagamento(db, db.get(models.Empresa, outra_id), 1990, "mercadopago", referencia_externa="mp-1")

        for argumentos in ({"meio": "boleto"}, {"meses": 0}, {"meses": 13}, {"valor_centavos": 0}):
            dados = {"valor_centavos": 1990, "meio": "manual", "meses": 1} | argumentos
            with pytest.raises(ValueError):
                assinatura.registrar_pagamento(db, empresa, **dados)
    finally:
        db.close()


def test_empresa_nova_ganha_teste_gratis_de_14_dias(monkeypatch, tmp_path):
    main, models, usuarios, _ = carregar(monkeypatch, tmp_path)
    assinatura = importlib.import_module("services.assinatura")
    empresa_id, _ = _seed_empresa(main, models, usuarios, "barbearia-a", "dono@a.com")
    db = main.SessionLocal()
    try:
        empresa = db.get(models.Empresa, empresa_id)
        situacao = assinatura.situacao_assinatura(empresa)
        assert (situacao.codigo, situacao.dias_restantes) == ("teste", models.DIAS_TESTE_GRATIS)
        assert empresa.assinatura_paga_ate is None
    finally:
        db.close()


def test_dono_ve_assinatura_e_aviso_mas_nao_registra_pagamento(monkeypatch, tmp_path):
    main, models, usuarios, _ = carregar(monkeypatch, tmp_path)
    empresa_id, _ = _seed_empresa(main, models, usuarios, "barbearia-a", "dono@a.com")
    db = main.SessionLocal()
    try:
        db.get(models.Empresa, empresa_id).teste_ate = models.agora_utc().date() + timedelta(days=2)
        db.commit()
    finally:
        db.close()

    with TestClient(main.app, base_url="https://testserver") as client:
        _login(client, "dono@a.com")
        dashboard = client.get("/admin/dashboard")
        assert "Teste grátis acabando" in dashboard.text

        pagina = client.get("/admin/assinatura")
        assert pagina.status_code == 200
        assert "R$ 19,90 <span" in pagina.text and "por mês" in pagina.text and "Teste grátis" in pagina.text
        assert "Registrar pagamento recebido" not in pagina.text

        proibido = client.post(
            "/admin/assinatura/pagamentos",
            data={"empresa_id": str(empresa_id), "meses": "1", "valor": "19,90"},
            follow_redirects=False,
        )
        assert proibido.status_code in (303, 403)
        assert "Registrar" not in proibido.headers.get("location", "")

    db = main.SessionLocal()
    try:
        assert db.query(models.PagamentoAssinatura).count() == 0
    finally:
        db.close()


def test_operador_nao_ve_aviso_de_assinatura(monkeypatch, tmp_path):
    main, models, usuarios, _ = carregar(monkeypatch, tmp_path)
    empresa_id, _ = _seed_empresa(main, models, usuarios, "barbearia-a", "op@a.com", papel="operador")
    db = main.SessionLocal()
    try:
        db.get(models.Empresa, empresa_id).teste_ate = models.agora_utc().date() - timedelta(days=1)
        db.commit()
    finally:
        db.close()

    with TestClient(main.app, base_url="https://testserver") as client:
        _login(client, "op@a.com")
        assert "Assinatura vencida" not in client.get("/admin/dashboard").text


def test_superadmin_registra_pagamento_e_ve_situacao_na_lista(monkeypatch, tmp_path):
    main, models, usuarios, _ = carregar(monkeypatch, tmp_path)
    empresa_id, _ = _seed_empresa(main, models, usuarios, "barbearia-a", "dono@a.com")
    db = main.SessionLocal()
    try:
        db.get(models.Empresa, empresa_id).teste_ate = models.agora_utc().date() - timedelta(days=3)
        db.commit()
    finally:
        db.close()

    with TestClient(main.app, base_url="https://testserver") as client:
        entrou = client.post(
            "/admin/login", data={"username": "admin", "password": ADMIN_PASSWORD}, follow_redirects=False
        )
        assert entrou.status_code == 303

        assert "Vencida" in client.get("/admin/empresas").text

        invalido = client.post(
            "/admin/assinatura/pagamentos",
            data={"empresa_id": str(empresa_id), "meses": "0", "valor": "19,90"},
            follow_redirects=False,
        )
        assert "Informe de 1 a 12 meses." in unquote(invalido.headers["location"])

        for valor in ("nan", "inf", "99999999"):
            recusado = client.post(
                "/admin/assinatura/pagamentos",
                data={"empresa_id": str(empresa_id), "meses": "1", "valor": valor},
                follow_redirects=False,
            )
            assert "Informe o valor recebido" in unquote(recusado.headers["location"])

        dados = {"empresa_id": str(empresa_id), "meses": "1", "valor": "19,90", "observacao": "Pix", "chave": "abc123"}
        resposta = client.post("/admin/assinatura/pagamentos", data=dados, follow_redirects=False)
        assert "Pagamento registrado. Assinatura paga até" in unquote(resposta.headers["location"])
        # Duplo clique: o mesmo formulário enviado de novo não credita outro mês.
        client.post("/admin/assinatura/pagamentos", data=dados, follow_redirects=False)

        pagina = client.get(f"/admin/assinatura?empresa_id={empresa_id}")
        assert "R$ 19,90" in pagina.text and "Registrado pela equipe Vempra" in pagina.text and "Pix" in pagina.text
        assert ">Ativa<" in client.get("/admin/empresas").text

    db = main.SessionLocal()
    try:
        pagamento = db.query(models.PagamentoAssinatura).one()
        assert (pagamento.valor_centavos, pagamento.meio) == (1990, "manual")
    finally:
        db.close()


def test_link_de_contato_so_aceita_esquemas_seguros(monkeypatch, tmp_path):
    main, models, usuarios, _ = carregar(monkeypatch, tmp_path)
    with TestClient(main.app, base_url="https://testserver") as client:
        client.post("/admin/login", data={"username": "admin", "password": ADMIN_PASSWORD}, follow_redirects=False)
        base = {"lembrete_antecedencia_horas": "24", "lembrete_intervalo_minutos": "15"}

        client.post("/admin/configuracoes", data=base | {"assinatura_link_contato": "https://wa.me/5586911111111"})
        recusado = client.post(
            "/admin/configuracoes", data=base | {"assinatura_link_contato": "javascript:alert(1)"}, follow_redirects=False
        )
        assert "precisa começar com https://" in unquote(recusado.headers["location"])
        pagina = client.get("/admin/configuracoes").text
        assert 'value="javascript' not in pagina and 'value="https://wa.me/5586911111111"' in pagina

        client.post("/admin/configuracoes", data=base | {"assinatura_link_contato": "https://wa.me/5586900000000"})
        assert 'value="https://wa.me/5586900000000"' in client.get("/admin/configuracoes").text


def test_excluir_empresa_apaga_pagamentos(monkeypatch, tmp_path):
    main, models, usuarios, _ = carregar(monkeypatch, tmp_path)
    assinatura = importlib.import_module("services.assinatura")
    empresa_id, _ = _seed_empresa(main, models, usuarios, "barbearia-a", "dono@a.com")
    db = main.SessionLocal()
    try:
        assinatura.registrar_pagamento(db, db.get(models.Empresa, empresa_id), 1990, "manual")
    finally:
        db.close()

    with TestClient(main.app, base_url="https://testserver") as client:
        _login(client, "dono@a.com")
        resposta = client.post(f"/admin/empresas/{empresa_id}/excluir", follow_redirects=False)
        assert resposta.status_code == 303

    db = main.SessionLocal()
    try:
        assert db.get(models.Empresa, empresa_id) is None
        assert db.query(models.PagamentoAssinatura).count() == 0
    finally:
        db.close()
