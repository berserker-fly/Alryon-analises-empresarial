"""Etapa 1: ingestão, detecção de estrutura e preservação dos dados originais."""
import os

import duckdb
import pytest

from conftest import rodar_pipeline
from app import projeto as pj


def _escrever(pasta, nome, texto, encoding="utf-8"):
    p = os.path.join(pasta, nome)
    with open(p, "w", encoding=encoding, newline="") as f:
        f.write(texto)
    return p


def _fato(org, pid):
    con = pj.conectar(org, pid)
    return con


def test_cp1252_preambulo_total_e_zeros_a_esquerda(bases):
    org, pid, meta = rodar_pipeline(bases["vendas_sujo"])
    ing = meta["ingestao"]
    assert ing["encoding"] == "cp1252"
    assert ing["delimitador"] == ";"
    assert ing["linha_cabecalho"] == 4                      # 3 linhas de título antes do cabeçalho
    assert ing["registros_lidos"] == 20001                  # 20.000 vendas + 1 linha TOTAL GERAL
    assert "remover_totais" in meta["acoes_aplicadas"]
    assert meta["tipos"]["Código Pedido"]["tipo_final"] == "texto"
    con = _fato(org, pid)
    primeiro = con.execute('SELECT "Código Pedido", "Vendedor", __linha FROM fato ORDER BY __registro LIMIT 1').fetchone()
    assert primeiro[0] == "00000001"                         # zero à esquerda preservado
    assert primeiro[2] == 5                                  # linha 5 do arquivo original
    # acentos preservados após conversão de encoding
    assert con.execute("""SELECT COUNT(*) FROM fato WHERE "Vendedor" = 'Fábio Nunes'""").fetchone()[0] > 0
    assert con.execute("SELECT motivo FROM rejeitadas").fetchall() == [("Linha de total/subtotal",)]


def test_numeros_datas_e_percentuais_brasileiros(tmp_path):
    p = _escrever(tmp_path, "br.csv",
                  "Data;Valor;Desconto;Codigo;Qtd\n"
                  "31/12/2024;R$ 1.234,56;12,5%;007;1\n"
                  "01/02/2025;-5,50;0%;010;2\n"
                  "15/03/2025;10;100%;123;3\n")
    org, pid, meta = rodar_pipeline(str(p), setor="generico")
    t = meta["tipos"]
    assert t["Data"]["tipo_final"] == "data"
    assert t["Valor"]["tipo_final"] == "moeda" and t["Valor"]["formato"] == "br"
    assert t["Desconto"]["tipo_final"] == "percentual"
    assert t["Codigo"]["tipo_final"] == "texto"
    con = _fato(org, pid)
    linhas = con.execute('SELECT CAST("Data" AS VARCHAR), "Valor", "Desconto", "Codigo" FROM fato ORDER BY __registro').fetchall()
    assert linhas[0] == ("2024-12-31", 1234.56, 0.125, "007")
    assert linhas[1][1] == -5.5
    assert linhas[2][2] == 1.0


def test_linhas_malformadas_sao_rejeitadas_com_motivo(tmp_path):
    p = _escrever(tmp_path, "mal.csv", "a;b;c\n1;2;3\n4;5\n6;7;8;9\n10;11;12\n")
    org, pid, meta = rodar_pipeline(str(p), setor="generico")
    ing = meta["ingestao"]
    assert ing["registros_aceitos"] == 2
    assert ing["rejeitados_leitor_total"] == 2
    motivos = {r["linha"]: r["motivo"] for r in ing["rejeitados_leitor"]}
    assert motivos[3].startswith("Menos colunas") and motivos[4].startswith("Mais colunas")
    rec = meta["reconciliacao"]
    assert rec["fecha"] and rec["linhas_lidas"] == 4 and rec["linhas_processadas"] == 2 and rec["linhas_rejeitadas"] == 2
    # nada truncado em silêncio: o valor "9" da linha 4 não pode virar um registro "6;7;8"
    con = _fato(org, pid)
    assert con.execute("SELECT a, __linha FROM fato ORDER BY __registro").fetchall() == [(1, 2), (10, 5)]


def test_aspas_quebra_de_linha_bom_e_linhas_vazias(tmp_path):
    p = tmp_path / "q.csv"
    p.write_bytes("\ufeffNome;Obs;Valor\r\nAna;\"linha1\r\nlinha2\";10\r\n\r\nBia;\"tem ; dentro\";20\r\nCaio;\"aspas \"\"duplas\"\"\";30\r\n".encode("utf-8"))
    org, pid, meta = rodar_pipeline(str(p), setor="generico")
    ing = meta["ingestao"]
    assert ing["colunas"] == ["Nome", "Obs", "Valor"]          # BOM não contamina o 1º nome
    assert ing["rejeitados_leitor_total"] == 0
    assert ing["linha_exata"] is False                         # quebra de linha entre aspas detectada
    con = _fato(org, pid)
    linhas = con.execute('SELECT "Nome", "Obs", "Valor" FROM fato ORDER BY __registro').fetchall()
    assert linhas == [("Ana", "linha1\r\nlinha2", 10), ("Bia", "tem ; dentro", 20), ("Caio", 'aspas "duplas"', 30)]
    # a linha vazia foi removida pelo plano (ação padrão), com registro em rejeitadas
    assert con.execute("SELECT COUNT(*) FROM rejeitadas").fetchone()[0] == 1
    assert meta["reconciliacao"]["fecha"]


def test_completar_colunas_so_com_opcao_explicita(tmp_path):
    p = _escrever(tmp_path, "mal2.csv", "a;b;c\n1;2;3\n4;5\n")
    org, pid, meta = rodar_pipeline(str(p), setor="generico", opcoes={"completar_colunas": True})
    assert meta["ingestao"]["registros_aceitos"] == 2
    con = _fato(org, pid)
    assert con.execute("SELECT c FROM fato WHERE a = '4'").fetchone()[0] is None   # vazio, não inventado


@pytest.mark.parametrize("delim", [",", "\t", "|"])
def test_detecta_delimitador(tmp_path, delim):
    p = _escrever(tmp_path, "d.csv", delim.join(["Nome", "Valor"]) + "\n" + "\n".join(delim.join([f"n{i}", str(i)]) for i in range(30)) + "\n")
    org, pid, meta = rodar_pipeline(str(p), setor="generico")
    assert meta["ingestao"]["delimitador"] == delim
    assert meta["reconciliacao"]["linhas_processadas"] == 30


def test_datas_americanas_detectadas(tmp_path):
    p = _escrever(tmp_path, "us.csv", "Data;Qtd\n" + "\n".join(f"01/{d:02d}/2024;1" for d in range(10, 29)) + "\n")
    org, pid, meta = rodar_pipeline(str(p), setor="generico")
    assert meta["tipos"]["Data"]["formato"] == "mdy"
    con = _fato(org, pid)
    assert str(con.execute('SELECT MAX("Data") FROM fato').fetchone()[0]) == "2024-01-28"


def test_excel_varias_abas_tipos_nativos(tmp_path):
    import datetime
    import xlsxwriter
    p = str(tmp_path / "planilha.xlsx")
    wb = xlsxwriter.Workbook(p)
    ws0 = wb.add_worksheet("Capa"); ws0.write(0, 0, "Relatório")
    ws = wb.add_worksheet("Dados")
    ws.write(0, 0, "Relatório mensal de vendas")
    ws.write_row(2, 0, ["Pedido", "Data", "Cliente", "Valor"])
    fmt = wb.add_format({"num_format": "dd/mm/yyyy"})
    for i in range(50):
        ws.write_string(3 + i, 0, f"{i:05d}")
        ws.write_datetime(3 + i, 1, datetime.datetime(2025, 1, 1) + datetime.timedelta(days=i), fmt)
        ws.write_string(3 + i, 2, ["Ana", "Bia", "Caio"][i % 3])
        ws.write_number(3 + i, 3, 10.5 + i)
    wb.close()
    org, pid, meta = rodar_pipeline(p, setor="vendas")
    ing = meta["ingestao"]
    assert ing["aba"] == "Dados"                      # 'Capa' tem só uma linha
    assert ing["linha_cabecalho"] == 3
    assert ing["registros_lidos"] == 50
    assert meta["tipos"]["Data"]["tipo_final"] == "data"
    assert meta["tipos"]["Valor"]["tipo_final"] in ("decimal", "moeda")
    con = _fato(org, pid)
    r = con.execute('SELECT "Pedido", CAST("Data" AS VARCHAR), "Valor", __linha FROM fato ORDER BY __registro LIMIT 1').fetchone()
    assert r == ("00000", "2025-01-01", 10.5, 4)       # linha 4 do Excel
    assert con.execute('SELECT SUM("Valor") FROM fato').fetchone()[0] == pytest.approx(sum(10.5 + i for i in range(50)))
