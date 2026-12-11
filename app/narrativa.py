"""Etapas 6 (prescritiva) e 8 — Narrativa executiva, alertas e ações recomendadas.

O texto é montado por regras a partir de números JÁ calculados pelo motor. Cada frase carrega a(s)
evidência(s) — o número e de onde ele veio — e um nível de confiança com o motivo.
"""
from __future__ import annotations

from .util import fmt_int, fmt_num, fmt_pct, fmt_valor


def _conf(n_linhas: int, nota_qualidade: float, extra: str = "") -> dict:
    if n_linhas >= 300 and nota_qualidade >= 85:
        nivel = "alta"
    elif n_linhas >= 30 and nota_qualidade >= 60:
        nivel = "média"
    else:
        nivel = "baixa"
    motivo = f"{fmt_int(n_linhas)} linhas de suporte; qualidade da base {fmt_num(nota_qualidade, 0)}/100"
    return {"nivel": nivel, "motivo": motivo + (f"; {extra}" if extra else "")}


def _ev(rotulo, valor, unidade, origem, medida=None):
    return {"rotulo": rotulo, "valor": valor, "texto": fmt_valor(valor, unidade), "origem": origem, "medida": medida}


def gerar(ctx: dict) -> dict:
    medidas = {m["id"]: m for m in ctx["medidas"]}
    kpis = ctx["kpis"]
    nota = ctx["qualidade"]["nota"]
    total_linhas = kpis.get("registros") or 0
    prim = medidas[ctx["primaria"]]
    pontos, riscos, oportunidades, acoes, alertas = [], [], [], [], []

    # 1. Tamanho e medida principal
    pontos.append({
        "texto": f"{prim['nome']}: {fmt_valor(kpis.get(prim['id']), prim['unidade'])} em {fmt_int(total_linhas)} registros"
                 + (f" ({ctx['periodo_texto']})." if ctx.get("periodo_texto") else "."),
        "evidencias": [_ev(prim["nome"], kpis.get(prim["id"]), prim["unidade"], prim["definicao"], prim["id"]),
                       _ev("Registros", total_linhas, "inteiro", "COUNT(*) da tabela fato", "registros")],
        "confianca": _conf(total_linhas, nota)})

    # 2. Variação e causa
    dec = ctx.get("diagnostico")
    if dec and dec.get("delta") is not None and dec.get("valor_base"):
        d = dec
        un = d["unidade"]
        mt = medidas.get(d["medida"], prim)
        sinal = "+" if d["delta"] > 0 else ""
        pct_txt = f" ({sinal}{fmt_pct(d['delta_pct'])})" if d["delta_pct"] is not None else ""
        frase = (f"{d['medida_decomposta']}: {fmt_valor(d['valor_base'], un)} em {d['rotulo_base']} → "
                 f"{fmt_valor(d['valor_atual'], un)} em {d['rotulo_atual']}{pct_txt}.")
        # o que define "piorou/melhorou" é a medida exibida (para taxas, a própria taxa)
        if d.get("taxa_base") is not None and d.get("taxa_atual") is not None:
            frase += f" {mt['nome']}: {fmt_valor(d['taxa_base'], mt['unidade'])} → {fmt_valor(d['taxa_atual'], mt['unidade'])}."
            var_ref = d["taxa_atual"] - d["taxa_base"]
            rel = abs(var_ref) / abs(d["taxa_base"]) if d["taxa_base"] else None
        else:
            var_ref, rel = d["delta"], (abs(d["delta_pct"]) if d["delta_pct"] is not None else None)
        ruim = (var_ref < 0) == (mt["sentido"] == "maior_melhor")
        relevante = rel is None or rel >= 0.03
        evid = [_ev(f"{d['medida_decomposta']} {d['rotulo_base']}", d["valor_base"], un, f"período {d['periodo_base'][0]} a {d['periodo_base'][1]}"),
                _ev(f"{d['medida_decomposta']} {d['rotulo_atual']}", d["valor_atual"], un, f"período {d['periodo_atual'][0]} a {d['periodo_atual'][1]}")]
        m0 = top = None
        if d.get("dimensoes"):
            top = d["dimensoes"][0]
            mesmo_sentido = [m for m in top["membros"] if (m["delta"] > 0) == (d["delta"] > 0)]
            if mesmo_sentido:
                m0 = max(mesmo_sentido, key=lambda m: abs(m["desvio_proporcional"]))
                parte = (f"{fmt_pct(abs(m0['contribuicao']))} da variação" if abs(m0["contribuicao"]) <= 1
                         else f"mais que a variação total, compensado por outros membros")
                frase += (f" A dimensão que mais explica é '{top['dimensao']}': {m0['membro']} variou "
                          f"{'+' if m0['delta'] > 0 else ''}{fmt_valor(m0['delta'], un)} ({parte}).")
                evid.append(_ev(f"Δ {top['dimensao']} = {m0['membro']}", m0["delta"], un, "decomposição da variação por membro (fecha com o Δ total)"))
        if not relevante:
            frase += " Variação pequena (< 3%); nenhuma ação recomendada com base nela."
        elif m0 is not None:
            if ruim:
                riscos.append({"texto": f"{mt['nome']} piorou no último mês completo ({d['rotulo_base']} → {d['rotulo_atual']}); maior contribuição: '{top['dimensao']}' = {m0['membro']}.",
                               "evidencias": evid[-1:], "confianca": _conf(total_linhas, nota)})
                acoes.append({"acao": f"Investigar '{top['dimensao']}' = {m0['membro']} ({'+' if m0['delta'] > 0 else ''}{fmt_valor(m0['delta'], un)} de {d['medida_decomposta']} entre {d['rotulo_base']} e {d['rotulo_atual']}).",
                              "impacto": abs(m0["delta"]), "impacto_texto": fmt_valor(abs(m0["delta"]), un) + " no mês",
                              "esforco": "médio", "evidencia": f"decomposição {d['rotulo_base']} → {d['rotulo_atual']}"})
            else:
                oportunidades.append({"texto": f"{mt['nome']} melhorou ({d['rotulo_base']} → {d['rotulo_atual']}); '{top['dimensao']}' = {m0['membro']} teve a maior contribuição — vale entender e replicar.",
                                      "evidencias": evid[-1:], "confianca": _conf(total_linhas, nota)})
        pontos.append({"texto": frase, "evidencias": evid,
                       "confianca": _conf(total_linhas, nota, "último mês parcial excluído da comparação" if ctx.get("ultimo_mes_parcial") else "")})

    # 3. Concentração (Pareto)
    par = ctx.get("pareto")
    if par:
        txt = (f"{fmt_pct(par['pct_membros_80'])} dos membros de '{par['dimensao']}' ({fmt_int(par['membros_80'])} de {fmt_int(par['membros'])}) "
               f"respondem por 80% de {medidas[par['medida']]['nome']}.")
        pontos.append({"texto": txt, "evidencias": [_ev("Membros classe A", par["membros_80"], "inteiro", par["regra"])],
                       "confianca": _conf(total_linhas, nota)})
        if par["pct_membros_80"] <= 0.2:
            riscos.append({"texto": f"Alta dependência: poucos '{par['dimensao']}' concentram o resultado. A perda de um deles tem impacto relevante.",
                           "evidencias": [_ev("% membros p/ 80%", par["pct_membros_80"], "percentual", par["regra"])],
                           "confianca": _conf(total_linhas, nota)})
            acoes.append({"acao": f"Criar acompanhamento dedicado aos {fmt_int(par['membros_80'])} '{par['dimensao']}' da classe A.",
                          "impacto": par["total"] * 0.8, "impacto_texto": f"protege 80% de {medidas[par['medida']]['nome']}",
                          "esforco": "baixo", "evidencia": "curva ABC"})

    # riscos por segmento (taxas)
    for r in (ctx.get("risco_segmento") or [])[:3]:
        m = medidas.get(ctx.get("medida_taxa"), prim)
        riscos.append({"texto": f"'{r['dimensao']}' = {r['membro']} tem {m['nome'].lower()} de {fmt_pct(r['taxa'])} "
                                f"(média {fmt_pct(r['taxa_geral'])}): {fmt_int(r['excesso_casos'])} casos acima do esperado.",
                       "evidencias": [_ev("Taxa do segmento", r["taxa"], "percentual", f"{fmt_int(r['casos'])} casos em {fmt_int(r['linhas'])} registros")],
                       "confianca": _conf(r["linhas"], nota)})
        acoes.append({"acao": f"Plano de ação para '{r['dimensao']}' = {r['membro']} (reduzir {m['nome'].lower()} à média geral).",
                      "impacto": r["excesso_casos"], "impacto_texto": f"{fmt_int(r['excesso_casos'])} casos evitáveis",
                      "esforco": "médio", "evidencia": "taxa por segmento × taxa geral"})

    # previsão
    prev = ctx.get("previsao")
    if prev and prev.get("ok"):
        p0 = prev["previsao"][0]
        m = medidas[prev["medida"]]
        (oportunidades if True else riscos).append({
            "texto": f"Estimativa para {p0['periodo'][:7]}: {fmt_valor(p0['previsto'], m['unidade'])} de {m['nome']} "
                     f"(95%: {fmt_valor(p0['min95'], m['unidade'])} a {fmt_valor(p0['max95'], m['unidade'])}). Confiabilidade {prev['confiabilidade']}.",
            "evidencias": [_ev("MAPE backtest", prev["backtest"]["mape"], "percentual", prev["backtest"]["metodo"])],
            "confianca": {"nivel": prev["confiabilidade"], "motivo": f"erro médio de backtest {fmt_pct(prev['backtest']['mape'] or 0)}"},
            "estimativa": True})

    # anomalias → alertas
    for a in (ctx.get("anomalias") or {}).get("anomalias", [])[:5]:
        ex = a.get("explicacao")
        txt = f"{a['tipo'].capitalize()} em {a['periodo'][:10]}: {fmt_valor(a['valor'], prim['unidade'] if ctx['medida_serie'] == prim['id'] else 'decimal')} vs. esperado {fmt_valor(a['esperado'], prim['unidade'] if ctx['medida_serie'] == prim['id'] else 'decimal')} (z = {fmt_num(a['z'], 1)})."
        if ex:
            txt += f" Provável origem: '{ex['dimensao']}' = {ex['membro']} ({'+' if ex['desvio'] > 0 else ''}{fmt_num(ex['desvio'])} vs. média)."
        alertas.append({"texto": txt, "gravidade": "alta" if abs(a["z"]) > 6 else "media", "tipo": "anomalia"})

    # qualidade
    q = ctx["qualidade"]
    if nota < 85:
        riscos.append({"texto": f"Qualidade da base {fmt_num(nota, 0)}/100: conclusões devem ser lidas com cautela.",
                       "evidencias": [_ev("Nota de qualidade", nota, "decimal", q.get("formula", ""))],
                       "confianca": {"nivel": "alta", "motivo": "cálculo direto sobre a base"}})
    for a in ctx.get("achados_altos", [])[:3]:
        alertas.append({"texto": a["descricao"], "gravidade": a["gravidade"], "tipo": "qualidade"})
        if a["tipo"] not in ("falha_conversao", "rejeicao_leitor"):
            continue  # vazios podem ser legítimos (ex.: motivo só existe quando há cancelamento)
        acoes.append({"acao": f"Corrigir na origem: {a['descricao'][:140]}", "impacto": a.get("linhas") or 0,
                      "impacto_texto": f"{fmt_int(a.get('linhas') or 0)} linhas", "esforco": "baixo", "evidencia": "relatório de qualidade"})

    # priorização: impacto relativo / esforço
    peso = {"baixo": 1, "médio": 2, "alto": 3}
    for a in acoes:
        a["prioridade_score"] = (a["impacto"] or 0) / peso.get(a["esforco"], 2)
    acoes.sort(key=lambda a: -a["prioridade_score"])
    for i, a in enumerate(acoes):
        a["prioridade"] = i + 1
    if not riscos:
        riscos.append({"texto": "Nenhum risco relevante identificado com os dados disponíveis.", "evidencias": [], "confianca": {"nivel": "média", "motivo": "ausência de sinais"}})
    if not oportunidades:
        oportunidades.append({"texto": "Não foi possível identificar oportunidades com segurança (dados insuficientes para comparação ou previsão).",
                              "evidencias": [], "confianca": {"nivel": "baixa", "motivo": "sem comparativo temporal"}})
    return {"pontos": pontos[:3], "riscos": riscos[:5], "oportunidades": oportunidades[:5], "acoes": acoes[:8], "alertas": alertas,
            "aviso": "Texto gerado por regras sobre números calculados de forma determinística; nenhum valor foi estimado pelo texto."}
