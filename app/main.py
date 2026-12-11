"""API HTTP (FastAPI). Execute: uvicorn app.main:app --port 8000"""
from __future__ import annotations

import os
import re
import shutil
import time

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.background import BackgroundTask

from . import armazenamento as arm, chat, exportar, integracoes as integ, projeto as pj
from .medidas import calcular
from .semantica import PAPEIS, SETORES
from .versao import VERSAO

ESTATICO = os.path.join(os.path.dirname(os.path.dirname(__file__)), "static")
EXTENSOES = (".csv", ".tsv", ".txt", ".xlsx", ".xlsm", ".xls")
TAMANHO_MAX = int(os.environ.get("ALRYON_TAMANHO_MAX_MB", "4096")) * 1024 * 1024
COOKIE = "alryon_sessao"

app = FastAPI(title="Alryon Análises Empresariais — BI automático", version="1.0.0")
arm.iniciar()
integ.iniciar()
if os.environ.get("ALRYON_AGENDADOR", "1") == "1":
    integ.iniciar_agendador()


@app.exception_handler(integ.ErroIntegracao)
def _erro_integracao(request, exc):
    return JSONResponse({"detail": str(exc)}, status_code=400)


@app.exception_handler(ValueError)
async def _erro_valor(_, exc):
    return JSONResponse({"detail": str(exc)}, status_code=400)


# ───────────────────────────── sessão ─────────────────────────────

def usuario(request: Request) -> dict:
    u = arm.usuario_da_sessao(request.cookies.get(COOKIE))
    if not u:
        raise HTTPException(401, "Sessão expirada. Entre novamente.")
    return u


def editor(u: dict = Depends(usuario)) -> dict:
    if u["perfil"] not in ("admin", "editor"):
        raise HTTPException(403, "Seu perfil (leitor) não permite esta ação.")
    return u


def admin(u: dict = Depends(usuario)) -> dict:
    if u["perfil"] != "admin":
        raise HTTPException(403, "Apenas administradores.")
    return u


def projeto_da_org(pid: str, u: dict) -> dict:
    if not re.fullmatch(r"[0-9a-f]{12}", pid):
        raise HTTPException(404, "Projeto não encontrado.")
    p = arm.obter_projeto(u["org_id"], pid)
    if not p:
        raise HTTPException(404, "Projeto não encontrado.")
    return p


def exige_pronto(pid, u):
    p = projeto_da_org(pid, u)
    meta = pj.ler_meta(u["org_id"], pid)
    if meta.get("status") != "pronto":
        raise HTTPException(409, "O plano de tratamento ainda não foi aprovado para este projeto.")
    return p, meta


class Registro(BaseModel):
    empresa: str
    nome: str
    email: str
    senha: str


class Login(BaseModel):
    email: str
    senha: str


class NovoUsuario(BaseModel):
    nome: str
    email: str
    senha: str
    perfil: str


def _cookie(resp: Response, token: str, request: Request):
    resp.set_cookie(COOKIE, token, httponly=True, samesite="strict", secure=request.url.scheme == "https", max_age=12 * 3600)


@app.get("/api/estado")
def estado():
    return {"tem_usuarios": arm.existe_usuario(), "setores": {k: v["nome"] for k, v in SETORES.items()} | {"generico": "Genérico"},
            "papeis": PAPEIS, "versao": VERSAO}


@app.post("/api/auth/registrar")
def registrar(dados: Registro, request: Request, response: Response):
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", dados.email):
        raise HTTPException(400, "E-mail inválido.")
    arm.criar_organizacao(dados.empresa, dados.nome, dados.email, dados.senha)
    token = arm.entrar(dados.email, dados.senha)
    _cookie(response, token, request)
    return {"ok": True}


@app.post("/api/auth/entrar")
def entrar(dados: Login, request: Request, response: Response):
    time.sleep(0.2)  # atenua força bruta
    token = arm.entrar(dados.email, dados.senha)
    if not token:
        raise HTTPException(401, "E-mail ou senha incorretos.")
    _cookie(response, token, request)
    return {"ok": True}


@app.post("/api/auth/sair")
def sair(request: Request, response: Response):
    t = request.cookies.get(COOKIE)
    if t:
        arm.sair(t)
    response.delete_cookie(COOKIE)
    return {"ok": True}


@app.get("/api/auth/eu")
def eu(u: dict = Depends(usuario)):
    return u


@app.get("/api/usuarios")
def usuarios(u: dict = Depends(admin)):
    return arm.listar_usuarios(u["org_id"])


@app.post("/api/usuarios")
def novo_usuario(dados: NovoUsuario, u: dict = Depends(admin)):
    arm.criar_usuario(u["org_id"], dados.nome, dados.email, dados.senha, dados.perfil)
    arm.auditar(u["org_id"], u["email"], "usuario_criado", f"{dados.email} ({dados.perfil})")
    return {"ok": True}


@app.get("/api/auditoria")
def auditoria(projeto: str | None = None, u: dict = Depends(admin)):
    return arm.listar_auditoria(u["org_id"], projeto_id=projeto)


@app.delete("/api/organizacao")
def excluir_org(confirmacao: str, u: dict = Depends(admin)):
    if confirmacao != "EXCLUIR":
        raise HTTPException(400, "Confirme digitando EXCLUIR.")
    arm.excluir_organizacao(u["org_id"])
    return {"ok": True}


# ───────────────────────────── projetos ─────────────────────────────

@app.get("/api/projetos")
def listar(u: dict = Depends(usuario)):
    return arm.listar_projetos(u["org_id"])


@app.post("/api/projetos")
async def enviar(arquivo: UploadFile = File(...), nome: str = Form(None), u: dict = Depends(editor)):
    original = os.path.basename(arquivo.filename or "planilha")
    ext = os.path.splitext(original)[1].lower()
    if ext not in EXTENSOES:
        raise HTTPException(400, f"Formato '{ext or '?'}' não suportado. Envie CSV, TSV, TXT, XLSX ou XLS.")
    pid = arm.criar_projeto(u["org_id"], nome or original, original, u["email"])
    destino = os.path.join(pj.pasta(u["org_id"], pid), "original" + ext)
    tamanho = 0
    with open(destino, "wb") as f:
        while True:
            bloco = await arquivo.read(8 * 1024 * 1024)
            if not bloco:
                break
            tamanho += len(bloco)
            if tamanho > TAMANHO_MAX:
                f.close()
                arm.excluir_projeto(u["org_id"], pid)
                raise HTTPException(413, f"Arquivo maior que o limite configurado ({TAMANHO_MAX // 1024 // 1024} MB).")
            f.write(bloco)
    arm.auditar(u["org_id"], u["email"], "upload", {"arquivo": original, "bytes": tamanho}, pid)
    jid = pj.novo_job(u["org_id"], pid, "ingestao")
    pj.rodar_em_thread(jid, pj.processar_upload, u["org_id"], pid, destino, {}, u["email"])
    return {"projeto": pid, "job": jid}


class Reprocessar(BaseModel):
    aba: str | None = None
    linha_cabecalho: int | None = None
    delimitador: str | None = None
    completar_colunas: bool = False


@app.post("/api/projetos/{pid}/reprocessar")
def reprocessar(pid: str, op: Reprocessar, u: dict = Depends(editor)):
    p = projeto_da_org(pid, u)
    ext = os.path.splitext(p["arquivo"])[1].lower()
    destino = os.path.join(pj.pasta(u["org_id"], pid), "original" + ext)
    opcoes = {k: v for k, v in op.model_dump().items() if v not in (None, False)}
    jid = pj.novo_job(u["org_id"], pid, "ingestao")
    arm.auditar(u["org_id"], u["email"], "reprocessar", opcoes, pid)
    pj.rodar_em_thread(jid, pj.processar_upload, u["org_id"], pid, destino, opcoes, u["email"])
    return {"job": jid}


@app.get("/api/jobs/{jid}")
def job(jid: str, u: dict = Depends(usuario)):
    j = pj.JOBS.get(jid)
    if not j or j["org"] != u["org_id"]:
        raise HTTPException(404, "Tarefa não encontrada.")
    return {k: v for k, v in j.items() if k != "org"}


@app.get("/api/projetos/{pid}")
def detalhe(pid: str, u: dict = Depends(usuario)):
    p = projeto_da_org(pid, u)
    meta = pj.ler_meta(u["org_id"], pid)
    return {"projeto": p, "meta": meta}


@app.delete("/api/projetos/{pid}")
def excluir(pid: str, u: dict = Depends(admin)):
    projeto_da_org(pid, u)
    arm.excluir_projeto(u["org_id"], pid)
    arm.auditar(u["org_id"], u["email"], "projeto_excluido_lgpd", pid, pid)
    return {"ok": True}


class Aprovacao(BaseModel):
    acoes: list[str] = []
    tipos: dict[str, dict] = {}
    setor: str | None = None


@app.post("/api/projetos/{pid}/aprovar")
def aprovar(pid: str, ap: Aprovacao, u: dict = Depends(editor)):
    projeto_da_org(pid, u)
    meta = pj.ler_meta(u["org_id"], pid)
    if meta.get("status") not in ("aguardando_aprovacao", "pronto"):
        raise HTTPException(409, "O projeto ainda está sendo lido.")
    if meta["setor_sugerido"].get("perguntar") and not ap.setor:
        raise HTTPException(400, "Confiança baixa na classificação do setor: escolha o setor antes de aprovar.")
    validos = {"texto", "inteiro", "decimal", "moeda", "percentual", "data", "datahora"}
    for c, t in ap.tipos.items():
        if c not in meta["plano"]["tipos"] or t.get("tipo") not in validos:
            raise HTTPException(400, f"Ajuste de tipo inválido para '{c}'.")
    jid = pj.novo_job(u["org_id"], pid, "aprovacao")
    arm.auditar(u["org_id"], u["email"], "plano_aprovado", {"acoes": ap.acoes, "tipos": ap.tipos, "setor": ap.setor}, pid)
    pj.rodar_em_thread(jid, pj.aprovar, u["org_id"], pid, ap.acoes, ap.tipos, ap.setor, u["email"])
    return {"job": jid}


@app.post("/api/projetos/{pid}/papeis")
def papeis(pid: str, novos: dict[str, str], u: dict = Depends(editor)):
    exige_pronto(pid, u)
    pj.ajustar_papeis(u["org_id"], pid, novos, u["email"])
    return {"ok": True}


@app.post("/api/projetos/{pid}/setor")
def setor(pid: str, dados: dict, u: dict = Depends(editor)):
    exige_pronto(pid, u)
    pj.ajustar_setor(u["org_id"], pid, dados.get("setor"), u["email"])
    return {"ok": True}


class Filtros(BaseModel):
    filtros: dict = {}
    pagina: int = 1
    por_pagina: int = 100
    busca: str | None = None
    ordem: dict | None = None
    revelar: bool = False
    medida: str | None = None
    rejeitadas: bool = False


@app.post("/api/projetos/{pid}/painel")
def painel(pid: str, f: Filtros, u: dict = Depends(usuario)):
    exige_pronto(pid, u)
    return pj.painel(u["org_id"], pid, f.filtros)


@app.post("/api/projetos/{pid}/linhas")
def linhas(pid: str, f: Filtros, u: dict = Depends(usuario)):
    exige_pronto(pid, u)
    if f.revelar:
        if u["perfil"] != "admin":
            raise HTTPException(403, "Apenas administradores podem ver dados pessoais sem máscara.")
        arm.auditar(u["org_id"], u["email"], "dados_pessoais_revelados", {"filtros": f.filtros, "pagina": f.pagina}, pid)
    return pj.linhas(u["org_id"], pid, f.filtros, f.pagina, min(500, f.por_pagina), f.busca, f.ordem, f.revelar,
                     fonte="rejeitadas" if f.rejeitadas else "fato")


@app.post("/api/projetos/{pid}/linhagem")
def linhagem(pid: str, f: Filtros, u: dict = Depends(usuario)):
    exige_pronto(pid, u)
    try:
        return pj.linhagem(u["org_id"], pid, f.medida, f.filtros, f.pagina)
    except KeyError:
        raise HTTPException(404, "Medida não encontrada.")


@app.post("/api/projetos/{pid}/risco")
def risco(pid: str, u: dict = Depends(usuario)):
    exige_pronto(pid, u)
    return pj.risco(u["org_id"], pid)


class Pergunta(BaseModel):
    pergunta: str
    filtros: dict = {}


@app.post("/api/projetos/{pid}/chat")
def perguntar(pid: str, p: Pergunta, u: dict = Depends(usuario)):
    _, meta = exige_pronto(pid, u)
    con = pj.conectar(u["org_id"], pid, com_bruto=False)
    try:
        r = chat.interpretar(con, p.pergunta[:500], meta)
    finally:
        con.close()
    arm.auditar(u["org_id"], u["email"], "chat", p.pergunta[:200], pid)
    import json
    from .util import jsonable
    return json.loads(json.dumps(r, default=jsonable))


@app.post("/api/projetos/{pid}/sql")
def sql(pid: str, dados: dict, u: dict = Depends(editor)):
    exige_pronto(pid, u)
    arm.auditar(u["org_id"], u["email"], "sql", str(dados.get("sql"))[:500], pid)
    return chat.consulta_sql(pj.pasta(u["org_id"], pid), str(dados.get("sql") or ""))


def _arquivo(caminho, nome, tipo):
    return FileResponse(caminho, filename=nome, media_type=tipo, background=BackgroundTask(os.remove, caminho))


@app.post("/api/projetos/{pid}/exportar/{formato}")
def exportar_(pid: str, formato: str, f: Filtros, com_csv: bool = False, u: dict = Depends(usuario)):
    p, meta = exige_pronto(pid, u)
    con = pj.conectar(u["org_id"], pid, com_bruto=False)
    base = re.sub(r"[^\w\-]+", "_", os.path.splitext(p["nome"])[0])[:60]
    arm.auditar(u["org_id"], u["email"], f"exportar_{formato}", {"filtros": f.filtros}, pid)
    try:
        if formato == "csv":
            tmp = exportar.csv_filtrado(con, meta, f.filtros)

            def gerar():
                yield "﻿".encode("utf-8")
                with open(tmp, "rb") as fh:
                    while True:
                        b = fh.read(1 << 20)
                        if not b:
                            break
                        yield b
                os.remove(tmp)
            return StreamingResponse(gerar(), media_type="text/csv; charset=utf-8",
                                     headers={"Content-Disposition": f'attachment; filename="{base}.csv"'})
        if formato == "xlsx":
            from . import analise
            where, _ = analise.montar_where(f.filtros, meta["papeis"])
            kpis = calcular(con, meta["medidas"], where)
            return _arquivo(exportar.excel(con, meta, f.filtros, kpis), f"{base}.xlsx",
                            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        if formato == "pacote":
            aud = arm.listar_auditoria(u["org_id"], projeto_id=pid)
            return _arquivo(exportar.pacote(con, meta, pj.pasta(u["org_id"], pid), aud, com_csv), f"{base}_pacote_tecnico.zip", "application/zip")
    finally:
        con.close()
    raise HTTPException(404, "Formato de exportação desconhecido.")


# ───────────────────────────── integrações via token ─────────────────────────────

class Integracao(BaseModel):
    nome: str = ""
    tipo: str
    config: dict = {}
    segredo: dict = {}
    intervalo_horas: float = 0
    reaplicar_plano: bool = False


class TesteIntegracao(BaseModel):
    tipo: str | None = None
    config: dict = {}
    segredo: dict = {}
    id: str | None = None


def _iid(iid: str) -> str:
    if not re.fullmatch(r"[0-9a-f]{12}", iid):
        raise HTTPException(404, "Integração não encontrada.")
    return iid


@app.get("/api/integracoes/conectores")
def conectores(u: dict = Depends(usuario)):
    return integ.CONECTORES


@app.get("/api/integracoes")
def listar_integracoes(u: dict = Depends(usuario)):
    return integ.listar(u["org_id"])


@app.post("/api/integracoes")
def criar_integracao(dados: Integracao, u: dict = Depends(admin)):
    return {"id": integ.salvar(u["org_id"], u["email"], dados.model_dump())}


@app.put("/api/integracoes/{iid}")
def editar_integracao(iid: str, dados: Integracao, u: dict = Depends(admin)):
    if not integ.obter(u["org_id"], _iid(iid)):
        raise HTTPException(404, "Integração não encontrada.")
    integ.salvar(u["org_id"], u["email"], dados.model_dump(), _iid(iid))
    return {"ok": True}


@app.delete("/api/integracoes/{iid}")
def excluir_integracao(iid: str, u: dict = Depends(admin)):
    if not integ.obter(u["org_id"], _iid(iid)):
        raise HTTPException(404, "Integração não encontrada.")
    integ.excluir(u["org_id"], u["email"], _iid(iid))
    return {"ok": True}


@app.post("/api/integracoes/testar")
def testar_integracao(t: TesteIntegracao, u: dict = Depends(editor)):
    if t.id:
        it = integ.obter(u["org_id"], _iid(t.id), com_segredo=True)
        if not it:
            raise HTTPException(404, "Integração não encontrada.")
        tipo, config = t.tipo or it["tipo"], t.config or it["config"]
        segredo = {**it["segredo"], **{k: v for k, v in t.segredo.items() if v}}
    else:
        tipo, config, segredo = t.tipo, t.config, t.segredo
    arm.auditar(u["org_id"], u["email"], "integracao_teste", {"tipo": tipo, "id": t.id})
    return integ.testar(tipo, config, segredo)


@app.post("/api/integracoes/{iid}/sincronizar")
def sincronizar_integracao(iid: str, u: dict = Depends(editor)):
    it = integ.obter(u["org_id"], _iid(iid))
    if not it:
        raise HTTPException(404, "Integração não encontrada.")
    if it["em_execucao"]:
        raise HTTPException(409, "Esta integração já está sincronizando.")
    jid = pj.novo_job(u["org_id"], it.get("projeto_id"), "integracao")
    pj.rodar_em_thread(jid, integ.sincronizar, u["org_id"], iid, u["email"])
    return {"job": jid}


@app.get("/api/saude")
def saude():
    return {"ok": True, "versao": VERSAO, "jobs_em_execucao": sum(1 for j in pj.JOBS.values() if j["status"] == "executando")}


@app.middleware("http")
async def _sem_cache_antigo(request: Request, call_next):
    resp = await call_next(request)
    if not request.url.path.startswith("/api/"):
        # o navegador pode guardar, mas precisa confirmar com o servidor antes de usar (evita telas de versão antiga)
        resp.headers["Cache-Control"] = "no-cache"
    else:
        resp.headers["Cache-Control"] = "no-store"
    return resp


app.mount("/", StaticFiles(directory=ESTATICO, html=True), name="estatico")
