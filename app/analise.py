"""Etapa 6 — Análise descritiva e diagnóstica (motor determinístico, DuckDB).

Todas as funções recebem `where` (filtros já validados) e só devolvem números calculados aqui.
"""
from __future__ import annotations

import calendar
from datetime import date, timedelta

from .medidas import calcular
from .semantica import colunas_por_papel
from .util import fmt_mes, fmt_valor, jsonable, qi, ql

VAZIO = "(vazio)"


# ───────────────────────────── filtros ─────────────────────────────

def montar_where(filtros: dict | None, colunas_validas: dict) -> tuple[str, list[str]]:
    """filtros = {"Coluna": ["v1", "v2"], "__periodo": {"coluna": "Data", "de": "2024-01-01", "ate": "2024-12-31"}}"""
    if not filtros:
        return "TRUE", []
    partes, desc = [], []
    for c, vals in filtros.items():
        if c == "__periodo":
            col = vals.get("coluna")
            if col not in colunas_validas:
                continue
            if vals.get("de"):
                d = date.fromisoformat(str(vals["de"])[:10])
                partes.append(f"CAST({qi(col)} AS DATE) >= DATE '{d.isoformat()}'")
            if vals.get("ate"):
                d = date.fromisoformat(str(vals["ate"])[:10])
                partes.append(f"CAST({qi(col)} AS DATE) <= DATE '{d.isoformat()}'")
            desc.append(f"{col} entre {vals.get('de') or 'início'} e {vals.get('ate') or 'fim'}")
            continue
        if c not in colunas_validas or not isinstance(vals, list) or not vals:
            continue
        nulos = VAZIO in vals
        outros = [v for v in vals if v != VAZIO]
        conds = []
        if outros:
            conds.append(f"CAST({qi(c)} AS VARCHAR) IN ({', '.join(ql(str(v)) for v in outros)})")
        if nulos:
            conds.append(f"{qi(c)} IS NULL")
        partes.append("(" + " OR ".join(conds) + ")")
        desc.append(f"{c} ∈ {{{', '.join(map(str, vals[:5]))}{'…' if len(vals) > 5 else ''}}}")
    return (" AND ".join(partes) or "TRUE"), desc


# ───────────────────────────── descritiva ─────────────────────────────

def escolher_dimensoes(papeis: dict, max_dims: int = 8) -> list[str]:
    ordem = {"status": 0, "categoria": 1, "regiao": 2, "responsavel": 3, "sim_nao": 4, "dimensao": 5}
    cand = [c for c, p in papeis.items() if p["papel"] in ordem and 2 <= p["distintos"] <= 5000]
    cand.sort(key=lambda c: (ordem[papeis[c]["papel"]], 0 if papeis[c]["distintos"] <= 50 else 1, papeis[c]["distintos"]))
    return cand[:max_dims]


def ranking(con, dim: str, medida: dict, where: str, top: int = 12) -> dict:
    rows = con.execute(f"""SELECT COALESCE(CAST({qi(dim)} AS VARCHAR), {ql(VAZIO)}) AS membro, {medida['sql']} AS v, COUNT(*) AS n
        FROM fato WHERE {where} GROUP BY 1 ORDER BY v DESC NULLS LAST""").fetchall()
    itens = [{"membro": r[0], "valor": jsonable(r[1]), "linhas": r[2]} for r in rows]
    if medida["aditiva"] and len(itens) > top:
        resto = itens[top:]
        itens = itens[:top] + [{"membro": f"Outros ({len(resto)})", "valor": sum(i["valor"] or 0 for i in resto),
                                "linhas": sum(i["linhas"] for i in resto), "outros": True}]
    elif len(itens) > top:
        itens = itens[:top]
    soma = sum((i["valor"] or 0) for i in itens) if medida["aditiva"] else None
    return {"dimensao": dim, "medida": medida["id"], "itens": itens, "soma_itens": soma,
            "sql": f"SELECT {qi(dim)}, {medida['sql']} AS valor FROM fato WHERE {where} GROUP BY 1 ORDER BY 2 DESC"}


def granularidade_temporal(con, col: str, where: str) -> str:
    r = con.execute(f"SELECT MIN(CAST({qi(col)} AS DATE)), MAX(CAST({qi(col)} AS DATE)) FROM fato WHERE {where}").fetchone()
    if not r[0]:
        return "mes"
    dias = (r[1] - r[0]).days
    if dias <= 62:
        return "dia"
    if dias <= 370:
        return "semana" if dias <= 180 else "mes"
    return "mes"


def serie_temporal(con, col: str, medida: dict, where: str, grao: str = "mes") -> dict:
    trunc = {"dia": "day", "semana": "week", "mes": "month", "trimestre": "quarter", "ano": "year"}[grao]
    rows = con.execute(f"""SELECT CAST(date_trunc('{trunc}', CAST({qi(col)} AS DATE)) AS DATE) AS p, {medida['sql']} AS v, COUNT(*) AS n
        FROM fato WHERE {where} AND {qi(col)} IS NOT NULL GROUP BY 1 ORDER BY 1""").fetchall()
    sem_data = con.execute(f"SELECT {medida['sql']}, COUNT(*) FROM fato WHERE {where} AND {qi(col)} IS NULL").fetchone()
    pontos = [{"periodo": jsonable(r[0]), "valor": jsonable(r[1]), "linhas": r[2]} for r in rows]
    # completa períodos sem registro com valor 0 apenas para medidas aditivas (contagem/soma de nada = 0)
    pontos = _completar(pontos, grao, medida["aditiva"])
    if medida["aditiva"]:
        acum, ytd, ano = 0.0, 0.0, None
        for i, p in enumerate(pontos):
            v = p["valor"] or 0
            acum += v
            a = p["periodo"][:4]
            ytd = v if a != ano else ytd + v
            ano = a
            p["acumulado"] = acum
            if grao == "mes":
                p["ytd"] = ytd
                if i >= 2:
                    p["media_movel_3"] = sum((pontos[j]["valor"] or 0) for j in range(i - 2, i + 1)) / 3
    for i, p in enumerate(pontos):
        if i >= 1 and pontos[i - 1]["valor"] not in (None, 0) and p["valor"] is not None:
            p["var_anterior"] = (p["valor"] - pontos[i - 1]["valor"]) / abs(pontos[i - 1]["valor"])
        if grao == "mes" and i >= 12:
            ant = pontos[i - 12]
            if ant["valor"] not in (None, 0) and p["valor"] is not None:
                p["var_ano_anterior"] = (p["valor"] - ant["valor"]) / abs(ant["valor"])
    ultimo = rows[-1][0] if rows else None
    parcial = _periodo_parcial(con, col, where, grao, ultimo)
    return {"coluna": col, "grao": grao, "medida": medida["id"], "pontos": pontos,
            "sem_data": {"valor": jsonable(sem_data[0]), "linhas": sem_data[1]},
            "ultimo_parcial": parcial,
            "sql": f"SELECT date_trunc('{trunc}', {qi(col)}) AS periodo, {medida['sql']} AS valor FROM fato WHERE {where} GROUP BY 1 ORDER BY 1"}


def _proximo(d: date, grao: str) -> date:
    if grao == "dia":
        return d + timedelta(days=1)
    if grao == "semana":
        return d + timedelta(days=7)
    if grao == "mes":
        return date(d.year + (d.month == 12), d.month % 12 + 1, 1)
    if grao == "trimestre":
        m = d.month + 3
        return date(d.year + (m > 12), (m - 1) % 12 + 1, 1)
    return date(d.year + 1, 1, 1)


def _completar(pontos, grao, aditiva):
    if len(pontos) < 2:
        return pontos
    por = {p["periodo"][:10]: p for p in pontos}
    d = date.fromisoformat(pontos[0]["periodo"][:10])
    fim = date.fromisoformat(pontos[-1]["periodo"][:10])
    out = []
    while d <= fim and len(out) < 5000:
        k = d.isoformat()
        out.append(por.get(k) or {"periodo": k, "valor": 0 if aditiva else None, "linhas": 0, "sem_registros": True})
        d = _proximo(d, grao)
    return out


def _periodo_parcial(con, col, where, grao, ultimo):
    if ultimo is None or grao not in ("mes", "semana"):
        return None
    mx = con.execute(f"SELECT MAX(CAST({qi(col)} AS DATE)) FROM fato WHERE {where}").fetchone()[0]
    if mx is None:
        return None
    if grao == "mes":
        fim = date(mx.year, mx.month, calendar.monthrange(mx.year, mx.month)[1])
    else:
        fim = (ultimo if isinstance(ultimo, date) else ultimo.date()) + timedelta(days=6)
    if mx < fim:
        return {"periodo": jsonable(ultimo), "dados_ate": mx.isoformat(),
                "aviso": f"Último período incompleto (dados até {mx.strftime('%d/%m/%Y')}); não é comparado como período cheio."}
    return None


def pareto(con, dim: str, medida: dict, where: str) -> dict | None:
    if not medida["aditiva"]:
        return None
    r = con.execute(f"""WITH g AS (SELECT {qi(dim)} AS k, {medida['sql']} AS v FROM fato WHERE {where} AND {qi(dim)} IS NOT NULL GROUP BY 1),
        o AS (SELECT k, v, SUM(v) OVER (ORDER BY v DESC, k ROWS UNBOUNDED PRECEDING) AS ac, SUM(v) OVER () AS tot,
              ROW_NUMBER() OVER (ORDER BY v DESC, k) AS rk, COUNT(*) OVER () AS n FROM g WHERE v > 0)
        SELECT MIN(rk) FILTER (WHERE ac >= 0.8 * tot), MAX(n), MAX(tot),
               COUNT(*) FILTER (WHERE ac - v < 0.8 * tot), COUNT(*) FILTER (WHERE ac - v >= 0.8 * tot AND ac - v < 0.95 * tot),
               COUNT(*) FILTER (WHERE ac - v >= 0.95 * tot) FROM o""").fetchone()
    if not r or not r[1] or r[1] < 5:
        return None
    k80, n, tot, a, b, c = r
    curva = con.execute(f"""WITH g AS (SELECT {qi(dim)} AS k, {medida['sql']} AS v FROM fato WHERE {where} AND {qi(dim)} IS NOT NULL GROUP BY 1)
        SELECT k, v, SUM(v) OVER (ORDER BY v DESC, k ROWS UNBOUNDED PRECEDING) / SUM(v) OVER () FROM g WHERE v > 0 ORDER BY v DESC, k LIMIT 30""").fetchall()
    return {"dimensao": dim, "medida": medida["id"], "membros": n, "membros_80": k80, "pct_membros_80": k80 / n,
            "abc": {"A": a, "B": b, "C": c}, "total": tot,
            "curva": [{"membro": str(x[0]), "valor": jsonable(x[1]), "acumulado_pct": jsonable(x[2])} for x in curva],
            "regra": "Classe A = membros que somam os primeiros 80% do total; B = até 95%; C = restante (ordenado do maior para o menor)."}


def correlacoes(con, cols: list[str], where: str) -> dict:
    cols = cols[:10]
    pares = []
    for i, a in enumerate(cols):
        for b in cols[i + 1:]:
            r = con.execute(f"SELECT corr({qi(a)}, {qi(b)}), COUNT(*) FILTER (WHERE {qi(a)} IS NOT NULL AND {qi(b)} IS NOT NULL) FROM fato WHERE {where}").fetchone()
            if r[0] is not None:
                pares.append({"a": a, "b": b, "r": jsonable(r[0]), "n": r[1]})
    fortes = [p for p in pares if abs(p["r"]) >= 0.5 and p["n"] >= 30]
    fortes.sort(key=lambda p: -abs(p["r"]))
    return {"colunas": cols, "pares": pares, "fortes": fortes,
            "aviso": "Correlação de Pearson mede associação linear; não prova causa."}


def dispersao(con, a: str, b: str, where: str, n: int = 1500) -> list:
    return [list(map(jsonable, r)) for r in con.execute(
        f"SELECT {qi(a)}, {qi(b)} FROM fato WHERE {where} AND {qi(a)} IS NOT NULL AND {qi(b)} IS NOT NULL "
        f"USING SAMPLE reservoir({n} ROWS) REPEATABLE (7)").fetchall()]


def boxplot(con, dim: str, col: str, where: str, top: int = 8) -> dict:
    rows = con.execute(f"""WITH t AS (SELECT {qi(dim)} AS k FROM fato WHERE {where} AND {qi(dim)} IS NOT NULL AND {qi(col)} IS NOT NULL
                                     GROUP BY 1 ORDER BY COUNT(*) DESC LIMIT {top})
        SELECT CAST(f.{qi(dim)} AS VARCHAR), MIN({qi(col)}), QUANTILE_CONT({qi(col)}, 0.25), MEDIAN({qi(col)}), QUANTILE_CONT({qi(col)}, 0.75), MAX({qi(col)}), COUNT(*)
        FROM fato f JOIN t ON f.{qi(dim)} = t.k WHERE {where} AND {qi(col)} IS NOT NULL GROUP BY 1 ORDER BY 7 DESC""").fetchall()
    return {"dimensao": dim, "coluna": col, "itens": [{"membro": r[0], "box": [jsonable(x) for x in r[1:6]], "n": r[6]} for r in rows]}


def mapa_calor(con, papeis, data_col, medida, where) -> dict | None:
    if not data_col:
        return None
    if papeis[data_col]["tipo"] == "datahora":
        rows = con.execute(f"""SELECT isodow({qi(data_col)}), hour({qi(data_col)}), {medida['sql']} FROM fato
            WHERE {where} AND {qi(data_col)} IS NOT NULL GROUP BY 1, 2""").fetchall()
        return {"tipo": "dia_hora", "x": [f"{h:02d}h" for h in range(24)], "y": ["seg", "ter", "qua", "qui", "sex", "sáb", "dom"],
                "valores": [[r[1], r[0] - 1, jsonable(r[2])] for r in rows], "medida": medida["id"]}
    rows = con.execute(f"""SELECT isodow({qi(data_col)}), month({qi(data_col)}), {medida['sql']} FROM fato
        WHERE {where} AND {qi(data_col)} IS NOT NULL GROUP BY 1, 2""").fetchall()
    if not rows:
        return None
    return {"tipo": "mes_diasemana", "x": ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"],
            "y": ["seg", "ter", "qua", "qui", "sex", "sáb", "dom"],
            "valores": [[r[1] - 1, r[0] - 1, jsonable(r[2])] for r in rows], "medida": medida["id"]}


# ───────────────────────────── diagnóstica ─────────────────────────────

def periodos_comparacao(con, data_col: str, where: str) -> dict | None:
    r = con.execute(f"SELECT MIN(CAST({qi(data_col)} AS DATE)), MAX(CAST({qi(data_col)} AS DATE)) FROM fato WHERE {where}").fetchone()
    if not r[0]:
        return None
    mn, mx = r
    fim_mes = date(mx.year, mx.month, calendar.monthrange(mx.year, mx.month)[1])
    atual_ini = date(mx.year, mx.month, 1)
    parcial = mx < fim_mes
    if parcial:  # usa o último mês completo
        atual_fim = atual_ini - timedelta(days=1)
        atual_ini = date(atual_fim.year, atual_fim.month, 1)
    else:
        atual_fim = fim_mes
    ant_fim = atual_ini - timedelta(days=1)
    ant_ini = date(ant_fim.year, ant_fim.month, 1)
    if ant_ini < date(mn.year, mn.month, 1):
        return None
    out = {"atual": [atual_ini.isoformat(), atual_fim.isoformat()], "anterior": [ant_ini.isoformat(), ant_fim.isoformat()],
           "rotulo_atual": fmt_mes(atual_ini), "rotulo_anterior": fmt_mes(ant_ini), "ultimo_mes_parcial": parcial}
    aa_ini = date(atual_ini.year - 1, atual_ini.month, 1)
    if aa_ini >= date(mn.year, mn.month, 1):
        aa_fim = date(aa_ini.year, aa_ini.month, calendar.monthrange(aa_ini.year, aa_ini.month)[1])
        out["ano_anterior"] = [aa_ini.isoformat(), aa_fim.isoformat()]
        out["rotulo_ano_anterior"] = fmt_mes(aa_ini)
    return out


def _w_periodo(data_col, p):
    return f"CAST({qi(data_col)} AS DATE) BETWEEN DATE '{p[0]}' AND DATE '{p[1]}'"


def decompor_variacao(con, data_col: str, medida: dict, dims: list[str], where: str, periodos: dict,
                      base: str = "anterior") -> dict | None:
    """Decompõe Δ(medida) entre dois períodos por membro de cada dimensão.

    Para medidas aditivas: Δ total = Σ Δ membros (fecha exatamente).
    Para taxas (ex.: churn), decompõe o NUMERADOR (ex.: nº de cancelamentos), que é aditivo.
    """
    if not periodos or base not in periodos:
        return None
    alvo = medida
    if not medida["aditiva"]:
        num = medida.get("numerador")
        if not num:
            return None
        vals = ", ".join(ql(v) for v in num["valores"])
        alvo = {"id": medida["id"] + "::numerador", "sql": f"COUNT(*) FILTER (WHERE {qi(num['coluna'])} IN ({vals}))",
                "aditiva": True, "nome": num.get("nome") or f"Casos ({medida['nome']})", "unidade": "inteiro"}
    wa = f"{where} AND {_w_periodo(data_col, periodos['atual'])}"
    wb = f"{where} AND {_w_periodo(data_col, periodos[base])}"
    va = calcular(con, [alvo], wa)[alvo["id"]] or 0
    vb = calcular(con, [alvo], wb)[alvo["id"]] or 0
    delta = va - vb
    resultado = {"medida": medida["id"], "medida_decomposta": alvo.get("nome", medida["nome"]), "unidade": alvo.get("unidade", medida["unidade"]),
                 "periodo_atual": periodos["atual"], "periodo_base": periodos[base],
                 "rotulo_atual": periodos["rotulo_atual"], "rotulo_base": periodos.get(f"rotulo_{base}"),
                 "valor_atual": va, "valor_base": vb, "delta": delta,
                 "delta_pct": (delta / abs(vb)) if vb else None, "dimensoes": []}
    if not medida["aditiva"]:
        ma = calcular(con, [medida], wa)[medida["id"]]
        mb = calcular(con, [medida], wb)[medida["id"]]
        resultado["taxa_atual"], resultado["taxa_base"] = ma, mb
    if delta == 0:
        return resultado
    for d in dims:
        rows = con.execute(f"""WITH a AS (SELECT COALESCE(CAST({qi(d)} AS VARCHAR), {ql(VAZIO)}) k, {alvo['sql']} v FROM fato WHERE {wa} GROUP BY 1),
            b AS (SELECT COALESCE(CAST({qi(d)} AS VARCHAR), {ql(VAZIO)}) k, {alvo['sql']} v FROM fato WHERE {wb} GROUP BY 1)
            SELECT COALESCE(a.k, b.k), COALESCE(a.v, 0), COALESCE(b.v, 0) FROM a FULL OUTER JOIN b ON a.k = b.k""").fetchall()
        membros = [{"membro": r[0], "atual": float(r[1]), "base": float(r[2]), "delta": float(r[1]) - float(r[2])} for r in rows]
        soma_abs = sum(abs(m["delta"]) for m in membros) or 1
        taxa_geral = delta / vb if vb else 0.0
        for m in membros:
            m["contribuicao"] = m["delta"] / delta
            # desvio em relação a uma variação proporcional (todos variando igual ao total)
            m["esperado_proporcional"] = m["base"] * taxa_geral
            m["desvio_proporcional"] = m["delta"] - m["esperado_proporcional"]
        soma_desv = sum(abs(m["desvio_proporcional"]) for m in membros)
        # fração do desvio total (em relação à variação proporcional) concentrada no membro mais "anormal"; 0–1
        poder = (max(abs(m["desvio_proporcional"]) for m in membros) / soma_desv) if soma_desv else 0
        # dimensões com 1 membro relevante não discriminam
        if len([m for m in membros if abs(m["delta"]) > 0]) < 2:
            poder = 0
        membros.sort(key=lambda m: -abs(m["delta"]))
        top = membros[:8]
        resto = membros[8:]
        concentracao = sum(abs(m["delta"]) for m in membros[:3]) / soma_abs
        # cascata: base → top membros → demais → atual (fecha exatamente)
        cascata = [{"rotulo": resultado["rotulo_base"], "valor": vb, "tipo": "total"}]
        cascata += [{"rotulo": m["membro"], "valor": m["delta"], "tipo": "delta"} for m in top]
        if resto:
            cascata.append({"rotulo": f"Demais ({len(resto)})", "valor": sum(m["delta"] for m in resto), "tipo": "delta"})
        cascata.append({"rotulo": resultado["rotulo_atual"], "valor": va, "tipo": "total"})
        resultado["dimensoes"].append({"dimensao": d, "concentracao_top3": concentracao, "poder_explicativo": poder, "membros": top,
                                       "demais": {"n": len(resto), "delta": sum(m["delta"] for m in resto)},
                                       "cascata": cascata, "fecha": abs(sum(m["delta"] for m in membros) - delta) < 1e-6 * max(1, abs(delta))})
    # dimensões ordenadas pelo membro que mais se afasta de uma variação proporcional (evita que
    # dimensões com 2–3 membros pareçam "explicar" tudo só por terem poucos membros)
    resultado["dimensoes"].sort(key=lambda x: -x["poder_explicativo"])
    return resultado


def risco_por_segmento(con, medida: dict, dims: list[str], where: str) -> list[dict]:
    """Para taxas (churn, atraso): segmentos com taxa acima da média e o excesso de casos que explicam."""
    num = medida.get("numerador")
    if not num:
        return []
    vals = ", ".join(ql(v) for v in num["valores"])
    geral = con.execute(f"SELECT COUNT(*) FILTER (WHERE {qi(num['coluna'])} IN ({vals}))::DOUBLE / NULLIF(COUNT(*), 0), COUNT(*) FROM fato WHERE {where}").fetchone()
    if not geral[0]:
        return []
    out = []
    for d in dims:
        if d == num["coluna"]:
            continue
        rows = con.execute(f"""SELECT COALESCE(CAST({qi(d)} AS VARCHAR), {ql(VAZIO)}), COUNT(*), COUNT(*) FILTER (WHERE {qi(num['coluna'])} IN ({vals}))
            FROM fato WHERE {where} GROUP BY 1 HAVING COUNT(*) >= 30""").fetchall()
        # dimensão que só é preenchida quando o evento ocorre (ex.: "motivo do cancelamento") não explica risco:
        # é consequência do evento. Detectada quando todos os membros preenchidos têm taxa ~0% ou ~100%.
        preench = [(k, n, x) for k, n, x in rows if k != VAZIO]
        if preench and all(x / n >= 0.99 or x / n <= 0.01 for k, n, x in preench):
            continue
        for k, n, x in rows:
            taxa = x / n
            excesso = x - geral[0] * n
            if taxa > geral[0] * 1.2 and excesso >= 5:
                out.append({"dimensao": d, "membro": k, "linhas": n, "casos": x, "taxa": taxa, "taxa_geral": geral[0],
                            "excesso_casos": excesso})
    out.sort(key=lambda r: -r["excesso_casos"])
    return out[:12]


def formatar(v, unidade):
    return fmt_valor(v, unidade)
