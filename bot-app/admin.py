import hmac
import logging
import re
from datetime import date, datetime, time, timedelta
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload
from starlette.middleware.sessions import SessionMiddleware
from starlette.templating import Jinja2Templates

from core.config import settings
from core.database import get_db
from core.models import (
    ORIGENS_AGENDAMENTO,
    Agendamento,
    ClienteFinal,
    ConversaIniciada,
    Empresa,
    EmpresaConhecimento,
    Profissional,
    Servico,
    SolicitacaoAtendimento,
    UsuarioPainel,
)
from core.rate_limit import excedeu_limite, ip_do_cliente
from core.redis_client import redis_cliente
from core.tempo import FUSOS_DISPONIVEIS, agora_local, agora_utc
from integrations.email_client import EmailError, email_configurado, enviar_email
from integrations.evolution_client import (
    EvolutionAPIConexaoError,
    EvolutionAPIError,
    criar_instancia,
    estado_conexao,
    excluir_instancia,
    gerar_qrcode,
    instancia_existe,
    qrcode_para_json,
)
from services.atendimento_humano import STATUS_EM_ATENDIMENTO, STATUS_FINALIZADO, STATUS_PENDENTE, atualizar_status_solicitacao_atendimento
from services.conhecimento import atualizar_conhecimento, criar_conhecimento, excluir_conhecimento, listar_conhecimento
from services.configuracoes import atualizar_configuracao, obter_configuracao
from services.metricas import calcular_metricas, gerar_insights, listar_clientes_inativos
from services.agenda import (
    agendar_servico,
    datas_indisponiveis,
    dias_funcionamento,
    dias_indisponiveis,
    obter_slots_disponiveis,
    profissionais_ativos,
    reagendar_agendamento,
    validar_agendamento,
)
from publico import preco_formatado
from services.notificacoes import link_agenda
from services.texto_utils import gerar_slug, normalizar_telefone, telefone_valido
from services.usuarios import (
    PAPEL_ADMIN,
    PAPEL_OPERADOR,
    atualizar_usuario,
    autenticar_usuario,
    criar_usuario,
    listar_usuarios,
    redefinir_senha,
    solicitar_redefinicao_senha,
    vincular_empresa,
)

logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))
templates.env.globals["preco_formatado"] = preco_formatado
admin_app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
SLUG_REGEX = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
admin_app.add_middleware(SessionMiddleware, secret_key=settings.session_secret_key, same_site="lax", https_only=True)


class AdminAuthRequired(Exception):
    """Levantada por `require_autenticado` quando a sessão não está autenticada."""


class EmpresaNaoVinculada(Exception):
    """Levantada por `require_admin` quando o usuário está autenticado mas ainda não tem empresa."""


@admin_app.exception_handler(AdminAuthRequired)
async def _admin_auth_required_handler(request: Request, exc: AdminAuthRequired):
    return RedirectResponse(url="/admin/login", status_code=303)


@admin_app.exception_handler(EmpresaNaoVinculada)
async def _empresa_nao_vinculada_handler(request: Request, exc: EmpresaNaoVinculada):
    return RedirectResponse(url="/admin/dashboard", status_code=303)


def require_autenticado(request: Request, db: Session = Depends(get_db)) -> None:
    """Exige sessão autenticada e revalida o usuário a cada requisição.

    Um usuário desativado perde o acesso na hora (não só no próximo login), e
    mudanças de papel ou de empresa valem imediatamente.
    """
    if not request.session.get("admin_authenticated"):
        raise AdminAuthRequired()
    if request.session.get("is_superadmin"):
        return
    usuario = db.query(UsuarioPainel).filter_by(id=request.session.get("usuario_id")).first()
    if not usuario or not usuario.ativo:
        request.session.clear()
        raise AdminAuthRequired()
    request.session["usuario_empresa_id"] = usuario.empresa_id
    request.session["usuario_papel"] = usuario.papel


def require_admin(request: Request, _: None = Depends(require_autenticado)) -> None:
    """Exige sessão autenticada E vinculada a uma empresa (superadmin sempre passa)."""
    if not request.session.get("is_superadmin") and not request.session.get("usuario_empresa_id"):
        raise EmpresaNaoVinculada()


def require_superadmin(request: Request, _: None = Depends(require_admin)) -> None:
    """Restringe a rotas de operação da plataforma (todas as empresas, config global)."""
    if not request.session.get("is_superadmin"):
        raise HTTPException(status_code=403, detail="acesso_restrito_ao_superadmin")


def require_papel_admin(request: Request, _: None = Depends(require_admin)) -> None:
    """Bloqueia o papel 'operador'; superadmin e papel 'admin' passam."""
    if request.session.get("is_superadmin"):
        return
    if request.session.get("usuario_papel") != PAPEL_ADMIN:
        raise HTTPException(status_code=403, detail="acao_restrita_ao_papel_admin")


def page_context(request: Request, **kwargs):
    contexto = {
        "request": request,
        "admin_username": request.session.get("admin_username"),
        "is_superadmin": bool(request.session.get("is_superadmin")),
        "usuario_papel": request.session.get("usuario_papel"),
        "message": request.query_params.get("message"),
        "error": request.query_params.get("error"),
        "public_base_url": settings.public_base_url,
        "whatsapp_habilitado": settings.whatsapp_habilitado,
    }
    contexto.update(kwargs)
    return contexto


def parse_bool(value):
    return str(value).lower() in {"1", "true", "yes", "on"}


def parse_optional_float(value):
    texto = (value or "").strip().replace("R$", "").strip()
    if not texto:
        return None
    try:
        return float(texto.replace(".", "").replace(",", ".") if "," in texto else texto)
    except ValueError:
        return None


def parse_optional_int(value):
    """Inteiro do formulário; vazio ou inválido vira None (nunca um erro 500)."""
    texto = (value or "").strip()
    try:
        return int(texto) if texto else None
    except ValueError:
        return None


def parse_int(value, padrao: int) -> int:
    valor = parse_optional_int(value)
    return padrao if valor is None else valor


def parse_optional_time(value):
    texto = (value or "").strip()
    if not texto:
        return None
    return texto


def parse_optional_str(value):
    texto = (value or "").strip()
    return texto or None


def _normalizar_telefone(telefone: str | None) -> str:
    return normalizar_telefone(telefone)


def _sessao_empresa_id(request: Request) -> int | None:
    """Empresa à qual a sessão está restrita, ou None para superadmin (acesso a todas)."""
    return request.session.get("usuario_empresa_id")


def _query_empresa_id(request: Request):
    """Empresa efetiva da requisição: forçada pela sessão quando escopada, senão o filtro da query string."""
    escopo = _sessao_empresa_id(request)
    if escopo is not None:
        return escopo
    return parse_optional_int(request.query_params.get("empresa_id"))


def _empresa_id_do_formulario(request: Request, form) -> int:
    """Como `_query_empresa_id`, mas para o valor submetido em formulários de criação/edição."""
    escopo = _sessao_empresa_id(request)
    if escopo is not None:
        return escopo
    empresa_id = parse_optional_int(form.get("empresa_id"))
    if empresa_id is None:
        raise HTTPException(status_code=400, detail="empresa_obrigatoria")
    return empresa_id


def _empresas_visiveis(db, request: Request):
    """Lista de empresas para seletores/dropdowns: só a própria quando a sessão é escopada."""
    escopo = _sessao_empresa_id(request)
    if escopo is not None:
        empresa = db.query(Empresa).filter_by(id=escopo).first()
        return [empresa] if empresa else []
    return db.query(Empresa).order_by(Empresa.nome.asc()).all()


def _base_empresa_contexto(db, request: Request, empresa_id: int | None):
    escopo = _sessao_empresa_id(request)
    if escopo is not None:
        empresa = db.query(Empresa).filter_by(id=escopo).first()
        return ([empresa] if empresa else []), empresa

    empresas = db.query(Empresa).order_by(Empresa.nome.asc()).all()
    empresa = db.query(Empresa).filter_by(id=empresa_id).first() if empresa_id else None
    if empresa is None and len(empresas) == 1:
        empresa = empresas[0]
    return empresas, empresa


def _assert_acesso_empresa(request: Request, empresa_id_recurso: int | None) -> None:
    """Levanta 404 se o recurso pertence a outra empresa que não a da sessão escopada."""
    escopo = _sessao_empresa_id(request)
    if escopo is not None and empresa_id_recurso != escopo:
        raise HTTPException(status_code=404, detail="recurso_nao_encontrado")


def _empresa_query_ids(empresa_id: int | None):
    if empresa_id is None:
        return None
    return int(empresa_id)


def _status_agendamento_rotulo(status: str) -> str:
    mapa = {
        "agendado": "Agendado",
        "confirmado": "Confirmado",
        "concluido": "Concluído",
        "cancelado": "Cancelado",
        "pendente": "Agendado",
        "realizado": "Concluído",
    }
    return mapa.get(status, status.title() if status else "-")


def _agendamento_status_permitido(status: str) -> bool:
    return status in {"agendado", "confirmado", "concluido", "cancelado"}


def form_namespace(form, **overrides):
    dados = {
        "nome": (form.get("nome") or "").strip(),
        "slug": (form.get("slug") or "").strip(),
        "segmento": (form.get("segmento") or "").strip(),
        "telefone_whatsapp": (form.get("telefone_whatsapp") or "").strip(),
        "email": (form.get("email") or "").strip().lower(),
        "endereco": (form.get("endereco") or "").strip(),
        "descricao": (form.get("descricao") or "").strip(),
        "logo_url": (form.get("logo_url") or "").strip(),
        "horario_abertura": (form.get("horario_abertura") or "08:00").strip(),
        "horario_fechamento": (form.get("horario_fechamento") or "18:00").strip(),
        "horario_almoco_inicio": (form.get("horario_almoco_inicio") or "").strip(),
        "horario_almoco_fim": (form.get("horario_almoco_fim") or "").strip(),
        "dias_funcionamento": (form.get("dias_funcionamento") or "0,1,2,3,4,5").strip(),
        "intervalo_entre_atendimentos_minutos": parse_int(form.get("intervalo_entre_atendimentos_minutos"), 15),
        "dias_indisponiveis": (form.get("dias_indisponiveis") or "").strip(),
        "datas_indisponiveis": (form.get("datas_indisponiveis") or "").strip(),
        "atendimento_automatico_ativo": parse_bool(form.get("atendimento_automatico_ativo")),
        "permitir_atendimento_humano": parse_bool(form.get("permitir_atendimento_humano")),
        "horario_resposta_inicio": (form.get("horario_resposta_inicio") or "08:00").strip(),
        "horario_resposta_fim": (form.get("horario_resposta_fim") or "18:00").strip(),
        "mensagem_fora_horario": (form.get("mensagem_fora_horario") or "").strip(),
        "tempo_max_conversa_minutos": parse_optional_int(form.get("tempo_max_conversa_minutos")) or 120,
        "tempo_expiracao_contexto_minutos": parse_optional_int(form.get("tempo_expiracao_contexto_minutos")) or 30,
        "mensagem_boas_vindas": (form.get("mensagem_boas_vindas") or "").strip(),
        "mensagem_encerramento": (form.get("mensagem_encerramento") or "").strip(),
        "mensagem_atendimento_humano": (form.get("mensagem_atendimento_humano") or "").strip(),
        "mensagem_sem_horarios": (form.get("mensagem_sem_horarios") or "").strip(),
        "mensagem_confirmacao": (form.get("mensagem_confirmacao") or "").strip(),
        "duracao_minutos": parse_int(form.get("duracao_minutos"), 30),
        "ordem_exibicao": parse_optional_int(form.get("ordem_exibicao")) or 0,
        "preco": parse_optional_float(form.get("preco")),
        "empresa_id": parse_optional_int(form.get("empresa_id")),
        "ativo": parse_bool(form.get("ativo")),
    }
    dados.update(overrides)
    return SimpleNamespace(**dados)


def load_empresa(db, request: Request, empresa_id: int):
    empresa = db.query(Empresa).filter(Empresa.id == empresa_id).first()
    if not empresa:
        raise HTTPException(status_code=404, detail="empresa_nao_encontrada")
    _assert_acesso_empresa(request, empresa.id)
    return empresa


def load_servico(db, request: Request, servico_id: int):
    servico = db.query(Servico).filter(Servico.id == servico_id).first()
    if not servico:
        raise HTTPException(status_code=404, detail="servico_nao_encontrado")
    _assert_acesso_empresa(request, servico.empresa_id)
    return servico


def load_cliente(db, request: Request, cliente_id: int):
    cliente = db.query(ClienteFinal).filter(ClienteFinal.id == cliente_id).first()
    if not cliente:
        raise HTTPException(status_code=404, detail="cliente_nao_encontrado")
    _assert_acesso_empresa(request, cliente.empresa_id)
    return cliente


def load_agendamento(db, request: Request, agendamento_id: int):
    agendamento = db.query(Agendamento).filter(Agendamento.id == agendamento_id).first()
    if not agendamento:
        raise HTTPException(status_code=404, detail="agendamento_nao_encontrado")
    _assert_acesso_empresa(request, agendamento.empresa_id)
    return agendamento


def load_conhecimento(db, request: Request, conhecimento_id: int):
    entrada = db.query(EmpresaConhecimento).filter(EmpresaConhecimento.id == conhecimento_id).first()
    if not entrada:
        raise HTTPException(status_code=404, detail="conhecimento_nao_encontrado")
    _assert_acesso_empresa(request, entrada.empresa_id)
    return entrada


def load_solicitacao(db, request: Request, solicitacao_id: int):
    solicitacao = db.query(SolicitacaoAtendimento).filter(SolicitacaoAtendimento.id == solicitacao_id).first()
    if not solicitacao:
        raise HTTPException(status_code=404, detail="solicitacao_nao_encontrada")
    _assert_acesso_empresa(request, solicitacao.empresa_id)
    return solicitacao


def load_usuario(db, request: Request, usuario_id: int):
    usuario = db.query(UsuarioPainel).filter(UsuarioPainel.id == usuario_id).first()
    if not usuario:
        raise HTTPException(status_code=404, detail="usuario_nao_encontrado")
    _assert_acesso_empresa(request, usuario.empresa_id)
    return usuario


def _aplicar_dados_empresa(empresa: Empresa, dados: SimpleNamespace):
    """Aplica os campos de identidade do estabelecimento (`_empresa_campos.html`).

    Horários têm tela própria (`/admin/configurar-bot/horarios`) e mensagens do bot
    também (`/admin/configurar-bot/atendimento`); a agenda é aberta/pausada pelo hub.
    Aplicar esses campos aqui sobrescreveria o que foi configurado lá.

    `telefone_whatsapp` só é aplicado enquanto a empresa não tem instância Evolution:
    depois de conectada, o número fica preso à instância.
    """
    empresa.nome = dados.nome
    empresa.slug = dados.slug
    empresa.segmento = dados.segmento
    empresa.email = dados.email or None
    empresa.endereco = dados.endereco or None
    empresa.descricao = dados.descricao or None
    if not empresa.evolution_instance_name and dados.telefone_whatsapp:
        empresa.telefone_whatsapp = _normalizar_telefone(dados.telefone_whatsapp)


def _aplicar_mensagens_padrao(empresa: Empresa, nome_empresa: str) -> None:
    """Pré-preenche as mensagens do bot com o nome da empresa — só chamado na criação.

    Objetivo: o bot já funciona bem e soa personalizado assim que a empresa é
    criada, sem exigir nenhuma configuração extra. Editar em
    `/admin/configurar-bot/atendimento` fica opcional, não obrigatório.
    """
    empresa.mensagem_boas_vindas = (
        f"Olá! Bem-vindo(a) à {nome_empresa} 😊 Posso te ajudar a ver nossos serviços, agendar um horário, "
        "reagendar, cancelar ou falar com um atendente. Como posso ajudar?"
    )
    empresa.mensagem_fora_horario = (
        f"No momento estamos fora do horário de atendimento humano da {nome_empresa}. "
        "Vou te ajudar por aqui mesmo enquanto isso — digite Menu para ver as opções."
    )
    empresa.mensagem_atendimento_humano = (
        f"Pronto! Registrei sua solicitação e a equipe da {nome_empresa} vai falar com você em breve."
    )
    empresa.mensagem_encerramento = f"Não encontrei nenhum agendamento seu em aberto na {nome_empresa}. Digite Menu para ver as opções."


def _aplicar_dados_servico(servico: Servico, dados: SimpleNamespace):
    servico.empresa_id = dados.empresa_id
    servico.nome = dados.nome
    servico.descricao = dados.descricao
    servico.duracao_minutos = dados.duracao_minutos
    servico.preco = dados.preco
    servico.ordem_exibicao = dados.ordem_exibicao
    servico.ativo = dados.ativo


def _excluir_empresa_em_cascata(db, empresa: Empresa) -> None:
    """Apaga a empresa e todos os dados vinculados a ela — exclusão definitiva, sem volta.

    Existe pra permitir testar o produto de ponta a ponta (cadastrar, usar,
    descadastrar) sem acumular lixo no banco — "desativar" (`Empresa.ativo`)
    não serve pra isso, porque mantém os dados. Ordem de exclusão respeita as
    FKs: agendamentos e solicitações primeiro (referenciam cliente/serviço),
    só depois clientes e serviços.

    Usuários do painel vinculados a essa empresa não são apagados — ficam sem
    empresa (mesmo estado de quem ainda não cadastrou nenhuma), podem vincular
    outra depois em `/admin/empresas/cadastrar`.
    """
    empresa_id = empresa.id

    db.query(Agendamento).filter(Agendamento.empresa_id == empresa_id).delete(synchronize_session=False)
    db.query(SolicitacaoAtendimento).filter(SolicitacaoAtendimento.empresa_id == empresa_id).delete(synchronize_session=False)
    db.query(ClienteFinal).filter(ClienteFinal.empresa_id == empresa_id).delete(synchronize_session=False)
    db.query(Servico).filter(Servico.empresa_id == empresa_id).delete(synchronize_session=False)
    db.query(EmpresaConhecimento).filter(EmpresaConhecimento.empresa_id == empresa_id).delete(synchronize_session=False)
    db.query(ConversaIniciada).filter(ConversaIniciada.empresa_id == empresa_id).delete(synchronize_session=False)
    db.query(UsuarioPainel).filter(UsuarioPainel.empresa_id == empresa_id).update(
        {UsuarioPainel.empresa_id: None}, synchronize_session=False
    )
    db.delete(empresa)
    db.commit()
    _limpar_redis_da_empresa(empresa_id)


def _limpar_redis_da_empresa(empresa_id: int) -> None:
    """Apaga estado de conversa e cache de IA da empresa excluída.

    Best-effort: a empresa já foi apagada do Postgres (fonte de verdade) nesse
    ponto, então uma falha aqui nunca deve impedir a exclusão — só deixaria
    chaves órfãs no Redis, que de qualquer forma nunca mais são alcançadas
    (nada consegue processar mensagem para um empresa_id que não existe mais).
    """
    try:
        chaves = list(redis_cliente.scan_iter(match=f"conversa:{empresa_id}:*"))
        chaves += list(redis_cliente.scan_iter(match=f"ai:cache:{empresa_id}:*"))
        if chaves:
            redis_cliente.delete(*chaves)
    except Exception:
        logger.warning("Falha ao limpar estado no Redis da empresa %s (dado órfão, sem efeito real).", empresa_id)


@admin_app.get("", include_in_schema=False)
@admin_app.get("/")
async def admin_root(request: Request):
    if not request.session.get("admin_authenticated"):
        return RedirectResponse(url="/admin/login", status_code=303)
    return RedirectResponse(url="/admin/dashboard", status_code=303)


@admin_app.get("/login", response_class=HTMLResponse)
async def login_page(request: Request):
    if request.session.get("admin_authenticated"):
        return RedirectResponse(url="/admin/dashboard", status_code=303)
    return templates.TemplateResponse(
        request,
        "admin/login.html",
        page_context(request, title="Entrar"),
    )


@admin_app.post("/login")
async def login_submit(request: Request, db: Session = Depends(get_db)):
    if excedeu_limite(f"ratelimit:login:{ip_do_cliente(request)}", limite=10, janela_segundos=60):
        return templates.TemplateResponse(
            request,
            "admin/login.html",
            page_context(request, title="Entrar", error="Muitas tentativas. Aguarde um minuto e tente novamente."),
            status_code=429,
        )

    form = await request.form()
    username = (form.get("username") or "").strip()
    password = form.get("password") or ""

    superadmin_valido = hmac.compare_digest(username, settings.admin_username) and hmac.compare_digest(
        password, settings.admin_password
    )
    if superadmin_valido:
        request.session["admin_authenticated"] = True
        request.session["admin_username"] = username
        request.session["is_superadmin"] = True
        request.session["usuario_id"] = None
        request.session["usuario_empresa_id"] = None
        request.session["usuario_papel"] = None
        return RedirectResponse(url="/admin/dashboard", status_code=303)

    usuario = autenticar_usuario(db, username, password)
    if usuario:
        request.session["admin_authenticated"] = True
        request.session["admin_username"] = usuario.nome or usuario.email
        request.session["is_superadmin"] = False
        request.session["usuario_id"] = usuario.id
        request.session["usuario_empresa_id"] = usuario.empresa_id
        request.session["usuario_papel"] = usuario.papel
        return RedirectResponse(url="/admin/dashboard", status_code=303)

    return templates.TemplateResponse(
        request,
        "admin/login.html",
        page_context(request, title="Entrar", error="Usuário ou senha inválidos."),
        status_code=401,
    )


@admin_app.get("/logout")
async def logout(request: Request):
    request.session.clear()
    return RedirectResponse(url="/admin/login", status_code=303)


@admin_app.get("/esqueci-senha", response_class=HTMLResponse)
async def esqueci_senha_page(request: Request):
    return templates.TemplateResponse(
        request,
        "admin/esqueci_senha.html",
        page_context(request, title="Recuperar acesso"),
    )


@admin_app.post("/esqueci-senha")
async def esqueci_senha_submit(request: Request, db: Session = Depends(get_db)):
    if excedeu_limite(f"ratelimit:esqueci-senha:{ip_do_cliente(request)}", limite=5, janela_segundos=60):
        return templates.TemplateResponse(
            request,
            "admin/esqueci_senha.html",
            page_context(request, title="Recuperar acesso", error="Muitas tentativas. Aguarde um minuto e tente novamente."),
            status_code=429,
        )

    form = await request.form()
    email = (form.get("email") or "").strip().lower()

    token = solicitar_redefinicao_senha(db, email) if email else None
    if token:
        link = f"{settings.public_base_url}/admin/redefinir-senha?token={token}"
        corpo = (
            "Recebemos um pedido para redefinir a senha do seu acesso ao painel.\n\n"
            f"Se foi você, clique no link abaixo (válido por 1 hora):\n{link}\n\n"
            "Se não foi você, pode ignorar este e-mail."
        )
        try:
            await enviar_email(email, "Redefinição de senha - Vempra", corpo)
        except EmailError:
            logger.exception("Falha ao enviar e-mail de redefinição de senha para %s", email)

    return templates.TemplateResponse(
        request,
        "admin/esqueci_senha.html",
        page_context(
            request,
            title="Recuperar acesso",
            message="Se esse e-mail estiver cadastrado, enviamos instruções para redefinir a senha.",
        ),
    )


@admin_app.get("/redefinir-senha", response_class=HTMLResponse)
async def redefinir_senha_page(request: Request):
    token = request.query_params.get("token") or ""
    return templates.TemplateResponse(
        request,
        "admin/redefinir_senha.html",
        page_context(request, title="Redefinir senha", token=token),
    )


@admin_app.post("/redefinir-senha")
async def redefinir_senha_submit(request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    token = (form.get("token") or "").strip()
    nova_senha = form.get("senha") or ""

    erro = None
    if len(nova_senha) < 8:
        erro = "A senha deve ter pelo menos 8 caracteres."
    else:
        usuario = redefinir_senha(db, token, nova_senha)
        if not usuario:
            erro = "Link inválido ou expirado. Solicite uma nova redefinição."

    if erro:
        return templates.TemplateResponse(
            request,
            "admin/redefinir_senha.html",
            page_context(request, title="Redefinir senha", token=token, error=erro),
            status_code=400,
        )

    return RedirectResponse(
        url="/admin/login?message=Senha redefinida com sucesso. Entre com a nova senha.",
        status_code=303,
    )


def _periodo_dashboard(request: Request, empresa: Empresa | None) -> tuple[datetime, datetime]:
    # Mesmo relógio de Agendamento.data_hora (horário local da empresa).
    agora = agora_local(empresa)
    padrao_inicio = agora - timedelta(days=30)

    data_inicio_str = (request.query_params.get("data_inicio") or "").strip()
    data_fim_str = (request.query_params.get("data_fim") or "").strip()

    try:
        data_inicio = datetime.combine(date.fromisoformat(data_inicio_str), time.min) if data_inicio_str else padrao_inicio
    except ValueError:
        data_inicio = padrao_inicio

    try:
        data_fim = datetime.combine(date.fromisoformat(data_fim_str), time.max) if data_fim_str else agora
    except ValueError:
        data_fim = agora

    return data_inicio, data_fim


@admin_app.get("/dashboard", response_class=HTMLResponse)
async def dashboard(request: Request, db: Session = Depends(get_db), _: None = Depends(require_autenticado)):
    if not request.session.get("is_superadmin") and not request.session.get("usuario_empresa_id"):
        return templates.TemplateResponse(
            request,
            "admin/dashboard_sem_empresa.html",
            page_context(request, title="Bem-vindo"),
        )

    empresa_id = _query_empresa_id(request)
    empresas, empresa = _base_empresa_contexto(db, request, empresa_id)
    data_inicio, data_fim = _periodo_dashboard(request, empresa)
    metricas_periodo = calcular_metricas(db, empresa_id, data_inicio, data_fim)

    status_bot = None
    if empresa and not empresa.ativo:
        status_bot = await _status_configuracao_bot(db, empresa)

    # Empresa ativa não faz round-trip na Evolution API a cada carga do dashboard —
    # usa o último estado avisado pelo webhook connection.update (ver main.py).
    whatsapp_desconectado = bool(
        settings.whatsapp_habilitado
        and empresa
        and empresa.ativo
        and empresa.evolution_instance_name
        and empresa.estado_conexao_whatsapp in ("close", "refused")
    )

    total_empresas = None
    empresas_ativas = None
    if request.session.get("is_superadmin"):
        total_empresas = db.query(func.count(Empresa.id)).scalar() or 0
        empresas_ativas = db.query(func.count(Empresa.id)).filter(Empresa.ativo.is_(True)).scalar() or 0
    total_clientes = db.query(func.count(ClienteFinal.id)).filter(*([ClienteFinal.empresa_id == empresa_id] if empresa_id else [])).scalar() or 0
    total_servicos = db.query(func.count(Servico.id)).filter(Servico.excluido_em.is_(None), *([Servico.empresa_id == empresa_id] if empresa_id else [])).scalar() or 0
    total_agendamentos = db.query(func.count(Agendamento.id)).filter(*([Agendamento.empresa_id == empresa_id] if empresa_id else [])).scalar() or 0
    total_solicitacoes = db.query(func.count(SolicitacaoAtendimento.id)).filter(
        SolicitacaoAtendimento.status == STATUS_PENDENTE,
        *([SolicitacaoAtendimento.empresa_id == empresa_id] if empresa_id else []),
    ).scalar() or 0
    atendimentos_dia = db.query(func.count(Agendamento.id)).filter(
        *( [Agendamento.empresa_id == empresa_id] if empresa_id else [] ),
        Agendamento.status != "cancelado",
        func.date(Agendamento.data_hora) == agora_local(empresa).date(),
    ).scalar() or 0
    recentes = (
        db.query(
            Agendamento,
            Empresa.nome.label("empresa_nome"),
            Servico.nome.label("servico_nome"),
            ClienteFinal.nome.label("cliente_nome"),
            ClienteFinal.telefone.label("cliente_telefone"),
        )
        .join(Empresa, Agendamento.empresa_id == Empresa.id)
        .join(Servico, Agendamento.servico_id == Servico.id)
        .join(ClienteFinal, Agendamento.cliente_final_id == ClienteFinal.id)
        .filter(*([Agendamento.empresa_id == empresa_id] if empresa_id else []))
        .order_by(Agendamento.data_hora.desc())
        .limit(8)
        .all()
    )

    agendamentos = [
        {
            "id": item.Agendamento.id,
            "empresa_nome": item.empresa_nome,
            "servico_nome": item.servico_nome,
            "cliente_nome": item.cliente_nome,
            "cliente_telefone": item.cliente_telefone,
            "cliente_final_id": item.Agendamento.cliente_final_id,
            "data_hora": item.Agendamento.data_hora,
            "status": item.Agendamento.status,
        }
        for item in recentes
    ]

    return templates.TemplateResponse(
        request,
        "admin/dashboard.html",
        page_context(
            request,
            title="Dashboard",
            empresa=empresa,
            status_bot=status_bot,
            whatsapp_desconectado=whatsapp_desconectado,
            link_agenda=link_agenda(empresa) if empresa else None,
            empresas=empresas,
            selected_empresa_id=empresa.id if empresa else empresa_id,
            total_empresas=total_empresas,
            empresas_ativas=empresas_ativas,
            total_clientes=total_clientes,
            total_servicos=total_servicos,
            total_agendamentos=total_agendamentos,
            total_solicitacoes=total_solicitacoes,
            atendimentos_dia=atendimentos_dia,
            agendamentos=agendamentos,
            metricas=metricas_periodo,
            data_inicio=data_inicio.date().isoformat(),
            data_fim=data_fim.date().isoformat(),
        ),
    )


@admin_app.get("/empresas", response_class=HTMLResponse)
async def empresas_list(request: Request, db: Session = Depends(get_db), _: None = Depends(require_superadmin)):
    empresas = db.query(Empresa).order_by(Empresa.nome.asc()).all()
    servicos_count = dict(
        db.query(Servico.empresa_id, func.count(Servico.id))
        .group_by(Servico.empresa_id)
        .all()
    )
    agendamentos_count = dict(
        db.query(Agendamento.empresa_id, func.count(Agendamento.id))
        .group_by(Agendamento.empresa_id)
        .all()
    )

    return templates.TemplateResponse(
        request,
        "admin/empresas_list.html",
        page_context(
            request,
            title="Empresas",
            empresas=empresas,
            servicos_count=servicos_count,
            agendamentos_count=agendamentos_count,
        ),
    )


@admin_app.get("/empresas/nova", response_class=HTMLResponse)
async def empresa_new_page(request: Request, _: None = Depends(require_superadmin)):
    return templates.TemplateResponse(
        request,
        "admin/empresa_form.html",
        page_context(request, title="Nova empresa", empresa=None, action_url="/admin/empresas/nova"),
    )


async def _cadastrar_empresa(db, request: Request, form, *, template: str, title: str, action_url: str, ativo: bool):
    """Valida e cria a empresa. Retorna (empresa, None) ou (None, resposta_de_erro).

    Com o canal WhatsApp habilitado, cria também a instância na Evolution API (e não
    grava a empresa se isso falhar). Sem ele, a empresa nasce só com a agenda online.
    """
    dados = form_namespace(form)
    telefone = _normalizar_telefone(dados.telefone_whatsapp)

    def erro(mensagem: str, status_code: int = 400):
        contexto = page_context(request, title=title, empresa=dados, action_url=action_url, error=mensagem)
        return None, templates.TemplateResponse(request, template, contexto, status_code=status_code)

    if not dados.nome:
        return erro("Informe o nome do estabelecimento.")
    if not dados.slug or not SLUG_REGEX.fullmatch(dados.slug):
        sugestao = gerar_slug(dados.nome or dados.slug or "")
        dica = f" Sugestão: {sugestao}" if sugestao else ""
        return erro(f"Use um slug com apenas letras minúsculas, números e hífens (sem acentos ou espaços).{dica}")
    if db.query(Empresa.id).filter(Empresa.slug == dados.slug).first():
        return erro("Já existe uma empresa com esse slug.")
    if not telefone:
        return erro("Informe o telefone WhatsApp para conectar a empresa.")
    if not telefone_valido(telefone):
        return erro("Informe o telefone com DDD, por exemplo (86) 99999-0000.")
    if db.query(Empresa.id).filter(Empresa.telefone_whatsapp == telefone).first():
        return erro("Esse número de WhatsApp já está conectado a outra empresa neste sistema.")

    nome_instancia = None
    if settings.whatsapp_habilitado:
        nome_instancia = dados.slug
        if await instancia_existe(nome_instancia):
            return erro(f"Já existe uma instância de WhatsApp com o identificador '{nome_instancia}'. Escolha outro slug.")
        webhook_url = f"{settings.public_base_url}/webhook?token={quote(settings.webhook_secret)}"
        try:
            await criar_instancia(nome_instancia, telefone, webhook_url)
        except EvolutionAPIConexaoError:
            return erro("Não foi possível conectar ao serviço de WhatsApp agora. Tente novamente em alguns instantes.", 502)
        except EvolutionAPIError as exc:
            return erro(f"O WhatsApp recusou a conexão: {exc}. Verifique o número informado e tente novamente.", 502)

    try:
        empresa = Empresa()
        _aplicar_dados_empresa(empresa, dados)
        _aplicar_mensagens_padrao(empresa, dados.nome)
        empresa.telefone_whatsapp = telefone
        empresa.evolution_instance_name = nome_instancia
        empresa.ativo = ativo
        if ativo:
            empresa.ativado_em = agora_utc()
        db.add(empresa)
        db.commit()
        db.refresh(empresa)
    except IntegrityError:
        db.rollback()
        logger.exception("Conflito ao salvar nova empresa (slug=%s)", dados.slug)
        if nome_instancia:
            await excluir_instancia(nome_instancia)
        return erro("Esse slug ou telefone acabou de ser usado por outro cadastro nesse instante. Volte e tente de novo.")
    return empresa, None


def _destino_apos_cadastro(empresa: Empresa) -> str:
    if settings.whatsapp_habilitado:
        return f"/admin/empresas/{empresa.id}/conectar?message=Empresa criada com sucesso. Escaneie o QR code para conectar o WhatsApp."
    return "/admin/configurar-bot?message=Empresa cadastrada! Agora cadastre seus serviços e revise os horários."


@admin_app.post("/empresas/nova")
async def empresa_new_submit(request: Request, db: Session = Depends(get_db), _: None = Depends(require_superadmin)):
    form = await request.form()
    empresa, resposta_erro = await _cadastrar_empresa(
        db,
        request,
        form,
        template="admin/empresa_form.html",
        title="Nova empresa",
        action_url="/admin/empresas/nova",
        ativo=parse_bool(form.get("ativo")),
    )
    if resposta_erro:
        return resposta_erro
    if settings.whatsapp_habilitado:
        return RedirectResponse(url=_destino_apos_cadastro(empresa), status_code=303)
    return RedirectResponse(url="/admin/empresas?message=Empresa criada com sucesso.", status_code=303)


@admin_app.get("/empresas/cadastrar", response_class=HTMLResponse)
async def empresa_cadastrar_page(request: Request, _: None = Depends(require_autenticado)):
    if request.session.get("is_superadmin") or request.session.get("usuario_empresa_id"):
        return RedirectResponse(url="/admin/dashboard", status_code=303)

    return templates.TemplateResponse(
        request,
        "admin/empresa_cadastrar.html",
        page_context(request, title="Cadastrar minha empresa", empresa=None, action_url="/admin/empresas/cadastrar"),
    )


@admin_app.post("/empresas/cadastrar")
async def empresa_cadastrar_submit(request: Request, db: Session = Depends(get_db), _: None = Depends(require_autenticado)):
    if request.session.get("is_superadmin") or request.session.get("usuario_empresa_id"):
        return RedirectResponse(url="/admin/dashboard", status_code=303)

    usuario = db.query(UsuarioPainel).filter_by(id=request.session.get("usuario_id")).first()
    if not usuario:
        request.session.clear()
        return RedirectResponse(url="/admin/login", status_code=303)

    form = await request.form()
    empresa, resposta_erro = await _cadastrar_empresa(
        db,
        request,
        form,
        template="admin/empresa_cadastrar.html",
        title="Cadastrar minha empresa",
        action_url="/admin/empresas/cadastrar",
        ativo=False,
    )
    if resposta_erro:
        return resposta_erro

    vincular_empresa(db, usuario, empresa.id)
    request.session["usuario_empresa_id"] = usuario.empresa_id
    request.session["usuario_papel"] = usuario.papel
    return RedirectResponse(url=_destino_apos_cadastro(empresa), status_code=303)


@admin_app.get("/empresas/{empresa_id}/editar", response_class=HTMLResponse)
async def empresa_edit_page(request: Request, empresa_id: int, db: Session = Depends(get_db), _: None = Depends(require_papel_admin)):
    empresa = load_empresa(db, request, empresa_id)

    return templates.TemplateResponse(
        request,
        "admin/empresa_form.html",
        page_context(
            request,
            title="Editar empresa",
            empresa=empresa,
            action_url=f"/admin/empresas/{empresa_id}/editar",
        ),
    )


@admin_app.post("/empresas/{empresa_id}/editar")
async def empresa_edit_submit(request: Request, empresa_id: int, db: Session = Depends(get_db), _: None = Depends(require_papel_admin)):
    form = await request.form()
    empresa = load_empresa(db, request, empresa_id)
    dados = form_namespace(form, empresa_id=empresa_id)

    def erro(mensagem: str):
        return templates.TemplateResponse(
            request,
            "admin/empresa_form.html",
            page_context(request, title="Editar empresa", empresa=empresa, action_url=f"/admin/empresas/{empresa_id}/editar", error=mensagem),
            status_code=400,
        )

    telefone = _normalizar_telefone(dados.telefone_whatsapp)
    if not dados.nome:
        return erro("Informe o nome do estabelecimento.")
    if not SLUG_REGEX.fullmatch(dados.slug or ""):
        return erro("O endereço da página só pode ter letras minúsculas, números e hífens.")
    if not empresa.evolution_instance_name and dados.telefone_whatsapp and not telefone_valido(telefone):
        return erro("Informe o telefone com DDD, por exemplo (86) 99999-0000.")

    try:
        _aplicar_dados_empresa(empresa, dados)
        db.commit()
    except IntegrityError:
        db.rollback()
        empresa = load_empresa(db, request, empresa_id)
        return erro("Esse endereço de página ou telefone já é usado por outra empresa.")

    destino = "/admin/empresas" if request.session.get("is_superadmin") else "/admin/configurar-bot"
    return RedirectResponse(url=f"{destino}?message=Dados do estabelecimento atualizados.", status_code=303)


@admin_app.post("/empresas/{empresa_id}/toggle")
async def empresa_toggle(request: Request, empresa_id: int, db: Session = Depends(get_db), _: None = Depends(require_superadmin)):
    empresa = load_empresa(db, request, empresa_id)
    empresa.ativo = not empresa.ativo
    if empresa.ativo and not empresa.ativado_em:
        empresa.ativado_em = agora_utc()
    db.commit()

    return RedirectResponse(url="/admin/empresas?message=Status da empresa atualizado.", status_code=303)


@admin_app.post("/empresas/{empresa_id}/ativar")
async def empresa_ativar(request: Request, empresa_id: int, db: Session = Depends(get_db), _: None = Depends(require_papel_admin)):
    empresa = load_empresa(db, request, empresa_id)
    status = await _status_configuracao_bot(db, empresa)
    if not status.pronto_para_ativar:
        return RedirectResponse(
            url="/admin/configurar-bot?error=Cadastre pelo menos um serviço ativo antes de abrir a agenda.", status_code=303
        )
    empresa.ativo = True
    if not empresa.ativado_em:
        empresa.ativado_em = agora_utc()
    db.commit()

    return RedirectResponse(
        url="/admin/configurar-bot?message=Agenda aberta! Seus clientes já podem agendar pelo link.", status_code=303
    )


@admin_app.post("/empresas/{empresa_id}/pausar")
async def empresa_pausar(request: Request, empresa_id: int, db: Session = Depends(get_db), _: None = Depends(require_papel_admin)):
    empresa = load_empresa(db, request, empresa_id)
    empresa.ativo = False
    db.commit()

    return RedirectResponse(
        url="/admin/configurar-bot?message=Agenda pausada. Ninguém consegue agendar até você abrir de novo.", status_code=303
    )


@admin_app.get("/empresas/{empresa_id}/excluir", response_class=HTMLResponse)
async def empresa_excluir_page(request: Request, empresa_id: int, db: Session = Depends(get_db), _: None = Depends(require_papel_admin)):
    empresa = load_empresa(db, request, empresa_id)
    contagens = {
        "servicos": db.query(func.count(Servico.id)).filter(Servico.empresa_id == empresa_id).scalar() or 0,
        "clientes": db.query(func.count(ClienteFinal.id)).filter(ClienteFinal.empresa_id == empresa_id).scalar() or 0,
        "agendamentos": db.query(func.count(Agendamento.id)).filter(Agendamento.empresa_id == empresa_id).scalar() or 0,
        "usuarios": db.query(func.count(UsuarioPainel.id)).filter(UsuarioPainel.empresa_id == empresa_id).scalar() or 0,
    }

    return templates.TemplateResponse(
        request,
        "admin/empresa_excluir.html",
        page_context(request, title="Excluir empresa", empresa=empresa, contagens=contagens),
    )


@admin_app.post("/empresas/{empresa_id}/excluir")
async def empresa_excluir_submit(request: Request, empresa_id: int, db: Session = Depends(get_db), _: None = Depends(require_papel_admin)):
    empresa = load_empresa(db, request, empresa_id)
    nome_instancia = empresa.evolution_instance_name
    excluindo_a_propria_empresa = request.session.get("usuario_empresa_id") == empresa_id

    _excluir_empresa_em_cascata(db, empresa)

    if nome_instancia:
        await excluir_instancia(nome_instancia)

    if excluindo_a_propria_empresa:
        request.session["usuario_empresa_id"] = None
        request.session["usuario_papel"] = None
        return RedirectResponse(url="/admin/dashboard?message=Empresa excluída com sucesso.", status_code=303)

    return RedirectResponse(url="/admin/empresas?message=Empresa excluída com sucesso.", status_code=303)


@admin_app.get("/empresas/{empresa_id}/conectar", response_class=HTMLResponse)
async def empresa_conectar_page(request: Request, empresa_id: int, db: Session = Depends(get_db), _: None = Depends(require_papel_admin)):
    empresa = load_empresa(db, request, empresa_id)
    if not settings.whatsapp_habilitado:
        return RedirectResponse(
            url="/admin/configurar-bot?error=A integração com WhatsApp não está habilitada nesta instalação.", status_code=303
        )
    if not empresa.evolution_instance_name:
        # Empresa cadastrada antes da integração ser habilitada: cria a instância agora.
        webhook_url = f"{settings.public_base_url}/webhook?token={quote(settings.webhook_secret)}"
        try:
            if not await instancia_existe(empresa.slug):
                await criar_instancia(empresa.slug, empresa.telefone_whatsapp, webhook_url)
            empresa.evolution_instance_name = empresa.slug
            db.commit()
        except EvolutionAPIError:
            return RedirectResponse(
                url="/admin/configurar-bot?error=Não foi possível falar com o serviço de WhatsApp agora. Tente de novo em instantes.",
                status_code=303,
            )

    qrcode_erro = None
    try:
        qrcode = await gerar_qrcode(empresa.evolution_instance_name, empresa.telefone_whatsapp)
    except EvolutionAPIError:
        qrcode = None
        qrcode_erro = "Não foi possível gerar o código de conexão agora. Tente novamente."

    return templates.TemplateResponse(
        request,
        "admin/empresa_conectar.html",
        page_context(
            request,
            title=f"Conectar WhatsApp - {empresa.nome}",
            empresa=empresa,
            qrcode=qrcode,
            qrcode_json=qrcode_para_json(qrcode),
            qrcode_erro=qrcode_erro,
            status_url=f"/admin/empresas/{empresa_id}/conectar/status",
            refresh_url=f"/admin/empresas/{empresa_id}/conectar/novo-qrcode",
            next_url="/admin/configurar-bot?message=WhatsApp conectado! Seus clientes também podem agendar por lá.",
        ),
    )


@admin_app.get("/empresas/{empresa_id}/conectar/status")
async def empresa_conectar_status(request: Request, empresa_id: int, db: Session = Depends(get_db), _: None = Depends(require_papel_admin)):
    empresa = load_empresa(db, request, empresa_id)
    try:
        state = await estado_conexao(empresa.evolution_instance_name)
    except EvolutionAPIError:
        state = "close"
    return {"state": state}


@admin_app.post("/empresas/{empresa_id}/conectar/novo-qrcode")
async def empresa_conectar_novo_qrcode(request: Request, empresa_id: int, db: Session = Depends(get_db), _: None = Depends(require_papel_admin)):
    empresa = load_empresa(db, request, empresa_id)
    try:
        qrcode = await gerar_qrcode(empresa.evolution_instance_name, empresa.telefone_whatsapp)
    except EvolutionAPIError:
        raise HTTPException(status_code=502, detail="falha_ao_gerar_qrcode")
    return qrcode


async def _status_configuracao_bot(db, empresa: Empresa) -> SimpleNamespace:
    """Checklist de configuração calculado ao vivo — reaproveitado pelo hub e pelo dashboard.

    Abrir a agenda só exige um serviço ativo: a página de agendamento funciona sem
    WhatsApp. O WhatsApp (quando a integração está habilitada) é um canal a mais.
    """
    whatsapp_conectado = False
    whatsapp_erro = False
    if settings.whatsapp_habilitado and empresa.evolution_instance_name:
        try:
            whatsapp_conectado = await estado_conexao(empresa.evolution_instance_name) == "open"
        except EvolutionAPIError:
            whatsapp_erro = True

    total_servicos_ativos = (
        db.query(func.count(Servico.id))
        .filter_by(empresa_id=empresa.id, ativo=True)
        .filter(Servico.excluido_em.is_(None))
        .scalar()
        or 0
    )
    total_profissionais = len(profissionais_ativos(db, empresa.id))
    atendimento_personalizado = bool(empresa.mensagem_boas_vindas or empresa.mensagem_fora_horario or empresa.mensagem_atendimento_humano or empresa.mensagem_encerramento)

    return SimpleNamespace(
        whatsapp_conectado=whatsapp_conectado,
        whatsapp_erro=whatsapp_erro,
        total_servicos_ativos=total_servicos_ativos,
        total_profissionais=total_profissionais,
        atendimento_personalizado=atendimento_personalizado,
        pronto_para_ativar=total_servicos_ativos > 0,
        link_agenda=link_agenda(empresa),
    )


@admin_app.get("/configurar-bot", response_class=HTMLResponse)
async def configurar_bot(request: Request, db: Session = Depends(get_db), _: None = Depends(require_admin)):
    empresa_id = _query_empresa_id(request)
    _, empresa = _base_empresa_contexto(db, request, empresa_id)
    if not empresa:
        return RedirectResponse(url="/admin/empresas", status_code=303)

    status = await _status_configuracao_bot(db, empresa)

    return templates.TemplateResponse(
        request,
        "admin/configurar_bot.html",
        page_context(request, title="Minha agenda", empresa=empresa, status=status),
    )


@admin_app.get("/configurar-bot/atendimento", response_class=HTMLResponse)
async def configurar_bot_atendimento_page(request: Request, db: Session = Depends(get_db), _: None = Depends(require_papel_admin)):
    empresa_id = _query_empresa_id(request)
    _, empresa = _base_empresa_contexto(db, request, empresa_id)
    if not empresa:
        return RedirectResponse(url="/admin/configurar-bot", status_code=303)

    return templates.TemplateResponse(
        request,
        "admin/configurar_bot_atendimento.html",
        page_context(request, title="Personalize o atendimento", empresa=empresa),
    )


@admin_app.post("/configurar-bot/atendimento")
async def configurar_bot_atendimento_submit(request: Request, db: Session = Depends(get_db), _: None = Depends(require_papel_admin)):
    empresa_id = _query_empresa_id(request)
    _, empresa = _base_empresa_contexto(db, request, empresa_id)
    if not empresa:
        return RedirectResponse(url="/admin/configurar-bot", status_code=303)

    form = await request.form()
    empresa.palavra_ativacao = parse_optional_str(form.get("palavra_ativacao")) or "oibot"
    empresa.mensagem_boas_vindas = parse_optional_str(form.get("mensagem_boas_vindas"))
    empresa.mensagem_fora_horario = parse_optional_str(form.get("mensagem_fora_horario"))
    empresa.mensagem_atendimento_humano = parse_optional_str(form.get("mensagem_atendimento_humano"))
    empresa.mensagem_encerramento = parse_optional_str(form.get("mensagem_encerramento"))
    db.commit()

    return RedirectResponse(url="/admin/configurar-bot?message=Atendimento personalizado com sucesso.", status_code=303)


@admin_app.get("/configurar-bot/lembretes", response_class=HTMLResponse)
async def configurar_bot_lembretes_page(request: Request, db: Session = Depends(get_db), _: None = Depends(require_papel_admin)):
    empresa_id = _query_empresa_id(request)
    _, empresa = _base_empresa_contexto(db, request, empresa_id)
    if not empresa:
        return RedirectResponse(url="/admin/configurar-bot", status_code=303)

    config = obter_configuracao(db)

    return templates.TemplateResponse(
        request,
        "admin/configurar_bot_lembretes.html",
        page_context(
            request,
            title="Lembretes automáticos",
            empresa=empresa,
            email_configurado=email_configurado(config),
        ),
    )


@admin_app.post("/configurar-bot/lembretes")
async def configurar_bot_lembretes_submit(request: Request, db: Session = Depends(get_db), _: None = Depends(require_papel_admin)):
    empresa_id = _query_empresa_id(request)
    _, empresa = _base_empresa_contexto(db, request, empresa_id)
    if not empresa:
        return RedirectResponse(url="/admin/configurar-bot", status_code=303)

    form = await request.form()
    empresa.lembrete_canal_email = parse_bool(form.get("lembrete_canal_email"))
    db.commit()

    return RedirectResponse(url="/admin/configurar-bot?message=Canais de lembrete atualizados com sucesso.", status_code=303)


DIAS_DA_SEMANA = ("Segunda", "Terça", "Quarta", "Quinta", "Sexta", "Sábado", "Domingo")


def _contexto_horarios(request: Request, empresa: Empresa, **extra):
    dias_abertos = {d for d in range(7) if d in _dias_semana_abertos(empresa)}
    hoje = agora_local(empresa).date()
    folgas = sorted(d for d in _datas_folga(empresa) if d >= hoje)
    return page_context(
        request,
        title="Horários de atendimento",
        empresa=empresa,
        fusos=FUSOS_DISPONIVEIS,
        dias_semana=DIAS_DA_SEMANA,
        dias_abertos=dias_abertos,
        folgas=folgas,
        **extra,
    )


def _dias_semana_abertos(empresa: Empresa) -> set[int]:
    return dias_funcionamento(empresa) - dias_indisponiveis(empresa)


def _datas_folga(empresa: Empresa) -> set[date]:
    return datas_indisponiveis(empresa)


def _hora_valida(texto: str | None) -> time | None:
    try:
        return time.fromisoformat((texto or "").strip()[:5]) if texto else None
    except ValueError:
        return None


@admin_app.get("/configurar-bot/horarios", response_class=HTMLResponse)
async def configurar_bot_horarios_page(request: Request, db: Session = Depends(get_db), _: None = Depends(require_papel_admin)):
    empresa_id = _query_empresa_id(request)
    _, empresa = _base_empresa_contexto(db, request, empresa_id)
    if not empresa:
        return RedirectResponse(url="/admin/configurar-bot", status_code=303)

    return templates.TemplateResponse(request, "admin/configurar_bot_horarios.html", _contexto_horarios(request, empresa))


@admin_app.post("/configurar-bot/horarios")
async def configurar_bot_horarios_submit(request: Request, db: Session = Depends(get_db), _: None = Depends(require_papel_admin)):
    empresa_id = _query_empresa_id(request)
    _, empresa = _base_empresa_contexto(db, request, empresa_id)
    if not empresa:
        return RedirectResponse(url="/admin/configurar-bot", status_code=303)

    form = await request.form()
    abertura = _hora_valida(form.get("horario_abertura"))
    fechamento = _hora_valida(form.get("horario_fechamento"))
    almoco_inicio = _hora_valida(form.get("horario_almoco_inicio"))
    almoco_fim = _hora_valida(form.get("horario_almoco_fim"))
    dias = sorted({d for d in (parse_optional_int(v) for v in form.getlist("dias")) if d is not None and 0 <= d <= 6})
    intervalo = parse_int(form.get("intervalo_entre_atendimentos_minutos"), 0)

    folgas = set()
    for valor in [*form.getlist("folgas"), *form.getlist("nova_folga")]:
        try:
            folgas.add(date.fromisoformat(valor.strip()))
        except (ValueError, AttributeError):
            continue

    erro = None
    if not abertura or not fechamento or abertura >= fechamento:
        erro = "O horário de abertura precisa ser antes do fechamento."
    elif not dias:
        erro = "Marque pelo menos um dia da semana de atendimento."
    elif bool(almoco_inicio) != bool(almoco_fim):
        erro = "Informe o início e o fim do almoço, ou deixe os dois em branco."
    elif almoco_inicio and not (abertura <= almoco_inicio < almoco_fim <= fechamento):
        erro = "O almoço precisa começar antes de terminar e ficar dentro do expediente."
    elif not 0 <= intervalo <= 240:
        erro = "O intervalo entre atendimentos deve ficar entre 0 e 240 minutos."
    if erro:
        return templates.TemplateResponse(
            request, "admin/configurar_bot_horarios.html", _contexto_horarios(request, empresa, error=erro), status_code=400
        )

    empresa.horario_abertura = abertura.strftime("%H:%M")
    empresa.horario_fechamento = fechamento.strftime("%H:%M")
    empresa.horario_almoco_inicio = almoco_inicio.strftime("%H:%M") if almoco_inicio else None
    empresa.horario_almoco_fim = almoco_fim.strftime("%H:%M") if almoco_fim else None
    empresa.dias_funcionamento = ",".join(str(d) for d in dias)
    empresa.dias_indisponiveis = ""  # consolidado em dias_funcionamento
    hoje = agora_local(empresa).date()
    empresa.datas_indisponiveis = ",".join(d.isoformat() for d in sorted(folgas) if d >= hoje)
    empresa.intervalo_entre_atendimentos_minutos = intervalo
    fuso = (form.get("fuso_horario") or "").strip()
    if fuso in FUSOS_DISPONIVEIS:
        empresa.fuso_horario = fuso
    db.commit()

    return RedirectResponse(url="/admin/configurar-bot?message=Horários atualizados com sucesso.", status_code=303)


@admin_app.get("/servicos", response_class=HTMLResponse)
async def servicos_list(request: Request, db: Session = Depends(get_db), _: None = Depends(require_admin)):
    empresa_id = _query_empresa_id(request)
    empresas = _empresas_visiveis(db, request)
    query = (
        db.query(Servico)
        .options(joinedload(Servico.empresa))
        .filter(Servico.excluido_em.is_(None))
        .order_by(Servico.ordem_exibicao.asc(), Servico.nome.asc())
    )
    if empresa_id:
        query = query.filter(Servico.empresa_id == empresa_id)
    servicos = query.all()

    return templates.TemplateResponse(
        request,
        "admin/servicos_list.html",
        page_context(
            request,
            title="Serviços",
            empresas=empresas,
            servicos=servicos,
            selected_empresa_id=empresa_id,
        ),
    )


@admin_app.get("/servicos/novo", response_class=HTMLResponse)
async def servico_new_page(request: Request, db: Session = Depends(get_db), _: None = Depends(require_papel_admin)):
    empresa_id = _query_empresa_id(request)
    empresas = _empresas_visiveis(db, request)

    return templates.TemplateResponse(
        request,
        "admin/servico_form.html",
        page_context(
            request,
            title="Novo serviço",
            empresas=empresas,
            servico=None,
            selected_empresa_id=empresa_id,
            action_url="/admin/servicos/novo",
        ),
    )


def _erro_servico(dados: SimpleNamespace) -> str | None:
    if not dados.nome:
        return "Informe o nome do serviço."
    if not 5 <= dados.duracao_minutos <= 600:
        return "A duração deve ficar entre 5 e 600 minutos."
    if dados.preco is not None and dados.preco < 0:
        return "O preço não pode ser negativo."
    return None


def _form_servico_com_erro(request: Request, db, dados: SimpleNamespace, erro: str, action_url: str, title: str):
    return templates.TemplateResponse(
        request,
        "admin/servico_form.html",
        page_context(
            request,
            title=title,
            empresas=_empresas_visiveis(db, request),
            servico=dados,
            selected_empresa_id=dados.empresa_id,
            action_url=action_url,
            error=erro,
        ),
        status_code=400,
    )


@admin_app.post("/servicos/novo")
async def servico_new_submit(request: Request, db: Session = Depends(get_db), _: None = Depends(require_papel_admin)):
    form = await request.form()
    empresa_id = _empresa_id_do_formulario(request, form)
    load_empresa(db, request, empresa_id)
    dados = form_namespace(form, empresa_id=empresa_id)
    erro = _erro_servico(dados)
    if erro:
        return _form_servico_com_erro(request, db, dados, erro, "/admin/servicos/novo", "Novo serviço")
    servico = Servico()
    _aplicar_dados_servico(servico, dados)
    db.add(servico)
    db.commit()

    return RedirectResponse(url=f"/admin/servicos?empresa_id={empresa_id}&message=Serviço criado com sucesso.", status_code=303)


@admin_app.get("/servicos/{servico_id}/editar", response_class=HTMLResponse)
async def servico_edit_page(request: Request, servico_id: int, db: Session = Depends(get_db), _: None = Depends(require_papel_admin)):
    empresas = _empresas_visiveis(db, request)
    servico = load_servico(db, request, servico_id)

    return templates.TemplateResponse(
        request,
        "admin/servico_form.html",
        page_context(
            request,
            title="Editar serviço",
            empresas=empresas,
            servico=servico,
            selected_empresa_id=servico.empresa_id,
            action_url=f"/admin/servicos/{servico_id}/editar",
        ),
    )


@admin_app.post("/servicos/{servico_id}/editar")
async def servico_edit_submit(request: Request, servico_id: int, db: Session = Depends(get_db), _: None = Depends(require_papel_admin)):
    form = await request.form()
    servico = load_servico(db, request, servico_id)
    empresa_id = _empresa_id_do_formulario(request, form)
    load_empresa(db, request, empresa_id)
    dados = form_namespace(form, empresa_id=empresa_id)
    erro = _erro_servico(dados)
    if erro:
        dados.id = servico.id
        return _form_servico_com_erro(request, db, dados, erro, f"/admin/servicos/{servico_id}/editar", "Editar serviço")
    _aplicar_dados_servico(servico, dados)
    db.commit()

    return RedirectResponse(url=f"/admin/servicos?empresa_id={empresa_id}&message=Serviço atualizado com sucesso.", status_code=303)


@admin_app.post("/servicos/{servico_id}/toggle")
async def servico_toggle(request: Request, servico_id: int, db: Session = Depends(get_db), _: None = Depends(require_papel_admin)):
    servico = load_servico(db, request, servico_id)
    servico.ativo = not servico.ativo
    db.commit()
    empresa_id = servico.empresa_id

    return RedirectResponse(url=f"/admin/servicos?empresa_id={empresa_id}&message=Status do serviço atualizado.", status_code=303)


@admin_app.post("/servicos/{servico_id}/excluir")
async def servico_delete(request: Request, servico_id: int, db: Session = Depends(get_db), _: None = Depends(require_papel_admin)):
    servico = load_servico(db, request, servico_id)
    servico.ativo = False
    servico.excluido_em = agora_utc()
    empresa_id = servico.empresa_id
    db.commit()

    return RedirectResponse(url=f"/admin/servicos?empresa_id={empresa_id}&message=Serviço excluído com sucesso.", status_code=303)


@admin_app.get("/conhecimento", response_class=HTMLResponse)
async def conhecimento_list(request: Request, db: Session = Depends(get_db), _: None = Depends(require_admin)):
    empresa_id = _query_empresa_id(request)
    empresas = _empresas_visiveis(db, request)
    entradas = listar_conhecimento(db, empresa_id)

    return templates.TemplateResponse(
        request,
        "admin/conhecimento_list.html",
        page_context(
            request,
            title="Base de conhecimento",
            empresas=empresas,
            entradas=entradas,
            selected_empresa_id=empresa_id,
        ),
    )


@admin_app.get("/conhecimento/novo", response_class=HTMLResponse)
async def conhecimento_new_page(request: Request, db: Session = Depends(get_db), _: None = Depends(require_papel_admin)):
    empresa_id = _query_empresa_id(request)
    empresas = _empresas_visiveis(db, request)

    return templates.TemplateResponse(
        request,
        "admin/conhecimento_form.html",
        page_context(
            request,
            title="Nova pergunta",
            empresas=empresas,
            entrada=None,
            selected_empresa_id=empresa_id,
            action_url="/admin/conhecimento/novo",
        ),
    )


@admin_app.post("/conhecimento/novo")
async def conhecimento_new_submit(request: Request, db: Session = Depends(get_db), _: None = Depends(require_papel_admin)):
    form = await request.form()
    empresa_id = _empresa_id_do_formulario(request, form)
    load_empresa(db, request, empresa_id)
    criar_conhecimento(
        db,
        empresa_id=empresa_id,
        categoria=parse_optional_str(form.get("categoria")),
        pergunta=(form.get("pergunta") or "").strip(),
        resposta=(form.get("resposta") or "").strip(),
        ativo=parse_bool(form.get("ativo")),
    )

    return RedirectResponse(url=f"/admin/conhecimento?empresa_id={empresa_id}&message=Pergunta criada com sucesso.", status_code=303)


@admin_app.get("/conhecimento/{conhecimento_id}/editar", response_class=HTMLResponse)
async def conhecimento_edit_page(request: Request, conhecimento_id: int, db: Session = Depends(get_db), _: None = Depends(require_papel_admin)):
    empresas = _empresas_visiveis(db, request)
    entrada = load_conhecimento(db, request, conhecimento_id)

    return templates.TemplateResponse(
        request,
        "admin/conhecimento_form.html",
        page_context(
            request,
            title="Editar pergunta",
            empresas=empresas,
            entrada=entrada,
            selected_empresa_id=entrada.empresa_id,
            action_url=f"/admin/conhecimento/{conhecimento_id}/editar",
        ),
    )


@admin_app.post("/conhecimento/{conhecimento_id}/editar")
async def conhecimento_edit_submit(request: Request, conhecimento_id: int, db: Session = Depends(get_db), _: None = Depends(require_papel_admin)):
    form = await request.form()
    entrada = load_conhecimento(db, request, conhecimento_id)
    empresa_id = _empresa_id_do_formulario(request, form)
    load_empresa(db, request, empresa_id)
    atualizar_conhecimento(
        entrada,
        categoria=parse_optional_str(form.get("categoria")),
        pergunta=(form.get("pergunta") or "").strip(),
        resposta=(form.get("resposta") or "").strip(),
        ativo=parse_bool(form.get("ativo")),
    )
    db.commit()

    return RedirectResponse(url=f"/admin/conhecimento?empresa_id={empresa_id}&message=Pergunta atualizada com sucesso.", status_code=303)


@admin_app.post("/conhecimento/{conhecimento_id}/toggle")
async def conhecimento_toggle(request: Request, conhecimento_id: int, db: Session = Depends(get_db), _: None = Depends(require_papel_admin)):
    entrada = load_conhecimento(db, request, conhecimento_id)
    entrada.ativo = not entrada.ativo
    db.commit()
    empresa_id = entrada.empresa_id

    return RedirectResponse(url=f"/admin/conhecimento?empresa_id={empresa_id}&message=Status atualizado.", status_code=303)


@admin_app.post("/conhecimento/{conhecimento_id}/excluir")
async def conhecimento_delete(request: Request, conhecimento_id: int, db: Session = Depends(get_db), _: None = Depends(require_papel_admin)):
    entrada = load_conhecimento(db, request, conhecimento_id)
    excluir_conhecimento(entrada)
    empresa_id = entrada.empresa_id
    db.commit()

    return RedirectResponse(url=f"/admin/conhecimento?empresa_id={empresa_id}&message=Pergunta excluída com sucesso.", status_code=303)


# ---------------------------------------------------------------------------
# Profissionais
# ---------------------------------------------------------------------------


def load_profissional(db, request: Request, profissional_id: int) -> Profissional:
    profissional = db.query(Profissional).filter(Profissional.id == profissional_id, Profissional.excluido_em.is_(None)).first()
    if not profissional:
        raise HTTPException(status_code=404, detail="profissional_nao_encontrado")
    _assert_acesso_empresa(request, profissional.empresa_id)
    return profissional


def _redirecionar_profissionais(empresa_id: int, mensagem: str | None = None, erro: str | None = None):
    query = f"empresa_id={empresa_id}"
    if mensagem:
        query += f"&message={quote(mensagem)}"
    if erro:
        query += f"&error={quote(erro)}"
    return RedirectResponse(url=f"/admin/profissionais?{query}", status_code=303)


@admin_app.get("/profissionais", response_class=HTMLResponse)
async def profissionais_list(request: Request, db: Session = Depends(get_db), _: None = Depends(require_admin)):
    empresas, empresa = _base_empresa_contexto(db, request, _query_empresa_id(request))
    profissionais = []
    if empresa:
        profissionais = (
            db.query(Profissional)
            .filter(Profissional.empresa_id == empresa.id, Profissional.excluido_em.is_(None))
            .order_by(Profissional.ativo.desc(), Profissional.nome.asc())
            .all()
        )
    return templates.TemplateResponse(
        request,
        "admin/profissionais_list.html",
        page_context(request, title="Profissionais", empresas=empresas, empresa=empresa, profissionais=profissionais),
    )


@admin_app.post("/profissionais/novo")
async def profissional_new_submit(request: Request, db: Session = Depends(get_db), _: None = Depends(require_papel_admin)):
    form = await request.form()
    empresa = load_empresa(db, request, _empresa_id_do_formulario(request, form))
    nome = (form.get("nome") or "").strip()[:80]
    if not nome:
        return _redirecionar_profissionais(empresa.id, erro="Informe o nome do profissional.")
    db.add(Profissional(empresa_id=empresa.id, nome=nome, ativo=True))
    db.commit()
    return _redirecionar_profissionais(empresa.id, mensagem=f"{nome} foi adicionado(a) à equipe.")


@admin_app.post("/profissionais/{profissional_id}/editar")
async def profissional_edit_submit(request: Request, profissional_id: int, db: Session = Depends(get_db), _: None = Depends(require_papel_admin)):
    profissional = load_profissional(db, request, profissional_id)
    form = await request.form()
    nome = (form.get("nome") or "").strip()[:80]
    if not nome:
        return _redirecionar_profissionais(profissional.empresa_id, erro="Informe o nome do profissional.")
    profissional.nome = nome
    db.commit()
    return _redirecionar_profissionais(profissional.empresa_id, mensagem="Nome atualizado.")


@admin_app.post("/profissionais/{profissional_id}/toggle")
async def profissional_toggle(request: Request, profissional_id: int, db: Session = Depends(get_db), _: None = Depends(require_papel_admin)):
    profissional = load_profissional(db, request, profissional_id)
    profissional.ativo = not profissional.ativo
    db.commit()
    estado = "volta a receber agendamentos" if profissional.ativo else "não recebe novos agendamentos"
    return _redirecionar_profissionais(profissional.empresa_id, mensagem=f"{profissional.nome} {estado}.")


@admin_app.post("/profissionais/{profissional_id}/excluir")
async def profissional_delete(request: Request, profissional_id: int, db: Session = Depends(get_db), _: None = Depends(require_papel_admin)):
    """Exclusão lógica: os agendamentos já feitos continuam mostrando quem atendeu."""
    profissional = load_profissional(db, request, profissional_id)
    profissional.ativo = False
    profissional.excluido_em = agora_utc()
    db.commit()
    return _redirecionar_profissionais(profissional.empresa_id, mensagem=f"{profissional.nome} foi removido(a) da equipe.")


# ---------------------------------------------------------------------------
# Agenda
# ---------------------------------------------------------------------------

PERIODOS_AGENDA = {"hoje": "Hoje", "proximos": "Próximos", "passados": "Anteriores", "todos": "Todos"}


@admin_app.get("/agendamentos", response_class=HTMLResponse)
async def agendamentos_list(request: Request, db: Session = Depends(get_db), _: None = Depends(require_admin)):
    empresa_id = _query_empresa_id(request)
    status = (request.query_params.get("status") or "").strip()
    data = (request.query_params.get("data") or "").strip()
    periodo = request.query_params.get("periodo") or ("todos" if data else "proximos")
    if periodo not in PERIODOS_AGENDA:
        periodo = "proximos"
    servico_id = parse_optional_int(request.query_params.get("servico_id"))
    cliente_id = parse_optional_int(request.query_params.get("cliente_id"))
    profissional_id = parse_optional_int(request.query_params.get("profissional_id"))

    empresas, empresa = _base_empresa_contexto(db, request, empresa_id)
    filtro_empresa = [Agendamento.empresa_id == empresa_id] if empresa_id else []
    servicos = (
        db.query(Servico)
        .filter(Servico.excluido_em.is_(None), *([Servico.empresa_id == empresa_id] if empresa_id else []))
        .order_by(Servico.ordem_exibicao.asc(), Servico.nome.asc())
        .all()
    )
    profissionais = profissionais_ativos(db, empresa.id) if empresa else []
    query = (
        db.query(
            Agendamento,
            Empresa.nome.label("empresa_nome"),
            Servico.nome.label("servico_nome"),
            ClienteFinal.nome.label("cliente_nome"),
            ClienteFinal.telefone.label("cliente_telefone"),
            Profissional.nome.label("profissional_nome"),
        )
        .join(Empresa, Agendamento.empresa_id == Empresa.id)
        .join(Servico, Agendamento.servico_id == Servico.id)
        .join(ClienteFinal, Agendamento.cliente_final_id == ClienteFinal.id)
        .outerjoin(Profissional, Agendamento.profissional_id == Profissional.id)
        .filter(*filtro_empresa)
    )

    agora = agora_local(empresa)
    inicio_hoje = datetime.combine(agora.date(), time.min)
    if periodo == "hoje":
        query = query.filter(Agendamento.data_hora >= inicio_hoje, Agendamento.data_hora < inicio_hoje + timedelta(days=1))
    elif periodo == "proximos":
        query = query.filter(Agendamento.data_hora >= inicio_hoje)
    elif periodo == "passados":
        query = query.filter(Agendamento.data_hora < inicio_hoje)
    data_obj = None
    if data:
        try:
            data_obj = date.fromisoformat(data)
        except ValueError:
            data_obj = None
        if data_obj:
            inicio_dia = datetime.combine(data_obj, time.min)
            query = query.filter(Agendamento.data_hora >= inicio_dia, Agendamento.data_hora < inicio_dia + timedelta(days=1))
    if status:
        query = query.filter(Agendamento.status == status)
    if servico_id:
        query = query.filter(Agendamento.servico_id == servico_id)
    if cliente_id:
        query = query.filter(Agendamento.cliente_final_id == cliente_id)
    if profissional_id:
        query = query.filter(Agendamento.profissional_id == profissional_id)

    ordem = Agendamento.data_hora.desc() if periodo in ("passados", "todos") else Agendamento.data_hora.asc()
    registros = query.order_by(ordem).limit(500).all()

    agendamentos = [
        {
            "id": item.Agendamento.id,
            "empresa_nome": item.empresa_nome,
            "servico_nome": item.servico_nome,
            "cliente_nome": item.cliente_nome,
            "cliente_telefone": item.cliente_telefone,
            "cliente_final_id": item.Agendamento.cliente_final_id,
            "profissional_nome": item.profissional_nome,
            "data_hora": item.Agendamento.data_hora,
            "status": item.Agendamento.status,
            "origem": ORIGENS_AGENDAMENTO.get(item.Agendamento.origem or "whatsapp", item.Agendamento.origem),
            "observacao": item.Agendamento.observacao,
            "futuro": item.Agendamento.data_hora > agora,
        }
        for item in registros
    ]

    return templates.TemplateResponse(
        request,
        "admin/agendamentos_list.html",
        page_context(
            request,
            title="Agenda",
            empresas=empresas,
            empresa=empresa,
            servicos=servicos,
            profissionais=profissionais,
            agendamentos=agendamentos,
            periodos=PERIODOS_AGENDA,
            selected_periodo=periodo,
            selected_empresa_id=empresa.id if empresa else empresa_id,
            selected_status=status,
            selected_data=data_obj.isoformat() if data_obj else "",
            selected_servico_id=servico_id,
            selected_cliente_id=cliente_id,
            selected_profissional_id=profissional_id,
            status_rotulo=_status_agendamento_rotulo,
        ),
    )


@admin_app.post("/agendamentos/{agendamento_id}/status")
async def agendamento_status_submit(request: Request, agendamento_id: int, db: Session = Depends(get_db), _: None = Depends(require_admin)):
    form = await request.form()
    status = (form.get("status") or "").strip()
    if not _agendamento_status_permitido(status):
        raise HTTPException(status_code=400, detail="status_invalido")

    agendamento = load_agendamento(db, request, agendamento_id)
    voltar = form.get("voltar") or f"/admin/agendamentos?empresa_id={agendamento.empresa_id}"
    if not voltar.startswith("/admin/"):
        voltar = "/admin/agendamentos"
    separador = "&" if "?" in voltar else "?"

    reativando = agendamento.status == "cancelado" and status in ("agendado", "confirmado")
    if reativando and agendamento.data_hora > agora_local(agendamento.empresa):
        # Reativar um cancelado não pode criar dois clientes no mesmo horário.
        validacao = validar_agendamento(
            db,
            agendamento.empresa,
            agendamento.servico,
            agendamento.data_hora,
            ignorar_agendamento_id=agendamento.id,
            profissional_id=agendamento.profissional_id,
            pelo_painel=True,
        )
        if not validacao.ok:
            return RedirectResponse(url=f"{voltar}{separador}error={quote('Não dá para reativar: ' + validacao.mensagem)}", status_code=303)

    agendamento.status = status
    if status == "cancelado":
        agendamento.cancelado_em = agora_utc()
        agendamento.motivo_cancelamento = agendamento.motivo_cancelamento or "Cancelado pela equipe"
    db.commit()

    return RedirectResponse(url=f"{voltar}{separador}message={quote('Agendamento atualizado com sucesso.')}", status_code=303)


def _contexto_form_agendamento(request, db, empresa: Empresa, params, agendamento: Agendamento | None = None, **extra):
    """Formulário de novo agendamento/remarcação: escolhe serviço, profissional e dia; lista os horários livres."""
    servicos = (
        db.query(Servico)
        .filter(Servico.empresa_id == empresa.id, Servico.ativo.is_(True), Servico.excluido_em.is_(None))
        .order_by(Servico.ordem_exibicao.asc(), Servico.nome.asc())
        .all()
    )
    profissionais = profissionais_ativos(db, empresa.id)
    servico_id = parse_optional_int(params.get("servico_id")) or (agendamento.servico_id if agendamento else None)
    servico = agendamento.servico if agendamento else next((s for s in servicos if s.id == servico_id), None)
    if "profissional_id" in params:
        profissional_id = parse_optional_int(params.get("profissional_id"))
    else:
        profissional_id = agendamento.profissional_id if agendamento else None
    if profissional_id not in {p.id for p in profissionais}:
        profissional_id = None
    try:
        dia = date.fromisoformat(params.get("data") or "")
    except ValueError:
        dia = agendamento.data_hora.date() if agendamento else agora_local(empresa).date()

    horarios = []
    if servico:
        horarios = obter_slots_disponiveis(
            db,
            empresa,
            servico,
            inicio_busca=datetime.combine(dia, time.min),
            dias_busca=0,
            limite=500,
            profissional_id=profissional_id,
            ignorar_agendamento_id=agendamento.id if agendamento else None,
        )
    contexto = page_context(
        request,
        empresa=empresa,
        servicos=servicos,
        servico=servico,
        profissionais=profissionais,
        profissional_id=profissional_id,
        dia=dia,
        horarios=horarios,
        agendamento=agendamento,
        dados={
            "nome": (params.get("nome") or "").strip(),
            "telefone": (params.get("telefone") or "").strip(),
            "email": (params.get("email") or "").strip(),
            "observacao": (params.get("observacao") or "").strip(),
            "horario": (params.get("horario") or "").strip(),
        },
    )
    contexto.update(extra)
    return contexto


def _empresa_da_agenda(db, request: Request) -> Empresa | None:
    _, empresa = _base_empresa_contexto(db, request, _query_empresa_id(request))
    return empresa


@admin_app.get("/agendamentos/novo", response_class=HTMLResponse)
async def agendamento_new_page(request: Request, db: Session = Depends(get_db), _: None = Depends(require_admin)):
    empresa = _empresa_da_agenda(db, request)
    if not empresa:
        return RedirectResponse(url="/admin/agendamentos?error=Escolha uma empresa para lançar o agendamento.", status_code=303)
    contexto = _contexto_form_agendamento(request, db, empresa, request.query_params, title="Novo agendamento")
    return templates.TemplateResponse(request, "admin/agendamento_form.html", contexto)


@admin_app.post("/agendamentos/novo", response_class=HTMLResponse)
async def agendamento_new_submit(request: Request, db: Session = Depends(get_db), _: None = Depends(require_admin)):
    empresa = _empresa_da_agenda(db, request)
    if not empresa:
        return RedirectResponse(url="/admin/agendamentos", status_code=303)
    form = await request.form()
    contexto = _contexto_form_agendamento(request, db, empresa, form, title="Novo agendamento")
    dados = contexto["dados"]
    telefone = normalizar_telefone(dados["telefone"])

    erro = None
    inicio = None
    try:
        inicio = datetime.combine(contexto["dia"], time.fromisoformat(dados["horario"]))
    except ValueError:
        erro = "Escolha um horário."
    if not contexto["servico"]:
        erro = "Escolha o serviço."
    elif not telefone_valido(telefone):
        erro = "Informe o telefone do cliente com DDD."
    elif dados["email"] and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", dados["email"]):
        erro = "E-mail do cliente inválido."
    if erro:
        return templates.TemplateResponse(request, "admin/agendamento_form.html", {**contexto, "error": erro}, status_code=400)

    agendamento, validacao = agendar_servico(
        db,
        empresa,
        contexto["servico"],
        telefone,
        inicio,
        profissional_id=contexto["profissional_id"],
        nome=dados["nome"] or None,
        email=dados["email"].lower() or None,
        origem="painel",
        observacao=dados["observacao"][:500] or None,
        pelo_painel=True,
    )
    if not agendamento:
        contexto = _contexto_form_agendamento(request, db, empresa, form, title="Novo agendamento", error=validacao.mensagem)
        return templates.TemplateResponse(request, "admin/agendamento_form.html", contexto, status_code=409)

    data = agendamento.data_hora.date().isoformat()
    return RedirectResponse(
        url=f"/admin/agendamentos?empresa_id={empresa.id}&data={data}&message={quote('Agendamento criado.')}", status_code=303
    )


@admin_app.get("/agendamentos/{agendamento_id}/remarcar", response_class=HTMLResponse)
async def agendamento_remarcar_page(request: Request, agendamento_id: int, db: Session = Depends(get_db), _: None = Depends(require_admin)):
    agendamento = load_agendamento(db, request, agendamento_id)
    contexto = _contexto_form_agendamento(
        request, db, agendamento.empresa, request.query_params, agendamento=agendamento, title="Remarcar agendamento"
    )
    return templates.TemplateResponse(request, "admin/agendamento_form.html", contexto)


@admin_app.post("/agendamentos/{agendamento_id}/remarcar", response_class=HTMLResponse)
async def agendamento_remarcar_submit(request: Request, agendamento_id: int, db: Session = Depends(get_db), _: None = Depends(require_admin)):
    agendamento = load_agendamento(db, request, agendamento_id)
    form = await request.form()
    contexto = _contexto_form_agendamento(request, db, agendamento.empresa, form, agendamento=agendamento, title="Remarcar agendamento")
    try:
        inicio = datetime.combine(contexto["dia"], time.fromisoformat(contexto["dados"]["horario"]))
    except ValueError:
        return templates.TemplateResponse(request, "admin/agendamento_form.html", {**contexto, "error": "Escolha um horário."}, status_code=400)

    resultado, validacao = reagendar_agendamento(
        db, agendamento.empresa, agendamento, inicio, profissional_id=contexto["profissional_id"], pelo_painel=True
    )
    if not resultado:
        return templates.TemplateResponse(request, "admin/agendamento_form.html", {**contexto, "error": validacao.mensagem}, status_code=409)

    data = resultado.data_hora.date().isoformat()
    return RedirectResponse(
        url=f"/admin/agendamentos?empresa_id={resultado.empresa_id}&data={data}&message={quote('Agendamento remarcado.')}",
        status_code=303,
    )


@admin_app.get("/clientes", response_class=HTMLResponse)
async def clientes_list(request: Request, db: Session = Depends(get_db), _: None = Depends(require_admin)):
    empresa_id = _query_empresa_id(request)
    q = (request.query_params.get("q") or "").strip()
    sort = (request.query_params.get("sort") or "recente").strip()

    empresas, empresa = _base_empresa_contexto(db, request, empresa_id)
    query = (
        db.query(
            ClienteFinal,
            Empresa.nome.label("empresa_nome"),
            func.count(Agendamento.id).label("agendamentos_count"),
            func.max(Agendamento.data_hora).label("ultimo_atendimento"),
        )
        .join(Empresa, ClienteFinal.empresa_id == Empresa.id)
        .outerjoin(Agendamento, Agendamento.cliente_final_id == ClienteFinal.id)
        .filter(*([ClienteFinal.empresa_id == empresa_id] if empresa_id else []))
        .group_by(ClienteFinal.id, Empresa.nome)
    )
    if q:
        like = f"%{q}%"
        query = query.filter(or_(ClienteFinal.nome.ilike(like), ClienteFinal.telefone.ilike(like)))

    if sort == "nome":
        query = query.order_by(ClienteFinal.nome.asc())
    elif sort == "agendamentos":
        query = query.order_by(func.count(Agendamento.id).desc(), ClienteFinal.nome.asc())
    elif sort == "ultimo":
        query = query.order_by(func.max(Agendamento.data_hora).desc().nullslast())
    else:
        query = query.order_by(ClienteFinal.criado_em.desc())

    registros = query.all()

    clientes = [
        {
            "id": item.ClienteFinal.id,
            "empresa_id": item.ClienteFinal.empresa_id,
            "empresa_nome": item.empresa_nome,
            "nome": item.ClienteFinal.nome,
            "telefone": item.ClienteFinal.telefone,
            "agendamentos_count": item.agendamentos_count,
            "ultimo_atendimento": item.ultimo_atendimento,
            "criado_em": item.ClienteFinal.criado_em,
        }
        for item in registros
    ]

    return templates.TemplateResponse(
        request,
        "admin/clientes_list.html",
        page_context(
            request,
            title="Clientes",
            empresas=empresas,
            clientes=clientes,
            selected_empresa_id=empresa.id if empresa else empresa_id,
            selected_sort=sort,
            search_q=q,
        ),
    )


@admin_app.get("/clientes/novo", response_class=HTMLResponse)
async def cliente_new_page(request: Request, db: Session = Depends(get_db), _: None = Depends(require_admin)):
    empresa_id = _query_empresa_id(request)
    empresas, empresa = _base_empresa_contexto(db, request, empresa_id)

    return templates.TemplateResponse(
        request,
        "admin/cliente_form.html",
        page_context(
            request,
            title="Novo cliente",
            empresas=empresas,
            cliente=None,
            selected_empresa_id=empresa.id if empresa else empresa_id,
            action_url="/admin/clientes/novo",
        ),
    )


@admin_app.post("/clientes/novo")
async def cliente_new_submit(request: Request, db: Session = Depends(get_db), _: None = Depends(require_admin)):
    form = await request.form()
    empresa_id = _empresa_id_do_formulario(request, form)
    empresa = load_empresa(db, request, empresa_id)
    nome = parse_optional_str(form.get("nome"))
    telefone = _normalizar_telefone(form.get("telefone"))
    email = parse_optional_str(form.get("email"))

    erro = None
    if not telefone:
        erro = "Informe um telefone válido."
    elif db.query(ClienteFinal).filter_by(empresa_id=empresa.id, telefone=telefone).first():
        erro = "Já existe um cliente com esse telefone para essa empresa."

    if erro:
        empresas, _ = _base_empresa_contexto(db, request, empresa_id)
        return templates.TemplateResponse(
            request,
            "admin/cliente_form.html",
            page_context(
                request,
                title="Novo cliente",
                empresas=empresas,
                cliente=SimpleNamespace(nome=nome, telefone=form.get("telefone") or "", email=email or ""),
                selected_empresa_id=empresa_id,
                action_url="/admin/clientes/novo",
                error=erro,
            ),
            status_code=400,
        )

    cliente = ClienteFinal(empresa_id=empresa.id, telefone=telefone, nome=nome, email=email)
    db.add(cliente)
    db.commit()
    db.refresh(cliente)

    return RedirectResponse(url=f"/admin/clientes/{cliente.id}?message=Cliente cadastrado com sucesso.", status_code=303)


@admin_app.get("/clientes/{cliente_id}", response_class=HTMLResponse)
async def cliente_detail(request: Request, cliente_id: int, db: Session = Depends(get_db), _: None = Depends(require_admin)):
    cliente = load_cliente(db, request, cliente_id)
    filtro_empresa_id = _query_empresa_id(request)
    if filtro_empresa_id and cliente.empresa_id != filtro_empresa_id:
        raise HTTPException(status_code=404, detail="cliente_nao_encontrado")

    empresa = load_empresa(db, request, cliente.empresa_id)
    agendamentos = (
        db.query(Agendamento)
        .options(joinedload(Agendamento.servico))
        .filter_by(cliente_final_id=cliente.id)
        .order_by(Agendamento.data_hora.desc())
        .all()
    )
    solicitacoes = (
        db.query(SolicitacaoAtendimento)
        .filter_by(cliente_id=cliente.id)
        .order_by(SolicitacaoAtendimento.criado_em.desc())
        .all()
    )

    return templates.TemplateResponse(
        request,
        "admin/cliente_detail.html",
        page_context(
            request,
            title=f"Cliente - {cliente.nome or cliente.telefone}",
            cliente=cliente,
            empresa=empresa,
            agendamentos=agendamentos,
            solicitacoes=solicitacoes,
        ),
    )


@admin_app.post("/clientes/{cliente_id}/email")
async def cliente_email_submit(request: Request, cliente_id: int, db: Session = Depends(get_db), _: None = Depends(require_admin)):
    cliente = load_cliente(db, request, cliente_id)
    form = await request.form()
    cliente.email = parse_optional_str(form.get("email"))
    db.commit()

    return RedirectResponse(url=f"/admin/clientes/{cliente.id}?message=E-mail atualizado com sucesso.", status_code=303)


@admin_app.get("/solicitacoes-atendimento", response_class=HTMLResponse)
async def solicitacoes_atendimento_list(request: Request, db: Session = Depends(get_db), _: None = Depends(require_admin)):
    empresa_id = _query_empresa_id(request)
    empresas = _empresas_visiveis(db, request)
    if not empresa_id and len(empresas) == 1:
        empresa_id = empresas[0].id

    registros = []
    if empresa_id:
        query = (
            db.query(
                SolicitacaoAtendimento,
                Empresa.nome.label("empresa_nome"),
                ClienteFinal.nome.label("cliente_nome"),
                ClienteFinal.telefone.label("cliente_telefone"),
            )
            .join(Empresa, SolicitacaoAtendimento.empresa_id == Empresa.id)
            .outerjoin(ClienteFinal, SolicitacaoAtendimento.cliente_id == ClienteFinal.id)
            .filter(SolicitacaoAtendimento.empresa_id == empresa_id)
            .filter(SolicitacaoAtendimento.status == STATUS_PENDENTE)
            .order_by(SolicitacaoAtendimento.criado_em.desc(), SolicitacaoAtendimento.id.desc())
        )
        registros = query.all()

    solicitacoes = [
        {
            "id": item.SolicitacaoAtendimento.id,
            "empresa_id": item.SolicitacaoAtendimento.empresa_id,
            "empresa_nome": item.empresa_nome,
            "cliente_id": item.SolicitacaoAtendimento.cliente_id,
            "cliente_nome": item.cliente_nome,
            "cliente_telefone": item.cliente_telefone,
            "nome": item.SolicitacaoAtendimento.nome,
            "mensagem": item.SolicitacaoAtendimento.mensagem,
            "status": item.SolicitacaoAtendimento.status,
            "criado_em": item.SolicitacaoAtendimento.criado_em,
        }
        for item in registros
    ]

    return templates.TemplateResponse(
        request,
        "admin/solicitacoes_atendimento_list.html",
        page_context(
            request,
            title="Solicitações de Atendimento",
            empresas=empresas,
            solicitacoes=solicitacoes,
            selected_empresa_id=empresa_id,
        ),
    )


@admin_app.post("/solicitacoes-atendimento/{solicitacao_id}/status")
async def solicitacao_atendimento_status_submit(request: Request, solicitacao_id: int, db: Session = Depends(get_db), _: None = Depends(require_admin)):
    form = await request.form()
    status = (form.get("status") or "").strip()

    if status not in {STATUS_EM_ATENDIMENTO, STATUS_FINALIZADO}:
        raise HTTPException(status_code=400, detail="status_invalido")

    solicitacao = load_solicitacao(db, request, solicitacao_id)
    atualizar_status_solicitacao_atendimento(db, solicitacao, status)

    mensagem = "Solicitação atualizada com sucesso."
    return RedirectResponse(
        url=f"/admin/solicitacoes-atendimento?empresa_id={solicitacao.empresa_id}&message={mensagem}",
        status_code=303,
    )


@admin_app.get("/insights", response_class=HTMLResponse)
async def insights_page(request: Request, db: Session = Depends(get_db), _: None = Depends(require_admin)):
    empresa_id = _query_empresa_id(request)
    empresas, empresa = _base_empresa_contexto(db, request, empresa_id)
    frases = gerar_insights(db, empresa.id if empresa else empresa_id)

    return templates.TemplateResponse(
        request,
        "admin/insights.html",
        page_context(
            request,
            title="Insights",
            empresas=empresas,
            selected_empresa_id=empresa.id if empresa else empresa_id,
            insights=frases,
        ),
    )


DIAS_INATIVIDADE_PERMITIDOS = (30, 60, 90, 180)


@admin_app.get("/clientes-inativos", response_class=HTMLResponse)
async def clientes_inativos_page(request: Request, db: Session = Depends(get_db), _: None = Depends(require_admin)):
    empresa_id = _query_empresa_id(request)
    try:
        dias = int(request.query_params.get("dias") or 90)
    except ValueError:
        dias = 90
    if dias not in DIAS_INATIVIDADE_PERMITIDOS:
        dias = 90

    empresas, empresa = _base_empresa_contexto(db, request, empresa_id)
    clientes = listar_clientes_inativos(db, empresa.id if empresa else empresa_id, dias)

    return templates.TemplateResponse(
        request,
        "admin/clientes_inativos.html",
        page_context(
            request,
            title="Clientes inativos",
            empresas=empresas,
            selected_empresa_id=empresa.id if empresa else empresa_id,
            clientes=clientes,
            dias_opcoes=DIAS_INATIVIDADE_PERMITIDOS,
            selected_dias=dias,
        ),
    )


@admin_app.get("/configuracoes", response_class=HTMLResponse)
async def configuracoes_page(request: Request, db: Session = Depends(get_db), _: None = Depends(require_superadmin)):
    config = obter_configuracao(db)

    return templates.TemplateResponse(
        request,
        "admin/configuracoes.html",
        page_context(
            request,
            title="Configurações",
            config=config,
            meta_token_configurado=bool(config.meta_token),
            ai_api_key_configurada=bool(config.ai_api_key),
            resend_api_key_configurada=bool(config.resend_api_key),
        ),
    )


@admin_app.post("/configuracoes")
async def configuracoes_submit(request: Request, db: Session = Depends(get_db), _: None = Depends(require_superadmin)):
    form = await request.form()
    campos = {
        "meta_phone_number_id": parse_optional_str(form.get("meta_phone_number_id")),
        "meta_business_id": parse_optional_str(form.get("meta_business_id")),
        "lembrete_antecedencia_horas": parse_optional_int(form.get("lembrete_antecedencia_horas")) or 24,
        "lembrete_intervalo_minutos": parse_optional_int(form.get("lembrete_intervalo_minutos")) or 15,
        "email_from_endereco": parse_optional_str(form.get("email_from_endereco")),
        "email_from_nome": parse_optional_str(form.get("email_from_nome")),
        "ai_enabled": parse_bool(form.get("ai_enabled")),
        "ai_provider": (form.get("ai_provider") or "openai").strip(),
        "ai_model": (form.get("ai_model") or "gpt-4o-mini").strip(),
        "ai_timeout_segundos": parse_optional_float(form.get("ai_timeout_segundos")) or 6.0,
        "ai_cache_ttl_segundos": parse_optional_int(form.get("ai_cache_ttl_segundos")) or 600,
    }

    meta_token_novo = (form.get("meta_token") or "").strip()
    if meta_token_novo:
        campos["meta_token"] = meta_token_novo

    ai_api_key_novo = (form.get("ai_api_key") or "").strip()
    if ai_api_key_novo:
        campos["ai_api_key"] = ai_api_key_novo

    resend_api_key_novo = (form.get("resend_api_key") or "").strip()
    if resend_api_key_novo:
        campos["resend_api_key"] = resend_api_key_novo

    atualizar_configuracao(db, **campos)

    return RedirectResponse(url="/admin/configuracoes?message=Configurações atualizadas com sucesso.", status_code=303)


@admin_app.get("/usuarios", response_class=HTMLResponse)
async def usuarios_list(request: Request, db: Session = Depends(get_db), _: None = Depends(require_papel_admin)):
    empresa_id = _query_empresa_id(request)
    empresas = _empresas_visiveis(db, request)
    if not empresa_id and len(empresas) == 1:
        empresa_id = empresas[0].id
    usuarios = listar_usuarios(db, empresa_id)

    return templates.TemplateResponse(
        request,
        "admin/usuarios_list.html",
        page_context(
            request,
            title="Usuários",
            empresas=empresas,
            usuarios=usuarios,
            selected_empresa_id=empresa_id,
        ),
    )


@admin_app.get("/usuarios/novo", response_class=HTMLResponse)
async def usuario_new_page(request: Request, db: Session = Depends(get_db), _: None = Depends(require_papel_admin)):
    empresa_id = _query_empresa_id(request)
    empresas = _empresas_visiveis(db, request)

    return templates.TemplateResponse(
        request,
        "admin/usuario_form.html",
        page_context(
            request,
            title="Novo usuário",
            empresas=empresas,
            usuario=None,
            selected_empresa_id=empresa_id,
            action_url="/admin/usuarios/novo",
        ),
    )


@admin_app.post("/usuarios/novo")
async def usuario_new_submit(request: Request, db: Session = Depends(get_db), _: None = Depends(require_papel_admin)):
    form = await request.form()
    empresa_id = _empresa_id_do_formulario(request, form)
    load_empresa(db, request, empresa_id)
    nome = (form.get("nome") or "").strip()
    email = (form.get("email") or "").strip().lower()
    senha = form.get("senha") or ""
    papel = (form.get("papel") or PAPEL_OPERADOR).strip()

    erro = None
    if not nome:
        erro = "Informe o nome."
    elif not email:
        erro = "Informe o e-mail."
    elif len(senha) < 8:
        erro = "A senha deve ter pelo menos 8 caracteres."
    elif papel not in {PAPEL_ADMIN, PAPEL_OPERADOR}:
        erro = "Papel inválido."

    if not erro:
        try:
            criar_usuario(db, empresa_id=empresa_id, nome=nome, email=email, senha=senha, papel=papel)
        except IntegrityError:
            db.rollback()
            erro = "Já existe um usuário com esse e-mail."

    if erro:
        empresas = _empresas_visiveis(db, request)
        return templates.TemplateResponse(
            request,
            "admin/usuario_form.html",
            page_context(
                request,
                title="Novo usuário",
                empresas=empresas,
                usuario=SimpleNamespace(nome=nome, email=email, papel=papel, ativo=True),
                selected_empresa_id=empresa_id,
                action_url="/admin/usuarios/novo",
                error=erro,
            ),
            status_code=400,
        )

    return RedirectResponse(url=f"/admin/usuarios?empresa_id={empresa_id}&message=Usuário criado com sucesso.", status_code=303)


@admin_app.get("/usuarios/{usuario_id}/editar", response_class=HTMLResponse)
async def usuario_edit_page(request: Request, usuario_id: int, db: Session = Depends(get_db), _: None = Depends(require_papel_admin)):
    empresas = _empresas_visiveis(db, request)
    usuario = load_usuario(db, request, usuario_id)

    return templates.TemplateResponse(
        request,
        "admin/usuario_form.html",
        page_context(
            request,
            title="Editar usuário",
            empresas=empresas,
            usuario=usuario,
            selected_empresa_id=usuario.empresa_id,
            action_url=f"/admin/usuarios/{usuario_id}/editar",
        ),
    )


@admin_app.post("/usuarios/{usuario_id}/editar")
async def usuario_edit_submit(request: Request, usuario_id: int, db: Session = Depends(get_db), _: None = Depends(require_papel_admin)):
    form = await request.form()
    usuario = load_usuario(db, request, usuario_id)
    nome = (form.get("nome") or "").strip()
    papel = (form.get("papel") or PAPEL_OPERADOR).strip()
    ativo = parse_bool(form.get("ativo"))
    nova_senha = form.get("senha") or ""

    erro = None
    if not nome:
        erro = "Informe o nome."
    elif papel not in {PAPEL_ADMIN, PAPEL_OPERADOR}:
        erro = "Papel inválido."
    elif nova_senha and len(nova_senha) < 8:
        erro = "A senha deve ter pelo menos 8 caracteres."

    if erro:
        empresas = _empresas_visiveis(db, request)
        return templates.TemplateResponse(
            request,
            "admin/usuario_form.html",
            page_context(
                request,
                title="Editar usuário",
                empresas=empresas,
                usuario=usuario,
                selected_empresa_id=usuario.empresa_id,
                action_url=f"/admin/usuarios/{usuario_id}/editar",
                error=erro,
            ),
            status_code=400,
        )

    atualizar_usuario(db, usuario, nome=nome, papel=papel, ativo=ativo, nova_senha=nova_senha or None)

    return RedirectResponse(url=f"/admin/usuarios?empresa_id={usuario.empresa_id}&message=Usuário atualizado com sucesso.", status_code=303)


@admin_app.post("/usuarios/{usuario_id}/toggle")
async def usuario_toggle(request: Request, usuario_id: int, db: Session = Depends(get_db), _: None = Depends(require_papel_admin)):
    usuario = load_usuario(db, request, usuario_id)
    if request.session.get("usuario_id") == usuario.id:
        raise HTTPException(status_code=400, detail="nao_e_possivel_desativar_a_propria_conta")
    usuario.ativo = not usuario.ativo
    db.commit()
    empresa_id = usuario.empresa_id

    return RedirectResponse(url=f"/admin/usuarios?empresa_id={empresa_id}&message=Status do usuário atualizado.", status_code=303)
