"""Utilitários: normalização de texto, identificadores SQL e formatação no padrão brasileiro."""
from __future__ import annotations

import math
import re
import unicodedata
from datetime import date, datetime


def norm(texto: str | None) -> str:
    """Minúsculas, sem acentos, espaços simples. Usado só para comparar nomes; nunca altera dados."""
    if texto is None:
        return ""
    s = unicodedata.normalize("NFKD", str(texto))
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"[^a-z0-9]+", " ", s.lower())
    return s.strip()


def tokens(texto: str) -> set[str]:
    return set(norm(texto).split())


def qi(nome: str) -> str:
    """Cita um identificador para SQL (DuckDB) com segurança."""
    return '"' + str(nome).replace('"', '""') + '"'


def ql(valor) -> str:
    """Literal SQL seguro para texto."""
    if valor is None:
        return "NULL"
    return "'" + str(valor).replace("'", "''") + "'"


def dax_col(nome: str, tabela: str = "Fato") -> str:
    return f"'{tabela}'[{str(nome).replace(']', ']]')}]"


def dax_str(valor: str) -> str:
    return '"' + str(valor).replace('"', '""') + '"'


def py_str(valor) -> str:
    return repr(valor)


def fmt_num(v, casas: int = 2) -> str:
    if v is None or (isinstance(v, float) and (math.isnan(v) or math.isinf(v))):
        return "—"
    s = f"{v:,.{casas}f}"
    return s.replace(",", "§").replace(".", ",").replace("§", ".")


def fmt_int(v) -> str:
    if v is None:
        return "—"
    return fmt_num(round(v), 0)


def fmt_brl(v) -> str:
    if v is None:
        return "—"
    s = fmt_num(abs(v), 2)
    return ("-R$ " if v < 0 else "R$ ") + s


def fmt_pct(v, casas: int = 1) -> str:
    """v é fração (0,125 → 12,5%)."""
    if v is None:
        return "—"
    return fmt_num(v * 100, casas) + "%"


def fmt_valor(v, unidade: str) -> str:
    if unidade == "moeda":
        return fmt_brl(v)
    if unidade == "percentual":
        return fmt_pct(v)
    if unidade == "inteiro":
        return fmt_int(v)
    if unidade == "dias":
        return fmt_num(v, 1) + " dias"
    if unidade == "horas":
        return fmt_num(v, 1) + " h"
    return fmt_num(v, 2)


def fmt_data(d) -> str:
    if d is None:
        return "—"
    if isinstance(d, datetime):
        return d.strftime("%d/%m/%Y")
    if isinstance(d, date):
        return d.strftime("%d/%m/%Y")
    return str(d)


MESES = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto",
         "setembro", "outubro", "novembro", "dezembro"]
MESES_ABREV = ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"]


def fmt_mes(d) -> str:
    if d is None:
        return "—"
    return f"{MESES_ABREV[d.month - 1]}/{d.year}"


def jsonable(v):
    """Converte valores do DuckDB/numpy para JSON."""
    if v is None:
        return None
    if isinstance(v, float):
        if math.isnan(v) or math.isinf(v):
            return None
        return v
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    if hasattr(v, "item"):
        return jsonable(v.item())
    if isinstance(v, (int, str, bool)):
        return v
    try:
        from decimal import Decimal
        if isinstance(v, Decimal):
            return float(v)
    except Exception:  # pragma: no cover
        pass
    return str(v)


def mascarar(valor: str | None, padrao: str) -> str | None:
    """Mascara dado pessoal (LGPD) para exibição."""
    if valor is None:
        return None
    s = str(valor)
    if padrao == "email" and "@" in s:
        u, d = s.split("@", 1)
        return (u[:1] + "***@" + d) if u else "***@" + d
    dig = re.sub(r"\D", "", s)
    if padrao in ("cpf", "cnpj", "telefone") and len(dig) >= 4:
        return "***" + dig[-2:]
    return "***"
