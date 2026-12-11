"""Etapa 4 — Modelagem dimensional (estrela) inferida da base.

Fato = linhas processadas. Dimensões = colunas descritivas; atributos de uma dimensão são as colunas
que dependem funcionalmente da sua chave (verificado nos dados: cada chave tem um único valor do atributo).
"""
from __future__ import annotations

import re

from .semantica import colunas_por_papel
from .util import dax_col, fmt_int, jsonable, norm, qi

PAPEIS_DIM = ("categoria", "dimensao", "regiao", "responsavel", "status", "sim_nao")


def nome_dim(c: str) -> str:
    base = re.sub(r"[^0-9A-Za-zÀ-ÿ]+", " ", c).title().replace(" ", "")
    return "Dim" + (base or "Coluna")


def propor_modelo(con, papeis: dict, perfil: dict, data_principal: str | None) -> dict:
    total = con.execute("SELECT COUNT(*) FROM fato").fetchone()[0]
    perfis = {p["coluna"]: p for p in perfil["colunas"]}
    chaves = colunas_por_papel(papeis, "chave")
    dims_cols = [c for c in colunas_por_papel(papeis, *PAPEIS_DIM) if 1 < papeis[c]["distintos"] <= 200_000]
    medidas = colunas_por_papel(papeis, "moeda", "quantidade", "medida", "custo", "meta", "duracao", "percentual")

    # granularidade
    grao, chave_unica = None, None
    for c in chaves:
        r = con.execute(f"SELECT COUNT(DISTINCT {qi(c)}), COUNT({qi(c)}) FROM fato").fetchone()
        if r[0] == total and r[1] == total:
            grao, chave_unica = f"1 linha por '{c}' (valor único em todas as {fmt_int(total)} linhas)", c
            break
    if not grao:
        grao = (f"1 linha por registro da planilha ({fmt_int(total)} linhas); nenhuma coluna identifica a linha de forma única"
                + (f" — '{chaves[0]}' se repete" if chaves else ""))

    # dimensões com chave natural (cliente, produto...) e seus atributos dependentes
    dimensoes = []
    usados = set()
    candidatas_chave = [c for c in chaves + dims_cols if c != chave_unica and 1 < papeis[c]["distintos"] < total]
    for k in candidatas_chave[:6]:
        nk = con.execute(f"SELECT COUNT(DISTINCT {qi(k)}) FROM fato").fetchone()[0]
        if nk > 1_000_000 or nk < 2:
            continue
        attrs = []
        for a in dims_cols:
            if a == k or a in usados or papeis[a]["distintos"] >= nk:
                continue
            r = con.execute(f"SELECT COUNT(*) FROM (SELECT {qi(k)} FROM fato WHERE {qi(k)} IS NOT NULL "
                            f"GROUP BY 1 HAVING COUNT(DISTINCT {qi(a)}) > 1)").fetchone()[0]
            if r == 0:
                attrs.append(a)
        if attrs:
            dimensoes.append({"nome": nome_dim(k), "chave": k, "atributos": attrs, "linhas": nk,
                              "origem": f"valores distintos de '{k}' (atributos dependem 1:1 da chave)"})
            usados.update(attrs)
            usados.add(k)
    for c in dims_cols:
        if c in usados:
            continue
        dimensoes.append({"nome": nome_dim(c), "chave": c, "atributos": [], "linhas": papeis[c]["distintos"],
                          "origem": f"valores distintos de '{c}'"})
    calendario = None
    if data_principal:
        r = con.execute(f"SELECT MIN(CAST({qi(data_principal)} AS DATE)), MAX(CAST({qi(data_principal)} AS DATE)) FROM fato").fetchone()
        if r[0]:
            calendario = {"nome": "Calendario", "chave": "Data", "coluna_fato": data_principal,
                          "de": jsonable(r[0]), "ate": jsonable(r[1]),
                          "atributos": ["Ano", "Trimestre", "Mês", "Nome do mês", "AnoMês", "Semana", "Dia da semana"],
                          "linhas": (r[1] - r[0]).days + 1,
                          "origem": f"gerada automaticamente de {jsonable(r[0])} a {jsonable(r[1])} (mín./máx. de '{data_principal}')"}
    relacionamentos = [{"de": f"Fato[{d['chave']}]", "para": f"{d['nome']}[{d['chave']}]", "cardinalidade": "N:1"} for d in dimensoes]
    if calendario:
        relacionamentos.insert(0, {"de": f"Fato[{data_principal}]", "para": "Calendario[Data]", "cardinalidade": "N:1"})
    return {
        "fato": {"nome": "Fato", "linhas": total, "granularidade": grao, "chave_unica": chave_unica,
                 "medidas": medidas, "chaves_estrangeiras": [d["chave"] for d in dimensoes] + ([data_principal] if calendario else [])},
        "dimensoes": dimensoes, "calendario": calendario, "relacionamentos": relacionamentos,
    }


def sql_dimensao(dim: dict) -> str:
    cols = ", ".join(qi(c) for c in [dim["chave"]] + dim["atributos"])
    return (f"SELECT ROW_NUMBER() OVER (ORDER BY {qi(dim['chave'])}) AS sk, {cols} FROM "
            f"(SELECT DISTINCT {cols} FROM fato WHERE {qi(dim['chave'])} IS NOT NULL)")


def sql_calendario(cal: dict) -> str:
    return f"""SELECT CAST(d AS DATE) AS "Data", year(d) AS "Ano", quarter(d) AS "Trimestre", month(d) AS "Mês",
        strftime(d, '%m/%Y') AS "AnoMês", weekofyear(d) AS "Semana", isodow(d) AS "Dia da semana"
        FROM range(DATE '{cal['de']}', DATE '{cal['ate']}' + INTERVAL 1 DAY, INTERVAL 1 DAY) t(d)"""


def _tipo_tmdl(t: str) -> str:
    return {"inteiro": "int64", "decimal": "double", "moeda": "decimal", "percentual": "double",
            "data": "dateTime", "datahora": "dateTime"}.get(t, "string")


def gerar_tmdl(modelo: dict, tipos: dict, medidas: list[dict], arquivo_csv: str = "fato.csv") -> dict[str, str]:
    """Gera arquivos TMDL (formato de definição do Power BI/Fabric). Experimental: valide no Power BI Desktop."""
    arquivos = {}
    def esc(n):
        return "'" + n.replace("'", "''") + "'"
    linhas = ["table Fato", ""]
    for i, m in enumerate(medidas):
        expr = m["dax"].replace("\n", " ")
        fmt = {"moeda": '"R$" #,##0.00', "percentual": "0.0%", "inteiro": "#,##0"}.get(m["unidade"], "#,##0.00")
        linhas += [f"\tmeasure {esc(m['nome'])} = {expr}", f"\t\tformatString: {fmt}", f"\t\tdisplayFolder: {m['grupo']}", ""]
    for c, t in tipos.items():
        tt = _tipo_tmdl(t.get("tipo_final", t["tipo"]))
        linhas += [f"\tcolumn {esc(c)}", f"\t\tdataType: {tt}", f"\t\tsourceColumn: {c}", "\t\tsummarizeBy: none", ""]
    tipos_m = ", ".join('{"' + c.replace('"', '""') + '", ' +
                        {"int64": "Int64.Type", "double": "type number", "decimal": "Currency.Type", "dateTime": "type date"}.get(
                            _tipo_tmdl(t.get("tipo_final", t["tipo"])), "type text") + "}"
                        for c, t in tipos.items())
    linhas += ["\tpartition Fato = m", "\t\tmode: import", "\t\tsource =",
               "\t\t\tlet",
               f'\t\t\t\tFonte = Csv.Document(File.Contents(PastaDados & "{arquivo_csv}"), [Delimiter=";", Encoding=65001, QuoteStyle=QuoteStyle.Csv]),',
               "\t\t\t\tCabecalho = Table.PromoteHeaders(Fonte, [PromoteAllScalars=true]),",
               f'\t\t\t\tTipos = Table.TransformColumnTypes(Cabecalho, {{{tipos_m}}}, "pt-BR")',
               "\t\t\tin", "\t\t\t\tTipos", ""]
    arquivos["tables/Fato.tmdl"] = "\n".join(linhas)
    if modelo.get("calendario"):
        cal = modelo["calendario"]
        de, ate = cal["de"].split("-"), cal["ate"].split("-")
        arquivos["tables/Calendario.tmdl"] = "\n".join([
            "table Calendario", "\tdataCategory: Time", "",
            "\tcolumn Data", "\t\tdataType: dateTime", "\t\tisKey", "\t\tsourceColumn: [Date]", "",
            "\tcolumn Ano = YEAR([Data])", "\t\tdataType: int64", "",
            "\tcolumn Mês = MONTH([Data])", "\t\tdataType: int64", "",
            "\tcolumn AnoMes = FORMAT([Data], \"yyyy-MM\")", "\t\tdataType: string", "",
            "\tpartition Calendario = calculated", "\t\tmode: import",
            f"\t\tsource = CALENDAR(DATE({int(de[0])}, {int(de[1])}, {int(de[2])}), DATE({int(ate[0])}, {int(ate[1])}, {int(ate[2])}))", ""])
    rel = []
    if modelo.get("calendario"):
        rel += [f"relationship Fato_Calendario", f"\tfromColumn: Fato.{esc(modelo['calendario']['coluna_fato'])}",
                "\ttoColumn: Calendario.Data", ""]
    arquivos["relationships.tmdl"] = "\n".join(rel)
    arquivos["model.tmdl"] = "\n".join(["model Model", "\tculture: pt-BR", "\tdefaultPowerBIDataSourceVersion: powerBI_V3", "",
                                        'expression PastaDados = "C:\\\\dados\\\\" meta [IsParameterQuery=true, Type="Text", IsParameterQueryRequired=true]', "",
                                        "ref table Fato"] + (["ref table Calendario"] if modelo.get("calendario") else []))
    return arquivos
