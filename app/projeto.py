"""Orquestra o pipeline do "analista": ingestão → perfil → plano (aprovação) → modelo → medidas → análises."""
from __future__ import annotations

import json
import os
import threading
import time
import traceback
import uuid
from collections import OrderedDict

import duckdb

from . import analise, armazenamento as arm, narrativa, preditivo
from .ingest import ingerir
from .medidas import calcular, escolher_data_principal, medida_principal_aditiva, montar_biblioteca, INTEL_TEMPO_DAX
from .modelo import propor_modelo
from .perfil import perfilar
from .plano import aplicar_plano, gerar_plano
from .semantica import PAPEIS, SETORES, amostras_texto, classificar_setor, colunas_por_papel, papeis_colunas
from .util import fmt_data, jsonable, qi, ql

JOBS: dict[str, dict] = {}
_CACHE: "OrderedDict[str, dict]" = OrderedDict()
_CACHE_MAX = 64
_cache_lock = threading.Lock()


# ───────────────────────────── utilidades ─────────────────────────────

def pasta(org, pid):
    return arm.pasta_projeto(org, pid)


def ler_meta(org, pid) -> dict:
    p = os.path.join(pasta(org, pid), "meta.json")
    if not os.path.exists(p):
        return {}
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def gravar_meta(org, pid, meta):
    p = os.path.join(pasta(org, pid), "meta.json")
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, default=jsonable)
    os.replace(tmp, p)
    with _cache_lock:
        for k in [k for k in _CACHE if k.startswith(pid + "|")]:
            del _CACHE[k]


def conectar(org, pid, com_bruto=True) -> duckdb.DuckDBPyConnection:
    d = pasta(org, pid)
    con = duckdb.connect(config={"threads": max(1, (os.cpu_count() or 2))})
    for nome in ("bruto", "fato", "rejeitadas"):
        arq = os.path.join(d, f"{nome}.parquet")
        if os.path.exists(arq) and (com_bruto or nome != "bruto"):
            con.execute(f"CREATE VIEW {nome} AS SELECT * FROM read_parquet({ql(arq)})")
    return con


def novo_job(org, pid, tipo):
    jid = uuid.uuid4().hex[:12]
    JOBS[jid] = {"id": jid, "org": org, "projeto": pid, "tipo": tipo, "status": "executando", "etapa": "Iniciando",
                 "progresso": 0.0, "inicio": time.time(), "erro": None, "etapas": []}
    return jid


def _etapa(jid, nome, ini, fim):
    j = JOBS[jid]
    if j["etapas"] and j["etapas"][-1]["fim"] is None:
        j["etapas"][-1]["fim"] = time.time()
    j["etapa"] = nome
    j["progresso"] = ini
    j["etapas"].append({"nome": nome, "inicio": time.time(), "fim": None})

    def cb(f):
        j["progresso"] = ini + (fim - ini) * max(0.0, min(1.0, f))
    return cb


def _finalizar(jid, erro=None):
    j = JOBS[jid]
    if j["etapas"] and j["etapas"][-1]["fim"] is None:
        j["etapas"][-1]["fim"] = time.time()
    j["status"] = "erro" if erro else "concluido"
    j["erro"] = erro
    j["progresso"] = 1.0 if not erro else j["progresso"]
    j["duracao"] = round(time.time() - j["inicio"], 2)


def rodar_em_thread(jid, fn, *args):
    def alvo():
        try:
            fn(jid, *args)
            _finalizar(jid)
        except Exception as e:  # erro com mensagem clara em português
            traceback.print_exc()
            msg = str(e)
            if not any(c in msg for c in "ãçéó"):
                msg = f"Falha ao processar: {msg}"
            _finalizar(jid, msg)
            p = JOBS[jid]["projeto"]
            arm.atualizar_projeto(p, status="erro")
    threading.Thread(target=alvo, daemon=True).start()


# ───────────────────────────── etapa 1+2: ingestão, perfil, plano ─────────────────────────────

def processar_upload(jid, org, pid, arquivo, opcoes, usuario):
    d = pasta(org, pid)
    for f in ("bruto.parquet", "fato.parquet", "rejeitadas.parquet"):
        if os.path.exists(os.path.join(d, f)):
            os.remove(os.path.join(d, f))
    arm.atualizar_projeto(pid, status="processando")
    ing = ingerir(arquivo, d, progresso=_etapa(jid, "Lendo arquivo (streaming → Parquet)", 0.0, 0.45), **(opcoes or {}))
    ingd = ing.to_dict()
    con = conectar(org, pid)
    perfil = perfilar(con, "bruto", ing.colunas, ing.tipos_nativos_excel, progresso=_etapa(jid, "Perfilando colunas", 0.45, 0.8))
    cb = _etapa(jid, "Gerando relatório de qualidade e plano de tratamento", 0.8, 0.98)
    plano = gerar_plano(con, ingd, perfil)
    amostras = {c: [t["valor"] for t in next(p for p in perfil["colunas"] if p["coluna"] == c)["top_valores"]]
                for c in ing.colunas}
    setor = classificar_setor(ing.colunas, amostras)
    cb(1.0)
    con.close()
    meta = {"versao": 1, "status": "aguardando_aprovacao", "arquivo": os.path.basename(arquivo), "opcoes": opcoes or {},
            "ingestao": ingd, "perfil": perfil, "plano": plano, "setor_sugerido": setor, "historico": []}
    antigo = ler_meta(org, pid)
    if antigo.get("historico"):
        meta["historico"] = antigo["historico"]
    meta["historico"].append({"quando": time.time(), "evento": "ingestao", "usuario": usuario,
                              "detalhe": f"{ing.registros_lidos} registros lidos ({ing.formato})"})
    gravar_meta(org, pid, meta)
    arm.atualizar_projeto(pid, status="aguardando_aprovacao", linhas=ing.registros_lidos)
    arm.auditar(org, usuario, "ingestao", {"arquivo": os.path.basename(arquivo), "lidos": ing.registros_lidos,
                                           "rejeitados_leitor": len(ing.rejeitados_leitor), "segundos": ing.segundos}, pid)


# ───────────────────────────── aprovação → modelo, medidas ─────────────────────────────

def aprovar(jid, org, pid, aprovadas, tipos_ajustados, setor_escolhido, usuario):
    meta = ler_meta(org, pid)
    con = conectar(org, pid)
    _etapa(jid, "Aplicando plano aprovado e reconciliando", 0.0, 0.5)
    res = aplicar_plano(con, pasta(org, pid), meta["plano"], aprovadas, tipos_ajustados, meta["ingestao"])
    _etapa(jid, "Classificando papéis das colunas", 0.5, 0.6)
    papeis = papeis_colunas(con, res["tipos"], meta["perfil"])
    setor = dict(meta["setor_sugerido"])
    if setor_escolhido and (setor_escolhido in SETORES or setor_escolhido == "generico"):
        if setor_escolhido != setor["setor"]:
            setor["escolhido_pelo_usuario"] = True
        setor["setor"] = setor_escolhido
        setor["nome"] = SETORES[setor_escolhido]["nome"] if setor_escolhido in SETORES else "Genérico"
        setor["perguntar"] = False
    meta.update({"tipos": res["tipos"], "reconciliacao": res["reconciliacao"], "log_tratamento": res["log"],
                 "acoes_aplicadas": res["acoes_aplicadas"], "setor": setor, "papeis": papeis})
    _etapa(jid, "Modelando (estrela) e gerando medidas", 0.6, 0.9)
    _montar_semantica(con, meta)
    meta["status"] = "pronto"
    meta["versao"] = meta.get("versao", 1) + 1
    meta["historico"].append({"quando": time.time(), "evento": "aprovacao", "usuario": usuario,
                              "detalhe": f"{len(res['acoes_aplicadas'])} ação(ões) aprovada(s); {res['reconciliacao']['equacao']}"})
    con.close()
    gravar_meta(org, pid, meta)
    arm.atualizar_projeto(pid, status="pronto", linhas=res["reconciliacao"]["linhas_processadas"], versao=meta["versao"])
    for item in res["log"]:
        arm.auditar(org, usuario, "tratamento_aprovado", item, pid)
    arm.auditar(org, usuario, "reconciliacao", {"equacao": res["reconciliacao"]["equacao"], "fecha": res["reconciliacao"]["fecha"]}, pid)


def _montar_semantica(con, meta):
    papeis, tipos = meta["papeis"], meta["tipos"]
    data_principal = escolher_data_principal(papeis, meta["perfil"])
    medidas = montar_biblioteca(con, meta["setor"]["setor"], papeis, tipos, meta["perfil"])
    meta["data_principal"] = data_principal
    meta["medidas"] = medidas
    meta["modelo"] = propor_modelo(con, papeis, meta["perfil"], data_principal)
    prim = medida_principal_aditiva(medidas)
    meta["intel_tempo"] = ({k: v.format(m=prim["nome"]) for k, v in INTEL_TEMPO_DAX.items()} if data_principal else {})
    meta["intel_tempo_medida"] = prim["id"]


def ajustar_papeis(org, pid, novos: dict, usuario):
    meta = ler_meta(org, pid)
    con = conectar(org, pid)
    for c, p in novos.items():
        if c in meta["papeis"] and p in PAPEIS:
            antigo = meta["papeis"][c]["papel"]
            meta["papeis"][c].update(papel=p, rotulo=PAPEIS[p], motivo="ajustado pelo usuário")
            arm.auditar(org, usuario, "papel_ajustado", f"'{c}': {antigo} → {p}", pid)
    _montar_semantica(con, meta)
    meta["versao"] += 1
    con.close()
    gravar_meta(org, pid, meta)
    return meta


def ajustar_setor(org, pid, setor, usuario):
    meta = ler_meta(org, pid)
    if setor not in SETORES and setor != "generico":
        raise ValueError("Setor inválido.")
    meta["setor"].update(setor=setor, nome=SETORES[setor]["nome"] if setor in SETORES else "Genérico",
                         perguntar=False, escolhido_pelo_usuario=True)
    con = conectar(org, pid)
    _montar_semantica(con, meta)
    meta["versao"] += 1
    con.close()
    gravar_meta(org, pid, meta)
    arm.auditar(org, usuario, "setor_ajustado", setor, pid)
    return meta


# ───────────────────────────── painel (dashboards + análises) ─────────────────────────────

def painel(org, pid, filtros: dict | None) -> dict:
    meta = ler_meta(org, pid)
    chave = f"{pid}|{meta.get('versao')}|{json.dumps(filtros or {}, sort_keys=True, default=str)}"
    with _cache_lock:
        if chave in _CACHE:
            _CACHE.move_to_end(chave)
            return _CACHE[chave]
    t0 = time.time()
    con = conectar(org, pid, com_bruto=False)
    papeis, medidas = meta["papeis"], meta["medidas"]
    where, desc_filtros = analise.montar_where(filtros, papeis)
    data_col = meta.get("data_principal")
    kpis = calcular(con, medidas, where)
    prim = next(m for m in medidas if m["primaria"])
    prim_ad = medida_principal_aditiva(medidas)
    dims = analise.escolher_dimensoes(papeis)
    out = {"filtros_aplicados": desc_filtros, "where_sql": where, "kpis": kpis, "primaria": prim["id"],
           "primaria_aditiva": prim_ad["id"], "dimensoes": dims}

    # comparação mês atual × anterior por KPI
    periodos = analise.periodos_comparacao(con, data_col, where) if data_col else None
    out["periodos"] = periodos
    if periodos:
        wa = f"{where} AND CAST({qi(data_col)} AS DATE) BETWEEN DATE '{periodos['atual'][0]}' AND DATE '{periodos['atual'][1]}'"
        wb = f"{where} AND CAST({qi(data_col)} AS DATE) BETWEEN DATE '{periodos['anterior'][0]}' AND DATE '{periodos['anterior'][1]}'"
        out["kpis_atual"] = calcular(con, medidas, wa)
        out["kpis_anterior"] = calcular(con, medidas, wb)
        mx = con.execute(f"SELECT MIN(CAST({qi(data_col)} AS DATE)), MAX(CAST({qi(data_col)} AS DATE)) FROM fato WHERE {where}").fetchone()
        out["periodo_texto"] = f"{fmt_data(mx[0])} a {fmt_data(mx[1])}"

    # séries
    if data_col:
        grao = analise.granularidade_temporal(con, data_col, where)
        out["serie"] = analise.serie_temporal(con, data_col, prim_ad, where, grao)
        out["serie_mensal"] = analise.serie_temporal(con, data_col, prim_ad, where, "mes")
        if prim["id"] != prim_ad["id"]:
            out["serie_primaria"] = analise.serie_temporal(con, data_col, prim, where, "mes")
        if prim_ad["id"] != "registros":
            reg = next(m for m in medidas if m["id"] == "registros")
            out["serie_registros"] = analise.serie_temporal(con, data_col, reg, where, grao)
        out["mapa_calor"] = analise.mapa_calor(con, papeis, data_col, prim_ad, where)

    # rankings (barras) – medida aditiva e, se a primária for taxa, também a taxa
    out["rankings"] = [analise.ranking(con, d, prim_ad, where) for d in dims]
    if prim["id"] != prim_ad["id"]:
        out["rankings_primaria"] = [analise.ranking(con, d, prim, where, top=15) for d in dims[:4] if d != (prim.get("numerador") or {}).get("coluna")]

    # pareto: dimensão com mais membros
    cand_par = sorted([c for c, p in papeis.items() if p["papel"] in ("chave", "categoria", "dimensao", "responsavel", "regiao") and 10 <= p["distintos"] <= 1_000_000],
                      key=lambda c: (papeis[c]["papel"] != "chave", -papeis[c]["distintos"]))
    out["pareto"] = None
    for c in cand_par[:3]:
        if c == (meta["modelo"]["fato"].get("chave_unica")):
            continue
        out["pareto"] = analise.pareto(con, c, prim_ad, where)
        if out["pareto"]:
            break

    num_cols = colunas_por_papel(papeis, "moeda", "quantidade", "medida", "custo", "meta", "duracao", "percentual")
    out["correlacoes"] = analise.correlacoes(con, num_cols, where) if len(num_cols) >= 2 else None
    if out["correlacoes"] and out["correlacoes"]["fortes"]:
        f = out["correlacoes"]["fortes"][0]
        out["dispersao"] = {"a": f["a"], "b": f["b"], "r": f["r"], "pontos": analise.dispersao(con, f["a"], f["b"], where)}
    if num_cols:
        from .perfil import histograma
        alvo = (prim_ad["colunas"] or num_cols)[0] if prim_ad["colunas"] and prim_ad["colunas"][0] in num_cols else num_cols[0]
        out["histograma"] = {"coluna": alvo, "bins": histograma(con, f"(SELECT * FROM fato WHERE {where})", qi(alvo))}
        if dims:
            out["boxplot"] = analise.boxplot(con, dims[0], alvo, where)

    # diagnóstica
    if periodos:
        out["diagnostico"] = analise.decompor_variacao(con, data_col, prim if prim.get("numerador") or prim["aditiva"] else prim_ad, dims, where, periodos)
        if out["diagnostico"] is None:
            out["diagnostico"] = analise.decompor_variacao(con, data_col, prim_ad, dims, where, periodos)
        if "ano_anterior" in periodos:
            out["diagnostico_yoy"] = analise.decompor_variacao(con, data_col, prim_ad, dims, where, periodos, base="ano_anterior")
    taxa = next((m for m in medidas if m.get("numerador") and m["sentido"] == "menor_melhor"), None)
    out["risco_segmento"] = analise.risco_por_segmento(con, taxa, dims, where) if taxa else []
    out["medida_taxa"] = taxa["id"] if taxa else None

    # preditiva (rápida)
    eventos = kpis.get("registros") or 0
    out["previsao"] = preditivo.prever(con, data_col, prim_ad, where, eventos)
    out["anomalias"] = preditivo.anomalias(con, data_col, prim_ad, dims, where)
    cliente = next((c for c in colunas_por_papel(papeis, "chave", "categoria", "dimensao") if "client" in c.lower() or "assinante" in c.lower()), None)
    moeda = next((m["colunas"][0] for m in medidas if m["id"].startswith("soma::") and m["unidade"] == "moeda"), None)
    out["rfm"] = preditivo.rfm(con, cliente, data_col, moeda, where)

    # verificações de consistência (totais do painel = total da base)
    out["consistencia"] = _consistencia(con, out, prim_ad, kpis, where)
    # narrativa
    q = meta["plano"]["nota_qualidade"]
    out["narrativa"] = narrativa.gerar({
        "medidas": medidas, "kpis": kpis, "qualidade": q, "primaria": prim["id"], "diagnostico": out.get("diagnostico"),
        "pareto": out["pareto"], "risco_segmento": out["risco_segmento"], "medida_taxa": out["medida_taxa"],
        "previsao": out["previsao"], "anomalias": out["anomalias"], "medida_serie": prim_ad["id"],
        "achados_altos": [a for a in meta["plano"]["achados"] if a.get("gravidade") == "alta"],
        "periodo_texto": out.get("periodo_texto"), "ultimo_mes_parcial": (periodos or {}).get("ultimo_mes_parcial")})
    out["tempo_ms"] = round((time.time() - t0) * 1000)
    con.close()
    out = json.loads(json.dumps(out, default=jsonable))
    with _cache_lock:
        _CACHE[chave] = out
        if len(_CACHE) > _CACHE_MAX:
            _CACHE.popitem(last=False)
    return out


def _consistencia(con, out, prim_ad, kpis, where):
    checks = []
    total = kpis.get(prim_ad["id"]) or 0
    tol = lambda a, b: abs((a or 0) - (b or 0)) <= 1e-6 * max(1.0, abs(b or 0))  # noqa: E731
    if out.get("serie"):
        s = out["serie"]
        soma = sum((p["valor"] or 0) for p in s["pontos"]) + (s["sem_data"]["valor"] or 0)
        checks.append({"verificacao": f"Σ série temporal + linhas sem data = total de {prim_ad['nome']}", "esperado": total, "obtido": soma, "ok": tol(soma, total)})
    for r in out.get("rankings", []):
        checks.append({"verificacao": f"Σ barras por '{r['dimensao']}' (incl. Outros e vazio) = total", "esperado": total, "obtido": r["soma_itens"], "ok": tol(r["soma_itens"], total)})
    n = con.execute(f"SELECT COUNT(*) FROM fato WHERE {where}").fetchone()[0]
    checks.append({"verificacao": "Registros do painel = COUNT(*) da base filtrada", "esperado": n, "obtido": kpis.get("registros"), "ok": n == kpis.get("registros")})
    return {"ok": all(c["ok"] for c in checks), "checks": checks}


def risco(org, pid):
    meta = ler_meta(org, pid)
    con = conectar(org, pid, com_bruto=False)
    taxa = next((m for m in meta["medidas"] if m.get("numerador") and m["sentido"] == "menor_melhor"), None)
    if not taxa:
        con.close()
        return {"ok": False, "motivo": "A base não tem uma medida de evento (cancelamento, churn, atraso) para modelar risco."}
    r = preditivo.risco_classificacao(con, taxa, meta["papeis"], meta["tipos"])
    con.close()
    return json.loads(json.dumps(r, default=jsonable))


# ───────────────────────────── linhagem e linhas ─────────────────────────────

def linhas(org, pid, filtros, pagina=1, por_pagina=100, busca=None, ordem=None, revelar=False, extra_where=None, fonte="fato"):
    meta = ler_meta(org, pid)
    con = conectar(org, pid, com_bruto=False)
    papeis = meta["papeis"]
    where, _ = analise.montar_where(filtros, papeis)
    if extra_where:
        where = f"({where}) AND ({extra_where})"
    if busca:
        cols_txt = [c for c, p in papeis.items() if p["tipo"] in ("texto",) and p["papel"] != "sensivel"]
        if cols_txt:
            b = ql("%" + busca.lower() + "%")
            where += " AND (" + " OR ".join(f"lower({qi(c)}) LIKE {b}" for c in cols_txt[:40]) + ")"
    colunas = list(meta["tipos"].keys())
    if fonte == "rejeitadas":
        colunas = ["motivo"] + colunas
        where = "TRUE"
    ordem_sql = "__registro"
    if ordem and ordem.get("coluna") in colunas:
        ordem_sql = f"{qi(ordem['coluna'])} {'DESC' if ordem.get('desc') else 'ASC'} NULLS LAST, __registro"
    total = con.execute(f"SELECT COUNT(*) FROM {fonte} WHERE {where}").fetchone()[0]
    off = max(0, (int(pagina) - 1) * int(por_pagina))
    sel = ", ".join(["__registro", "__linha"] + [qi(c) for c in colunas])
    rows = con.execute(f"SELECT {sel} FROM {fonte} WHERE {where} ORDER BY {ordem_sql} LIMIT {int(por_pagina)} OFFSET {off}").fetchall()
    con.close()
    from .util import mascarar
    sens = {c: meta["tipos"][c].get("padrao") for c, p in papeis.items() if p["papel"] == "sensivel"}
    saida = []
    for r in rows:
        r = list(r)
        for i, c in enumerate(colunas):
            if c in sens and not revelar:
                r[i + 2] = mascarar(r[i + 2], sens[c])
        saida.append([jsonable(x) for x in r])
    return {"colunas": ["__registro", "__linha"] + colunas, "linhas": saida, "total": total, "pagina": pagina,
            "por_pagina": por_pagina, "mascaradas": [] if revelar else list(sens), "where": where}


def linhagem(org, pid, medida_id, filtros, pagina=1):
    meta = ler_meta(org, pid)
    m = next((x for x in meta["medidas"] if x["id"] == medida_id), None)
    if not m:
        raise KeyError("medida")
    con = conectar(org, pid, com_bruto=False)
    where, desc = analise.montar_where(filtros, meta["papeis"])
    valor = calcular(con, [m], where)[m["id"]]
    con.close()
    # linhas de origem: as que contribuem (filtro da própria medida, quando houver)
    extra = None
    if m.get("numerador"):
        n = m["numerador"]
        extra = f"{qi(n['coluna'])} IN ({', '.join(ql(v) for v in n['valores'])})"
    elif m["colunas"]:
        extra = " AND ".join(f"{qi(c)} IS NOT NULL" for c in m["colunas"])
    rows = linhas(org, pid, filtros, pagina=pagina, por_pagina=50, extra_where=extra)
    return {"medida": m, "valor": jsonable(valor), "filtros": desc, "where": where,
            "sql_completo": f"SELECT {m['sql']} AS {qi(m['nome'])}\nFROM fato\nWHERE {where};",
            "linhas_origem": rows, "criterio_linhas": extra or "todas as linhas do filtro"}
