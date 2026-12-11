"""Gera bases sintéticas (determinísticas) para testes, demonstração e teste de carga.

Os dados são FICTÍCIOS e servem só para testar o sistema; não representam nenhuma empresa real.

  python tools/gerar_dados.py vendas 1000000 /tmp/vendas_1M.csv
  python tools/gerar_dados.py churn 50000 exemplos/churn.csv
  python tools/gerar_dados.py suporte 20000 exemplos/suporte.csv
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile

import duckdb


def _escrever(sql: str, destino: str, preambulo: list[str] | None = None, rodape: list[str] | None = None,
              encoding: str = "utf-8", delim: str = ";"):
    con = duckdb.connect()
    con.execute("SELECT setseed(0.42)")
    fd, tmp = tempfile.mkstemp(suffix=".csv")
    os.close(fd)
    con.execute(f"COPY ({sql}) TO '{tmp}' (FORMAT csv, DELIMITER '{delim}', HEADER true, QUOTE '\"')")
    os.makedirs(os.path.dirname(os.path.abspath(destino)), exist_ok=True)
    if encoding == "utf-8" and not preambulo and not rodape:
        shutil.move(tmp, destino)
        return
    with open(destino, "w", encoding=encoding, newline="") as fo:
        for l in preambulo or []:
            fo.write(l + "\r\n")
        with open(tmp, encoding="utf-8") as fi:
            shutil.copyfileobj(fi, fo, 16 << 20)
        for l in rodape or []:
            fo.write(l + "\r\n")
    os.remove(tmp)


def _br(expr: str, casas: int = 2) -> str:
    """Número no formato brasileiro: 1.234,56"""
    return f"replace(replace(replace(format('{{:,.{casas}f}}', {expr}), ',', '#'), '.', ','), '#', '.')"


def vendas(n: int, destino: str, sujo: bool = False, meses: int = 30):
    """Vendas com R$ no formato BR, datas dd/mm/aaaa, código com zero à esquerda e vendedor/região/produto."""
    sql = f"""
    WITH b AS (
      SELECT i,
        DATE '2024-01-01' + CAST(floor(random() * {meses * 30.4}) AS INT) AS dt,
        (['Norte','Nordeste','Sul','Sudeste','Centro-Oeste'])[1 + CAST(floor(random()*5) AS INT)] AS regiao,
        (['Ana Souza','Bruno Lima','Carla Dias','Diego Melo','Elisa Rocha','Fábio Nunes','Gabriela Reis','Hugo Teles'])[1 + CAST(floor(random()*8) AS INT)] AS vendedor,
        (['Plano Fibra 300','Plano Fibra 600','Plano Fibra 1G','Roteador Wi-Fi 6','Instalação','TV Básica'])[1 + CAST(floor(pow(random(), 1.6)*6) AS INT)] AS produto,
        1 + CAST(floor(random()*4) AS INT) AS qtd,
        random() AS r
      FROM range(1, {n} + 1) t(i))
    SELECT lpad(CAST(i AS VARCHAR), 8, '0') AS "Código Pedido",
           strftime(dt, '%d/%m/%Y') AS "Data da Venda",
           regiao AS "Região", vendedor AS "Vendedor", produto AS "Produto",
           CAST(qtd AS VARCHAR) AS "Quantidade",
           'R$ ' || {_br("qtd * (CASE produto WHEN 'Plano Fibra 300' THEN 99.9 WHEN 'Plano Fibra 600' THEN 129.9 WHEN 'Plano Fibra 1G' THEN 199.9 WHEN 'Roteador Wi-Fi 6' THEN 349.0 WHEN 'Instalação' THEN 150 ELSE 59.9 END) * (0.9 + r*0.2) * (1 + 0.15*sin(month(dt)/12.0*6.283)) * (CASE WHEN regiao='Sudeste' AND dt >= DATE '2026-03-01' THEN 0.7 ELSE 1 END)")} AS "Valor Total",
           {_br("qtd * 40 * (0.8 + r*0.3)")} AS "Custo",
           CASE WHEN r < 0.06 THEN 'Cancelada' ELSE 'Concluída' END AS "Status"
    FROM b ORDER BY i"""
    pre = ["Relatório de Vendas — Base sintética de teste", "Gerado automaticamente", ""] if sujo else None
    rod = ["TOTAL GERAL;;;;;;;;"] if sujo else None
    _escrever(sql, destino, pre, rod, encoding="cp1252" if sujo else "utf-8")


def churn(n: int, destino: str):
    sql = f"""
    WITH b AS (
      SELECT i, random() r1, random() r2, random() r3,
        DATE '2023-06-01' + CAST(floor(random() * 900) AS INT) AS adesao,
        (['Fibra 300','Fibra 600','Fibra 1G'])[1 + CAST(floor(random()*3) AS INT)] AS plano,
        (['Campinas','Sorocaba','Jundiaí','Piracicaba','Limeira','Americana'])[1 + CAST(floor(random()*6) AS INT)] AS cidade,
        (['Loja','Site','Televendas','Parceiro'])[1 + CAST(floor(random()*4) AS INT)] AS canal
      FROM range(1, {n} + 1) t(i))
    SELECT 'CT' || lpad(CAST(i AS VARCHAR), 7, '0') AS "Contrato",
      lpad(CAST(CAST(floor(r3*999999999) AS BIGINT) AS VARCHAR), 9, '0')[1:3] || '.' || lpad(CAST(CAST(floor(r3*999999999) AS BIGINT) AS VARCHAR), 9, '0')[4:6] || '.' || lpad(CAST(CAST(floor(r3*999999999) AS BIGINT) AS VARCHAR), 9, '0')[7:9] || '-' || lpad(CAST(i % 100 AS VARCHAR), 2, '0') AS "CPF",
      strftime(adesao, '%d/%m/%Y') AS "Data Adesão", plano AS "Plano", cidade AS "Cidade", canal AS "Canal",
      {_br("CASE plano WHEN 'Fibra 300' THEN 99.9 WHEN 'Fibra 600' THEN 129.9 ELSE 199.9 END")} AS "Mensalidade",
      CAST(CAST(floor(r2 * 6) AS INT) AS VARCHAR) AS "Chamados Suporte",
      CASE WHEN r1 < 0.08 + 0.10 * (canal = 'Parceiro')::INT + 0.04 * floor(r2*6) / 5 + 0.05 * (cidade = 'Limeira')::INT THEN 'Cancelado' ELSE 'Ativo' END AS "Status",
      CASE WHEN r1 < 0.08 + 0.10 * (canal = 'Parceiro')::INT + 0.04 * floor(r2*6) / 5 + 0.05 * (cidade = 'Limeira')::INT
           THEN (['Preço','Instabilidade','Mudança de endereço','Concorrência'])[1 + CAST(floor(r3*4) AS INT)] END AS "Motivo Cancelamento"
    FROM b ORDER BY i"""
    _escrever(sql, destino)


def suporte(n: int, destino: str):
    sql = f"""
    WITH b AS (
      SELECT i, random() r1, random() r2,
        TIMESTAMP '2024-01-01 08:00:00' + INTERVAL (CAST(floor(random() * 700 * 24) AS INT)) HOUR AS ab,
        (['Sem conexão','Lentidão','Financeiro','Troca de plano','Equipamento'])[1 + CAST(floor(random()*5) AS INT)] AS assunto,
        (['N1 - Carlos','N1 - Paula','N2 - Rafael','N2 - Júlia'])[1 + CAST(floor(random()*4) AS INT)] AS atendente
      FROM range(1, {n} + 1) t(i))
    SELECT 'CH-' || CAST(100000 + i AS VARCHAR) AS "Protocolo", strftime(ab, '%d/%m/%Y %H:%M') AS "Data Abertura",
      CASE WHEN r1 < 0.07 THEN NULL ELSE strftime(ab + INTERVAL (CAST(1 + floor(r2 * 72) AS INT)) HOUR, '%d/%m/%Y %H:%M') END AS "Data Fechamento",
      assunto AS "Assunto", atendente AS "Atendente",
      CASE WHEN r1 < 0.07 THEN 'Em atendimento' ELSE 'Resolvido' END AS "Status",
      CASE WHEN r2 < 0.66 THEN 'Sim' ELSE 'Não' END AS "SLA Cumprido",
      CAST(CAST(1 + floor(random()*5) AS INT) AS VARCHAR) AS "CSAT"
    FROM b ORDER BY i"""
    _escrever(sql, destino)


if __name__ == "__main__":
    tipo, n, destino = sys.argv[1], int(sys.argv[2]), sys.argv[3]
    sujo = "--sujo" in sys.argv
    {"vendas": lambda: vendas(n, destino, sujo), "churn": lambda: churn(n, destino), "suporte": lambda: suporte(n, destino)}[tipo]()
    print("ok", destino)
