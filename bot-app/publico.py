"""Página pública de agendamento (`/agendar/<link>`) e autoatendimento do cliente (`/agendamento/<token>`).

Tudo é renderizado no servidor, em etapas por links e formulários simples
(serviço → profissional → dia → horário → dados): funciona em qualquer celular,
sem depender de JavaScript, e é navegável por leitor de tela.
"""

from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from sqlalchemy.orm import Session
from starlette.templating import Jinja2Templates

from core.config import settings
from core.database import get_db
from core.models import STATUS_ATIVOS, Agendamento, ClienteFinal, Empresa, Servico
from core.rate_limit import excedeu_limite, ip_do_cliente
from core.security import id_do_token_descadastro, id_do_token_falta, id_do_token_gestao, ids_do_token_retorno
from core.tempo import agora_local, agora_utc
from services.agenda import (
    agendar_servico,
    alterar_situacao,
    cancelar_agendamento,
    dia_aberto,
    obter_slots_disponiveis,
    profissionais_ativos,
    reagendar_agendamento,
)
from services.baixa import pode_marcar_falta_pelo_link
from services.calendario import gerar_ics, link_google_agenda
from services.convites import oferecer_vaga
from services.notificacoes import avisar_agendamento, link_gestao
from services.retorno import habito_do_cliente, horarios_sugeridos, profissional_do_habito
from services.texto_utils import normalizar_telefone, telefone_valido

BASE_DIR = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))
router = APIRouter()

DIAS_AGENDA_ONLINE = 30
LIMITE_AGENDAMENTOS_FUTUROS_POR_TELEFONE = 3
EMAIL_REGEX = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
DIAS_SEMANA = ("seg", "ter", "qua", "qui", "sex", "sáb", "dom")
DIAS_SEMANA_LONGOS = ("segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira", "sábado", "domingo")
MESES = ("jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez")


def data_por_extenso(dia: date) -> str:
    return f"{DIAS_SEMANA_LONGOS[dia.weekday()]}, {dia.day:02d}/{dia.month:02d}"


def preco_formatado(valor) -> str | None:
    if valor is None:
        return None
    return "R$ " + f"{valor:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def qs(**params) -> str:
    """Query string só com os parâmetros preenchidos (mantém "0" = sem preferência de profissional)."""
    return urlencode({chave: str(valor) for chave, valor in params.items() if valor not in (None, "")})


templates.env.globals.update(data_por_extenso=data_por_extenso, preco_formatado=preco_formatado, qs=qs)


def _int_ou_none(valor) -> int | None:
    try:
        return int(valor) if valor not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _data_ou_none(valor) -> date | None:
    try:
        return date.fromisoformat(valor) if valor else None
    except ValueError:
        return None


def _horario_ou_none(dia: date | None, valor) -> datetime | None:
    if not dia or not valor:
        return None
    try:
        return datetime.combine(dia, time.fromisoformat(valor))
    except ValueError:
        return None


def _dias_para_escolha(empresa: Empresa) -> list[dict]:
    hoje = agora_local(empresa).date()
    return [
        {
            "data": dia,
            "semana": DIAS_SEMANA[dia.weekday()],
            "rotulo": f"{dia.day:02d} {MESES[dia.month - 1]}",
            "aberto": dia_aberto(empresa, dia),
        }
        for dia in (hoje + timedelta(days=n) for n in range(DIAS_AGENDA_ONLINE + 1))
    ]


def _dentro_da_janela(empresa: Empresa, dia: date | None) -> bool:
    hoje = agora_local(empresa).date()
    return dia is not None and hoje <= dia <= hoje + timedelta(days=DIAS_AGENDA_ONLINE)


def _horarios_do_dia(db, empresa, servico, dia, profissional_id=None, ignorar_agendamento_id=None):
    if not _dentro_da_janela(empresa, dia):
        return []
    return obter_slots_disponiveis(
        db,
        empresa,
        servico,
        inicio_busca=datetime.combine(dia, time.min),
        dias_busca=0,
        limite=500,
        profissional_id=profissional_id,
        ignorar_agendamento_id=ignorar_agendamento_id,
    )


def _pagina_indisponivel(request: Request, empresa: Empresa | None = None):
    return templates.TemplateResponse(
        request,
        "publico/indisponivel.html",
        {"request": request, "empresa": empresa, "title": "Agenda indisponível"},
        status_code=404,
    )


def _empresa_por_slug(db, slug: str) -> Empresa | None:
    return db.query(Empresa).filter(Empresa.slug == slug).first()


def _servicos_ativos(db, empresa: Empresa) -> list[Servico]:
    return (
        db.query(Servico)
        .filter(Servico.empresa_id == empresa.id, Servico.ativo.is_(True), Servico.excluido_em.is_(None))
        .order_by(Servico.ordem_exibicao.asc(), Servico.nome.asc())
        .all()
    )


def _contexto_agendar(request, db, empresa: Empresa, params) -> dict:
    """Decide a etapa atual a partir dos parâmetros já escolhidos (servico, profissional, data, horario)."""
    servicos = _servicos_ativos(db, empresa)
    profissionais = profissionais_ativos(db, empresa.id)
    servico = next((s for s in servicos if s.id == _int_ou_none(params.get("servico"))), None)

    profissional_param = params.get("profissional")
    profissional_id = _int_ou_none(profissional_param) or None
    profissional = next((p for p in profissionais if p.id == profissional_id), None)
    if profissional_id and not profissional:
        profissional_param, profissional_id = None, None

    dia = _data_ou_none(params.get("data"))
    if dia and not _dentro_da_janela(empresa, dia):
        dia = None
    inicio = _horario_ou_none(dia, params.get("horario"))

    contexto = {
        "request": request,
        "title": f"Agendar - {empresa.nome}",
        "empresa": empresa,
        "servicos": servicos,
        "servico": servico,
        "profissionais": profissionais,
        "profissional": profissional,
        "profissional_param": "" if profissional_param is None else str(profissional_id or 0),
        "dia": dia,
        "inicio": inicio,
        "horarios": [],
        "dias": [],
        "erros": {},
        "dados": {},
    }

    retorno = _retorno_da_sessao(request, db, empresa)
    if retorno and servico and retorno[1].id == servico.id:
        contexto["dados"] = {"nome": retorno[0].nome or "", "telefone": retorno[0].telefone}

    if not servico:
        contexto["etapa"] = "servico"
    elif profissionais and profissional_param is None:
        contexto["etapa"] = "profissional"
    elif not inicio:
        contexto["etapa"] = "dia"
        contexto["dias"] = _dias_para_escolha(empresa)
        if dia:
            contexto["horarios"] = _horarios_do_dia(db, empresa, servico, dia, profissional_id)
    else:
        livres = {slot.inicio_em for slot in _horarios_do_dia(db, empresa, servico, dia, profissional_id)}
        if inicio in livres:
            contexto["etapa"] = "dados"
        else:
            contexto["etapa"] = "dia"
            contexto["aviso"] = "Esse horário acabou de ficar indisponível. Escolha outro."
            contexto["dias"] = _dias_para_escolha(empresa)
            contexto["horarios"] = _horarios_do_dia(db, empresa, servico, dia, profissional_id)
            contexto["inicio"] = None
    return contexto


@router.get("/agendar/{slug}", response_class=HTMLResponse)
async def agendar_pagina(request: Request, slug: str, db: Session = Depends(get_db)):
    empresa = _empresa_por_slug(db, slug)
    if not empresa or not empresa.ativo:
        return _pagina_indisponivel(request, empresa)
    return templates.TemplateResponse(request, "publico/agendar.html", _contexto_agendar(request, db, empresa, request.query_params))


def _validar_dados_cliente(form) -> tuple[dict, dict]:
    dados = {
        "nome": (form.get("nome") or "").strip()[:120],
        "telefone": (form.get("telefone") or "").strip()[:30],
        "email": (form.get("email") or "").strip().lower()[:200],
        "observacao": (form.get("observacao") or "").strip()[:500],
    }
    erros = {}
    if len(dados["nome"]) < 2:
        erros["nome"] = "Informe seu nome."
    if not telefone_valido(normalizar_telefone(dados["telefone"])):
        erros["telefone"] = "Informe um telefone com DDD, por exemplo (86) 99999-0000."
    if dados["email"] and not EMAIL_REGEX.fullmatch(dados["email"]):
        erros["email"] = "Informe um e-mail válido ou deixe em branco."
    return dados, erros


@router.post("/agendar/{slug}", response_class=HTMLResponse)
async def agendar_enviar(request: Request, slug: str, background: BackgroundTasks, db: Session = Depends(get_db)):
    empresa = _empresa_por_slug(db, slug)
    if not empresa or not empresa.ativo:
        return _pagina_indisponivel(request, empresa)

    form = await request.form()
    contexto = _contexto_agendar(request, db, empresa, form)
    if contexto["etapa"] != "dados":
        # Horário tomado por outra pessoa entre a escolha e o envio: volta para a escolha do horário.
        contexto.setdefault("aviso", "Não foi possível concluir: escolha o horário novamente.")
        return templates.TemplateResponse(request, "publico/agendar.html", contexto, status_code=409)

    if form.get("website"):  # campo invisível: só robôs preenchem
        return templates.TemplateResponse(request, "publico/agendar.html", contexto, status_code=400)

    dados, erros = _validar_dados_cliente(form)
    contexto["dados"] = dados
    if not erros and excedeu_limite(f"ratelimit:agendar:{ip_do_cliente(request)}", limite=10, janela_segundos=600):
        erros["geral"] = "Muitas tentativas seguidas. Aguarde alguns minutos e tente de novo."

    telefone = normalizar_telefone(dados["telefone"])
    if not erros:
        futuros = (
            db.query(Agendamento)
            .join(ClienteFinal, Agendamento.cliente_final_id == ClienteFinal.id)
            .filter(
                Agendamento.empresa_id == empresa.id,
                ClienteFinal.telefone == telefone,
                Agendamento.status.in_(STATUS_ATIVOS),
                Agendamento.data_hora >= agora_local(empresa),
            )
            .count()
        )
        if futuros >= LIMITE_AGENDAMENTOS_FUTUROS_POR_TELEFONE:
            erros["geral"] = (
                f"Este telefone já tem {futuros} agendamentos marcados aqui. "
                "Para marcar mais, fale direto com o estabelecimento."
            )

    if erros:
        contexto["erros"] = erros
        return templates.TemplateResponse(request, "publico/agendar.html", contexto, status_code=400)

    retorno = _retorno_da_sessao(request, db, empresa)
    veio_do_retorno = retorno is not None and retorno[0].telefone == telefone and retorno[1].id == contexto["servico"].id
    agendamento, validacao = agendar_servico(
        db,
        empresa,
        contexto["servico"],
        telefone,
        contexto["inicio"],
        profissional_id=contexto["profissional"].id if contexto["profissional"] else None,
        nome=dados["nome"],
        email=dados["email"] or None,
        origem="retorno" if veio_do_retorno else "online",
        observacao=dados["observacao"] or None,
    )
    if not agendamento:
        contexto.update(etapa="dia", inicio=None, aviso=validacao.mensagem, dias=_dias_para_escolha(empresa))
        contexto["horarios"] = _horarios_do_dia(
            db, empresa, contexto["servico"], contexto["dia"], contexto["profissional"].id if contexto["profissional"] else None
        )
        return templates.TemplateResponse(request, "publico/agendar.html", contexto, status_code=409)

    if veio_do_retorno:
        request.session.pop(CHAVE_SESSAO_RETORNO, None)
    background.add_task(avisar_agendamento, agendamento.id, "novo")
    return RedirectResponse(url=f"{link_gestao(agendamento.id)}?novo=1", status_code=303)


# ---------------------------------------------------------------------------
# "Marcar igual da última vez": o cliente abre o link do convite e confirma com um toque.
# ---------------------------------------------------------------------------

# Guarda o token do link de retorno quando o cliente prefere "Ver outros horários": o
# agendamento feito pelo fluxo normal ainda conta como retorno e já vem com nome e telefone.
CHAVE_SESSAO_RETORNO = "retorno"


def _retorno_por_token(db, token: str) -> tuple[ClienteFinal, Servico] | None:
    ids = ids_do_token_retorno(token, settings.session_secret_key)
    if ids is None:
        return None
    cliente, servico = db.get(ClienteFinal, ids[0]), db.get(Servico, ids[1])
    if not cliente or not servico or cliente.empresa_id != servico.empresa_id:
        return None
    return cliente, servico


def _retorno_da_sessao(request: Request, db, empresa: Empresa) -> tuple[ClienteFinal, Servico] | None:
    token = request.session.get(CHAVE_SESSAO_RETORNO)
    retorno = _retorno_por_token(db, token) if token else None
    return retorno if retorno and retorno[1].empresa_id == empresa.id else None


def _proximo_agendamento(db, empresa: Empresa, cliente_id: int) -> Agendamento | None:
    return (
        db.query(Agendamento)
        .filter(
            Agendamento.empresa_id == empresa.id,
            Agendamento.cliente_final_id == cliente_id,
            Agendamento.status.in_(STATUS_ATIVOS),
            Agendamento.data_hora > agora_local(empresa),
        )
        .order_by(Agendamento.data_hora.asc())
        .first()
    )


def _momento_ou_none(valor) -> datetime | None:
    """Horário no formato do formulário e do link de vaga (2026-12-21T09:00), em minutos cheios."""
    try:
        momento = datetime.fromisoformat((valor or "").strip())
    except ValueError:
        return None
    return momento.replace(second=0, microsecond=0, tzinfo=None)


def _contexto_voltar(request, db, token, cliente, servico, params, aviso: str | None = None) -> dict:
    """Até 3 horários parecidos com o costume do cliente e, se o link oferece uma vaga, ela em primeiro lugar."""
    empresa = servico.empresa
    habito = habito_do_cliente(db, empresa, cliente.id, servico.id)
    profissional = profissional_do_habito(db, empresa, habito)
    sugestoes = horarios_sugeridos(db, empresa, servico, habito, profissional.id if profissional else None)
    if profissional and not sugestoes:
        profissional = None
        sugestoes = horarios_sugeridos(db, empresa, servico, habito)

    vaga, profissional_vaga = None, None
    momento_vaga = _momento_ou_none(params.get("horario"))
    if momento_vaga:
        profissional_vaga_id = _int_ou_none(params.get("profissional")) or None
        profissional_vaga = next((p for p in profissionais_ativos(db, empresa.id) if p.id == profissional_vaga_id), None)
        livres = _horarios_do_dia(db, empresa, servico, momento_vaga.date(), profissional_vaga.id if profissional_vaga else None)
        vaga = next((slot for slot in livres if slot.inicio_em == momento_vaga), None)
        if vaga:
            sugestoes = [slot for slot in sugestoes if slot.inicio_em != vaga.inicio_em]
        elif not aviso:
            aviso = "Essa vaga já foi preenchida. Veja outros horários perto do seu costume."

    profissionais = profissionais_ativos(db, empresa.id)
    outros = {"servico": servico.id}
    if profissionais:
        outros["profissional"] = profissional.id if profissional else 0
    return {
        "request": request,
        "title": f"Marcar {servico.nome} - {empresa.nome}",
        "empresa": empresa,
        "servico": servico,
        "primeiro_nome": (cliente.nome or "").split(" ")[0],
        "profissional": profissional,
        "sugestoes": sugestoes,
        "vaga": vaga,
        "profissional_vaga": profissional_vaga,
        "aviso": aviso,
        "token": token,
        "link_outros": f"/agendar/{empresa.slug}?{qs(**outros)}",
    }


def _abrir_retorno(db, token: str):
    """(cliente, serviço, destino): destino é para onde mandar quando o link não serve para marcar."""
    retorno = _retorno_por_token(db, token)
    if not retorno:
        return None, None, None
    cliente, servico = retorno
    empresa = servico.empresa
    if not empresa.ativo:
        return cliente, servico, "indisponivel"
    if not servico.ativo or servico.excluido_em is not None:
        return cliente, servico, f"/agendar/{empresa.slug}"
    proximo = _proximo_agendamento(db, empresa, cliente.id)
    if proximo:
        return cliente, servico, link_gestao(proximo.id)
    return cliente, servico, None


@router.get("/voltar/{token}", response_class=HTMLResponse)
async def voltar_pagina(request: Request, token: str, db: Session = Depends(get_db)):
    cliente, servico, destino = _abrir_retorno(db, token)
    if not cliente:
        return _pagina_indisponivel(request)
    if destino == "indisponivel":
        return _pagina_indisponivel(request, servico.empresa)
    if destino:
        return RedirectResponse(url=destino, status_code=303)
    request.session[CHAVE_SESSAO_RETORNO] = token
    contexto = _contexto_voltar(request, db, token, cliente, servico, request.query_params)
    return templates.TemplateResponse(request, "publico/voltar.html", contexto)


@router.post("/voltar/{token}", response_class=HTMLResponse)
async def voltar_marcar(request: Request, token: str, background: BackgroundTasks, db: Session = Depends(get_db)):
    cliente, servico, destino = _abrir_retorno(db, token)
    if not cliente:
        return _pagina_indisponivel(request)
    if destino == "indisponivel":
        return _pagina_indisponivel(request, servico.empresa)
    if destino:
        return RedirectResponse(url=destino, status_code=303)
    empresa = servico.empresa

    form = await request.form()
    inicio = _momento_ou_none(form.get("horario"))
    profissional_id = _int_ou_none(form.get("profissional")) or None
    if excedeu_limite(f"ratelimit:agendar:{ip_do_cliente(request)}", limite=10, janela_segundos=600):
        aviso, status = "Muitas tentativas seguidas. Aguarde alguns minutos e tente de novo.", 429
    elif not inicio or not _dentro_da_janela(empresa, inicio.date()):
        aviso, status = "Escolha um dos horários abaixo.", 400
    else:
        agendamento, _ = agendar_servico(
            db, empresa, servico, cliente.telefone, inicio, profissional_id=profissional_id, origem="retorno"
        )
        if agendamento:
            request.session.pop(CHAVE_SESSAO_RETORNO, None)
            background.add_task(avisar_agendamento, agendamento.id, "novo")
            return RedirectResponse(url=f"{link_gestao(agendamento.id)}?novo=1", status_code=303)
        aviso, status = "Esse horário acabou de ser preenchido. Escolha outro abaixo.", 409

    contexto = _contexto_voltar(request, db, token, cliente, servico, {}, aviso=aviso)
    return templates.TemplateResponse(request, "publico/voltar.html", contexto, status_code=status)


# ---------------------------------------------------------------------------
# Autoatendimento: o cliente vê, remarca ou cancela pelo link recebido.
# ---------------------------------------------------------------------------


def _agendamento_por_token(db, token: str) -> Agendamento | None:
    agendamento_id = id_do_token_gestao(token, settings.session_secret_key)
    if agendamento_id is None:
        return None
    return db.query(Agendamento).filter(Agendamento.id == agendamento_id).first()


def _pode_alterar(agendamento: Agendamento) -> bool:
    return agendamento.status in STATUS_ATIVOS and agendamento.data_hora > agora_local(agendamento.empresa)


TITULOS_GESTAO = {
    "confirmado": "Presença confirmada",
    "cancelado": "Agendamento cancelado",
    "remarcado": "Agendamento remarcado",
}


def _contexto_gestao(request, agendamento: Agendamento, **extra) -> dict:
    contexto = {
        "request": request,
        "title": f"{TITULOS_GESTAO.get(request.query_params.get('msg'), 'Seu agendamento')} - {agendamento.empresa.nome}",
        "empresa": agendamento.empresa,
        "agendamento": agendamento,
        "pode_alterar": _pode_alterar(agendamento),
        "link_google_agenda": link_google_agenda(agendamento, link_gestao(agendamento.id)) if _vai_acontecer(agendamento) else None,
        "token": request.path_params["token"],
        "novo": request.query_params.get("novo") == "1",
        "mensagem": request.query_params.get("msg"),
        "resposta": request.query_params.get("resposta"),
    }
    contexto.update(extra)
    return contexto


def manifesto_pwa(nome: str, inicio: str, escopo: str, cor_tema: str, cor_fundo: str) -> JSONResponse:
    """Manifesto de aplicativo instalável (PWA): ícone na tela inicial e abertura em tela cheia."""
    icones = [
        {"src": "/static/icone-192.png", "sizes": "192x192", "type": "image/png"},
        {"src": "/static/icone-512.png", "sizes": "512x512", "type": "image/png"},
        {"src": "/static/icone-maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
    ]
    nome_curto = nome if len(nome) <= 12 else nome[:12].rstrip()
    conteudo = {
        "name": nome,
        "short_name": nome_curto,
        "lang": "pt-BR",
        "start_url": inicio,
        "scope": escopo,
        "display": "standalone",
        "theme_color": cor_tema,
        "background_color": cor_fundo,
        "icons": icones,
    }
    return JSONResponse(conteudo, media_type="application/manifest+json", headers={"Cache-Control": "public, max-age=3600"})


@router.get("/agendar/{slug}/manifest.webmanifest", include_in_schema=False)
async def agendar_manifesto(slug: str, db: Session = Depends(get_db)):
    empresa = _empresa_por_slug(db, slug)
    if not empresa:
        raise HTTPException(status_code=404)
    return manifesto_pwa(empresa.nome, f"/agendar/{empresa.slug}", f"/agendar/{empresa.slug}", "#0f766e", "#f4f7f8")


def _vai_acontecer(agendamento: Agendamento) -> bool:
    """Ainda faz sentido pôr na agenda do celular: ativo e o horário não terminou."""
    fim = agendamento.fim_em or agendamento.data_hora
    return agendamento.status in STATUS_ATIVOS and fim > agora_local(agendamento.empresa)


@router.get("/agendamento/{token}/calendario.ics")
async def agendamento_calendario(request: Request, token: str, db: Session = Depends(get_db)):
    agendamento = _agendamento_por_token(db, token)
    if not agendamento or not _vai_acontecer(agendamento):
        return _pagina_indisponivel(request)
    conteudo = gerar_ics(agendamento, link_gestao(agendamento.id), urlsplit(settings.public_base_url).hostname or "vempra")
    return Response(
        content=conteudo,
        media_type="text/calendar; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="agendamento.ics"', "Cache-Control": "no-store"},
    )


@router.get("/agendamento/{token}", response_class=HTMLResponse)
async def agendamento_ver(request: Request, token: str, db: Session = Depends(get_db)):
    agendamento = _agendamento_por_token(db, token)
    if not agendamento:
        return _pagina_indisponivel(request)
    return templates.TemplateResponse(request, "publico/agendamento.html", _contexto_gestao(request, agendamento))


@router.post("/agendamento/{token}/cancelar")
async def agendamento_cancelar(request: Request, token: str, background: BackgroundTasks, db: Session = Depends(get_db)):
    agendamento = _agendamento_por_token(db, token)
    if not agendamento:
        return _pagina_indisponivel(request)
    if _pode_alterar(agendamento):
        cancelar_agendamento(db, agendamento, motivo="Cancelado pelo cliente pelo link")
        background.add_task(avisar_agendamento, agendamento.id, "cancelado")
        background.add_task(oferecer_vaga, agendamento.id)
        return RedirectResponse(url=f"/agendamento/{token}?msg=cancelado", status_code=303)
    return RedirectResponse(url=f"/agendamento/{token}", status_code=303)


@router.post("/agendamento/{token}/confirmar")
async def agendamento_confirmar(request: Request, token: str, db: Session = Depends(get_db)):
    """O cliente avisa que vai comparecer (botão "Confirmo" do lembrete)."""
    agendamento = _agendamento_por_token(db, token)
    if not agendamento:
        return _pagina_indisponivel(request)
    if _pode_alterar(agendamento) and agendamento.status == "agendado":
        agendamento.status = "confirmado"
        db.commit()
        return RedirectResponse(url=f"/agendamento/{token}?msg=confirmado", status_code=303)
    return RedirectResponse(url=f"/agendamento/{token}", status_code=303)


@router.get("/agendamento/{token}/remarcar", response_class=HTMLResponse)
async def agendamento_remarcar_pagina(request: Request, token: str, db: Session = Depends(get_db)):
    agendamento = _agendamento_por_token(db, token)
    if not agendamento:
        return _pagina_indisponivel(request)
    if not _pode_alterar(agendamento):
        return RedirectResponse(url=f"/agendamento/{token}", status_code=303)
    return _render_remarcar(request, db, agendamento, request.query_params)


def _render_remarcar(request, db, agendamento: Agendamento, params, aviso: str | None = None, status_code: int = 200):
    empresa = agendamento.empresa
    dia = _data_ou_none(params.get("data"))
    if dia and not _dentro_da_janela(empresa, dia):
        dia = None
    horarios = []
    if dia:
        horarios = _horarios_do_dia(
            db, empresa, agendamento.servico, dia, agendamento.profissional_id, ignorar_agendamento_id=agendamento.id
        )
    inicio = _horario_ou_none(dia, params.get("horario"))
    if inicio and inicio not in {slot.inicio_em for slot in horarios}:
        inicio, aviso = None, aviso or "Esse horário acabou de ficar indisponível. Escolha outro."
    contexto = _contexto_gestao(
        request,
        agendamento,
        remarcar=True,
        dias=_dias_para_escolha(empresa),
        dia=dia,
        horarios=horarios,
        inicio=inicio,
        aviso=aviso,
        agenda_fechada=not empresa.ativo,
    )
    return templates.TemplateResponse(request, "publico/agendamento.html", contexto, status_code=status_code)


@router.post("/agendamento/{token}/remarcar", response_class=HTMLResponse)
async def agendamento_remarcar(request: Request, token: str, background: BackgroundTasks, db: Session = Depends(get_db)):
    agendamento = _agendamento_por_token(db, token)
    if not agendamento:
        return _pagina_indisponivel(request)
    if not _pode_alterar(agendamento):
        return RedirectResponse(url=f"/agendamento/{token}", status_code=303)

    form = await request.form()
    if excedeu_limite(f"ratelimit:remarcar:{ip_do_cliente(request)}", limite=20, janela_segundos=600):
        return _render_remarcar(request, db, agendamento, form, "Muitas tentativas seguidas. Aguarde alguns minutos.", 429)

    inicio = _horario_ou_none(_data_ou_none(form.get("data")), form.get("horario"))
    if not inicio or not _dentro_da_janela(agendamento.empresa, inicio.date()):
        return _render_remarcar(request, db, agendamento, form, "Escolha um dia e um horário.", 400)

    resultado, validacao = reagendar_agendamento(db, agendamento.empresa, agendamento, inicio)
    if not resultado:
        return _render_remarcar(request, db, agendamento, {"data": form.get("data")}, validacao.mensagem, 409)

    background.add_task(avisar_agendamento, agendamento.id, "remarcado")
    return RedirectResponse(url=f"/agendamento/{token}?msg=remarcado", status_code=303)


# ---------------------------------------------------------------------------
# Link "Faltou" do resumo do dia: o dono marca a falta sem entrar no painel.
# O GET só mostra a pergunta (leitores de e-mail abrem links sozinhos); quem grava é o POST.
# ---------------------------------------------------------------------------


def _agendamento_por_token_falta(db, token: str) -> Agendamento | None:
    agendamento_id = id_do_token_falta(token, settings.session_secret_key)
    if agendamento_id is None:
        return None
    return db.query(Agendamento).filter(Agendamento.id == agendamento_id).first()


def _pagina_falta(request: Request, token: str, agendamento: Agendamento, **extra):
    contexto = {
        "request": request,
        "title": ("Falta registrada" if agendamento.status == "faltou" else "Marcar falta") + f" - {agendamento.empresa.nome}",
        "empresa": agendamento.empresa,
        "agendamento": agendamento,
        "token": token,
        "valido": pode_marcar_falta_pelo_link(agendamento, agora_local(agendamento.empresa)),
        "mensagem": request.query_params.get("msg"),
    }
    contexto.update(extra)
    return templates.TemplateResponse(request, "publico/falta.html", contexto)


@router.get("/falta/{token}", response_class=HTMLResponse)
async def falta_pagina(request: Request, token: str, db: Session = Depends(get_db)):
    agendamento = _agendamento_por_token_falta(db, token)
    if not agendamento:
        return _pagina_indisponivel(request)
    return _pagina_falta(request, token, agendamento)


@router.post("/falta/{token}")
async def falta_marcar(request: Request, token: str, db: Session = Depends(get_db)):
    agendamento = _agendamento_por_token_falta(db, token)
    if not agendamento:
        return _pagina_indisponivel(request)
    form = await request.form()
    desfazer = form.get("acao") == "desfazer"
    if pode_marcar_falta_pelo_link(agendamento, agora_local(agendamento.empresa)):
        novo = "concluido" if desfazer else "faltou"
        if alterar_situacao(db, agendamento, novo) is None:
            return RedirectResponse(url=f"/falta/{token}?msg={'desfeito' if desfazer else 'marcado'}", status_code=303)
    return RedirectResponse(url=f"/falta/{token}", status_code=303)


# ---------------------------------------------------------------------------
# Descadastro dos convites por e-mail (link presente em todo convite).
# ---------------------------------------------------------------------------


def _cliente_por_token_descadastro(db, token: str) -> ClienteFinal | None:
    cliente_id = id_do_token_descadastro(token, settings.session_secret_key)
    return db.get(ClienteFinal, cliente_id) if cliente_id is not None else None


@router.get("/convites/sair/{token}", response_class=HTMLResponse)
async def convites_sair_pagina(request: Request, token: str, db: Session = Depends(get_db)):
    cliente = _cliente_por_token_descadastro(db, token)
    if not cliente:
        return _pagina_indisponivel(request)
    empresa = db.get(Empresa, cliente.empresa_id)
    contexto = {
        "request": request,
        "title": f"Convites de {empresa.nome}",
        "empresa": empresa,
        "recusou": cliente.convites_recusados_em is not None,
        "token": token,
        "mensagem": request.query_params.get("msg"),
    }
    return templates.TemplateResponse(request, "publico/convites_sair.html", contexto)


@router.post("/convites/sair/{token}")
async def convites_sair(request: Request, token: str, db: Session = Depends(get_db)):
    cliente = _cliente_por_token_descadastro(db, token)
    if not cliente:
        return _pagina_indisponivel(request)
    form = await request.form()
    if form.get("acao") == "voltar":
        cliente.convites_recusados_em = None
        mensagem = "voltou"
    else:
        cliente.convites_recusados_em = cliente.convites_recusados_em or agora_utc()
        mensagem = "saiu"
    db.commit()
    return RedirectResponse(url=f"/convites/sair/{token}?msg={mensagem}", status_code=303)
