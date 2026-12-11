"""Etapa 5 — Biblioteca de medidas e KPIs por setor.

Cada medida tem definição de negócio e TRÊS implementações equivalentes:
  • sql    — expressão de agregação DuckDB sobre a tabela `fato` (é a que o motor executa);
  • dax    — medida Power BI sobre a tabela 'Fato';
  • python — expressão pandas sobre o DataFrame `d` (usada no teste de reprodução).
Conjuntos de valores (ex.: o que conta como "cancelado") são sempre retirados dos valores reais da
coluna e aparecem na definição, para que o critério seja auditável.
"""
from __future__ import annotations

from .semantica import colunas_por_papel
from .util import dax_col, dax_str, norm, py_str, qi, ql

# palavras que classificam valores de status
GRUPOS_STATUS = {
    "cancelado": ["cancel", "churn", "inativ", "desist", "rescind", "encerrad", "desligad", "perdid", "baixad"],
    "ativo": ["ativo", "ativa", "vigente", "em dia", "adimplent"],
    "aberto": ["abert", "pendent", "andamento", "aguard", "novo", "nova", "em atendimento", "fila", "backlog", "agendad", "em execu"],
    "concluido": ["conclu", "fechad", "resolvid", "finaliz", "entregu", "realizad", "executad", "atendid", "ganho", "fechou"],
    "atrasado": ["atras", "vencid", "inadimpl", "em aberto", "devedor", "protest"],
    "pago": ["pago", "paga", "quitad", "liquidad", "recebid"],
    "recuperado": ["recuper", "revert", "retid", "reativ"],
}
SIM = {"sim", "s", "true", "verdadeiro", "yes", "1", "ok", "cumpriu", "no prazo", "dentro"}
NAO = {"nao", "n", "false", "falso", "no", "0", "nao cumpriu", "fora", "atrasado"}

INICIO = {"abertura", "inicio", "criacao", "pedido", "admissao", "entrada", "agendamento", "emissao", "solicitacao",
          "cadastro", "adesao", "contratacao", "compra", "chegada", "registro"}
FIM = {"fechamento", "fim", "termino", "resolucao", "entrega", "demissao", "saida", "conclusao", "encerramento",
       "execucao", "pagamento", "baixa", "cancelamento", "desligamento", "finalizacao", "atendimento", "realizacao"}


def classificar_valor(v: str) -> str | None:
    n = norm(v)
    if not n:
        return None
    # ordem importa: "em aberto" financeiro x "aberto" suporte
    for g in ("recuperado", "cancelado", "atrasado", "pago", "concluido", "aberto", "ativo"):
        for t in GRUPOS_STATUS[g]:
            if n.startswith(t) or f" {t}" in f" {n}":
                if g == "ativo" and ("inativ" in n):
                    continue
                return g
    return None


def valores_por_grupo(con, coluna: str, limite: int = 200) -> dict[str, list[str]]:
    vals = [r[0] for r in con.execute(
        f"SELECT {qi(coluna)} FROM fato WHERE {qi(coluna)} IS NOT NULL GROUP BY 1 ORDER BY COUNT(*) DESC LIMIT {limite}").fetchall()]
    out: dict[str, list[str]] = {}
    for v in vals:
        g = classificar_valor(str(v))
        if g:
            out.setdefault(g, []).append(v)
    return out


def valores_sim_nao(con, coluna: str) -> tuple[list[str], list[str]]:
    vals = [r[0] for r in con.execute(f"SELECT DISTINCT {qi(coluna)} FROM fato WHERE {qi(coluna)} IS NOT NULL").fetchall()]
    sim = [v for v in vals if norm(v) in SIM]
    nao = [v for v in vals if norm(v) in NAO]
    return sim, nao


class Medida(dict):
    pass


def _m(id, nome, definicao, unidade, sql, dax, python, colunas, aditiva=False, grupo="Geral", primaria=False,
       sentido="maior_melhor", numerador=None):
    return Medida(id=id, nome=nome, definicao=definicao, unidade=unidade, sql=sql, dax=dax, python=python,
                  colunas=colunas, aditiva=aditiva, grupo=grupo, primaria=primaria, sentido=sentido,
                  numerador=numerador)


def _lista_sql(vals):
    return "(" + ", ".join(ql(v) for v in vals) + ")"


def _lista_dax(vals):
    return "{" + ", ".join(dax_str(v) for v in vals) + "}"


def _lista_py(vals):
    return "[" + ", ".join(py_str(v) for v in vals) + "]"


def contagem():
    return _m("registros", "Registros", "Quantidade de linhas processadas da base (após o plano aprovado).", "inteiro",
              "COUNT(*)", "COUNTROWS('Fato')", "len(d)", [], aditiva=True, grupo="Volume")


def _nome_soma(c):
    tk = norm(c).split()
    if tk and tk[0] in ("valor", "total", "receita", "faturamento", "custo", "despesa", "vl", "soma", "montante", "saldo",
                        "quantidade", "qtd", "qtde", "volume"):
        return c
    return f"Total de {c}"


def soma(c, nome=None, unidade="decimal", grupo="Valores", primaria=False, sentido="maior_melhor"):
    return _m(f"soma::{c}", nome or _nome_soma(c), f"Soma de todos os valores preenchidos de '{c}'.", unidade,
              f"COALESCE(SUM({qi(c)}), 0)", f"SUM({dax_col(c)})", f"d[{py_str(c)}].sum()", [c], aditiva=True,
              grupo=grupo, primaria=primaria, sentido=sentido)


def media(c, nome=None, unidade="decimal", grupo="Valores", sentido="maior_melhor"):
    return _m(f"media::{c}", nome or f"Média de {c}", f"Média aritmética dos valores preenchidos de '{c}' (vazios ignorados).",
              unidade, f"AVG({qi(c)})", f"AVERAGE({dax_col(c)})", f"d[{py_str(c)}].mean()", [c], grupo=grupo, sentido=sentido)


def distintos(c, nome=None, grupo="Volume"):
    return _m(f"distintos::{c}", nome or f"{c} distintos", f"Quantidade de valores distintos (não vazios) de '{c}'.",
              "inteiro", f"COUNT(DISTINCT {qi(c)})", f"DISTINCTCOUNTNOBLANK({dax_col(c)})", f"d[{py_str(c)}].nunique()",
              [c], grupo=grupo)


def contagem_em(c, vals, id, nome, definicao, grupo="Status", sentido="maior_melhor"):
    return _m(id, nome, f"{definicao} Critério: '{c}' ∈ {{{', '.join(map(str, vals))}}}.", "inteiro",
              f"COUNT(*) FILTER (WHERE {qi(c)} IN {_lista_sql(vals)})",
              f"CALCULATE(COUNTROWS('Fato'), {dax_col(c)} IN {_lista_dax(vals)})",
              f"int(d[{py_str(c)}].isin({_lista_py(vals)}).sum())", [c], aditiva=True, grupo=grupo, sentido=sentido)


def taxa_em(c, vals, id, nome, definicao, grupo="Status", sentido="maior_melhor", primaria=False, base_nao_nula=False,
            nome_casos=None):
    den_sql = f"COUNT({qi(c)})" if base_nao_nula else "COUNT(*)"
    den_dax = f"COUNT({dax_col(c)})" if base_nao_nula else "COUNTROWS('Fato')"
    den_py = f"d[{py_str(c)}].notna().sum()" if base_nao_nula else "len(d)"
    base_txt = f"registros com '{c}' preenchido" if base_nao_nula else "total de registros"
    return _m(id, nome, f"{definicao} = registros com '{c}' ∈ {{{', '.join(map(str, vals))}}} ÷ {base_txt}.", "percentual",
              f"COUNT(*) FILTER (WHERE {qi(c)} IN {_lista_sql(vals)}) / NULLIF({den_sql}, 0)::DOUBLE",
              f"DIVIDE(CALCULATE(COUNTROWS('Fato'), {dax_col(c)} IN {_lista_dax(vals)}), {den_dax})",
              f"(d[{py_str(c)}].isin({_lista_py(vals)}).sum() / {den_py}) if {den_py} else None",
              [c], grupo=grupo, sentido=sentido, primaria=primaria,
              numerador={"tipo": "contagem_em", "coluna": c, "valores": vals, "nome": nome_casos or f"Casos ({nome})"})


def razao_somas(a, b, id, nome, definicao, unidade="decimal", grupo="Eficiência", sentido="maior_melhor", primaria=False):
    return _m(id, nome, definicao, unidade,
              f"SUM({qi(a)}) / NULLIF(SUM({qi(b)}), 0)",
              f"DIVIDE(SUM({dax_col(a)}), SUM({dax_col(b)}))",
              f"(d[{py_str(a)}].sum() / d[{py_str(b)}].sum()) if d[{py_str(b)}].sum() else None",
              [a, b], grupo=grupo, sentido=sentido, primaria=primaria)


def soma_por_linhas(a, id, nome, definicao, unidade="moeda", grupo="Valores"):
    return _m(id, nome, definicao, unidade,
              f"SUM({qi(a)}) / NULLIF(COUNT(*), 0)::DOUBLE",
              f"DIVIDE(SUM({dax_col(a)}), COUNTROWS('Fato'))",
              f"(d[{py_str(a)}].sum() / len(d)) if len(d) else None", [a], grupo=grupo)


def soma_por_distintos(a, k, id, nome, definicao, unidade="moeda", grupo="Valores"):
    return _m(id, nome, definicao, unidade,
              f"SUM({qi(a)}) / NULLIF(COUNT(DISTINCT {qi(k)}), 0)::DOUBLE",
              f"DIVIDE(SUM({dax_col(a)}), DISTINCTCOUNTNOBLANK({dax_col(k)}))",
              f"(d[{py_str(a)}].sum() / d[{py_str(k)}].nunique()) if d[{py_str(k)}].nunique() else None", [a, k], grupo=grupo)


def margem(r, c):
    return _m(f"margem::{r}::{c}", "Margem", f"(Σ '{r}' − Σ '{c}') ÷ Σ '{r}'.", "percentual",
              f"(SUM({qi(r)}) - SUM({qi(c)})) / NULLIF(SUM({qi(r)}), 0)",
              f"DIVIDE(SUM({dax_col(r)}) - SUM({dax_col(c)}), SUM({dax_col(r)}))",
              f"((d[{py_str(r)}].sum() - d[{py_str(c)}].sum()) / d[{py_str(r)}].sum()) if d[{py_str(r)}].sum() else None",
              [r, c], grupo="Rentabilidade")


def soma_em(a, c, vals, id, nome, definicao, unidade="moeda", grupo="Valores", sentido="maior_melhor"):
    return _m(id, nome, f"{definicao} Critério: '{c}' ∈ {{{', '.join(map(str, vals))}}}.", unidade,
              f"COALESCE(SUM({qi(a)}) FILTER (WHERE {qi(c)} IN {_lista_sql(vals)}), 0)",
              f"CALCULATE(SUM({dax_col(a)}), {dax_col(c)} IN {_lista_dax(vals)})",
              f"d.loc[d[{py_str(c)}].isin({_lista_py(vals)}), {py_str(a)}].sum()", [a, c], aditiva=True, grupo=grupo, sentido=sentido)


def fracao_valor_em(a, c, vals, id, nome, definicao, grupo="Risco", sentido="menor_melhor"):
    return _m(id, nome, f"{definicao} = Σ '{a}' com '{c}' ∈ {{{', '.join(map(str, vals))}}} ÷ Σ '{a}'.", "percentual",
              f"SUM({qi(a)}) FILTER (WHERE {qi(c)} IN {_lista_sql(vals)}) / NULLIF(SUM({qi(a)}), 0)",
              f"DIVIDE(CALCULATE(SUM({dax_col(a)}), {dax_col(c)} IN {_lista_dax(vals)}), SUM({dax_col(a)}))",
              f"(d.loc[d[{py_str(c)}].isin({_lista_py(vals)}), {py_str(a)}].sum() / d[{py_str(a)}].sum()) if d[{py_str(a)}].sum() else None",
              [a, c], grupo=grupo, sentido=sentido)


def duracao_media(ini, fim, tipo_ini, tipo_fim, nome=None, grupo="Tempo", sentido="menor_melhor"):
    horas = "datahora" in (tipo_ini, tipo_fim)
    if horas:
        sql = f"AVG((epoch(CAST({qi(fim)} AS TIMESTAMP)) - epoch(CAST({qi(ini)} AS TIMESTAMP))) / 3600.0)"
        dax = (f"AVERAGEX(FILTER('Fato', NOT ISBLANK({dax_col(ini)}) && NOT ISBLANK({dax_col(fim)})), "
               f"DATEDIFF({dax_col(ini)}, {dax_col(fim)}, SECOND) / 3600)")
        py = f"((pd.to_datetime(d[{py_str(fim)}]) - pd.to_datetime(d[{py_str(ini)}])).dt.total_seconds() / 3600).mean()"
        un = "horas"
    else:
        sql = f"AVG(date_diff('day', {qi(ini)}, {qi(fim)}))"
        dax = (f"AVERAGEX(FILTER('Fato', NOT ISBLANK({dax_col(ini)}) && NOT ISBLANK({dax_col(fim)})), "
               f"DATEDIFF({dax_col(ini)}, {dax_col(fim)}, DAY))")
        py = f"(pd.to_datetime(d[{py_str(fim)}]) - pd.to_datetime(d[{py_str(ini)}])).dt.days.mean()"
        un = "dias"
    return _m(f"duracao::{ini}::{fim}", nome or f"Tempo médio {ini} → {fim}",
              f"Média de ('{fim}' − '{ini}') em {un}, só nas linhas com as duas datas preenchidas.", un,
              sql, dax, py, [ini, fim], grupo=grupo, sentido=sentido)


def pct_sim(c, sim, nome=None, grupo="Indicadores", sentido="maior_melhor", primaria=False):
    m = taxa_em(c, sim, f"pct_sim::{c}", nome or f"% {c} = Sim", f"Percentual de '{c}' = Sim", grupo=grupo,
                sentido=sentido, primaria=primaria, base_nao_nula=True, nome_casos=f"{c} = Sim")
    return m


def nps(c):
    return _m(f"nps::{c}", "NPS", f"% promotores ('{c}' 9–10) − % detratores ('{c}' 0–6), sobre notas preenchidas. Escala −100 a 100.",
              "decimal",
              f"100.0 * (COUNT(*) FILTER (WHERE {qi(c)} >= 9) - COUNT(*) FILTER (WHERE {qi(c)} <= 6)) / NULLIF(COUNT({qi(c)}), 0)",
              f"100 * DIVIDE(CALCULATE(COUNTROWS('Fato'), {dax_col(c)} >= 9) - CALCULATE(COUNTROWS('Fato'), {dax_col(c)} <= 6), COUNT({dax_col(c)}))",
              f"(100.0 * ((d[{py_str(c)}] >= 9).sum() - (d[{py_str(c)}] <= 6).sum()) / d[{py_str(c)}].notna().sum()) if d[{py_str(c)}].notna().sum() else None",
              [c], grupo="Satisfação")


def _achar(cols, *palavras):
    for p in palavras:
        for c in cols:
            if p in norm(c).split() or norm(c) == p:
                return c
    return None


def escolher_data_principal(papeis: dict, perfil: dict) -> str | None:
    datas = colunas_por_papel(papeis, "data")
    if not datas:
        return None
    perfis = {p["coluna"]: p for p in perfil["colunas"]}
    pref = ("data", "dt", "emissao", "venda", "abertura", "criacao", "pedido", "competencia", "lancamento", "referencia",
            "agendamento", "adesao", "ativacao", "inicio")

    def score(c):
        tk = norm(c).split()
        bonus = 0
        for i, p in enumerate(pref):
            if p in tk:
                bonus = max(bonus, 10 - i * 0.3)
        return (perfis[c]["preenchidos"] / max(1, perfis[c]["total"])) * 10 + bonus
    return max(datas, key=score)


def pares_datas(papeis: dict, tipos: dict) -> list[tuple[str, str]]:
    datas = colunas_por_papel(papeis, "data")
    pares = []
    for a in datas:
        for b in datas:
            if a == b:
                continue
            ta, tb = set(norm(a).split()), set(norm(b).split())
            if ta & INICIO and tb & FIM and not (ta & FIM):
                pares.append((a, b))
    return pares[:3]


def montar_biblioteca(con, setor: str, papeis: dict, tipos: dict, perfil: dict) -> list[Medida]:
    P = lambda *ps: colunas_por_papel(papeis, *ps)  # noqa: E731
    moedas, qtds, medidas_num, custos, metas = P("moeda"), P("quantidade"), P("medida"), P("custo"), P("meta")
    chaves, status, simnao, durs, pcts = P("chave"), P("status"), P("sim_nao"), P("duracao"), P("percentual")
    cats = P("categoria", "dimensao", "status", "responsavel", "regiao")
    out: list[Medida] = [contagem()]
    tipo_de = lambda c: tipos[c].get("tipo_final", tipos[c]["tipo"])  # noqa: E731

    receita = _achar(moedas, "receita", "faturamento", "faturado", "vendido", "venda", "total", "valor", "liquido") or (moedas[0] if moedas else None)
    pedido = _achar(chaves, "pedido", "venda", "nf", "nota", "contrato", "os", "chamado", "protocolo") or (chaves[0] if chaves else None)
    cliente = _achar(chaves + cats, "cliente", "assinante", "cpf", "cnpj", "conta", "comprador")

    # ── genéricas: somas e médias
    for c in moedas:
        eh_rec = c == receita and setor in ("vendas", "financeiro", "generico")
        out.append(soma(c, nome=("Receita" if eh_rec and setor == "vendas" else None), unidade="moeda", primaria=eh_rec))
    for c in qtds:
        out.append(soma(c, unidade="decimal" if tipo_de(c) != "inteiro" else "inteiro", grupo="Volume"))
    for c in custos:
        out.append(soma(c, unidade="moeda" if tipo_de(c) in ("moeda", "decimal") else "decimal", grupo="Custos", sentido="menor_melhor"))
    for c in metas:
        out.append(soma(c, unidade="moeda" if tipo_de(c) == "moeda" else "decimal", grupo="Metas"))
    for c in medidas_num[:8]:
        out.append(soma(c))
        out.append(media(c))
    for c in durs:
        out.append(media(c, nome=f"{c} médio", unidade="decimal", grupo="Tempo", sentido="menor_melhor"))
    for c in pcts:
        out.append(media(c, nome=f"{c} médio", unidade="percentual", grupo="Indicadores"))
    for c in chaves[:2]:
        out.append(distintos(c))
    if cliente and cliente not in chaves[:2]:
        out.append(distintos(cliente, nome="Clientes distintos"))
    for ini, fim in pares_datas(papeis, tipos):
        out.append(duracao_media(ini, fim, tipo_de(ini), tipo_de(fim)))
    for c in simnao:
        sim, nao = valores_sim_nao(con, c)
        if sim:
            ruim = any(k in norm(c) for k in ("reab", "retrab", "atras", "falha", "erro", "reclam", "devol", "cancel"))
            out.append(pct_sim(c, sim, sentido="menor_melhor" if ruim else "maior_melhor"))
    for c in medidas_num + qtds:
        if any(k in norm(c).split() for k in ("nps",)):
            out.append(nps(c))

    # ── ticket médio
    if receita:
        if pedido and setor in ("vendas", "generico", "financeiro"):
            out.append(soma_por_distintos(receita, pedido, f"ticket::{receita}::{pedido}", "Ticket médio",
                                          f"Σ '{receita}' ÷ nº de '{pedido}' distintos."))
        elif setor in ("vendas", "generico"):
            out.append(soma_por_linhas(receita, f"ticket::{receita}", "Ticket médio (por registro)",
                                       f"Σ '{receita}' ÷ nº de registros (não há coluna de pedido; cada linha é tratada como uma venda)."))
    if receita and custos:
        out.append(margem(receita, custos[0]))
    if metas:
        realizado = receita if (receita and tipo_de(metas[0]) == "moeda") else (qtds[0] if qtds else receita)
        if realizado:
            out.append(razao_somas(realizado, metas[0], f"atingimento::{realizado}::{metas[0]}", "Atingimento da meta",
                                   f"Σ '{realizado}' ÷ Σ '{metas[0]}'.", unidade="percentual", grupo="Metas", primaria=True))

    # ── status (retenção, suporte, financeiro, operações, RH)
    for c in status + [x for x in P("categoria", "dimensao") if any(k in norm(x) for k in ("status", "situacao"))]:
        grupos = valores_por_grupo(con, c)
        if "cancelado" in grupos:
            nome = "Taxa de turnover" if setor == "rh" else "Taxa de churn" if setor in ("retencao", "generico") else "Taxa de cancelamento"
            out.append(taxa_em(c, grupos["cancelado"], f"churn::{c}", nome, f"{nome}", grupo="Retenção",
                               sentido="menor_melhor", primaria=setor in ("retencao", "rh"),
                               nome_casos="Desligamentos" if setor == "rh" else "Cancelamentos"))
            out.append(contagem_em(c, grupos["cancelado"], f"cancelados::{c}", "Cancelamentos" if setor != "rh" else "Desligamentos",
                                   "Registros cancelados/desligados.", grupo="Retenção", sentido="menor_melhor"))
        if "ativo" in grupos:
            out.append(contagem_em(c, grupos["ativo"], f"ativos::{c}", "Base ativa" if setor != "rh" else "Headcount ativo",
                                   "Registros com status ativo.", grupo="Retenção"))
        if "recuperado" in grupos:
            out.append(taxa_em(c, grupos["recuperado"], f"recuperacao::{c}", "Taxa de recuperação", "Taxa de recuperação",
                               grupo="Retenção", nome_casos="Recuperados"))
        if "aberto" in grupos:
            out.append(contagem_em(c, grupos["aberto"], f"backlog::{c}", "Backlog (em aberto)",
                                   "Registros ainda em aberto/pendentes.", grupo="Operação", sentido="menor_melhor"))
        if "concluido" in grupos:
            out.append(taxa_em(c, grupos["concluido"], f"concluidos::{c}", "% concluídos/resolvidos", "% concluídos",
                               grupo="Operação", primaria=setor in ("suporte", "operacoes", "logistica"), nome_casos="Concluídos"))
        if "atrasado" in grupos:
            if receita:
                out.append(fracao_valor_em(receita, c, grupos["atrasado"], f"inadimplencia::{c}", "Inadimplência (valor)",
                                           "Inadimplência"))
            out.append(taxa_em(c, grupos["atrasado"], f"atrasados::{c}", "% em atraso", "% em atraso", grupo="Risco",
                               sentido="menor_melhor", primaria=setor == "financeiro" and not receita, nome_casos="Em atraso"))
        if "pago" in grupos and receita:
            out.append(soma_em(receita, c, grupos["pago"], f"pago::{c}", "Valor pago/recebido", "Soma do valor nas linhas pagas."))

    # ── financeiro: receita x despesa por coluna de tipo
    if receita:
        for c in P("categoria", "dimensao"):
            vals = [r[0] for r in con.execute(f"SELECT DISTINCT {qi(c)} FROM fato WHERE {qi(c)} IS NOT NULL LIMIT 30").fetchall()]
            rec = [v for v in vals if norm(v) in ("receita", "receitas", "entrada", "entradas", "credito", "recebimento")]
            desp = [v for v in vals if norm(v) in ("despesa", "despesas", "saida", "saidas", "debito", "pagamento")]
            if rec and desp:
                out.append(soma_em(receita, c, rec, f"receitas::{c}", "Receitas", "Soma das linhas de receita/entrada."))
                out.append(soma_em(receita, c, desp, f"despesas::{c}", "Despesas", "Soma das linhas de despesa/saída.",
                                   sentido="menor_melhor"))
                out.append(_m(f"resultado::{c}", "Resultado (receitas − despesas)",
                              f"Σ '{receita}' com '{c}' ∈ {rec} − Σ '{receita}' com '{c}' ∈ {desp}.", "moeda",
                              f"COALESCE(SUM({qi(receita)}) FILTER (WHERE {qi(c)} IN {_lista_sql(rec)}), 0) - COALESCE(SUM({qi(receita)}) FILTER (WHERE {qi(c)} IN {_lista_sql(desp)}), 0)",
                              f"CALCULATE(SUM({dax_col(receita)}), {dax_col(c)} IN {_lista_dax(rec)}) - CALCULATE(SUM({dax_col(receita)}), {dax_col(c)} IN {_lista_dax(desp)})",
                              f"d.loc[d[{py_str(c)}].isin({_lista_py(rec)}), {py_str(receita)}].sum() - d.loc[d[{py_str(c)}].isin({_lista_py(desp)}), {py_str(receita)}].sum()",
                              [receita, c], aditiva=True, grupo="Resultado", primaria=setor == "financeiro"))
                break

    # ── marketing
    num = moedas + qtds + medidas_num + custos
    cliques, impr = _achar(num, "cliques", "clique", "clicks"), _achar(num, "impressoes", "impressions", "alcance")
    leads, invest = _achar(num, "leads", "lead"), _achar(num + moedas, "investimento", "custo", "gasto", "spend")
    conv = _achar(num, "conversoes", "conversao", "vendas")
    if cliques and impr:
        out.append(razao_somas(cliques, impr, "ctr", "CTR", f"Σ '{cliques}' ÷ Σ '{impr}'.", "percentual", "Marketing", primaria=setor == "marketing"))
    if invest and leads:
        out.append(razao_somas(invest, leads, "cpl", "CPL (custo por lead)", f"Σ '{invest}' ÷ Σ '{leads}'.", "moeda", "Marketing", "menor_melhor"))
    if invest and cliques:
        out.append(razao_somas(invest, cliques, "cpc", "CPC (custo por clique)", f"Σ '{invest}' ÷ Σ '{cliques}'.", "moeda", "Marketing", "menor_melhor"))
    if conv and (leads or cliques) and conv not in (leads, cliques):
        base = leads or cliques
        out.append(razao_somas(conv, base, "conversao", "Taxa de conversão", f"Σ '{conv}' ÷ Σ '{base}'.", "percentual", "Marketing"))
    if invest and receita and invest != receita and setor == "marketing":
        out.append(razao_somas(receita, invest, "roas", "ROAS", f"Σ '{receita}' ÷ Σ '{invest}'.", "decimal", "Marketing"))

    # remove duplicadas por id, mantém ordem
    vistos, final = set(), []
    for m in out:
        if m["id"] not in vistos:
            vistos.add(m["id"])
            final.append(m)
    # primária: se nenhuma marcada, escolhe por setor
    if not any(m["primaria"] for m in final):
        pref = {"vendas": "soma::", "suporte": "registros", "operacoes": "registros", "logistica": "registros",
                "estoque": "soma::", "marketing": "soma::"}.get(setor)
        alvo = next((m for m in final if pref and m["id"].startswith(pref)), None) or \
            next((m for m in final if m["id"].startswith("soma::") and m["unidade"] == "moeda"), None) or final[0]
        alvo["primaria"] = True
    final.sort(key=lambda m: (not m["primaria"], 0))
    return final


def calcular(con, medidas: list[dict], where: str = "TRUE", tabela: str = "fato") -> dict:
    if not medidas:
        return {}
    exprs = ", ".join(f"{m['sql']} AS {qi('m' + str(i))}" for i, m in enumerate(medidas))
    r = con.execute(f"SELECT {exprs} FROM {tabela} WHERE {where}").fetchone()
    out = {}
    for m, v in zip(medidas, r):
        if v is not None and hasattr(v, "__float__"):
            v = float(v)
        out[m["id"]] = v
    return out


def medida_principal_aditiva(medidas: list[dict]) -> dict:
    prim = next((m for m in medidas if m["primaria"]), medidas[0])
    if prim["aditiva"]:
        return prim
    return next((m for m in medidas if m["aditiva"] and m["unidade"] == "moeda"), None) or \
        next(m for m in medidas if m["id"] == "registros")


INTEL_TEMPO_DAX = {
    "YTD": "TOTALYTD([{m}], 'Calendario'[Data])",
    "MTD": "TOTALMTD([{m}], 'Calendario'[Data])",
    "Período anterior (mês)": "CALCULATE([{m}], DATEADD('Calendario'[Data], -1, MONTH))",
    "MoM %": "DIVIDE([{m}] - CALCULATE([{m}], DATEADD('Calendario'[Data], -1, MONTH)), CALCULATE([{m}], DATEADD('Calendario'[Data], -1, MONTH)))",
    "YoY %": "DIVIDE([{m}] - CALCULATE([{m}], SAMEPERIODLASTYEAR('Calendario'[Data])), CALCULATE([{m}], SAMEPERIODLASTYEAR('Calendario'[Data])))",
    "Média móvel 3M": "CALCULATE(AVERAGEX(VALUES('Calendario'[AnoMes]), [{m}]), DATESINPERIOD('Calendario'[Data], MAX('Calendario'[Data]), -3, MONTH))",
    "Acumulado": "CALCULATE([{m}], FILTER(ALL('Calendario'[Data]), 'Calendario'[Data] <= MAX('Calendario'[Data])))",
}
