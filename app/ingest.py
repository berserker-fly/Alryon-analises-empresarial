"""Etapa 1 — Ingestão.

Lê CSV/TSV/TXT/XLSX/XLS em streaming e grava `bruto.parquet` com TODAS as colunas como texto,
exatamente como vieram da origem (zeros à esquerda, vírgula decimal e datas preservados).
Nenhuma conversão de tipo acontece aqui: isso só ocorre depois da aprovação do plano.

Colunas técnicas adicionadas (prefixo __, nunca exibidas como dado de negócio):
  __registro : nº sequencial do registro de dados (1 = primeiro registro após o cabeçalho)
  __linha    : nº da linha na origem (linha do arquivo CSV ou linha do Excel)
"""
from __future__ import annotations

import csv
import io
import os
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import date, datetime, time as dtime, timedelta

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

from .util import norm, qi, ql

DELIMITADORES = [";", ",", "\t", "|"]
CHUNK_EXCEL = 100_000


class ErroIngestao(Exception):
    pass


@dataclass
class ResultadoIngestao:
    formato: str
    encoding: str | None = None
    delimitador: str | None = None
    aba: str | None = None
    abas: list[dict] = field(default_factory=list)
    linha_cabecalho: int = 1              # linha (1-based) do cabeçalho na origem
    linhas_antes_cabecalho: list[str] = field(default_factory=list)
    colunas: list[str] = field(default_factory=list)
    colunas_origem: list[dict] = field(default_factory=list)  # nome original x nome usado
    registros_lidos: int = 0              # aceitos + rejeitados pelo leitor
    registros_aceitos: int = 0
    rejeitados_leitor: list[dict] = field(default_factory=list)
    linhas_fisicas_dados: int | None = None
    linha_exata: bool = True
    tipos_nativos_excel: bool = False
    segundos: float = 0.0
    avisos: list[str] = field(default_factory=list)

    def to_dict(self):
        d = dict(self.__dict__)
        d["rejeitados_leitor_total"] = len(self.rejeitados_leitor)
        d["rejeitados_leitor"] = self.rejeitados_leitor[:500]
        return d


# ───────────────────────────── detecção ─────────────────────────────

def detectar_encoding(caminho: str) -> str:
    with open(caminho, "rb") as f:
        amostra = f.read(2_000_000)
    if amostra.startswith(b"\xef\xbb\xbf"):
        return "utf-8-sig"
    if amostra.startswith(b"\xff\xfe") or amostra.startswith(b"\xfe\xff"):
        return "utf-16"
    try:
        amostra.decode("utf-8")
        return "utf-8"
    except UnicodeDecodeError as e:
        # amostra pode ter cortado um caractere multibyte no fim
        if e.start >= len(amostra) - 4:
            return "utf-8"
    try:
        amostra.decode("cp1252")
        return "cp1252"
    except UnicodeDecodeError:
        return "latin-1"


def detectar_delimitador(linhas: list[str]) -> str:
    linhas = [l for l in linhas if l.strip()][:50]
    if not linhas:
        raise ErroIngestao("O arquivo está vazio.")
    melhor, melhor_score = ",", -1.0
    for d in DELIMITADORES:
        contagens = []
        for l in linhas:
            try:
                contagens.append(len(next(csv.reader([l], delimiter=d))) - 1)
            except Exception:
                contagens.append(0)
        if max(contagens) == 0:
            continue
        moda = max(set(contagens), key=contagens.count)
        consist = contagens.count(moda) / len(contagens)
        score = consist * (1 + min(moda, 50) / 50) if moda > 0 else 0
        if score > melhor_score:
            melhor, melhor_score = d, score
    return melhor


def _e_numero(s: str) -> bool:
    return bool(re.fullmatch(r"[-+R$\s]*[\d.,]+%?", s.strip()))


def detectar_cabecalho(registros: list[list[str | None]]) -> int:
    """Índice (0-based) do registro que é o cabeçalho real.

    Critério: primeira linha com pelo menos 60% da largura preenchida, ≥70% de células textuais
    (não numéricas), valores distintos e seguida de uma linha também preenchida.
    """
    if not registros:
        return 0
    largura = max(len([c for c in r if c not in (None, "")]) for r in registros[:60])
    if largura == 0:
        return 0
    for i, r in enumerate(registros[:30]):
        cel = [str(c).strip() for c in r if c not in (None, "") and str(c).strip()]
        if len(cel) < max(1, 0.6 * largura):
            continue
        texto = [c for c in cel if not _e_numero(c)]
        if len(texto) / len(cel) < 0.7:
            continue
        if len(set(norm(c) for c in cel)) < len(cel) * 0.9:
            continue
        prox = registros[i + 1] if i + 1 < len(registros) else None
        if prox is not None and len([c for c in prox if c not in (None, "")]) < 0.3 * largura:
            # linha seguinte quase vazia: pode ser título; continua procurando
            if i + 2 < len(registros):
                continue
        return i
    return 0


def nomes_colunas(cabecalho: list) -> tuple[list[str], list[dict]]:
    usados: dict[str, int] = {}
    nomes, mapa = [], []
    for i, c in enumerate(cabecalho):
        original = "" if c is None else str(c).strip()
        nome = original
        obs = None
        if not nome:
            nome = f"Coluna {i + 1}"
            obs = f"Sem cabeçalho na origem (coluna {i + 1}); nome técnico atribuído."
        if nome.startswith("__"):
            nome = nome.lstrip("_") or f"Coluna {i + 1}"
            obs = "Nome iniciado por __ (reservado); prefixo removido."
        chave = nome.lower()
        if chave in usados:
            usados[chave] += 1
            nome = f"{nome} ({usados[chave]})"
            obs = f"Cabeçalho repetido na origem; renomeado para '{nome}'."
        else:
            usados[chave] = 1
        nomes.append(nome)
        mapa.append({"posicao": i + 1, "origem": original, "nome": nome, "obs": obs})
    return nomes, mapa


# ───────────────────────────── CSV ─────────────────────────────

def _transcodificar(caminho: str, encoding: str, destino: str) -> None:
    with open(caminho, "r", encoding=encoding, newline="") as fi, \
            open(destino, "w", encoding="utf-8", newline="") as fo:
        while True:
            bloco = fi.read(16 * 1024 * 1024)
            if not bloco:
                break
            fo.write(bloco)


def _contar_linhas_fisicas(caminho: str) -> int:
    """Conta linhas físicas (\\n), incluindo a última sem quebra de linha. Verificação independente."""
    n = 0
    ultimo = b"\n"
    with open(caminho, "rb") as f:
        while True:
            bloco = f.read(16 << 20)
            if not bloco:
                break
            n += bloco.count(b"\n")
            ultimo = bloco[-1:]
    if ultimo != b"\n":
        n += 1
    return n


def ingerir_csv(caminho: str, pasta: str, progresso=None, linha_cabecalho: int | None = None,
                delimitador: str | None = None, completar_colunas: bool = False) -> ResultadoIngestao:
    """Leitura estrita: cada registro precisa ter exatamente o nº de colunas do cabeçalho.

    Registros com colunas a mais, a menos ou aspas malformadas NÃO são truncados nem completados
    em silêncio: vão para `rejeitados_leitor.parquet` com nº do registro, motivo e conteúdo original.
    Com `completar_colunas=True` (opção explícita do usuário), registros com colunas faltando são
    aceitos com as colunas ausentes vazias (nunca preenchidas com valor inventado).
    """
    import numpy as np
    import pyarrow.csv as pacsv

    t0 = time.time()
    enc = detectar_encoding(caminho)
    fonte = caminho
    res = ResultadoIngestao(formato="csv", encoding=enc)
    if enc not in ("utf-8", "utf-8-sig"):
        fonte = os.path.join(pasta, "_origem_utf8.csv")
        _transcodificar(caminho, enc, fonte)
        res.avisos.append(f"Arquivo em {enc}; convertido para UTF-8 sem perda antes da leitura.")
        enc_leitura = "utf-8"
    else:
        enc_leitura = enc

    with open(fonte, "r", encoding=enc_leitura, newline="", errors="strict") as f:
        primeiras = []
        for _ in range(200):
            l = f.readline()
            if not l:
                break
            primeiras.append(l)
    delim = delimitador or detectar_delimitador(primeiras)
    res.delimitador = delim
    registros = list(csv.reader(io.StringIO("".join(primeiras)), delimiter=delim))
    if not registros:
        raise ErroIngestao("O arquivo está vazio.")
    if linha_cabecalho is not None:
        idx = max(0, linha_cabecalho - 1)
    else:
        idx = detectar_cabecalho(registros)
    res.linha_cabecalho = idx + 1
    res.linhas_antes_cabecalho = [l.rstrip("\r\n") for l in primeiras[:idx]]
    nomes, mapa = nomes_colunas(registros[idx])
    res.colunas, res.colunas_origem = nomes, mapa
    ncol = len(nomes)

    invalidos: list[tuple[int, int, str]] = []   # (nº do registro na origem, nº de colunas, texto)

    def ao_invalido(r):
        invalidos.append((int(r.number) if r.number is not None else -1, int(r.actual_columns), r.text))
        return "skip"

    tamanho = max(os.path.getsize(fonte), 1)
    fh = open(fonte, "rb")
    leitor = pacsv.open_csv(
        fh,
        read_options=pacsv.ReadOptions(skip_rows=idx + 1, column_names=nomes, use_threads=False,
                                       block_size=8 << 20, encoding="utf8"),
        parse_options=pacsv.ParseOptions(delimiter=delim, quote_char='"', double_quote=True,
                                         newlines_in_values=True, ignore_empty_lines=False,
                                         invalid_row_handler=ao_invalido),
        convert_options=pacsv.ConvertOptions(column_types={n: pa.string() for n in nomes},
                                             strings_can_be_null=True, null_values=[""],
                                             quoted_strings_can_be_null=True),
    )
    destino = os.path.join(pasta, "bruto.parquet")
    esquema = pa.schema([("__registro", pa.int64()), ("__linha", pa.int64())] + [(n, pa.string()) for n in nomes])
    escritor = pq.ParquetWriter(destino, esquema, compression="zstd")
    proximo = idx + 2            # nº (1-based) do próximo registro da origem
    usados = 0                   # inválidos já posicionados
    aceitos = 0
    completados: list[tuple[int, list]] = []
    try:
        for lote in leitor:
            n = lote.num_rows
            if n == 0:
                continue
            pend = [r[0] for r in invalidos[usados:]]
            # números de registro dos válidos deste lote: sequência a partir de `proximo` pulando inválidos
            cand = np.arange(proximo, proximo + n + len(pend), dtype=np.int64)
            if pend:
                cand = cand[~np.isin(cand, np.asarray(pend, dtype=np.int64))]
            nums = cand[:n]
            usados += sum(1 for x in pend if x <= nums[-1])
            proximo = int(nums[-1]) + 1
            reg = np.arange(aceitos + 1, aceitos + n + 1, dtype=np.int64)
            aceitos += n
            tab = pa.Table.from_batches([lote]).select(nomes)
            tab = tab.add_column(0, "__linha", pa.array(nums))
            tab = tab.add_column(0, "__registro", pa.array(reg))
            escritor.write_table(tab.cast(esquema))
            if progresso:
                progresso(0.8 * min(fh.tell() / tamanho, 1.0))
    finally:
        fh.close()
    # registros com colunas faltando: completar somente se o usuário pediu explicitamente
    rejeitados = []
    for num, nc, texto in invalidos:
        if nc < ncol and completar_colunas and num > 0:
            campos = next(csv.reader([texto], delimiter=delim)) if texto else []
            completados.append((num, (campos + [None] * ncol)[:ncol]))
            continue
        if nc > ncol:
            motivo = f"Mais colunas que o cabeçalho — esperadas {ncol}, encontradas {nc}"
        elif nc < ncol:
            motivo = f"Menos colunas que o cabeçalho — esperadas {ncol}, encontradas {nc}"
        else:
            motivo = "Aspas malformadas"
        if '"' in (texto or "") and nc != ncol:
            motivo += " (verifique aspas no conteúdo)"
        rejeitados.append({"linha": num, "motivo": motivo, "conteudo": texto})
    if completados:
        linhas = [c[0] for c in completados]
        cols = {"__registro": pa.array([0] * len(linhas), pa.int64()), "__linha": pa.array(linhas, pa.int64())}
        for i, n_ in enumerate(nomes):
            cols[n_] = pa.array([(c[1][i] if c[1][i] != "" else None) for c in completados], pa.string())
        escritor.write_table(pa.table(cols, schema=esquema))
    escritor.close()
    if completados:
        # reordena pela ordem da origem e renumera __registro
        con = duckdb.connect()
        tmp = os.path.join(pasta, "_bruto_ord.parquet")
        sel = ", ".join(qi(n) for n in nomes)
        con.execute(f"""COPY (SELECT CAST(ROW_NUMBER() OVER (ORDER BY __linha) AS BIGINT) AS __registro, __linha, {sel}
                        FROM read_parquet({ql(destino)}) ORDER BY __linha)
                        TO {ql(tmp)} (FORMAT parquet, COMPRESSION zstd)""")
        con.close()
        os.replace(tmp, destino)
        aceitos += len(completados)
        res.avisos.append(f"{len(completados)} registro(s) com colunas faltando foram aceitos com as colunas "
                          "ausentes vazias, por opção explícita do usuário.")
    if rejeitados:
        pq.write_table(pa.table({
            "linha": pa.array([r["linha"] for r in rejeitados], pa.int64()),
            "motivo": pa.array([r["motivo"] for r in rejeitados], pa.string()),
            "conteudo": pa.array([r["conteudo"] for r in rejeitados], pa.string()),
        }), os.path.join(pasta, "rejeitados_leitor.parquet"))
    res.rejeitados_leitor = [dict(r, conteudo=(r["conteudo"] or "")[:300]) for r in rejeitados]
    res.registros_aceitos = aceitos
    res.registros_lidos = aceitos + len(rejeitados)
    # verificação independente: linhas físicas após o cabeçalho = registros (se não há quebra de linha entre aspas)
    total_fis = _contar_linhas_fisicas(fonte)
    preambulo = sum(l.count("\n") for l in primeiras[: idx + 1])
    res.linhas_fisicas_dados = total_fis - preambulo
    res.linha_exata = res.linhas_fisicas_dados == res.registros_lidos
    if not res.linha_exata:
        res.avisos.append(
            f"Linhas físicas de dados ({res.linhas_fisicas_dados}) diferem dos registros lidos "
            f"({res.registros_lidos}); há campo com quebra de linha entre aspas. "
            "O nº exibido em 'linha' é o nº do registro na origem.")
    if rejeitados and not completar_colunas:
        res.avisos.append(
            f"{len(rejeitados)} registro(s) rejeitado(s) pelo leitor por estrutura inválida "
            "(ver motivo). Você pode reprocessar aceitando linhas com colunas faltando.")
    if fonte != caminho:
        os.remove(fonte)
    res.segundos = round(time.time() - t0, 2)
    if progresso:
        progresso(1.0)
    return res


def _motivo_pt(tipo: str, msg: str) -> str:
    mapa = {
        "TOO MANY COLUMNS": "Mais colunas que o cabeçalho",
        "MISSING COLUMNS": "Menos colunas que o cabeçalho",
        "UNQUOTED VALUE": "Aspas malformadas",
        "LINE SIZE OVER MAXIMUM": "Linha excede o tamanho máximo",
        "INVALID UNICODE": "Caractere inválido (encoding)",
        "CAST": "Falha de conversão",
    }
    return f"{mapa.get(tipo, tipo)} — {msg}"


def _executar_com_progresso(con, sql, progresso, ini, fim):
    if not progresso:
        con.execute(sql)
        return
    erro = []

    def rodar():
        try:
            con.execute(sql)
        except Exception as e:  # pragma: no cover - repassado abaixo
            erro.append(e)

    th = threading.Thread(target=rodar)
    th.start()
    while th.is_alive():
        th.join(0.3)
        try:
            p = con.query_progress()
            if p and p > 0:
                progresso(ini + (fim - ini) * min(p, 100) / 100)
        except Exception:
            pass
    if erro:
        raise erro[0]


# ───────────────────────────── Excel ─────────────────────────────

def _celula_texto(v):
    if v is None:
        return None
    if isinstance(v, bool):
        return "VERDADEIRO" if v else "FALSO"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        if v != v:
            return None
        if v.is_integer() and abs(v) < 1e15:
            return str(int(v))
        return repr(v)
    if isinstance(v, datetime):
        if v.hour == 0 and v.minute == 0 and v.second == 0 and v.microsecond == 0:
            return v.strftime("%Y-%m-%d")
        return v.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(v, date):
        return v.strftime("%Y-%m-%d")
    if isinstance(v, dtime):
        return v.strftime("%H:%M:%S")
    if isinstance(v, timedelta):
        return str(v.total_seconds() / 3600)
    s = str(v)
    return s if s != "" else None


def listar_abas(caminho: str) -> list[dict]:
    if caminho.lower().endswith(".xls"):
        import xlrd
        wb = xlrd.open_workbook(caminho, on_demand=True)
        return [{"nome": n, "linhas": wb.sheet_by_name(n).nrows} for n in wb.sheet_names()]
    from python_calamine import CalamineWorkbook
    wb = CalamineWorkbook.from_path(caminho)
    out = []
    for n in wb.sheet_names:
        try:
            s = wb.get_sheet_by_name(n)
            out.append({"nome": n, "linhas": s.height})
        except Exception:
            out.append({"nome": n, "linhas": None})
    return out


def _iter_excel(caminho: str, aba: str):
    """Itera (nº da linha no Excel, lista de células) da aba."""
    if caminho.lower().endswith(".xls"):
        import xlrd
        wb = xlrd.open_workbook(caminho)
        sh = wb.sheet_by_name(aba)
        for r in range(sh.nrows):
            linha = []
            for c in range(sh.ncols):
                cel = sh.cell(r, c)
                v = cel.value
                if cel.ctype == xlrd.XL_CELL_DATE:
                    v = xlrd.xldate.xldate_as_datetime(v, wb.datemode)
                elif cel.ctype == xlrd.XL_CELL_BOOLEAN:
                    v = bool(v)
                elif cel.ctype == xlrd.XL_CELL_EMPTY:
                    v = None
                linha.append(v)
            yield r + 1, linha
        return
    from python_calamine import CalamineWorkbook
    wb = CalamineWorkbook.from_path(caminho)
    sh = wb.get_sheet_by_name(aba)
    inicio = (sh.start or (0, 0))[0]
    for i, linha in enumerate(sh.iter_rows()):
        yield inicio + i + 1, linha


def ingerir_excel(caminho: str, pasta: str, aba: str | None = None, progresso=None,
                  linha_cabecalho: int | None = None) -> ResultadoIngestao:
    t0 = time.time()
    res = ResultadoIngestao(formato="xls" if caminho.lower().endswith(".xls") else "xlsx")
    res.abas = listar_abas(caminho)
    if not res.abas:
        raise ErroIngestao("A planilha não tem abas.")
    if aba is None:
        com_dados = [a for a in res.abas if (a["linhas"] or 0) >= 2]
        aba = (com_dados or res.abas)[0]["nome"]
        if len(res.abas) > 1:
            res.avisos.append(
                f"A planilha tem {len(res.abas)} abas; foi lida a aba '{aba}'. Troque a aba no topo se necessário.")
    res.aba = aba
    res.tipos_nativos_excel = True
    total_est = next((a["linhas"] for a in res.abas if a["nome"] == aba), None) or 1

    it = _iter_excel(caminho, aba)
    previa: list[tuple[int, list]] = []
    for item in it:
        previa.append((item[0], [_celula_texto(v) for v in item[1]]))
        if len(previa) >= 60:
            break
    if not previa:
        raise ErroIngestao(f"A aba '{aba}' está vazia.")
    regs = [p[1] for p in previa]
    idx = (linha_cabecalho - previa[0][0]) if linha_cabecalho else detectar_cabecalho(regs)
    idx = max(0, min(idx, len(previa) - 1))
    res.linha_cabecalho = previa[idx][0]
    res.linhas_antes_cabecalho = [" | ".join(c or "" for c in r) for r in regs[:idx]]
    cab = regs[idx]
    # remove colunas totalmente sem cabeçalho no fim
    while cab and (cab[-1] in (None, "")):
        cab = cab[:-1]
    nomes, mapa = nomes_colunas(cab)
    res.colunas, res.colunas_origem = nomes, mapa
    ncol = len(nomes)
    esquema = pa.schema([("__registro", pa.int64()), ("__linha", pa.int64())] +
                        [(n, pa.string()) for n in nomes])
    destino = os.path.join(pasta, "bruto.parquet")
    writer = pq.ParquetWriter(destino, esquema, compression="zstd")
    buf_lin: list[int] = []
    buf_cols: list[list] = [[] for _ in range(ncol)]
    reg = 0
    excedentes = 0

    def descarregar():
        nonlocal buf_lin, buf_cols
        if not buf_lin:
            return
        arrays = [pa.array(list(range(reg - len(buf_lin) + 1, reg + 1)), pa.int64()),
                  pa.array(buf_lin, pa.int64())] + [pa.array(c, pa.string()) for c in buf_cols]
        writer.write_table(pa.Table.from_arrays(arrays, schema=esquema))
        buf_lin = []
        buf_cols = [[] for _ in range(ncol)]

    def tratar(nlinha, valores):
        nonlocal reg, excedentes
        if all(v in (None, "") for v in valores):
            # linhas totalmente vazias no Excel são mantidas como registro vazio
            # para que a proposta de remoção seja explícita e auditável
            pass
        extra = [v for v in valores[ncol:] if v not in (None, "")]
        if extra:
            excedentes += 1
        reg += 1
        buf_lin.append(nlinha)
        for j in range(ncol):
            buf_cols[j].append(valores[j] if j < len(valores) else None)
        if len(buf_lin) >= CHUNK_EXCEL:
            descarregar()
            if progresso:
                progresso(min(0.95, reg / total_est))

    for nlinha, vals in previa[idx + 1:]:
        tratar(nlinha, vals)
    for nlinha, vals in it:
        tratar(nlinha, [_celula_texto(v) for v in vals])
    descarregar()
    writer.close()
    # linhas vazias finais (comuns no Excel) são contadas como lidas e tratadas no plano
    res.registros_aceitos = reg
    res.registros_lidos = reg
    res.linhas_fisicas_dados = reg
    if excedentes:
        res.avisos.append(
            f"{excedentes} linha(s) têm valores em colunas sem cabeçalho, à direita da tabela; "
            "esses valores não foram importados. Verifique a planilha.")
    res.segundos = round(time.time() - t0, 2)
    if progresso:
        progresso(1.0)
    return res


def ingerir(caminho: str, pasta: str, progresso=None, **opcoes) -> ResultadoIngestao:
    ext = os.path.splitext(caminho)[1].lower()
    if ext in (".xlsx", ".xlsm", ".xls"):
        return ingerir_excel(caminho, pasta, aba=opcoes.get("aba"), progresso=progresso,
                             linha_cabecalho=opcoes.get("linha_cabecalho"))
    if ext in (".csv", ".tsv", ".txt"):
        delim = opcoes.get("delimitador") or ("\t" if ext == ".tsv" else None)
        return ingerir_csv(caminho, pasta, progresso=progresso,
                           linha_cabecalho=opcoes.get("linha_cabecalho"), delimitador=delim,
                           completar_colunas=bool(opcoes.get("completar_colunas")))
    raise ErroIngestao(f"Formato '{ext}' não suportado. Use CSV, TSV, TXT, XLSX ou XLS.")
