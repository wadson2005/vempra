"""Motor de agenda com profissionais: capacidade simultânea, escolha e distribuição."""

import importlib
from datetime import datetime, timedelta
from pathlib import Path

from conftest import preparar_ambiente


def carregar(monkeypatch, tmp_path: Path):
    preparar_ambiente(monkeypatch, tmp_path)
    main = importlib.import_module("main")
    models = importlib.import_module("core.models")
    agenda = importlib.import_module("services.agenda")
    main.ensure_schema()
    return main, models, agenda


def _seed(db, models, profissionais=(), almoco=None):
    empresa = models.Empresa(
        nome="Salão",
        slug="salao",
        segmento="salao",
        telefone_whatsapp="5586900000001",
        horario_abertura="08:00",
        horario_fechamento="18:00",
        dias_funcionamento="0,1,2,3,4,5,6",
        intervalo_entre_atendimentos_minutos=0,
        horario_almoco_inicio=almoco[0] if almoco else None,
        horario_almoco_fim=almoco[1] if almoco else None,
        ativo=True,
    )
    db.add(empresa)
    db.flush()
    servico = models.Servico(empresa_id=empresa.id, nome="Escova", duracao_minutos=60, ativo=True)
    db.add(servico)
    pros = [models.Profissional(empresa_id=empresa.id, nome=nome, ativo=True) for nome in profissionais]
    db.add_all(pros)
    db.commit()
    return empresa, servico, pros


def _amanha(agenda, hora):
    dia = (agenda._agora() + timedelta(days=1)).date()
    return datetime(dia.year, dia.month, dia.day, hora, 0)


def test_sem_profissionais_continua_agenda_unica(monkeypatch, tmp_path):
    main, models, agenda = carregar(monkeypatch, tmp_path)
    db = main.SessionLocal()
    try:
        empresa, servico, _ = _seed(db, models)
        inicio = _amanha(agenda, 10)
        primeiro, _ = agenda.agendar_servico(db, empresa, servico, "5586911111111", inicio)
        assert primeiro.profissional_id is None
        segundo, validacao = agenda.agendar_servico(db, empresa, servico, "5586922222222", inicio)
        assert segundo is None and not validacao.ok
    finally:
        db.close()


def test_profissional_escolhido_ocupado_e_outro_livre(monkeypatch, tmp_path):
    main, models, agenda = carregar(monkeypatch, tmp_path)
    db = main.SessionLocal()
    try:
        empresa, servico, (ana, bruno) = _seed(db, models, ("Ana", "Bruno"))
        inicio = _amanha(agenda, 10)
        com_ana, _ = agenda.agendar_servico(db, empresa, servico, "5586911111111", inicio, profissional_id=ana.id)
        assert com_ana.profissional_id == ana.id

        recusado, validacao = agenda.agendar_servico(db, empresa, servico, "5586922222222", inicio, profissional_id=ana.id)
        assert recusado is None and "ocupado" in validacao.mensagem

        sem_preferencia, _ = agenda.agendar_servico(db, empresa, servico, "5586922222222", inicio)
        assert sem_preferencia.profissional_id == bruno.id

        slots_ana = agenda.obter_slots_disponiveis(db, empresa, servico, inicio_busca=inicio, dias_busca=0, profissional_id=ana.id)
        assert inicio not in {s.inicio_em for s in slots_ana}
    finally:
        db.close()


def test_sem_preferencia_distribui_para_quem_tem_menos_atendimentos(monkeypatch, tmp_path):
    main, models, agenda = carregar(monkeypatch, tmp_path)
    db = main.SessionLocal()
    try:
        empresa, servico, (ana, bruno) = _seed(db, models, ("Ana", "Bruno"))
        agenda.agendar_servico(db, empresa, servico, "5586911111111", _amanha(agenda, 8), profissional_id=ana.id)
        escolhido, _ = agenda.agendar_servico(db, empresa, servico, "5586922222222", _amanha(agenda, 14))
        assert escolhido.profissional_id == bruno.id
    finally:
        db.close()


def test_agendamento_antigo_sem_profissional_ocupa_capacidade(monkeypatch, tmp_path):
    main, models, agenda = carregar(monkeypatch, tmp_path)
    db = main.SessionLocal()
    try:
        empresa, servico, (ana,) = _seed(db, models, ("Ana",))
        inicio = _amanha(agenda, 10)
        cliente = models.ClienteFinal(empresa_id=empresa.id, telefone="5586933333333")
        db.add(cliente)
        db.flush()
        db.add(
            models.Agendamento(
                empresa_id=empresa.id,
                cliente_final_id=cliente.id,
                servico_id=servico.id,
                data_hora=inicio,
                fim_em=inicio + timedelta(minutes=60),
                duracao_minutos=60,
                status="agendado",
            )
        )
        db.commit()
        validacao = agenda.validar_agendamento(db, empresa, servico, inicio)
        assert not validacao.ok
    finally:
        db.close()


def test_horario_digitado_no_almoco_e_recusado(monkeypatch, tmp_path):
    main, models, agenda = carregar(monkeypatch, tmp_path)
    db = main.SessionLocal()
    try:
        empresa, servico, _ = _seed(db, models, almoco=("12:00", "13:00"))
        validacao = agenda.validar_agendamento(db, empresa, servico, _amanha(agenda, 12))
        assert not validacao.ok and "almoço" in validacao.mensagem
    finally:
        db.close()


def test_reagendar_mantem_profissional(monkeypatch, tmp_path):
    main, models, agenda = carregar(monkeypatch, tmp_path)
    db = main.SessionLocal()
    try:
        empresa, servico, (ana, bruno) = _seed(db, models, ("Ana", "Bruno"))
        agendamento, _ = agenda.agendar_servico(db, empresa, servico, "5586911111111", _amanha(agenda, 10), profissional_id=bruno.id)
        movido, validacao = agenda.reagendar_agendamento(db, empresa, agendamento, _amanha(agenda, 15))
        assert validacao.ok and movido.profissional_id == bruno.id
    finally:
        db.close()


def test_servico_de_outra_empresa_e_recusado(monkeypatch, tmp_path):
    main, models, agenda = carregar(monkeypatch, tmp_path)
    db = main.SessionLocal()
    try:
        empresa, servico, _ = _seed(db, models)
        outra = models.Empresa(nome="Outra", slug="outra", segmento="x", telefone_whatsapp="5586900000002", ativo=True)
        db.add(outra)
        db.commit()
        validacao = agenda.validar_agendamento(db, outra, servico, _amanha(agenda, 10))
        assert not validacao.ok
    finally:
        db.close()
