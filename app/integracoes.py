"""Integrações via token: puxa dados diretamente de outros sistemas (ex.: IXC Provedor) e os entrega
ao MESMO pipeline auditável das planilhas (leitura estrita → plano → aprovação → painéis).

Garantias
- O token nunca volta para o navegador nem vai para logs: fica cifrado (Fernet/AES) no banco.
- Filtros são aplicados NA ORIGEM (a API devolve só o que foi pedido) e ficam registrados.
- Reconciliação da extração: total informado pela API × registros recebidos × duplicados entre páginas.
  Se não fechar, a sincronização é marcada como divergente (nada é escondido).
- Proteção contra SSRF: só HTTPS e só endereços públicos, salvo liberação explícita por variável de ambiente
  (ALRYON_PERMITIR_HTTP=1, ALRYON_PERMITIR_REDE_INTERNA=1 — útil quando o IXC roda na rede do provedor).
- Os dados extraídos NÃO são tratados aqui: são gravados como texto (CSV UTF-8) exatamente como vieram.
"""
from __future__ import annotations

import base64
import csv
import ipaddress
import json
import os
import socket
import threading
import time
import uuid
from urllib.parse import urlparse

import httpx
from cryptography.fernet import Fernet, InvalidToken

from . import armazenamento as arm

_TRANSPORTE = None          # testes injetam um httpx.MockTransport aqui
LIMITE_PADRAO = int(os.environ.get("ALRYON_INTEGRACAO_LIMITE", "5000000"))
TAMANHO_PAGINA_IXC = 1000
_lock = threading.Lock()
_EM_EXECUCAO: set[str] = set()

ESQUEMA = """
CREATE TABLE IF NOT EXISTS integracoes (id TEXT PRIMARY KEY, org_id TEXT NOT NULL, nome TEXT NOT NULL, tipo TEXT NOT NULL,
    config TEXT NOT NULL, segredo TEXT NOT NULL, projeto_id TEXT, intervalo_horas REAL DEFAULT 0, reaplicar_plano INTEGER DEFAULT 0,
    ultima_sync REAL, ultimo_status TEXT, ultimo_resumo TEXT, criado_por TEXT, criado REAL NOT NULL);
CREATE INDEX IF NOT EXISTS ix_integ_org ON integracoes(org_id);
"""

# ───────────────────────────── catálogo ─────────────────────────────

OPERADORES_IXC = {"=": "igual a", "!=": "diferente de", ">": "maior que", ">=": "maior ou igual a",
                  "<": "menor que", "<=": "menor ou igual a", "L": "contém (LIKE)"}

TABELAS_IXC = [
    {"tabela": "cliente", "nome": "Clientes", "data": "data_cadastro", "id": "id"},
    {"tabela": "cliente_contrato", "nome": "Contratos de clientes", "data": "data_ativacao", "id": "id"},
    {"tabela": "fn_areceber", "nome": "Contas a receber (financeiro)", "data": "data_vencimento", "id": "id"},
    {"tabela": "su_oss_chamado", "nome": "Ordens de serviço", "data": "data_abertura", "id": "id"},
    {"tabela": "su_ticket", "nome": "Atendimentos (tickets)", "data": "data_criacao", "id": "id"},
    {"tabela": "radusuarios", "nome": "Logins de acesso (PPPoE/Radius)", "data": "ultima_conexao_inicial", "id": "id"},
    {"tabela": "vd_contratos", "nome": "Planos de venda", "data": None, "id": "id"},
]

CONECTORES = {
    "ixc": {
        "nome": "IXC Provedor (IXCSoft)",
        "descricao": "API webservice v1 do IXC. Autenticação Basic com ID do usuário da API + token gerado no IXC "
                     "(Configurações › Usuários › Token). Filtros e período são enviados ao IXC (qtype/query/oper e grid_param).",
        "segredos": [{"campo": "usuario_id", "rotulo": "ID do usuário da API"}, {"campo": "token", "rotulo": "Token"}],
        "tabelas": TABELAS_IXC, "operadores": OPERADORES_IXC,
    },
    "rest": {
        "nome": "API REST genérica (JSON)",
        "descricao": "Qualquer sistema com API JSON autenticada por token (Bearer, Basic ou cabeçalho próprio). "
                     "Filtros viram parâmetros da URL; paginação por página ou deslocamento.",
        "segredos": [{"campo": "token", "rotulo": "Token / chave de API"}, {"campo": "usuario", "rotulo": "Usuário (só Basic)"}],
        "operadores": {"=": "igual a"},
    },
}


class ErroIntegracao(Exception):
    pass


# ───────────────────────────── segredo cifrado ─────────────────────────────

def _fernet() -> Fernet:
    chave = os.environ.get("ALRYON_CHAVE_SEGREDOS")
    if not chave:
        arq = os.path.join(arm.DADOS, ".chave_segredos")
        if not os.path.exists(arq):
            os.makedirs(arm.DADOS, exist_ok=True)
            fd = os.open(arq, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(Fernet.generate_key())
        with open(arq, "rb") as f:
            chave = f.read().strip()
    return Fernet(chave)


def cifrar(segredo: dict) -> str:
    return _fernet().encrypt(json.dumps(segredo).encode()).decode()


def decifrar(texto: str) -> dict:
    try:
        return json.loads(_fernet().decrypt(texto.encode()))
    except InvalidToken:
        raise ErroIntegracao("Não foi possível decifrar o token salvo (a chave de segredos mudou). Cadastre o token novamente.")


# ───────────────────────────── banco ─────────────────────────────

def iniciar():
    with arm._lock, arm._db() as con:
        con.executescript(ESQUEMA)


def _publico(r: dict) -> dict:
    d = dict(r)
    d["config"] = json.loads(d["config"])
    d["ultimo_resumo"] = json.loads(d["ultimo_resumo"]) if d.get("ultimo_resumo") else None
    seg = d.pop("segredo", None)
    d["token_cadastrado"] = bool(seg)
    d["reaplicar_plano"] = bool(d["reaplicar_plano"])
    d["em_execucao"] = d["id"] in _EM_EXECUCAO
    return d


def listar(org) -> list[dict]:
    with arm._db() as con:
        return [_publico(dict(r)) for r in con.execute("SELECT * FROM integracoes WHERE org_id = ? ORDER BY criado DESC", (org,))]


def obter(org, iid, com_segredo=False) -> dict | None:
    with arm._db() as con:
        r = con.execute("SELECT * FROM integracoes WHERE id = ? AND org_id = ?", (iid, org)).fetchone()
    if not r:
        return None
    d = dict(r)
    seg = d["segredo"]
    out = _publico(d)
    if com_segredo:
        out["segredo"] = decifrar(seg)
    return out


def validar_config(tipo: str, config: dict) -> dict:
    if tipo not in CONECTORES:
        raise ErroIntegracao("Tipo de conector desconhecido.")
    c = dict(config or {})
    url = str(c.get("url_base") or c.get("url") or "").strip().rstrip("/")
    if not url:
        raise ErroIntegracao("Informe o endereço do sistema.")
    verificar_url(url)
    filtros = []
    for f in c.get("filtros") or []:
        campo, op, valor = str(f.get("campo") or "").strip(), str(f.get("operador") or "=").strip(), f.get("valor")
        if not campo:
            continue
        if tipo == "ixc" and op not in OPERADORES_IXC:
            raise ErroIntegracao(f"Operador '{op}' não suportado pelo IXC.")
        if not all(ch.isalnum() or ch in "._-" for ch in campo):
            raise ErroIntegracao(f"Nome de campo inválido: '{campo}'.")
        filtros.append({"campo": campo, "operador": op, "valor": "" if valor is None else str(valor)})
    periodo = c.get("periodo") or {}
    if periodo.get("campo") and not all(ch.isalnum() or ch in "._-" for ch in periodo["campo"]):
        raise ErroIntegracao("Campo de período inválido.")
    for k in ("de", "ate"):
        if periodo.get(k):
            try:
                time.strptime(str(periodo[k])[:10], "%Y-%m-%d")
            except ValueError:
                raise ErroIntegracao("Período inválido: use datas no formato AAAA-MM-DD.")
    limite = int(c.get("limite") or LIMITE_PADRAO)
    out = {"url_base": url, "filtros": filtros, "periodo": {k: periodo.get(k) for k in ("campo", "de", "ate") if periodo.get(k)},
           "limite": max(1, min(limite, LIMITE_PADRAO))}
    if tipo == "ixc":
        tabela = str(c.get("tabela") or "").strip()
        if not tabela or not all(ch.isalnum() or ch == "_" for ch in tabela):
            raise ErroIntegracao("Informe a tabela do IXC (ex.: cliente_contrato).")
        out["tabela"] = tabela
        out["ordenar_por"] = str(c.get("ordenar_por") or "id")
    else:
        out["metodo"] = "POST" if str(c.get("metodo", "GET")).upper() == "POST" else "GET"
        out["autenticacao"] = c.get("autenticacao") if c.get("autenticacao") in ("bearer", "basic", "cabecalho") else "bearer"
        out["cabecalho"] = str(c.get("cabecalho") or "X-Api-Key")
        out["caminho_registros"] = str(c.get("caminho_registros") or "")
        out["campo_total"] = str(c.get("campo_total") or "")
        out["paginacao"] = c.get("paginacao") if c.get("paginacao") in ("nenhuma", "pagina", "offset") else "nenhuma"
        out["param_pagina"] = str(c.get("param_pagina") or ("page" if out["paginacao"] == "pagina" else "offset"))
        out["param_tamanho"] = str(c.get("param_tamanho") or "limit")
        out["tamanho_pagina"] = max(1, min(int(c.get("tamanho_pagina") or 500), 10000))
        out["param_de"] = str(c.get("param_de") or "")
        out["param_ate"] = str(c.get("param_ate") or "")
    return out


def salvar(org, usuario, dados: dict, iid: str | None = None) -> str:
    tipo = dados.get("tipo")
    cfg = validar_config(tipo, dados.get("config") or {})
    seg = {k: str(v) for k, v in (dados.get("segredo") or {}).items() if v not in (None, "")}
    intervalo = float(dados.get("intervalo_horas") or 0)
    if intervalo and intervalo < 1:
        raise ErroIntegracao("O intervalo mínimo de sincronização automática é de 1 hora.")
    nome = str(dados.get("nome") or "").strip()[:120] or CONECTORES[tipo]["nome"]
    with arm._lock, arm._db() as con:
        if iid:
            atual = con.execute("SELECT segredo FROM integracoes WHERE id = ? AND org_id = ?", (iid, org)).fetchone()
            if not atual:
                raise ErroIntegracao("Integração não encontrada.")
            segredo = cifrar(seg) if seg else atual[0]       # token em branco = manter o atual
            con.execute("""UPDATE integracoes SET nome=?, tipo=?, config=?, segredo=?, intervalo_horas=?, reaplicar_plano=?
                           WHERE id=? AND org_id=?""",
                        (nome, tipo, json.dumps(cfg), segredo, intervalo, int(bool(dados.get("reaplicar_plano"))), iid, org))
        else:
            if not seg.get("token"):
                raise ErroIntegracao("Informe o token de acesso.")
            iid = uuid.uuid4().hex[:12]
            con.execute("""INSERT INTO integracoes (id, org_id, nome, tipo, config, segredo, intervalo_horas, reaplicar_plano, criado_por, criado)
                           VALUES (?,?,?,?,?,?,?,?,?,?)""",
                        (iid, org, nome, tipo, json.dumps(cfg), cifrar(seg), intervalo, int(bool(dados.get("reaplicar_plano"))), usuario, time.time()))
    arm.auditar(org, usuario, "integracao_salva", {"id": iid, "tipo": tipo, "nome": nome, "config": cfg, "token_alterado": bool(seg)})
    return iid


def excluir(org, usuario, iid):
    with arm._lock, arm._db() as con:
        n = con.execute("DELETE FROM integracoes WHERE id = ? AND org_id = ?", (iid, org)).rowcount
    if not n:
        raise ErroIntegracao("Integração não encontrada.")
    arm.auditar(org, usuario, "integracao_excluida", {"id": iid})


def _atualizar(iid, **campos):
    sets = ", ".join(f"{k} = ?" for k in campos)
    with arm._lock, arm._db() as con:
        con.execute(f"UPDATE integracoes SET {sets} WHERE id = ?", (*campos.values(), iid))


# ───────────────────────────── rede (anti-SSRF) ─────────────────────────────

def verificar_url(url: str):
    u = urlparse(url)
    if u.scheme not in ("https", "http") or not u.hostname:
        raise ErroIntegracao("Endereço inválido: use https://dominio-do-sistema.")
    if u.scheme == "http" and os.environ.get("ALRYON_PERMITIR_HTTP") != "1":
        raise ErroIntegracao("Por segurança o token só é enviado por HTTPS. (O administrador do servidor pode liberar HTTP "
                             "com ALRYON_PERMITIR_HTTP=1, por exemplo para um IXC na rede interna.)")
    if u.username or u.password:
        raise ErroIntegracao("Não coloque usuário/senha na URL; use os campos de token.")
    if os.environ.get("ALRYON_PERMITIR_REDE_INTERNA") == "1" or _TRANSPORTE is not None:
        return
    try:
        ips = {ai[4][0] for ai in socket.getaddrinfo(u.hostname, u.port or (443 if u.scheme == "https" else 80))}
    except socket.gaierror:
        raise ErroIntegracao(f"Não foi possível resolver o endereço '{u.hostname}'.")
    for ip in ips:
        a = ipaddress.ip_address(ip.split("%")[0])
        if a.is_private or a.is_loopback or a.is_link_local or a.is_reserved or a.is_multicast or a.is_unspecified:
            raise ErroIntegracao(f"O endereço '{u.hostname}' aponta para rede interna ({ip}). Por segurança isso é bloqueado; "
                                 "o administrador do servidor pode liberar com ALRYON_PERMITIR_REDE_INTERNA=1.")


def _cliente() -> httpx.Client:
    return httpx.Client(timeout=httpx.Timeout(60.0, connect=15.0), follow_redirects=False, transport=_TRANSPORTE,
                        headers={"User-Agent": "Alryon-BI/1.0", "Accept": "application/json"})


def _json(resp: httpx.Response):
    if resp.status_code in (401, 403):
        raise ErroIntegracao(f"O sistema recusou o token (HTTP {resp.status_code}). Confira o usuário/token e as permissões da API.")
    if resp.status_code >= 300:
        raise ErroIntegracao(f"O sistema respondeu HTTP {resp.status_code}: {resp.text[:200]}")
    try:
        return resp.json()
    except ValueError:
        raise ErroIntegracao("A resposta do sistema não é JSON (confira o endereço e se a API está habilitada).")


# ───────────────────────────── extratores ─────────────────────────────

def _campo_ixc(tabela, campo):
    return campo if "." in campo else f"{tabela}.{campo}"


def corpo_ixc(cfg: dict, pagina: int, rp: int) -> dict:
    """Monta o corpo do 'listar' do IXC. 1º filtro em qtype/query/oper; demais e o período em grid_param."""
    t = cfg["tabela"]
    conds = [{"TB": _campo_ixc(t, f["campo"]), "OP": f["operador"], "P": f["valor"]} for f in cfg["filtros"]]
    per = cfg.get("periodo") or {}
    if per.get("campo"):
        if per.get("de"):
            conds.append({"TB": _campo_ixc(t, per["campo"]), "OP": ">=", "P": per["de"]})
        if per.get("ate"):
            conds.append({"TB": _campo_ixc(t, per["campo"]), "OP": "<=", "P": per["ate"]})
    if conds:
        prim, resto = conds[0], conds[1:]
    else:
        prim, resto = {"TB": _campo_ixc(t, "id"), "OP": ">=", "P": "0"}, []
    corpo = {"qtype": prim["TB"], "query": prim["P"], "oper": prim["OP"], "page": str(pagina), "rp": str(rp),
             "sortname": _campo_ixc(t, cfg.get("ordenar_por") or "id"), "sortorder": "asc"}
    if resto:
        corpo["grid_param"] = json.dumps(resto, ensure_ascii=False)
    return corpo


def extrair_ixc(cfg, seg, maximo=None, ao_progredir=None, estado=None):
    estado = {} if estado is None else estado
    if not seg.get("token") or not seg.get("usuario_id"):
        raise ErroIntegracao("Informe o ID do usuário da API e o token do IXC.")
    url = f"{cfg['url_base']}/webservice/v1/{cfg['tabela']}"
    basic = base64.b64encode(f"{seg['usuario_id']}:{seg['token']}".encode()).decode()
    cab = {"Authorization": f"Basic {basic}", "ixcsoft": "listar", "Content-Type": "application/json"}
    limite = min(cfg["limite"], maximo or cfg["limite"])
    rp = min(TAMANHO_PAGINA_IXC, limite)
    pagina, recebidos, total = 1, 0, None
    with _cliente() as c:
        while recebidos < limite:
            d = _json(c.post(url, headers=cab, json=corpo_ixc(cfg, pagina, rp)))
            if isinstance(d, dict) and d.get("type") == "error":
                raise ErroIntegracao(f"IXC: {d.get('message') or 'erro sem mensagem'}")
            if total is None:
                try:
                    total = int(d.get("total"))
                except (TypeError, ValueError):
                    total = None
                estado["total"] = total
            regs = d.get("registros") or []
            if not isinstance(regs, list):
                raise ErroIntegracao("Resposta do IXC sem a lista 'registros'.")
            if not regs:
                break
            for r in regs[: limite - recebidos]:
                yield r
            recebidos += min(len(regs), limite - recebidos)
            if ao_progredir:
                ao_progredir(recebidos, total)
            if len(regs) < rp or (total is not None and recebidos >= total):
                break
            pagina += 1


def _caminho(d, caminho):
    if not caminho:
        return d
    for p in caminho.split("."):
        if isinstance(d, dict):
            d = d.get(p)
        else:
            return None
    return d


def extrair_rest(cfg, seg, maximo=None, ao_progredir=None, estado=None):
    estado = {} if estado is None else estado
    if not seg.get("token"):
        raise ErroIntegracao("Informe o token da API.")
    cab = {}
    auth = None
    if cfg["autenticacao"] == "bearer":
        cab["Authorization"] = f"Bearer {seg['token']}"
    elif cfg["autenticacao"] == "basic":
        auth = (seg.get("usuario") or "", seg["token"])
    else:
        cab[cfg["cabecalho"]] = seg["token"]
    limite = min(cfg["limite"], maximo or cfg["limite"])
    params = {f["campo"]: f["valor"] for f in cfg["filtros"]}
    per = cfg.get("periodo") or {}
    if per.get("de") and cfg.get("param_de"):
        params[cfg["param_de"]] = per["de"]
    if per.get("ate") and cfg.get("param_ate"):
        params[cfg["param_ate"]] = per["ate"]
    tam = cfg["tamanho_pagina"]
    pagina, recebidos, total = (1 if cfg["paginacao"] == "pagina" else 0), 0, None
    with _cliente() as c:
        while recebidos < limite:
            p = dict(params)
            if cfg["paginacao"] != "nenhuma":
                p[cfg["param_pagina"]] = pagina
                p[cfg["param_tamanho"]] = tam
            if cfg["metodo"] == "POST":
                d = _json(c.post(cfg["url_base"], headers=cab, auth=auth, json=p))
            else:
                d = _json(c.get(cfg["url_base"], headers=cab, auth=auth, params=p))
            regs = _caminho(d, cfg["caminho_registros"])
            if not isinstance(regs, list):
                raise ErroIntegracao("Não encontrei a lista de registros na resposta. Informe o caminho (ex.: data.items).")
            if total is None and cfg.get("campo_total"):
                try:
                    total = int(_caminho(d, cfg["campo_total"]))
                except (TypeError, ValueError):
                    total = None
                estado["total"] = total
            for r in regs[: limite - recebidos]:
                yield r
            recebidos += min(len(regs), limite - recebidos)
            if ao_progredir:
                ao_progredir(recebidos, total)
            if cfg["paginacao"] == "nenhuma" or len(regs) < tam or not regs:
                break
            pagina += 1 if cfg["paginacao"] == "pagina" else len(regs)


EXTRATORES = {"ixc": extrair_ixc, "rest": extrair_rest}


def _achatar(r, prefixo="", out=None):
    """Registro JSON → colunas de texto. Objetos aninhados viram 'pai.filho'; listas ficam como JSON."""
    out = {} if out is None else out
    if not isinstance(r, dict):
        out[prefixo or "valor"] = r
        return out
    for k, v in r.items():
        nome = f"{prefixo}.{k}" if prefixo else str(k)
        if isinstance(v, dict):
            _achatar(v, nome, out)
        else:
            out[nome] = v
    return out


def _texto(v):
    if v is None:
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (list, dict)):
        return json.dumps(v, ensure_ascii=False)
    return str(v)


def extrair_para_csv(tipo, cfg, seg, destino, ao_progredir=None) -> dict:
    """Extrai tudo para `destino` (CSV ; UTF-8, valores como vieram) e devolve a reconciliação da extração."""
    t0 = time.time()
    ext = EXTRATORES[tipo]
    estado: dict = {}
    tmp = destino + ".jsonl"
    colunas: dict[str, None] = {}
    n = 0
    ids: set = set()
    duplicados = 0
    campo_id = "id"
    with open(tmp, "w", encoding="utf-8") as f:
        for r in ext(cfg, seg, ao_progredir=ao_progredir, estado=estado):
            plano = _achatar(r)
            for k in plano:
                colunas.setdefault(k, None)
            if campo_id in plano and plano[campo_id] not in (None, ""):
                chave = str(plano[campo_id])
                if chave in ids:
                    duplicados += 1
                ids.add(chave)
            f.write(json.dumps(plano, ensure_ascii=False) + "\n")
            n += 1
    if n == 0:
        os.remove(tmp)
        raise ErroIntegracao("A consulta não retornou nenhum registro com os filtros informados.")
    nomes = list(colunas)
    with open(tmp, encoding="utf-8") as fi, open(destino, "w", encoding="utf-8", newline="") as fo:
        w = csv.writer(fo, delimiter=";", quoting=csv.QUOTE_MINIMAL, lineterminator="\n")
        w.writerow(nomes)
        for linha in fi:
            r = json.loads(linha)
            w.writerow([_texto(r.get(c)) for c in nomes])
    os.remove(tmp)
    total = estado.get("total")
    limite_atingido = n >= cfg["limite"] and (total is None or total > n)
    fecha = (total is None or total == n or limite_atingido) and duplicados == 0
    return {"registros_recebidos": n, "total_informado_pela_api": total, "duplicados_por_id": duplicados,
            "limite": cfg["limite"], "limite_atingido": limite_atingido, "colunas": len(nomes), "fecha": fecha,
            "segundos": round(time.time() - t0, 2),
            "equacao": (f"{n} recebidos" + (f" = {total} informados pela API" if total is not None else " (a API não informa o total)")
                        + (f"; {duplicados} id(s) repetido(s) entre páginas" if duplicados else "")
                        + ("; LIMITE de registros atingido — extração parcial" if limite_atingido else ""))}


def testar(tipo, config, segredo) -> dict:
    cfg = validar_config(tipo, config)
    amostra, estado = [], {}
    for r in EXTRATORES[tipo](cfg, segredo, maximo=5, estado=estado):
        amostra.append(_achatar(r))
    total = estado.get("total")
    colunas = list(dict.fromkeys(k for r in amostra for k in r))
    return {"ok": True, "total_informado_pela_api": total, "colunas": colunas, "amostra_registros": len(amostra),
            "mensagem": f"Conexão OK. {len(amostra)} registro(s) de amostra, {len(colunas)} coluna(s)"
                        + (f"; a consulta tem {total} registro(s) no total." if total is not None else ".")}


# ───────────────────────────── sincronização → pipeline ─────────────────────────────

def sincronizar(jid, org, iid, usuario):
    """Extrai → grava original.csv do projeto da integração → leitura/perfil/plano (mesmo pipeline das planilhas).
    Se `reaplicar_plano` estiver ligado e já houver um plano aprovado, reaplica as MESMAS ações aprovadas antes."""
    from . import projeto as pj
    it = obter(org, iid, com_segredo=True)
    if not it:
        raise ErroIntegracao("Integração não encontrada.")
    with _lock:
        if iid in _EM_EXECUCAO:
            raise ErroIntegracao("Esta integração já está sincronizando.")
        _EM_EXECUCAO.add(iid)
    try:
        cb = pj._etapa(jid, f"Extraindo dados de {CONECTORES[it['tipo']]['nome']} (filtros aplicados na origem)", 0.0, 0.4)

        def prog(rec, tot):
            cb(rec / tot if tot else 0.5)
        pasta_tmp = os.path.join(arm.DADOS, "orgs", org, "_extracoes")
        os.makedirs(pasta_tmp, exist_ok=True)
        tmp = os.path.join(pasta_tmp, f"{iid}_{jid}.csv")
        try:
            rec = extrair_para_csv(it["tipo"], it["config"], it["segredo"], tmp, prog)
        except BaseException:
            if os.path.exists(tmp):
                os.remove(tmp)
            raise
        # só depois de extrair com sucesso o projeto é criado/atualizado (falha na extração não estraga a versão anterior)
        pid = it.get("projeto_id")
        if not pid or not arm.obter_projeto(org, pid):
            nome_arq = f"{it['tipo']}_{it['config'].get('tabela') or 'api'}.csv"
            pid = arm.criar_projeto(org, it["nome"], nome_arq, usuario)
            _atualizar(iid, projeto_id=pid)
        pj.JOBS[jid]["projeto"] = pid
        anterior = pj.ler_meta(org, pid)
        destino = os.path.join(pj.pasta(org, pid), "original.csv")
        os.replace(tmp, destino)
        rec.update({"conector": it["tipo"], "integracao": iid, "nome": it["nome"], "extraido_em": time.time(),
                    "filtros": it["config"].get("filtros"), "periodo": it["config"].get("periodo"),
                    "tabela": it["config"].get("tabela"), "endereco": it["config"]["url_base"]})
        arm.auditar(org, usuario, "integracao_extracao", {k: v for k, v in rec.items() if k != "extraido_em"}, pid)
        pj.processar_upload(jid, org, pid, destino, {}, usuario)
        meta = pj.ler_meta(org, pid)
        meta["origem_integracao"] = rec
        pj.gravar_meta(org, pid, meta)
        reaplicado = False
        if it["reaplicar_plano"] and anterior.get("status") == "pronto":
            acoes_validas = {a["id"] for a in meta["plano"]["acoes"]}
            acoes = [a for a in anterior.get("acoes_aplicadas", []) if a in acoes_validas]
            tipos = {c: {"tipo": t.get("tipo_final"), "formato": t.get("formato")} for c, t in (anterior.get("tipos") or {}).items()
                     if c in meta["plano"]["tipos"] and t.get("ajustado_pelo_usuario")}
            pj.aprovar(jid, org, pid, acoes, tipos, (anterior.get("setor") or {}).get("setor"),
                       f"{usuario} (reaplicação automática do plano aprovado)")
            meta = pj.ler_meta(org, pid)
            meta["origem_integracao"] = rec
            pj.gravar_meta(org, pid, meta)
            reaplicado = True
        status = "ok" if rec["fecha"] else "divergente"
        _atualizar(iid, ultima_sync=time.time(), ultimo_status=status,
                   ultimo_resumo=json.dumps({"equacao": rec["equacao"], "registros": rec["registros_recebidos"],
                                             "plano_reaplicado": reaplicado, "projeto": pid}, ensure_ascii=False))
        return pid
    except Exception as e:
        _atualizar(iid, ultima_sync=time.time(), ultimo_status="erro", ultimo_resumo=json.dumps({"erro": str(e)[:300]}, ensure_ascii=False))
        raise
    finally:
        with _lock:
            _EM_EXECUCAO.discard(iid)


# ───────────────────────────── agendador ─────────────────────────────

def _vencidas():
    agora = time.time()
    with arm._db() as con:
        rows = con.execute("SELECT id, org_id, intervalo_horas, ultima_sync, criado_por FROM integracoes WHERE intervalo_horas >= 1").fetchall()
    return [dict(r) for r in rows if (r["ultima_sync"] or 0) + r["intervalo_horas"] * 3600 <= agora and r["id"] not in _EM_EXECUCAO]


def iniciar_agendador(intervalo_verificacao=60):
    from . import projeto as pj

    def laco():
        while True:
            try:
                for r in _vencidas():
                    jid = pj.novo_job(r["org_id"], None, "integracao")
                    pj.rodar_em_thread(jid, sincronizar, r["org_id"], r["id"], "agendador")
            except Exception:  # pragma: no cover
                pass
            time.sleep(intervalo_verificacao)
    threading.Thread(target=laco, daemon=True, name="agendador-integracoes").start()
