"""Etapa 2 — Relatório de qualidade, plano de tratamento (com aprovação) e reconciliação.

Fluxo:
  1. `gerar_plano` lê o bruto + perfil e devolve achados com AÇÕES SUGERIDAS. Nada é aplicado.
  2. O usuário aprova (ou não) cada ação e cada conversão de tipo.
  3. `aplicar_plano` grava `fato.parquet` (linhas processadas, tipadas) e `rejeitadas.parquet`
     (linhas excluídas, com motivo) e gera a reconciliação:  lidas = processadas + rejeitadas.
"""
from __future__ import annotations

import os
from collections import defaultdict
from datetime import date

from .perfil import estatisticas_numericas, expr_conversao, tipo_sql
from .util import fmt_int, fmt_num, jsonable, norm, qi, ql

TIPOS_NUMERICOS = ("inteiro", "decimal", "moeda", "percentual")
TIPOS_DATA = ("data", "datahora")


def _expr_vazia(colunas):
    return " AND ".join(f"NULLIF(trim({qi(c)}), '') IS NULL" for c in colunas) or "FALSE"


def _expr_total(colunas_texto):
    if not colunas_texto:
        return "FALSE"
    conds = [f"regexp_matches(lower(trim({qi(c)})), '^(sub)?total( geral| geral:|:)?\\b|^soma\\b|^totais\\b')"
             for c in colunas_texto[:3]]
    return "(" + " OR ".join(conds) + ")"


def gerar_plano(con, ingestao: dict, perfil: dict) -> dict:
    colunas = [p["coluna"] for p in perfil["colunas"]]
    perfis = {p["coluna"]: p for p in perfil["colunas"]}
    total = perfil["total"]
    acoes, achados = [], []

    # tipos propostos
    tipos = {}
    for c in colunas:
        p = perfis[c]
        tipos[c] = {"tipo": p["tipo"], "formato": p.get("formato"), "proposto": p["tipo"],
                    "confianca": p.get("confianca_tipo", 1.0), "padrao": p.get("padrao_detectado")}
        if p["tipo"] not in ("texto", "vazia"):
            e = expr_conversao(c, p["tipo"], p.get("formato"))
            falhas = con.execute(
                f"SELECT COUNT(*) FROM bruto WHERE NULLIF(trim({qi(c)}), '') IS NOT NULL AND ({e}) IS NULL").fetchone()[0]
            exemplos = [r[0] for r in con.execute(
                f"SELECT DISTINCT {qi(c)} FROM bruto WHERE NULLIF(trim({qi(c)}), '') IS NOT NULL AND ({e}) IS NULL LIMIT 8"
            ).fetchall()]
            tipos[c]["falhas_conversao"] = falhas
            tipos[c]["exemplos_falha"] = exemplos
            if falhas and falhas >= p["preenchidos"]:
                # nenhum valor converte (ex.: '0000-00-00' usado como vazio): propor texto, sem perder nada
                achados.append({"tipo": "observacao_tipo", "gravidade": "media", "coluna": c, "linhas": falhas,
                                "descricao": f"Nenhum valor de '{c}' é {p['tipo']} válido (ex.: {', '.join(map(str, exemplos[:4]))}); "
                                             "proposto manter como texto.",
                                "sugestao": "Se esses valores significam 'vazio' na origem, isso pode ser tratado na origem."})
                tipos[c].update({"tipo": "texto", "proposto": "texto", "formato": None, "falhas_conversao": 0, "exemplos_falha": []})
            elif falhas:
                achados.append({"tipo": "falha_conversao", "gravidade": "alta" if falhas / max(1, p["preenchidos"]) > 0.02 else "media",
                                "coluna": c, "linhas": falhas,
                                "descricao": f"{fmt_int(falhas)} valor(es) de '{c}' não são {p['tipo']} válidos "
                                             f"(ex.: {', '.join(map(str, exemplos[:4]))}). Ficarão vazios se o tipo for aprovado; "
                                             "a linha é mantida.",
                                "sugestao": "Revise a origem ou mantenha a coluna como texto."})
        for obs in p.get("observacoes", []):
            achados.append({"tipo": "observacao_tipo", "gravidade": "info", "coluna": c, "descricao": obs})

    colunas_texto = [c for c in colunas if perfis[c]["tipo"] == "texto"]

    # linhas vazias
    n_vazias = con.execute(f"SELECT COUNT(*) FROM bruto WHERE {_expr_vazia(colunas)}").fetchone()[0]
    if n_vazias:
        acoes.append({"id": "remover_vazias", "tipo": "remover_linhas", "padrao": True,
                      "linhas": n_vazias, "motivo": "Linha totalmente vazia",
                      "descricao": f"Remover {fmt_int(n_vazias)} linha(s) totalmente vazia(s)."})

    # linhas de total/subtotal
    n_total = con.execute(f"SELECT COUNT(*) FROM bruto WHERE {_expr_total(colunas_texto)}").fetchone()[0]
    if n_total:
        ex = con.execute(f"SELECT __linha FROM bruto WHERE {_expr_total(colunas_texto)} LIMIT 10").fetchall()
        acoes.append({"id": "remover_totais", "tipo": "remover_linhas", "padrao": True, "linhas": n_total,
                      "motivo": "Linha de total/subtotal",
                      "descricao": f"Remover {fmt_int(n_total)} linha(s) de TOTAL/SUBTOTAL (linhas {', '.join(str(e[0]) for e in ex)}). "
                                   "Mantê-las duplicaria os totais.",
                      "params": {"colunas": colunas_texto[:3]}})

    # duplicatas exatas
    todas = ", ".join(qi(c) for c in colunas)
    n_dup = con.execute(f"SELECT COALESCE(SUM(n - 1), 0) FROM (SELECT COUNT(*) n FROM bruto GROUP BY {todas} HAVING COUNT(*) > 1)").fetchone()[0]
    if n_dup:
        acoes.append({"id": "remover_duplicadas", "tipo": "remover_linhas", "padrao": False, "linhas": int(n_dup),
                      "motivo": "Linha duplicada (cópia exata de linha anterior)",
                      "descricao": f"Remover {fmt_int(n_dup)} linha(s) duplicada(s) exatas (mantém a 1ª ocorrência). "
                                   "Só aprove se as repetições não forem legítimas (ex.: duas vendas iguais no mesmo dia)."})

    # espaços extras e variações de grafia
    for c in colunas_texto:
        p = perfis[c]
        if p["distintos"] == 0 or p["distintos"] > 5000:
            continue
        grupos = con.execute(f"""
            WITH v AS (SELECT {qi(c)} AS bruto, COUNT(*) AS n FROM bruto WHERE NULLIF(trim({qi(c)}), '') IS NOT NULL GROUP BY 1)
            SELECT bruto, n FROM v""").fetchall()
        por_norm = defaultdict(list)
        for valor, n in grupos:
            por_norm[norm(valor)].append((valor, n))
        mapeamento, afetadas = {}, 0
        exemplos = []
        for chave, vals in por_norm.items():
            if len(vals) > 1 and chave:
                vals.sort(key=lambda x: (-x[1], x[0]))
                canonico = vals[0][0].strip()
                for valor, n in vals:
                    if valor != canonico:
                        mapeamento[valor] = canonico
                        afetadas += n
                if len(exemplos) < 4:
                    exemplos.append(" / ".join(f"'{v}'" for v, _ in vals[:3]) + f" → '{canonico}'")
            elif len(vals) == 1 and vals[0][0] != vals[0][0].strip():
                mapeamento[vals[0][0]] = vals[0][0].strip()
                afetadas += vals[0][1]
        if mapeamento:
            acoes.append({"id": f"unificar::{c}", "tipo": "unificar_grafia", "padrao": False, "coluna": c,
                          "linhas": afetadas, "params": {"mapa": mapeamento},
                          "descricao": f"Unificar {len(mapeamento)} variação(ões) de grafia/espaços em '{c}' "
                                       f"({fmt_int(afetadas)} linhas). {'; '.join(exemplos)}"})

    # numéricos: negativos, outliers
    for c in colunas:
        t = tipos[c]["tipo"]
        if t not in TIPOS_NUMERICOS:
            continue
        e = expr_conversao(c, t, tipos[c]["formato"])
        est = estatisticas_numericas(con, "bruto", e)
        tipos[c]["estatisticas"] = est
        nome = norm(c)
        if est.get("negativos") and any(k in nome.split() for k in ("qtd", "quantidade", "preco", "idade", "qtde", "volume", "unidades")):
            achados.append({"tipo": "negativo_indevido", "gravidade": "media", "coluna": c, "linhas": est["negativos"],
                            "descricao": f"{fmt_int(est['negativos'])} valor(es) negativos em '{c}', onde não se esperam negativos.",
                            "sugestao": "Confirme se são estornos/devoluções legítimos."})
        if est["p25"] is not None and est["p75"] is not None and est["n"] and est["n"] >= 30:
            iqr = est["p75"] - est["p25"]
            if iqr > 0:
                lo, hi = est["p25"] - 3 * iqr, est["p75"] + 3 * iqr
                n_out = con.execute(f"SELECT COUNT(*) FROM bruto WHERE ({e}) < {lo} OR ({e}) > {hi}").fetchone()[0]
                if n_out:
                    acoes.append({"id": f"outliers::{c}", "tipo": "remover_linhas", "padrao": False, "coluna": c,
                                  "linhas": n_out, "motivo": f"Outlier extremo em '{c}' (fora de Q1−3·IQR / Q3+3·IQR)",
                                  "params": {"min": lo, "max": hi},
                                  "descricao": f"{fmt_int(n_out)} outlier(s) extremo(s) em '{c}' fora de "
                                               f"[{fmt_num(lo)} ; {fmt_num(hi)}] (critério IQR×3). Excluir apenas se forem erro de digitação."})
    # datas implausíveis
    hoje = date.today()
    for c in colunas:
        t = tipos[c]["tipo"]
        if t not in TIPOS_DATA:
            continue
        e = expr_conversao(c, t, tipos[c]["formato"])
        r = con.execute(f"""SELECT MIN(x), MAX(x),
            SUM(CASE WHEN year(x) < 1900 OR year(x) > {hoje.year + 30} THEN 1 ELSE 0 END),
            SUM(CASE WHEN CAST(x AS DATE) > DATE '{hoje.isoformat()}' THEN 1 ELSE 0 END)
            FROM (SELECT {e} AS x FROM bruto)""").fetchone()
        tipos[c]["intervalo"] = [jsonable(r[0]), jsonable(r[1])]
        if r[2]:
            acoes.append({"id": f"datas_invalidas::{c}", "tipo": "anular_valor", "padrao": False, "coluna": c,
                          "linhas": r[2], "params": {"cond": f"year(x) < 1900 OR year(x) > {hoje.year + 30}"},
                          "descricao": f"{fmt_int(r[2])} data(s) implausível(is) em '{c}' (ano < 1900 ou > {hoje.year + 30}). "
                                       "Tratar como vazia (a linha é mantida)."})
        if r[3]:
            achados.append({"tipo": "data_futura", "gravidade": "info", "coluna": c, "linhas": r[3],
                            "descricao": f"{fmt_int(r[3])} data(s) futuras em '{c}'. Normal para vencimentos/agendamentos; "
                                         "verifique se for data de ocorrência."})

    # nulos e colunas vazias/constantes
    for c in colunas:
        p = perfis[c]
        if p["tipo"] == "vazia":
            achados.append({"tipo": "coluna_vazia", "gravidade": "info", "coluna": c,
                            "descricao": f"'{c}' está totalmente vazia; ignorada nas análises."})
        elif p["pct_nulos"] > 0:
            g = "alta" if p["pct_nulos"] > 0.3 else ("media" if p["pct_nulos"] > 0.05 else "baixa")
            achados.append({"tipo": "nulos", "gravidade": g, "coluna": c, "linhas": p["nulos"],
                            "descricao": f"'{c}' tem {fmt_int(p['nulos'])} vazio(s) ({fmt_num(p['pct_nulos']*100, 1)}%). "
                                         "Mantidos como vazios; nenhum valor é preenchido automaticamente."})
        if p["distintos"] == 1 and total > 1:
            achados.append({"tipo": "constante", "gravidade": "info", "coluna": c,
                            "descricao": f"'{c}' tem um único valor ('{p['top_valores'][0]['valor']}')."})

    for r in ingestao.get("rejeitados_leitor", [])[:1]:
        achados.insert(0, {"tipo": "rejeicao_leitor", "gravidade": "alta",
                           "linhas": ingestao.get("rejeitados_leitor_total"),
                           "descricao": f"{ingestao.get('rejeitados_leitor_total')} registro(s) com estrutura inválida "
                                        f"foram rejeitados na leitura (ex.: linha {r['linha']}: {r['motivo']})."})
    ordem = {"alta": 0, "media": 1, "baixa": 2, "info": 3}
    achados.sort(key=lambda a: ordem.get(a.get("gravidade"), 9))
    nota = _nota_qualidade(perfis, achados, acoes, total)
    return {"tipos": tipos, "acoes": acoes, "achados": achados, "nota_qualidade": nota}


def _nota_qualidade(perfis, achados, acoes, total) -> dict:
    """Nota 0–100: completude (40), validade de tipos (30), unicidade (15), estrutura (15)."""
    cols = [p for p in perfis.values() if p["tipo"] != "vazia"]
    if not cols or not total:
        return {"nota": 0, "componentes": {}}
    completude = 1 - sum(p["pct_nulos"] for p in cols) / len(cols)
    falhas = sum(a.get("linhas", 0) for a in achados if a["tipo"] == "falha_conversao")
    validade = 1 - min(1, falhas / (total * len(cols)))
    dup = next((a["linhas"] for a in acoes if a["id"] == "remover_duplicadas"), 0)
    unicidade = 1 - min(1, dup / total)
    estrut = 1 - min(1, sum(a["linhas"] for a in acoes if a["id"] in ("remover_vazias", "remover_totais")) / total)
    comp = {"completude": completude, "validade": validade, "unicidade": unicidade, "estrutura": estrut}
    nota = 40 * completude + 30 * validade + 15 * unicidade + 15 * estrut
    return {"nota": round(nota, 1), "componentes": {k: round(v, 4) for k, v in comp.items()},
            "formula": "40×completude + 30×validade + 15×unicidade + 15×estrutura"}


# ───────────────────────────── aplicação ─────────────────────────────

def condicao_acao(acao: dict, tipos: dict, colunas: list[str]) -> str | None:
    if acao["id"] == "remover_vazias":
        return _expr_vazia(colunas)
    if acao["id"] == "remover_totais":
        return _expr_total(acao["params"]["colunas"])
    if acao["id"] == "remover_duplicadas":
        return "__dup_ordem > 1"
    if acao["id"].startswith("outliers::"):
        c = acao["coluna"]
        e = expr_conversao(c, tipos[c]["tipo"], tipos[c]["formato"])
        return f"(({e}) < {acao['params']['min']} OR ({e}) > {acao['params']['max']})"
    return None


def aplicar_plano(con, pasta: str, plano: dict, aprovadas: list[str], tipos_ajustados: dict,
                  ingestao: dict) -> dict:
    colunas = list(plano["tipos"].keys())
    tipos = {c: dict(plano["tipos"][c]) for c in colunas}
    for c, ajuste in (tipos_ajustados or {}).items():
        if c in tipos:
            tipos[c]["tipo"] = ajuste.get("tipo", tipos[c]["tipo"])
            tipos[c]["formato"] = ajuste.get("formato", tipos[c]["formato"])
            if tipos[c]["tipo"] != plano["tipos"][c]["tipo"] or tipos[c]["formato"] != plano["tipos"][c].get("formato"):
                tipos[c]["ajustado_pelo_usuario"] = True
    acoes = {a["id"]: a for a in plano["acoes"]}
    aplicadas = [acoes[i] for i in aprovadas if i in acoes]
    log = []

    precisa_dup = any(a["id"] == "remover_duplicadas" for a in aplicadas)
    todas = ", ".join(qi(c) for c in colunas)
    base = "SELECT *" + (f", ROW_NUMBER() OVER (PARTITION BY {todas} ORDER BY __registro) AS __dup_ordem" if precisa_dup else "") + " FROM bruto"
    # motivo da rejeição: primeira ação aprovada que casa
    casos = []
    for a in aplicadas:
        if a["tipo"] != "remover_linhas":
            continue
        cond = condicao_acao(a, tipos, colunas)
        if cond:
            casos.append(f"WHEN {cond} THEN {ql(a['motivo'])}")
    motivo = ("CASE " + " ".join(casos) + " END") if casos else "CAST(NULL AS VARCHAR)"
    con.execute(f"CREATE OR REPLACE TEMP VIEW _marcado AS SELECT *, {motivo} AS __motivo FROM ({base})")

    # expressões tipadas (com unificação de grafia e anulação aprovadas)
    selects = ["__registro", "__linha"]
    for c in colunas:
        t = tipos[c]["tipo"]
        if t == "vazia":
            t = "texto"
        e = expr_conversao(c, t, tipos[c]["formato"])
        un = next((a for a in aplicadas if a["id"] == f"unificar::{c}"), None)
        if un and t == "texto":
            ramos = " ".join(f"WHEN {qi(c)} = {ql(k)} THEN {ql(v)}" for k, v in un["params"]["mapa"].items())
            e = f"CASE {ramos} ELSE {qi(c)} END"
        an = next((a for a in aplicadas if a["id"] == f"datas_invalidas::{c}"), None)
        if an:
            e = f"CASE WHEN year({e}) < 1900 OR year({e}) > {date.today().year + 30} THEN NULL ELSE {e} END"
        selects.append(f"CAST({e} AS {tipo_sql(t)}) AS {qi(c)}")
        tipos[c]["tipo_final"] = t
    fato = os.path.join(pasta, "fato.parquet")
    rejeitadas = os.path.join(pasta, "rejeitadas.parquet")
    con.execute(f"COPY (SELECT {', '.join(selects)} FROM _marcado WHERE __motivo IS NULL ORDER BY __registro) "
                f"TO {ql(fato)} (FORMAT parquet, COMPRESSION zstd, ROW_GROUP_SIZE 122880)")
    con.execute(f"COPY (SELECT __registro, __linha, __motivo AS motivo, {todas} FROM _marcado WHERE __motivo IS NOT NULL ORDER BY __registro) "
                f"TO {ql(rejeitadas)} (FORMAT parquet, COMPRESSION zstd)")
    for a in aplicadas:
        log.append({"acao": a["id"], "descricao": a["descricao"], "linhas_previstas": a.get("linhas")})
    for c in colunas:
        if tipos[c]["tipo"] != tipos[c]["proposto"]:
            log.append({"acao": f"tipo::{c}", "descricao": f"Tipo de '{c}' ajustado pelo usuário: {tipos[c]['proposto']} → {tipos[c]['tipo']}"})
        elif tipos[c]["tipo"] not in ("texto", "vazia"):
            log.append({"acao": f"tipo::{c}", "descricao": f"Conversão aprovada: '{c}' texto → {tipos[c]['tipo']}"
                                                          + (f" (formato {tipos[c]['formato']})" if tipos[c]["formato"] else "")})
    con.execute(f"CREATE OR REPLACE VIEW fato AS SELECT * FROM read_parquet({ql(fato)})")
    con.execute(f"CREATE OR REPLACE VIEW rejeitadas AS SELECT * FROM read_parquet({ql(rejeitadas)})")
    rec = reconciliar(con, ingestao, tipos, colunas)
    return {"tipos": tipos, "log": log, "reconciliacao": rec, "acoes_aplicadas": [a["id"] for a in aplicadas]}


def reconciliar(con, ingestao: dict, tipos: dict, colunas: list[str]) -> dict:
    lidos = ingestao["registros_lidos"]
    rej_leitor = ingestao.get("rejeitados_leitor_total", len(ingestao.get("rejeitados_leitor", [])))
    processadas = con.execute("SELECT COUNT(*) FROM fato").fetchone()[0]
    por_motivo = con.execute("SELECT motivo, COUNT(*) FROM rejeitadas GROUP BY 1 ORDER BY 2 DESC").fetchall()
    rej_plano = sum(n for _, n in por_motivo)
    motivos = [{"motivo": m, "linhas": n} for m, n in por_motivo]
    if rej_leitor:
        motivos.insert(0, {"motivo": "Estrutura inválida na leitura (ver ingestão)", "linhas": rej_leitor})
    ok_linhas = lidos == processadas + rej_plano + rej_leitor
    # conservação de valores: Σ(bruto convertido) = Σ(processadas) + Σ(rejeitadas)
    somas = []
    for c in colunas:
        t = tipos[c].get("tipo_final", tipos[c]["tipo"])
        if t not in TIPOS_NUMERICOS:
            continue
        e = expr_conversao(c, t, tipos[c]["formato"])
        s_bruto = con.execute(f"SELECT SUM({e}), COUNT({e}) FROM bruto").fetchone()
        s_fato = con.execute(f"SELECT SUM({qi(c)}), COUNT({qi(c)}) FROM fato").fetchone()
        s_rej = con.execute(f"SELECT SUM({e}), COUNT({e}) FROM rejeitadas").fetchone()
        b, f, r = (s_bruto[0] or 0), (s_fato[0] or 0), (s_rej[0] or 0)
        tol = 1e-6 * max(1.0, abs(b))
        somas.append({"coluna": c, "soma_origem": b, "soma_processada": f, "soma_rejeitada": r,
                      "diferenca": b - f - r, "ok": abs(b - f - r) <= tol,
                      "valores_origem": s_bruto[1], "valores_processados": s_fato[1], "valores_rejeitados": s_rej[1]})
    falhas = []
    for c in colunas:
        t = tipos[c].get("tipo_final", tipos[c]["tipo"])
        if t in ("texto", "vazia"):
            continue
        n = con.execute(f"""SELECT COUNT(*) FROM fato f JOIN bruto b USING (__registro)
                            WHERE NULLIF(trim(b.{qi(c)}), '') IS NOT NULL AND f.{qi(c)} IS NULL""").fetchone()[0]
        if n:
            falhas.append({"coluna": c, "valores_vazios_por_falha": n})
    return {
        "linhas_lidas": lidos, "linhas_processadas": processadas,
        "linhas_rejeitadas": rej_plano + rej_leitor, "rejeicoes_por_motivo": motivos,
        "fecha": ok_linhas,
        "equacao": f"{fmt_int(lidos)} lidas = {fmt_int(processadas)} processadas + {fmt_int(rej_plano + rej_leitor)} rejeitadas",
        "conservacao_valores": somas,
        "conservacao_ok": all(s["ok"] for s in somas),
        "falhas_conversao": falhas,
    }
