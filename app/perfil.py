"""Etapa 1 (cont.) — Perfilamento de colunas e inferência de tipos.

Tudo é calculado sobre `bruto.parquet` (texto original). A inferência gera uma PROPOSTA de tipo
e a expressão SQL de conversão; a conversão só é aplicada depois da aprovação do plano.
"""
from __future__ import annotations

import re

from .util import jsonable, norm, qi, ql

LIMIAR_TIPO = 0.98  # fração mínima de valores não vazios compatíveis com o tipo

PADROES = {
    "inteiro": r"^[+-]?\d+$",
    "zero_esq": r"^0\d+$",
    "num_br": r"^[+-]?(\d{1,3}(\.\d{3})+|\d+)(,\d+)?$",
    "num_us": r"^[+-]?(\d{1,3}(,\d{3})+|\d+)(\.\d+)?$",
    "br_virgula": r"^[+-]?\d+(\.\d{3})*,\d+$",               # tem vírgula decimal
    "us_ponto": r"^[+-]?(\d{1,3}(,\d{3})+\.\d+|\d+\.(\d{1,2}|\d{4,}))$",  # ponto decimal inequívoco
    "ambig_ponto": r"^[+-]?\d{1,3}(\.\d{3})+$",               # 1.234 (milhar BR ou decimal US)
    "moeda": r"(R\$|\$)",
    "pct": r"^[+-]?[\d.,]+\s?%$",
    "data_br": r"^\d{1,2}/\d{1,2}/(\d{4}|\d{2})( \d{1,2}:\d{2}(:\d{2})?)?$",
    "data_iso": r"^\d{4}-\d{2}-\d{2}([ T]\d{2}:\d{2}(:\d{2}(\.\d+)?)?)?$",
    "data_traco": r"^\d{1,2}[-.]\d{1,2}[-.]\d{4}$",
    "hora": r"^\d{1,2}:\d{2}(:\d{2})?$",
    "cpf": r"^\d{3}\.\d{3}\.\d{3}-\d{2}$",
    "cnpj": r"^\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}$",
    "email": r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$",
    "telefone": r"^(\+?55\s?)?\(?\d{2}\)?\s?9?\d{4}[-\s]?\d{4}$",
    "cep": r"^\d{5}-\d{3}$",
    "booleano": r"^(?i)(sim|n[aã]o|s|n|true|false|verdadeiro|falso|yes|no)$",
}


def _limpo(c: str) -> str:
    return f"NULLIF(trim({qi(c)}), '')"


def expr_numero(c: str, formato: str) -> str:
    s = f"regexp_replace(trim({qi(c)}), '(R\\$|\\$|\\s|%)', '', 'g')"
    if formato == "br":
        return (f"CASE WHEN regexp_full_match({s}, '[+-]?(\\d{{1,3}}(\\.\\d{{3}})+|\\d+)(,\\d+)?') "
                f"THEN TRY_CAST(replace(replace({s}, '.', ''), ',', '.') AS DOUBLE) END")
    return (f"CASE WHEN regexp_full_match({s}, '[+-]?(\\d{{1,3}}(,\\d{{3}})+|\\d+)(\\.\\d+)?([eE][+-]?\\d+)?') "
            f"THEN TRY_CAST(replace({s}, ',', '') AS DOUBLE) END")


FORMATOS_DATA = {
    "dmy": ["%d/%m/%Y", "%d/%m/%y", "%d/%m/%Y %H:%M", "%d/%m/%Y %H:%M:%S", "%d-%m-%Y", "%d.%m.%Y"],
    "mdy": ["%m/%d/%Y", "%m/%d/%y", "%m/%d/%Y %H:%M", "%m/%d/%Y %H:%M:%S", "%m-%d-%Y"],
    "iso": ["%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S.%f"],
}


def expr_data(c: str, formato: str, com_hora: bool) -> str:
    fmts = FORMATOS_DATA["iso"] + FORMATOS_DATA.get(formato, FORMATOS_DATA["dmy"])
    lista = "[" + ", ".join(ql(f) for f in fmts) + "]"
    base = f"TRY_STRPTIME(trim({qi(c)}), {lista})"
    return base if com_hora else f"CAST({base} AS DATE)"


def expr_conversao(c: str, tipo: str, formato: str | None = None) -> str:
    if tipo in ("decimal", "inteiro", "moeda"):
        e = expr_numero(c, formato or "br")
        return f"CAST({e} AS BIGINT)" if tipo == "inteiro" else e
    if tipo == "percentual":
        return f"({expr_numero(c, formato or 'br')}) / 100.0"
    if tipo == "data":
        return expr_data(c, formato or "dmy", False)
    if tipo == "datahora":
        return expr_data(c, formato or "dmy", True)
    return qi(c)


def tipo_sql(tipo: str) -> str:
    return {"inteiro": "BIGINT", "decimal": "DOUBLE", "moeda": "DOUBLE", "percentual": "DOUBLE",
            "data": "DATE", "datahora": "TIMESTAMP"}.get(tipo, "VARCHAR")


AMOSTRA_PADROES = 300_000


def perfilar(con, tabela: str, colunas: list[str], tipos_nativos_excel: bool = False, progresso=None) -> dict:
    """Retorna o perfil de cada coluna com o tipo proposto.

    Contagens (nulos, distintos, top valores) usam a base inteira. Os padrões de formato usados para
    PROPOR o tipo são medidos numa amostra fixa (semente 42) quando a base passa de 300 mil linhas;
    as falhas de conversão são depois contadas na base inteira.
    """
    total = con.execute(f"SELECT COUNT(*) FROM {tabela}").fetchone()[0]
    if total > AMOSTRA_PADROES:
        con.execute(f"CREATE OR REPLACE TEMP TABLE _amostra AS SELECT * FROM {tabela} "
                    f"USING SAMPLE reservoir({AMOSTRA_PADROES} ROWS) REPEATABLE (42)")
        amostra, n_amostra = "_amostra", AMOSTRA_PADROES
    else:
        amostra, n_amostra = tabela, total
    perfis = []
    for i, c in enumerate(colunas):
        if progresso:
            progresso(i / max(1, len(colunas)))
        v = _limpo(c)
        cont = con.execute(f"""SELECT COUNT({v}), COUNT(DISTINCT {v}), MIN(length({v})), MAX(length({v})),
            SUM(CASE WHEN {qi(c)} IS NOT NULL AND {qi(c)} <> trim({qi(c)}) THEN 1 ELSE 0 END)
            FROM {tabela}""").fetchone()
        partes = [f"COUNT({v}) AS preenchidos_amostra"]
        for nome, rx in PADROES.items():
            flag = ""
            if rx.startswith("^(?i)"):
                rx, flag = "^" + rx[5:], ", 'i'"
            partes.append(f"SUM(CASE WHEN regexp_matches({v}, {ql(rx)}{flag}) THEN 1 ELSE 0 END) AS {nome}")
        r = con.execute(f"SELECT {', '.join(partes)} FROM {amostra}").fetchone()
        st = dict(zip(["preenchidos_amostra"] + list(PADROES), [x or 0 for x in r]))
        st.update(zip(["preenchidos", "distintos", "min_len", "max_len", "espacos"], [x or 0 for x in cont]))
        top = con.execute(
            f"SELECT {v} AS valor, COUNT(*) AS n FROM {tabela} WHERE {v} IS NOT NULL "
            f"GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT 12").fetchall()
        p = {
            "coluna": c,
            "total": total,
            "preenchidos": st["preenchidos"],
            "nulos": total - st["preenchidos"],
            "pct_nulos": (total - st["preenchidos"]) / total if total else 0,
            "distintos": st["distintos"],
            "min_len": st["min_len"], "max_len": st["max_len"],
            "com_espacos_extras": st["espacos"],
            "padroes": {k: st[k] for k in PADROES},
            "padroes_em_amostra": amostra != tabela,
            "top_valores": [{"valor": t[0], "n": t[1]} for t in top],
        }
        p.update(_inferir(c, st, con, amostra, tipos_nativos_excel))
        perfis.append(p)
    return {"total": total, "amostra_padroes": n_amostra, "colunas": perfis}


def _inferir(c: str, st: dict, con, tabela: str, excel: bool) -> dict:
    n = st["preenchidos_amostra"]
    nome = norm(c)
    out = {"tipo": "texto", "formato": None, "padrao_detectado": None, "confianca_tipo": 1.0,
           "observacoes": []}
    if n == 0:
        out["tipo"] = "vazia"
        out["observacoes"].append("Coluna sem nenhum valor preenchido.")
        return out
    frac = {k: st[k] / n for k in PADROES}

    # dados pessoais (LGPD): mantidos como texto e mascarados na exibição
    for pad in ("cpf", "cnpj", "email", "telefone"):
        if frac[pad] >= 0.9 or (pad in nome.split() and frac["inteiro"] + frac[pad] >= 0.9):
            out.update(tipo="texto", padrao_detectado=pad, confianca_tipo=max(frac[pad], 0.9))
            out["observacoes"].append(f"Padrão de {pad.upper()} detectado: tratado como dado pessoal (LGPD).")
            return out
    if frac["cep"] >= 0.9:
        out.update(tipo="texto", padrao_detectado="cep")
        return out

    # códigos com zero à esquerda nunca viram número
    if frac["inteiro"] >= LIMIAR_TIPO and st["zero_esq"] > 0:
        out.update(tipo="texto", padrao_detectado="codigo", confianca_tipo=frac["inteiro"])
        out["observacoes"].append(
            f"{st['zero_esq']} valor(es) com zero à esquerda: mantido como texto para preservar o código.")
        return out

    datas = st["data_br"] + st["data_iso"] + st["data_traco"]
    if datas / n >= LIMIAR_TIPO:
        formato = "dmy"
        if st["data_br"] or st["data_traco"]:
            v = _limpo(c)
            r = con.execute(f"""
                SELECT SUM(CASE WHEN TRY_CAST(split_part(replace({v},'-','/'),'/',1) AS INT) > 12 THEN 1 ELSE 0 END),
                       SUM(CASE WHEN TRY_CAST(split_part(replace({v},'-','/'),'/',2) AS INT) > 12 THEN 1 ELSE 0 END)
                FROM {tabela} WHERE regexp_matches({v}, '^\\d{{1,2}}[/.-]')""").fetchone()
            dia1, dia2 = r[0] or 0, r[1] or 0
            if dia2 > 0 and dia1 == 0:
                formato = "mdy"
                out["observacoes"].append("Datas no formato mês/dia/ano (padrão americano) detectadas.")
            elif dia1 == 0 and dia2 == 0:
                out["observacoes"].append(
                    "Datas ambíguas (nenhum dia > 12): assumido dd/mm/aaaa (padrão brasileiro). Confirme.")
                out["confianca_tipo"] = 0.8
        v = _limpo(c)
        com_hora = con.execute(
            f"SELECT COUNT(*) FROM {tabela} WHERE regexp_matches({v}, '\\d{{1,2}}:\\d{{2}}') "
            f"AND NOT regexp_matches({v}, '00:00(:00)?$')").fetchone()[0] > 0
        out.update(tipo="datahora" if com_hora else "data", formato=formato,
                   confianca_tipo=min(out["confianca_tipo"], datas / n))
        return out

    if frac["pct"] >= LIMIAR_TIPO:
        formato = "br" if st["br_virgula"] or not st["us_ponto"] else "us"
        out.update(tipo="percentual", formato=formato, confianca_tipo=frac["pct"])
        out["observacoes"].append("Percentual: '12,5%' é armazenado como 0,125 e exibido como 12,5%.")
        return out

    # números (removendo R$ e espaços)
    v = _limpo(c)
    s = f"regexp_replace({v}, '(R\\$|\\$|\\s)', '', 'g')"
    r = con.execute(f"""SELECT
        SUM(CASE WHEN regexp_full_match({s}, '[+-]?(\\d{{1,3}}(\\.\\d{{3}})+|\\d+)(,\\d+)?') THEN 1 ELSE 0 END),
        SUM(CASE WHEN regexp_full_match({s}, '[+-]?(\\d{{1,3}}(,\\d{{3}})+|\\d+)(\\.\\d+)?([eE][+-]?\\d+)?') THEN 1 ELSE 0 END),
        SUM(CASE WHEN regexp_full_match({s}, '[+-]?\\d+(\\.\\d{{3}})*,\\d+') THEN 1 ELSE 0 END),
        SUM(CASE WHEN regexp_full_match({s}, '[+-]?(\\d{{1,3}}(,\\d{{3}})+\\.\\d+|\\d+\\.(\\d{{1,2}}|\\d{{4,}}))([eE][+-]?\\d+)?') THEN 1 ELSE 0 END),
        SUM(CASE WHEN regexp_full_match({s}, '[+-]?\\d{{1,3}}(\\.\\d{{3}})+') THEN 1 ELSE 0 END),
        SUM(CASE WHEN regexp_full_match({s}, '[+-]?\\d+') THEN 1 ELSE 0 END)
        FROM {tabela}""").fetchone()
    br, us, br_v, us_p, ambig, inteiros = [x or 0 for x in r]
    if max(br, us) / n >= LIMIAR_TIPO:
        if br_v > us_p:
            formato = "br"
        elif us_p > br_v:
            formato = "us"
        else:
            formato = "us" if excel else "br"
            if ambig:
                out["observacoes"].append(
                    f"{ambig} valor(es) como '1.234' são ambíguos; assumido ponto como separador de milhar "
                    f"({'padrão Excel' if excel else 'padrão brasileiro'}). Confirme.")
                out["confianca_tipo"] = 0.75
        if br_v and us_p:
            out["observacoes"].append(
                f"Mistura de formatos: {br_v} com vírgula decimal e {us_p} com ponto decimal. "
                "Os valores no formato minoritário falharão na conversão e serão listados.")
            out["confianca_tipo"] = min(out["confianca_tipo"], 0.7)
        compat = br if formato == "br" else us
        eh_moeda = st["moeda"] / n >= 0.5 or any(t in nome.split() for t in
                                                  ("valor", "preco", "receita", "faturamento", "custo", "despesa",
                                                   "salario", "ticket", "montante", "pago", "vl", "mensalidade",
                                                   "comissao", "frete", "desconto", "orcamento"))
        if inteiros == n and not eh_moeda:
            tipo = "inteiro"
        else:
            tipo = "moeda" if eh_moeda else "decimal"
        out.update(tipo=tipo, formato=formato, confianca_tipo=min(out["confianca_tipo"], compat / n))
        if compat < n:
            out["observacoes"].append(f"{n - compat} valor(es) não numéricos ficarão vazios após a conversão.")
        return out

    if frac["booleano"] >= LIMIAR_TIPO:
        out.update(tipo="texto", padrao_detectado="sim_nao")
        return out
    if frac["hora"] >= LIMIAR_TIPO:
        out.update(tipo="texto", padrao_detectado="hora")
        return out
    # tipo texto com formatos misturados
    dominantes = sorted(((k, frac[k]) for k in ("data_br", "data_iso", "num_br", "num_us")), key=lambda x: -x[1])
    if dominantes[0][1] >= 0.6:
        out["observacoes"].append(
            f"{dominantes[0][1]*100:.1f}% dos valores parecem {dominantes[0][0].replace('_', ' ')}, mas há valores "
            "fora do padrão; mantida como texto. Ajuste o tipo se desejar.")
        out["inconsistencia_formato"] = dominantes[0][0]
    return out


def estatisticas_numericas(con, tabela: str, expr: str) -> dict:
    r = con.execute(f"""SELECT COUNT(x), MIN(x), MAX(x), AVG(x), STDDEV_SAMP(x),
        QUANTILE_CONT(x, 0.25), QUANTILE_CONT(x, 0.5), QUANTILE_CONT(x, 0.75), SUM(x),
        SUM(CASE WHEN x < 0 THEN 1 ELSE 0 END), SUM(CASE WHEN x = 0 THEN 1 ELSE 0 END)
        FROM (SELECT {expr} AS x FROM {tabela})""").fetchone()
    chaves = ["n", "min", "max", "media", "desvio", "p25", "mediana", "p75", "soma", "negativos", "zeros"]
    return {k: jsonable(v) for k, v in zip(chaves, r)}


def histograma(con, tabela: str, expr: str, bins: int = 20) -> list[dict]:
    r = con.execute(f"SELECT MIN(x), MAX(x) FROM (SELECT {expr} AS x FROM {tabela}) WHERE x IS NOT NULL").fetchone()
    if r[0] is None or r[0] == r[1]:
        return []
    lo, hi = float(r[0]), float(r[1])
    larg = (hi - lo) / bins
    rows = con.execute(f"""SELECT LEAST(CAST(FLOOR((x - {lo}) / {larg}) AS INT), {bins - 1}) AS b, COUNT(*)
        FROM (SELECT {expr} AS x FROM {tabela}) WHERE x IS NOT NULL GROUP BY 1 ORDER BY 1""").fetchall()
    return [{"de": lo + b * larg, "ate": lo + (b + 1) * larg, "n": n} for b, n in rows]
