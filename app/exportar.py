"""Exportações: CSV (filtrado), Excel (várias abas) e pacote técnico (modelo + medidas DAX/SQL/Python + TMDL)."""
from __future__ import annotations

import io
import json
import os
import tempfile
import zipfile

from . import analise
from .medidas import calcular
from .modelo import gerar_tmdl, sql_calendario, sql_dimensao
from .util import jsonable, qi, ql

LIMITE_EXCEL = 1_048_575


def csv_filtrado(con, meta, filtros) -> str:
    where, _ = analise.montar_where(filtros, meta["papeis"])
    cols = ", ".join(qi(c) for c in meta["tipos"])
    fd, tmp = tempfile.mkstemp(suffix=".csv")
    os.close(fd)
    con.execute(f"""COPY (SELECT {cols} FROM fato WHERE {where} ORDER BY __registro) TO {ql(tmp)}
        (FORMAT csv, DELIMITER ';', HEADER true, DATEFORMAT '%d/%m/%Y', TIMESTAMPFORMAT '%d/%m/%Y %H:%M:%S', DECIMAL_SEPARATOR ',')""")
    return tmp


def excel(con, meta, filtros, kpis) -> str:
    import xlsxwriter
    where, desc = analise.montar_where(filtros, meta["papeis"])
    fd, tmp = tempfile.mkstemp(suffix=".xlsx")
    os.close(fd)
    wb = xlsxwriter.Workbook(tmp, {"constant_memory": True, "strings_to_numbers": False, "strings_to_formulas": False})
    b = wb.add_format({"bold": True, "bg_color": "#1e1b4b", "font_color": "#ffffff"})
    moeda = wb.add_format({"num_format": '"R$" #,##0.00'})
    pct = wb.add_format({"num_format": "0.0%"})
    data = wb.add_format({"num_format": "dd/mm/yyyy"})
    dh = wb.add_format({"num_format": "dd/mm/yyyy hh:mm:ss"})
    # KPIs
    ws = wb.add_worksheet("KPIs")
    ws.write_row(0, 0, ["Medida", "Valor", "Unidade", "Definição", "Filtros"], b)
    for i, m in enumerate(meta["medidas"], 1):
        v = kpis.get(m["id"])
        ws.write(i, 0, m["nome"])
        if v is None:
            ws.write_blank(i, 1, None)
        else:
            ws.write_number(i, 1, float(v), moeda if m["unidade"] == "moeda" else pct if m["unidade"] == "percentual" else None)
        ws.write(i, 2, m["unidade"])
        ws.write(i, 3, m["definicao"])
        ws.write(i, 4, "; ".join(desc) or "nenhum")
    ws.set_column(0, 0, 32)
    ws.set_column(3, 3, 80)
    # Medidas (código)
    ws = wb.add_worksheet("Medidas (código)")
    ws.write_row(0, 0, ["Medida", "DAX", "SQL (DuckDB)", "Python (pandas)"], b)
    for i, m in enumerate(meta["medidas"], 1):
        ws.write_row(i, 0, [m["nome"], m["dax"], m["sql"], m["python"]])
    ws.set_column(0, 3, 50)
    # Qualidade
    ws = wb.add_worksheet("Qualidade")
    ws.write_row(0, 0, ["Gravidade", "Tipo", "Coluna", "Linhas", "Descrição"], b)
    for i, a in enumerate(meta["plano"]["achados"], 1):
        ws.write_row(i, 0, [a.get("gravidade"), a.get("tipo"), a.get("coluna") or "", a.get("linhas") or 0, a.get("descricao")])
    ws.set_column(4, 4, 100)
    # Reconciliação
    ws = wb.add_worksheet("Reconciliação")
    rec = meta["reconciliacao"]
    linhas = [["Linhas lidas", rec["linhas_lidas"]], ["Linhas processadas", rec["linhas_processadas"]],
              ["Linhas rejeitadas", rec["linhas_rejeitadas"]], ["Fecha?", "SIM" if rec["fecha"] else "NÃO"], []]
    linhas += [[f"Rejeição: {r['motivo']}", r["linhas"]] for r in rec["rejeicoes_por_motivo"]]
    linhas += [[], ["Coluna", "Σ origem", "Σ processada", "Σ rejeitada", "Diferença"]]
    linhas += [[s["coluna"], s["soma_origem"], s["soma_processada"], s["soma_rejeitada"], s["diferenca"]] for s in rec["conservacao_valores"]]
    for i, l in enumerate(linhas):
        ws.write_row(i, 0, l)
    ws.set_column(0, 0, 50)
    # Dados
    ws = wb.add_worksheet("Dados")
    cols = list(meta["tipos"].keys())
    ws.write_row(0, 0, ["Linha na origem"] + cols, b)
    cur = con.execute(f"SELECT __linha, {', '.join(qi(c) for c in cols)} FROM fato WHERE {where} ORDER BY __registro LIMIT {LIMITE_EXCEL}")
    tipos = [meta["tipos"][c].get("tipo_final", meta["tipos"][c]["tipo"]) for c in cols]
    i = 1
    while True:
        lote = cur.fetchmany(20000)
        if not lote:
            break
        for r in lote:
            ws.write_number(i, 0, r[0])
            for j, v in enumerate(r[1:], 1):
                if v is None:
                    continue
                t = tipos[j - 1]
                if t in ("inteiro", "decimal", "moeda", "percentual"):
                    ws.write_number(i, j, float(v), moeda if t == "moeda" else pct if t == "percentual" else None)
                elif t == "data":
                    ws.write_datetime(i, j, v if hasattr(v, "hour") else __import__("datetime").datetime(v.year, v.month, v.day), data)
                elif t == "datahora":
                    ws.write_datetime(i, j, v, dh)
                else:
                    ws.write_string(i, j, str(v))
            i += 1
    total = con.execute(f"SELECT COUNT(*) FROM fato WHERE {where}").fetchone()[0]
    if total > LIMITE_EXCEL:
        ws.write(i + 1, 0, f"ATENÇÃO: {total} linhas no filtro; o Excel comporta {LIMITE_EXCEL}. Use a exportação CSV para a base completa.")
    wb.close()
    return tmp


def script_python(meta) -> str:
    linhas = ['"""Reproduz todas as medidas do painel a partir de fato.parquet (pandas).',
              "Uso: python reproduzir.py  → compara com valores_esperados.json e imprime OK/DIVERGE por medida.", '"""',
              "import json, math, os, sys", "import pandas as pd", "",
              "AQUI = os.path.dirname(os.path.abspath(__file__))",
              "d = pd.read_parquet(os.path.join(AQUI, 'fato.parquet'))", "r = {}"]
    for m in meta["medidas"]:
        linhas.append(f"r[{m['id']!r}] = {m['python']}  # {m['nome']}")
    linhas += ["", "def num(v):", "    try:", "        v = float(v)", "        return None if math.isnan(v) else v", "    except (TypeError, ValueError):", "        return None", "",
               "r = {k: num(v) for k, v in r.items()}",
               "esp = json.load(open(os.path.join(AQUI, 'valores_esperados.json'), encoding='utf-8'))",
               "falhas = 0",
               "for k, v in r.items():",
               "    e = esp.get(k)",
               "    ok = (v is None and e is None) or (v is not None and e is not None and abs(v - e) <= 1e-6 * max(1.0, abs(e)))",
               "    falhas += not ok",
               "    print(('OK     ' if ok else 'DIVERGE'), k, v, e)",
               "print(json.dumps(r, ensure_ascii=False))",
               "sys.exit(1 if falhas else 0)"]
    return "\n".join(linhas) + "\n"


def script_sql(meta) -> str:
    partes = ["-- Medidas em SQL (DuckDB). Execute: duckdb -c \".read medidas.sql\" na pasta do pacote.",
              "CREATE OR REPLACE VIEW fato AS SELECT * FROM read_parquet('fato.parquet');", "SELECT"]
    partes.append(",\n".join(f"  {m['sql']} AS {qi(m['id'])}  /* {m['nome'].replace('*/', '')} */" for m in meta["medidas"]))
    partes.append("FROM fato;")
    return "\n".join(partes) + "\n"


def script_dax(meta) -> str:
    out = ["// Medidas DAX para a tabela 'Fato' (e 'Calendario' para inteligência de tempo)", ""]
    for m in meta["medidas"]:
        out += [f"// {m['definicao']}", f"[{m['nome']}] = {m['dax']}", ""]
    if meta.get("intel_tempo"):
        out.append("// ── Inteligência de tempo ──")
        for k, v in meta["intel_tempo"].items():
            out += [f"[{k}] = {v}", ""]
    return "\n".join(out)


def pacote(con, meta, pasta_proj, auditoria, com_csv=False) -> str:
    kpis = calcular(con, meta["medidas"])
    fd, tmp = tempfile.mkstemp(suffix=".zip")
    os.close(fd)
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        z.write(os.path.join(pasta_proj, "fato.parquet"), "fato.parquet")
        z.writestr("valores_esperados.json", json.dumps({k: jsonable(v) for k, v in kpis.items()}, ensure_ascii=False, indent=1))
        z.writestr("reproduzir.py", script_python(meta))
        z.writestr("medidas.sql", script_sql(meta))
        z.writestr("medidas.dax", script_dax(meta))
        z.writestr("medidas.json", json.dumps(meta["medidas"], ensure_ascii=False, indent=1))
        z.writestr("modelo.json", json.dumps(meta["modelo"], ensure_ascii=False, indent=1, default=jsonable))
        sqls = ["-- Dimensões e calendário (DuckDB)", "CREATE OR REPLACE VIEW fato AS SELECT * FROM read_parquet('fato.parquet');"]
        for dmn in meta["modelo"]["dimensoes"]:
            sqls.append(f"CREATE OR REPLACE VIEW {qi(dmn['nome'])} AS {sql_dimensao(dmn)};")
        if meta["modelo"].get("calendario"):
            sqls.append(f"CREATE OR REPLACE VIEW Calendario AS {sql_calendario(meta['modelo']['calendario'])};")
        z.writestr("modelo.sql", "\n".join(sqls) + "\n")
        for nome, conteudo in gerar_tmdl(meta["modelo"], meta["tipos"], meta["medidas"]).items():
            z.writestr("powerbi_tmdl/" + nome, conteudo)
        z.writestr("qualidade.json", json.dumps({"nota": meta["plano"]["nota_qualidade"], "achados": meta["plano"]["achados"],
                                                 "acoes_propostas": meta["plano"]["acoes"], "acoes_aplicadas": meta["acoes_aplicadas"]},
                                                ensure_ascii=False, indent=1, default=jsonable))
        z.writestr("reconciliacao.json", json.dumps(meta["reconciliacao"], ensure_ascii=False, indent=1, default=jsonable))
        z.writestr("auditoria.json", json.dumps(auditoria, ensure_ascii=False, indent=1, default=jsonable))
        if com_csv:
            csvp = csv_filtrado(con, meta, None)
            z.write(csvp, "fato.csv")
            os.remove(csvp)
        z.writestr("LEIAME.txt", LEIAME)
    return tmp


LEIAME = """PACOTE TÉCNICO — Alryon Análises Empresariais

fato.parquet           Base processada (após o plano de tratamento aprovado). Colunas __registro/__linha = rastreio da origem.
reproduzir.py          Recalcula TODAS as medidas com pandas e compara com valores_esperados.json (python reproduzir.py).
medidas.sql            As mesmas medidas em SQL (DuckDB).
medidas.dax            As mesmas medidas em DAX (Power BI), incluindo inteligência de tempo.
modelo.json / .sql     Modelo estrela inferido (fato, dimensões, calendário, relacionamentos).
powerbi_tmdl/          Definição do modelo em TMDL (EXPERIMENTAL). Abra uma pasta PBIP no Power BI Desktop e substitua a
                       definição; ajuste o parâmetro PastaDados para a pasta onde está fato.csv (exporte com ?com_csv=1).
                       As dimensões ficam como colunas da tabela Fato; o calendário é uma tabela calculada.
qualidade.json         Achados, ações propostas e as que foram aprovadas.
reconciliacao.json     Linhas lidas = processadas + rejeitadas, e conservação das somas de cada coluna numérica.
auditoria.json         Registro de ações sobre o projeto.

Observação: o DAX não foi executado neste servidor (não há motor do Power BI aqui); SQL e Python foram executados e
os valores estão em valores_esperados.json.
"""
