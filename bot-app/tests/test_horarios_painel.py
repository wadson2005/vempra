"""Tela de horários do painel: dias da semana, almoço, folgas e validações."""

import importlib
from datetime import timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from conftest import ADMIN_PASSWORD, preparar_ambiente


def carregar(monkeypatch, tmp_path: Path):
    preparar_ambiente(monkeypatch, tmp_path)
    main = importlib.import_module("main")
    models = importlib.import_module("core.models")
    main.ensure_schema()
    db = main.SessionLocal()
    try:
        empresa = models.Empresa(nome="Studio", slug="studio", segmento="estetica", telefone_whatsapp="5586900000009", ativo=True)
        db.add(empresa)
        db.commit()
        return main, models, empresa.id
    finally:
        db.close()


def _login(client):
    client.post("/admin/login", data={"username": "admin", "password": ADMIN_PASSWORD})


def _form(**extra):
    dados = {
        "dias": ["0", "1", "2", "3", "4", "6"],
        "horario_abertura": "09:00",
        "horario_fechamento": "19:00",
        "horario_almoco_inicio": "12:00",
        "horario_almoco_fim": "13:00",
        "intervalo_entre_atendimentos_minutos": "10",
        "fuso_horario": "America/Sao_Paulo",
    }
    dados.update(extra)
    return dados


def test_salva_dias_almoco_e_folgas(monkeypatch, tmp_path):
    main, models, empresa_id = carregar(monkeypatch, tmp_path)
    agenda = importlib.import_module("services.agenda")
    futura = (agenda._agora() + timedelta(days=10)).date().isoformat()
    passada = (agenda._agora() - timedelta(days=10)).date().isoformat()

    with TestClient(main.app, base_url="https://testserver") as client:
        _login(client)
        url = f"/admin/configurar-bot/horarios?empresa_id={empresa_id}"
        assert "Domingo" in client.get(url).text
        resposta = client.post(url, data=_form(nova_folga=[futura, passada, ""]), follow_redirects=False)
        assert resposta.status_code == 303

    db = main.SessionLocal()
    try:
        empresa = db.get(models.Empresa, empresa_id)
        assert empresa.dias_funcionamento == "0,1,2,3,4,6"  # domingo aberto, sábado fechado
        assert (empresa.horario_almoco_inicio, empresa.horario_almoco_fim) == ("12:00", "13:00")
        assert empresa.datas_indisponiveis == futura  # data passada descartada
        assert empresa.intervalo_entre_atendimentos_minutos == 10
    finally:
        db.close()


def test_rejeita_expediente_invertido_almoco_fora_e_sem_dias(monkeypatch, tmp_path):
    main, models, empresa_id = carregar(monkeypatch, tmp_path)
    url = f"/admin/configurar-bot/horarios?empresa_id={empresa_id}"

    with TestClient(main.app, base_url="https://testserver") as client:
        _login(client)
        assert client.post(url, data=_form(horario_abertura="19:00", horario_fechamento="09:00")).status_code == 400
        assert client.post(url, data=_form(horario_almoco_inicio="20:00", horario_almoco_fim="21:00")).status_code == 400
        assert client.post(url, data=_form(horario_almoco_fim="")).status_code == 400
        assert client.post(url, data=_form(dias=[])).status_code == 400
        assert client.post(url, data=_form(intervalo_entre_atendimentos_minutos="abc"), follow_redirects=False).status_code == 303
