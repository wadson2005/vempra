"""Cria (ou recria) o estabelecimento de demonstração em /agendar/demonstracao.

Serve para mostrar o produto a quem ainda não tem conta e para conferir a
página pública depois de uma implantação. Fica separado dos dados reais: slug
próprio, nenhum usuário de painel e nenhum telefone. Rodar de novo apaga só os
agendamentos e clientes da demonstração e recria serviços e equipe.

    python -m scripts.seed
"""

from core.database import SessionLocal
from core.models import Agendamento, ClienteFinal, Empresa, Profissional, Servico
from core.schema import ensure_schema

SLUG_DEMONSTRACAO = "demonstracao"

SERVICOS = [
    ("Corte de cabelo", 30, 35.0, "Tesoura ou máquina, com acabamento"),
    ("Barba", 20, 25.0, "Toalha quente e navalha"),
    ("Corte + barba", 50, 55.0, None),
]
PROFISSIONAIS = ["Ana", "Bruno"]


def criar_demonstracao() -> Empresa:
    ensure_schema()
    db = SessionLocal()
    try:
        empresa = db.query(Empresa).filter_by(slug=SLUG_DEMONSTRACAO).first()
        if empresa is None:
            empresa = Empresa(slug=SLUG_DEMONSTRACAO)
            db.add(empresa)
        empresa.nome = "Barbearia Demonstração"
        empresa.segmento = "barbearia"
        empresa.endereco = "Endereço fictício — página de demonstração do Vempra"
        empresa.descricao = "Esta é uma página de exemplo. Pode testar à vontade: nenhum horário é real."
        empresa.horario_abertura = "09:00"
        empresa.horario_fechamento = "19:00"
        empresa.horario_almoco_inicio = "12:00"
        empresa.horario_almoco_fim = "13:00"
        empresa.dias_funcionamento = "0,1,2,3,4,5"
        empresa.intervalo_entre_atendimentos_minutos = 0
        empresa.ativo = True
        db.flush()

        db.query(Agendamento).filter_by(empresa_id=empresa.id).delete()
        db.query(ClienteFinal).filter_by(empresa_id=empresa.id).delete()
        db.query(Servico).filter_by(empresa_id=empresa.id).delete()
        db.query(Profissional).filter_by(empresa_id=empresa.id).delete()
        for nome, duracao, preco, descricao in SERVICOS:
            db.add(Servico(empresa_id=empresa.id, nome=nome, duracao_minutos=duracao, preco=preco, descricao=descricao, ativo=True))
        for nome in PROFISSIONAIS:
            db.add(Profissional(empresa_id=empresa.id, nome=nome, ativo=True))
        db.commit()
        db.refresh(empresa)
        return empresa
    finally:
        db.close()


if __name__ == "__main__":
    empresa = criar_demonstracao()
    print(f"Demonstração pronta em /agendar/{empresa.slug} (empresa {empresa.id}).")
