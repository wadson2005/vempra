import asyncio
import logging
import re
from contextlib import suppress
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.middleware.sessions import SessionMiddleware
from starlette.templating import Jinja2Templates

from admin import admin_app
from core.config import settings
from core.database import SessionLocal, get_db
from core.models import DIAS_TESTE_GRATIS, UsuarioPainel
from publico import manifesto_pwa
from publico import router as publico_router
from core.rate_limit import excedeu_limite, ip_do_cliente
from core.schema import ensure_schema
from services.assinatura import PRECO_MENSAL_FORMATADO
from services.baixa import concluir_atendimentos_passados, enviar_resumos_do_dia
from services.configuracoes import obter_configuracao
from services.convites import enviar_convites_de_retorno
from services.lembretes import enviar_lembretes_pendentes
from services.usuarios import PAPEL_OPERADOR, criar_usuario

logger = logging.getLogger(__name__)

TOKEN_NA_URL_REGEX = re.compile(r"(token=)[^&\s]+")


def mascarar_token_no_log_de_acesso(record: logging.LogRecord) -> bool:
    """Troca o valor de `token=` por `***` nas linhas do log de acesso do Uvicorn.

    O token de redefinição de senha vai na query string (`/admin/redefinir-senha?token=`)
    e o log de acesso grava a URL completa — sem isso, quem lesse o log poderia
    trocar a senha de outra pessoa.
    """
    if isinstance(record.args, tuple):
        record.args = tuple(
            TOKEN_NA_URL_REGEX.sub(r"\1***", arg) if isinstance(arg, str) else arg for arg in record.args
        )
    return True


logging.getLogger("uvicorn.access").addFilter(mascarar_token_no_log_de_acesso)

BASE_DIR = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))

EMAIL_REGEX = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(SessionMiddleware, secret_key=settings.session_secret_key, same_site="lax", https_only=True)
app.mount("/admin", admin_app)
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")
app.include_router(publico_router)


@app.middleware("http")
async def cabecalhos_de_seguranca(request: Request, call_next):
    resposta = await call_next(request)
    resposta.headers.setdefault("X-Content-Type-Options", "nosniff")
    resposta.headers.setdefault("X-Frame-Options", "DENY")
    # Links autenticados pela URL (/agendamento/<token>, /falta/<token>) não podem vazar por Referer.
    politica = "no-referrer" if request.url.path.startswith(("/agendamento/", "/falta/")) else "strict-origin-when-cross-origin"
    resposta.headers.setdefault("Referrer-Policy", politica)
    if request.url.scheme == "https":
        resposta.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
    return resposta


def _validar_conta_form(form) -> tuple[dict[str, str], dict]:
    erros: dict[str, str] = {}
    dados = {
        "nome": (form.get("nome") or "").strip(),
        "email": (form.get("email") or "").strip().lower(),
    }
    senha = form.get("senha") or ""

    if not dados["nome"]:
        erros["nome"] = "Informe seu nome."
    if not dados["email"]:
        erros["email"] = "Informe seu e-mail."
    elif not EMAIL_REGEX.fullmatch(dados["email"]):
        erros["email"] = "Informe um e-mail válido."
    if len(senha) < 8:
        erros["senha"] = "A senha deve ter pelo menos 8 caracteres."

    dados["senha"] = senha
    return erros, dados


def _autenticar_sessao(request: Request, usuario: UsuarioPainel) -> None:
    request.session["admin_authenticated"] = True
    request.session["admin_username"] = usuario.nome
    request.session["is_superadmin"] = False
    request.session["usuario_id"] = usuario.id
    request.session["usuario_empresa_id"] = usuario.empresa_id
    request.session["usuario_papel"] = usuario.papel


@app.get("/", response_class=HTMLResponse)
async def raiz(request: Request):
    if request.session.get("admin_authenticated"):
        return RedirectResponse(url="/admin/dashboard", status_code=303)
    return templates.TemplateResponse(
        request,
        "site/landing.html",
        {"request": request, "preco_mensal": PRECO_MENSAL_FORMATADO, "dias_teste": DIAS_TESTE_GRATIS},
    )


@app.get("/onboarding", response_class=HTMLResponse)
async def onboarding_inicio(request: Request):
    if request.session.get("admin_authenticated"):
        return RedirectResponse(url="/admin/dashboard", status_code=303)

    return templates.TemplateResponse(
        request,
        "onboarding/setup.html",
        {"request": request, "title": "Criar minha conta", "draft": {}, "errors": {}},
    )


@app.post("/onboarding")
async def onboarding_submit(request: Request, db: Session = Depends(get_db)):
    if excedeu_limite(f"ratelimit:onboarding:{ip_do_cliente(request)}", limite=5, janela_segundos=60):
        return templates.TemplateResponse(
            request,
            "onboarding/setup.html",
            {
                "request": request,
                "title": "Criar minha conta",
                "draft": {},
                "errors": {"geral": "Muitas tentativas. Aguarde um minuto e tente novamente."},
            },
            status_code=429,
        )

    form = await request.form()
    erros, dados = _validar_conta_form(form)

    if not erros.get("email") and db.query(UsuarioPainel.id).filter_by(email=dados["email"]).first():
        erros["email"] = "Já existe uma conta com esse e-mail."

    if erros:
        return templates.TemplateResponse(
            request,
            "onboarding/setup.html",
            {"request": request, "title": "Criar minha conta", "draft": dados, "errors": erros},
            status_code=400,
        )

    try:
        usuario = criar_usuario(db, nome=dados["nome"], email=dados["email"], senha=dados["senha"], papel=PAPEL_OPERADOR)
    except IntegrityError:
        db.rollback()
        logger.exception("Conflito ao criar conta (email=%s)", dados["email"])
        return templates.TemplateResponse(
            request,
            "onboarding/setup.html",
            {
                "request": request,
                "title": "Criar minha conta",
                "draft": dados,
                "errors": {"email": "Já existe uma conta com esse e-mail."},
            },
            status_code=400,
        )

    _autenticar_sessao(request, usuario)

    return RedirectResponse(url="/admin/dashboard", status_code=303)


@app.get("/favicon.ico", include_in_schema=False)
async def favicon():
    # Navegadores e robôs pedem /favicon.ico mesmo quando a página indica o ícone SVG.
    return FileResponse(BASE_DIR / "static" / "favicon.ico", media_type="image/x-icon", headers={"Cache-Control": "public, max-age=604800"})


@app.get("/painel.webmanifest", include_in_schema=False)
async def painel_manifesto():
    return manifesto_pwa("Vempra · Painel", "/admin/dashboard", "/admin/", "#0b3b4f", "#f5f7fb")


@app.get("/sw.js", include_in_schema=False)
async def service_worker():
    # Servido na raiz para valer para o painel e para as páginas de agendamento.
    return FileResponse(BASE_DIR / "static" / "sw.js", media_type="application/javascript", headers={"Cache-Control": "no-cache"})


@app.get("/offline", response_class=HTMLResponse, include_in_schema=False)
async def sem_conexao(request: Request):
    return templates.TemplateResponse(request, "site/offline.html", {"request": request})


@app.get("/healthz")
async def healthz():
    return {"status": "ok"}


@app.get("/readyz")
async def readyz(db: Session = Depends(get_db)):
    try:
        db.execute(text("SELECT 1"))
    except Exception as exc:
        raise HTTPException(status_code=503, detail="servico_indisponivel") from exc

    return {"status": "ok", "database": "ok"}


_lembretes_task: asyncio.Task | None = None


async def _loop_lembretes():
    """Laço de fundo: lembretes, baixa automática, convites de retorno e resumo do dia, cada um com o próprio tratamento de erro."""
    while True:
        db = SessionLocal()
        intervalo_minutos = settings.lembrete_intervalo_minutos
        try:
            try:
                intervalo_minutos = obter_configuracao(db).lembrete_intervalo_minutos
                enviados = await enviar_lembretes_pendentes(db)
                if enviados:
                    logger.info("Lembretes automáticos enviados: %s", enviados)
            except Exception:
                db.rollback()
                logger.exception("Falha no ciclo de lembretes automáticos")
            try:
                concluidos = concluir_atendimentos_passados(db)
                if concluidos:
                    logger.info("Atendimentos concluídos automaticamente: %s", concluidos)
            except Exception:
                db.rollback()
                logger.exception("Falha na baixa automática dos atendimentos")
            try:
                convites = await enviar_convites_de_retorno(db)
                if convites:
                    logger.info("Convites de retorno enviados: %s", convites)
            except Exception:
                db.rollback()
                logger.exception("Falha no envio dos convites de retorno")
            try:
                resumos = await enviar_resumos_do_dia(db)
                if resumos:
                    logger.info("Resumos do dia enviados: %s", resumos)
            except Exception:
                db.rollback()
                logger.exception("Falha no envio dos resumos do dia")
        finally:
            db.close()
        await asyncio.sleep(intervalo_minutos * 60)


@app.on_event("startup")
async def startup_schema():
    ensure_schema()
    global _lembretes_task
    if settings.tarefas_automaticas:
        _lembretes_task = asyncio.create_task(_loop_lembretes())


@app.on_event("shutdown")
async def shutdown_lembretes():
    if _lembretes_task is not None:
        _lembretes_task.cancel()
        with suppress(asyncio.CancelledError):
            await _lembretes_task
