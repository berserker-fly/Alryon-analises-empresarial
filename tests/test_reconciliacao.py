"""Testes de reconciliação (obrigatórios): totais do painel batem com um cálculo INDEPENDENTE feito
diretamente sobre o arquivo original (módulo csv + Decimal), sem passar pelo pipeline."""
import csv
import os
import subprocess
import sys
import zipfile
from collections import defaultdict
from datetime import datetime
from decimal import Decimal

import duckdb
import pytest

from conftest import rodar_pipeline
from app import projeto as pj
from app.exportar import pacote


def dec_br(s):
    s = (s or "").replace("R$", "").strip()
    return Decimal(s.replace(".", "").replace(",", ".")) if s else None


def ler_original(caminho, encoding, pular):
    with open(caminho, encoding=encoding, newline="") as f:
        linhas = list(csv.reader(f, delimiter=";"))
    cab = linhas[pular]
    return [dict(zip(cab, l)) for l in linhas[pular + 1:]]


@pytest.fixture(scope="module")
def vendas(bases):
    org, pid, meta = rodar_pipeline(bases["vendas_sujo"])
    orig = ler_original(bases["vendas_sujo"], "cp1252", 3)
    dados = [r for r in orig if r["Código Pedido"] != "TOTAL GERAL"]
    return org, pid, meta, dados


def test_linhas_lidas_igual_processadas_mais_rejeitadas(vendas):
    org, pid, meta, dados = vendas
    rec = meta["reconciliacao"]
    assert rec["fecha"]
    assert rec["linhas_lidas"] == len(dados) + 1
    assert rec["linhas_processadas"] == len(dados)
    assert rec["linhas_rejeitadas"] == 1
    assert rec["conservacao_ok"] and all(c["ok"] for c in rec["conservacao_valores"])
    # cada rejeitada tem motivo
    con = pj.conectar(org, pid)
    assert con.execute("SELECT COUNT(*) FROM rejeitadas WHERE motivo IS NULL OR motivo = ''").fetchone()[0] == 0


def test_kpis_igual_calculo_independente(vendas):
    org, pid, meta, dados = vendas
    p = pj.painel(org, pid, {})
    k = p["kpis"]
    assert k["registros"] == len(dados)
    receita = sum(dec_br(r["Valor Total"]) for r in dados)
    assert Decimal(str(k["soma::Valor Total"])).quantize(Decimal("0.01")) == receita
    custo = sum(dec_br(r["Custo"]) for r in dados)
    assert Decimal(str(k["soma::Custo"])).quantize(Decimal("0.01")) == custo
    assert k["soma::Quantidade"] == sum(int(r["Quantidade"]) for r in dados)
    assert k["distintos::Código Pedido"] == len({r["Código Pedido"] for r in dados})


def test_graficos_somam_o_total_e_batem_com_a_origem(vendas):
    org, pid, meta, dados = vendas
    p = pj.painel(org, pid, {})
    assert p["consistencia"]["ok"], p["consistencia"]
    # série mensal = agrupamento independente por mês
    por_mes = defaultdict(Decimal)
    for r in dados:
        d = datetime.strptime(r["Data da Venda"], "%d/%m/%Y")
        por_mes[f"{d.year}-{d.month:02d}"] += dec_br(r["Valor Total"])
    serie = {pt["periodo"][:7]: pt["valor"] for pt in p["serie_mensal"]["pontos"] if pt["valor"]}
    assert set(serie) == set(por_mes)
    for mes, v in por_mes.items():
        assert serie[mes] == pytest.approx(float(v), abs=0.005)
    # ranking por região = agrupamento independente
    rk = next(r for r in p["rankings"] if r["dimensao"] == "Região")
    por_reg = defaultdict(Decimal)
    for r in dados:
        por_reg[r["Região"]] += dec_br(r["Valor Total"])
    for it in rk["itens"]:
        assert it["valor"] == pytest.approx(float(por_reg[it["membro"]]), abs=0.005)


def test_filtros_aplicados_batem_com_a_origem(vendas):
    org, pid, meta, dados = vendas
    p = pj.painel(org, pid, {"Região": ["Sul", "Norte"], "__periodo": {"coluna": "Data da Venda", "de": "2025-01-01", "ate": "2025-06-30"}})
    sel = [r for r in dados if r["Região"] in ("Sul", "Norte")
           and "2025-01-01" <= datetime.strptime(r["Data da Venda"], "%d/%m/%Y").strftime("%Y-%m-%d") <= "2025-06-30"]
    assert p["kpis"]["registros"] == len(sel)
    assert p["kpis"]["soma::Valor Total"] == pytest.approx(float(sum(dec_br(r["Valor Total"]) for r in sel)), abs=0.005)
    assert p["consistencia"]["ok"]


def test_linhagem_aponta_linhas_da_origem(vendas):
    org, pid, meta, dados = vendas
    lg = pj.linhagem(org, pid, "soma::Valor Total", {"Região": ["Sul"]})
    assert "SUM" in lg["medida"]["sql"] and lg["medida"]["dax"] and lg["medida"]["python"]
    lo = lg["linhas_origem"]
    primeira = dict(zip(lo["colunas"], lo["linhas"][0]))
    # __linha = linha física do arquivo original (3 linhas de título + cabeçalho na linha 4)
    fisicas = open(_origem(org, pid), encoding="cp1252").read().splitlines()
    texto = fisicas[primeira["__linha"] - 1]
    assert texto.split(";")[0] == primeira["Código Pedido"]


def _origem(org, pid):
    pasta = pj.pasta(org, pid)
    return os.path.join(pasta, next(f for f in os.listdir(pasta) if f.startswith("original")))


def test_churn_taxa_igual_calculo_independente(bases):
    org, pid, meta = rodar_pipeline(bases["churn"])
    dados = ler_original(bases["churn"], "utf-8", 0)
    p = pj.painel(org, pid, {})
    canc = sum(1 for r in dados if r["Status"] == "Cancelado")
    assert p["kpis"]["churn::Status"] == pytest.approx(canc / len(dados), abs=1e-12)
    assert p["consistencia"]["ok"]
    # CPF tratado como dado sensível e mascarado na listagem
    assert meta["papeis"]["CPF"]["papel"] == "sensivel"
    l = pj.linhas(org, pid, {}, por_pagina=5)
    i = l["colunas"].index("CPF")
    assert "CPF" in l["mascaradas"]
    originais = {r["CPF"] for r in dados[:5]}
    assert all(x[i] not in originais for x in l["linhas"])


def test_suporte_consistencia(bases):
    org, pid, meta = rodar_pipeline(bases["suporte"])
    assert meta["reconciliacao"]["fecha"]
    assert pj.painel(org, pid, {})["consistencia"]["ok"]


def test_pacote_tecnico_reproduz_os_numeros(vendas, tmp_path):
    org, pid, meta, dados = vendas
    con = pj.conectar(org, pid, com_bruto=False)
    zp = pacote(con, meta, pj.pasta(org, pid), [], com_csv=False)
    with zipfile.ZipFile(zp) as z:
        z.extractall(tmp_path)
    os.remove(zp)
    # Python (pandas) — script gerado compara com valores_esperados.json
    r = subprocess.run([sys.executable, "reproduzir.py"], cwd=tmp_path, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "DIVERGE" not in r.stdout
    # SQL gerado, executado em um DuckDB limpo
    import json
    esperado = json.load(open(tmp_path / "valores_esperados.json", encoding="utf-8"))
    c = duckdb.connect()
    os.chdir(tmp_path)
    sql = open("medidas.sql", encoding="utf-8").read()
    for s in sql.split(";")[:-2]:
        if s.strip():
            c.execute(s)
    linha = c.execute(sql.split(";")[-2]).fetchone()
    nomes = [d[0] for d in c.description]
    for n, v in zip(nomes, linha):
        e = esperado[n]
        if e is None:
            assert v is None
        else:
            assert float(v) == pytest.approx(float(e), rel=1e-9), n
    # modelo.sql cria as dimensões e o calendário sem erro
    c.execute(open("modelo.sql", encoding="utf-8").read())
    assert c.execute("SELECT COUNT(*) FROM Calendario").fetchone()[0] > 300
