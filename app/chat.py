"""Etapa 9 — Chat analítico.

Tradutor por regras (determinístico e auditável) de perguntas em português para consultas no motor.
O sistema mostra o que entendeu, o SQL executado e o resultado. Se não identificar com segurança a
métrica/coluna pedida, responde que não consegue — não chuta.
"""
from __future__ import annotations

import re

from . import analise
from .medidas import calcular, distintos, media, soma
from .util import MESES, fmt_mes, fmt_valor, norm, qi, ql

MESES_N = {norm(m): i + 1 for i, m in enumerate(MESES)} | {m[:3]: i + 1 for i, m in enumerate(map(norm, MESES))}


def _contem(q: str, termo: str) -> bool:
    t = norm(termo)
    return bool(t) and re.search(rf"(^| ){re.escape(t)}( |$)", q) is not None


def interpretar(con, pergunta: str, ctx: dict) -> dict:
    q = norm(pergunta)
    medidas = ctx["medidas"]
    papeis = ctx["papeis"]
    data_col = ctx.get("data_principal")
    entendido = {"pergunta": pergunta}
    # medida
    medida = None
    for m in sorted(medidas, key=lambda m: -len(m["nome"])):
        if _contem(q, m["nome"]) or (m["id"].startswith("soma::") and _contem(q, m["colunas"][0])):
            medida = m
            break
    num_cols = [c for c, p in papeis.items() if p["papel"] in ("moeda", "quantidade", "medida", "custo", "meta", "duracao", "percentual")]
    if not medida:
        for c in sorted(num_cols, key=lambda c: -len(c)):
            if _contem(q, c):
                if re.search(r"\bmedia\b|\bmedio\b", q):
                    medida = media(c)
                else:
                    medida = soma(c, unidade="moeda" if papeis[c]["papel"] == "moeda" else "decimal")
                break
    if not medida and re.search(r"\b(quantos|quantas|numero de|qtd|quantidade de|volume de|contagem)\b", q):
        alvo = next((c for c, p in papeis.items() if p["papel"] in ("chave", "categoria", "dimensao", "responsavel", "regiao")
                     and _contem(q, c)), None)
        medida = distintos(alvo) if alvo and papeis[alvo]["papel"] == "chave" else next(m for m in medidas if m["id"] == "registros")
    if not medida and re.search(r"\b(receita|faturamento|vendas|valor)\b", q):
        medida = next((m for m in medidas if m["primaria"]), None)
    # dimensão de agrupamento
    dim = None
    dims = [c for c, p in papeis.items() if p["papel"] in ("categoria", "dimensao", "regiao", "responsavel", "status", "sim_nao", "chave")]
    m_por = re.search(r"\b(por|cada|entre os|entre as|dos|das)\s+(.+)$", q)
    if m_por:
        resto = m_por.group(2)
        dim = next((c for c in sorted(dims, key=lambda c: -len(c)) if _contem(resto, c) or _contem(resto, c + "s") or _contem(resto, c + "es")), None)
    # filtros por valor citado
    filtros = {}
    for c in [d for d in dims if papeis[d]["distintos"] <= 500 and d != dim]:
        vals = [r[0] for r in con.execute(f"SELECT DISTINCT CAST({qi(c)} AS VARCHAR) FROM fato WHERE {qi(c)} IS NOT NULL LIMIT 500").fetchall()]
        for v in vals:
            if len(norm(v)) >= 3 and _contem(q, v):
                filtros.setdefault(c, []).append(v)
    # mês citado
    mes, ano = None, None
    for tok in q.split():
        if tok in MESES_N and mes is None:
            mes = MESES_N[tok]
        if re.fullmatch(r"(19|20)\d{2}", tok):
            ano = int(tok)
    m_data = re.search(r"\b(\d{1,2})/(\d{4})\b", pergunta)
    if m_data:
        mes, ano = int(m_data.group(1)), int(m_data.group(2))

    where, desc = analise.montar_where(filtros, papeis)
    entendido.update({"medida": medida["nome"] if medida else None, "dimensao": dim, "filtros": desc})

    if re.search(r"\b(por que|porque|pq|motivo|causa)\b", q) and re.search(r"\b(subiu|aumentou|caiu|diminuiu|cresceu|piorou|melhorou|variou|mudou|caiu)\b", q):
        if not data_col:
            return _nao(entendido, "A base não tem coluna de data; não dá para comparar períodos.")
        alvo = medida or next(m for m in medidas if m["primaria"])
        periodos = analise.periodos_comparacao(con, data_col, where)
        if mes:
            import calendar
            from datetime import date, timedelta
            a = ano or int(periodos["atual"][0][:4]) if periodos else ano
            if not a:
                return _nao(entendido, "Não identifiquei o ano do mês citado.")
            ini = date(a, mes, 1)
            fim = date(a, mes, calendar.monthrange(a, mes)[1])
            ant_fim = ini - timedelta(days=1)
            ant_ini = date(ant_fim.year, ant_fim.month, 1)
            periodos = {"atual": [ini.isoformat(), fim.isoformat()], "anterior": [ant_ini.isoformat(), ant_fim.isoformat()],
                        "rotulo_atual": fmt_mes(ini), "rotulo_anterior": fmt_mes(ant_ini)}
        if not periodos:
            return _nao(entendido, "Não há dois meses de dados para comparar.")
        dec = analise.decompor_variacao(con, data_col, alvo, analise.escolher_dimensoes(papeis), where, periodos)
        if not dec:
            return _nao(entendido, f"'{alvo['nome']}' não é decomponível por soma (é uma razão sem numerador de contagem).")
        if dec["valor_base"] == 0 and dec["valor_atual"] == 0:
            return _nao(entendido, f"Não há dados de '{alvo['nome']}' nos meses comparados.")
        un = dec["unidade"]
        txt = (f"{dec['medida_decomposta']}: {fmt_valor(dec['valor_base'], un)} em {dec['rotulo_base']} → "
               f"{fmt_valor(dec['valor_atual'], un)} em {dec['rotulo_atual']} (Δ {fmt_valor(dec['delta'], un)}).")
        if dec["dimensoes"]:
            d0 = dec["dimensoes"][0]
            partes = [f"{m['membro']} ({'+' if m['delta'] > 0 else ''}{fmt_valor(m['delta'], un)})" for m in d0["membros"][:3]]
            txt += f" A dimensão que mais explica é '{d0['dimensao']}': {', '.join(partes)}. Os 3 maiores somam {d0['concentracao_top3']*100:.0f}% da variação absoluta."
        txt += " (Decomposição mostra ONDE a variação ocorreu; a causa de negócio deve ser confirmada.)"
        sql = (f"-- valor por membro em cada período\nSELECT dimensao, {alvo['sql']} FROM fato WHERE {where} AND {qi(data_col)} BETWEEN "
               f"'{periodos['anterior'][0]}' AND '{periodos['atual'][1]}' GROUP BY dimensao, date_trunc('month', {qi(data_col)})")
        return {"ok": True, "tipo": "diagnostico", "entendido": entendido, "texto": txt, "sql": sql, "dados": dec}

    if re.search(r"\b(previsao|prever|projecao|proximo mes|proximos meses|vai ser|tendencia futura)\b", q):
        return {"ok": True, "tipo": "ir_para", "pagina": "previsao", "entendido": entendido,
                "texto": "Previsões ficam na página Previsão, com intervalo de confiança e erro de backtest."}

    if not medida:
        return _nao(entendido, "Não identifiquei qual métrica ou coluna você quer. Use o nome de uma medida (ex.: "
                    + ", ".join(m["nome"] for m in medidas[:5]) + ") ou de uma coluna numérica.")

    if re.search(r"\b(evolucao|tendencia|por mes|mensal|ao longo|historico|mes a mes|serie)\b", q):
        if not data_col:
            return _nao(entendido, "A base não tem coluna de data.")
        s = analise.serie_temporal(con, data_col, medida, where, "mes")
        txt = f"{medida['nome']} por mês ({len(s['pontos'])} meses)."
        return {"ok": True, "tipo": "serie", "entendido": entendido, "texto": txt, "sql": s["sql"], "dados": s, "medida": medida}

    if dim:
        n = 10
        mt = re.search(r"\b(top|maiores|principais|melhores|piores)\s+(\d+)", q)
        if mt:
            n = int(mt.group(2))
        r = analise.ranking(con, dim, medida, where, top=n)
        if re.search(r"\b(piores|menores)\b", q):
            r["itens"] = [i for i in r["itens"] if not i.get("outros")][::-1][:n]
        txt = f"{medida['nome']} por '{dim}'" + (f", filtrado por {', '.join(desc)}" if desc else "") + "."
        return {"ok": True, "tipo": "ranking", "entendido": entendido, "texto": txt, "sql": r["sql"], "dados": r, "medida": medida}

    if mes and data_col:
        import calendar
        from datetime import date
        a = ano or con.execute(f"SELECT year(MAX({qi(data_col)})) FROM fato").fetchone()[0]
        w2 = f"{where} AND CAST({qi(data_col)} AS DATE) BETWEEN DATE '{date(a, mes, 1)}' AND DATE '{date(a, mes, calendar.monthrange(a, mes)[1])}'"
        where = w2
        entendido["filtros"].append(f"{MESES[mes-1]}/{a}")
    v = calcular(con, [medida], where)[medida["id"]]
    txt = f"{medida['nome']}" + (f" ({', '.join(entendido['filtros'])})" if entendido["filtros"] else "") + f": {fmt_valor(v, medida['unidade'])}."
    return {"ok": True, "tipo": "valor", "entendido": entendido, "texto": txt,
            "sql": f"SELECT {medida['sql']} AS valor FROM fato WHERE {where}", "dados": {"valor": v}, "medida": medida}


def _nao(entendido, motivo):
    return {"ok": False, "tipo": "nao_respondido", "entendido": entendido,
            "texto": "Não foi possível responder com segurança. " + motivo}


PROIBIDO = re.compile(r"\b(copy|attach|install|load|pragma|set|create|insert|update|delete|drop|alter|export|import|call|read_|write|checkpoint|detach|use)\b", re.I)


def consulta_sql(pasta: str, sql: str, limite: int = 1000) -> dict:
    """Executa SELECT somente-leitura numa conexão isolada que só enxerga os arquivos do projeto."""
    import duckdb
    s = sql.strip().rstrip(";")
    if ";" in s or not re.match(r"^\s*(select|with)\b", s, re.I) or PROIBIDO.search(re.sub(r"'[^']*'", "''", s)):
        return {"ok": False, "erro": "Somente consultas SELECT/WITH sobre a tabela `fato` são permitidas."}
    import os
    con = duckdb.connect()
    con.execute(f"CREATE VIEW fato AS SELECT * FROM read_parquet({ql(os.path.join(pasta, 'fato.parquet'))})")
    con.execute(f"SET allowed_directories=[{ql(pasta + os.sep)}]")
    con.execute("SET enable_external_access=false")
    con.execute("SET lock_configuration=true")
    try:
        cur = con.execute(f"SELECT * FROM ({s}) LIMIT {int(limite)}")
        cols = [d[0] for d in cur.description]
        from .util import jsonable
        rows = [[jsonable(x) for x in r] for r in cur.fetchall()]
        return {"ok": True, "colunas": cols, "linhas": rows, "limite": limite}
    except Exception as e:
        return {"ok": False, "erro": str(e).split("\n")[0]}
    finally:
        con.close()
