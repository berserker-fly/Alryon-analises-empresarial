"""Banco da aplicação (SQLite): organizações, usuários, sessões, projetos e auditoria.

Isolamento multiempresa: todo acesso a projeto passa por `tenant_id`; os arquivos de cada
organização ficam em pastas separadas (DADOS/<tenant>/<projeto>).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import shutil
import sqlite3
import threading
import time
import uuid

DADOS = os.environ.get("ALRYON_DADOS", os.path.join(os.path.dirname(os.path.dirname(__file__)), "dados"))
_lock = threading.Lock()

ESQUEMA = """
CREATE TABLE IF NOT EXISTS organizacoes (id TEXT PRIMARY KEY, nome TEXT NOT NULL, criado REAL NOT NULL);
CREATE TABLE IF NOT EXISTS usuarios (id TEXT PRIMARY KEY, org_id TEXT NOT NULL, email TEXT UNIQUE NOT NULL, nome TEXT NOT NULL,
    senha TEXT NOT NULL, perfil TEXT NOT NULL CHECK (perfil IN ('admin','editor','leitor')), criado REAL NOT NULL);
CREATE TABLE IF NOT EXISTS sessoes (token_hash TEXT PRIMARY KEY, usuario_id TEXT NOT NULL, expira REAL NOT NULL);
CREATE TABLE IF NOT EXISTS projetos (id TEXT PRIMARY KEY, org_id TEXT NOT NULL, nome TEXT NOT NULL, arquivo TEXT NOT NULL,
    status TEXT NOT NULL, linhas INTEGER, criado REAL NOT NULL, atualizado REAL NOT NULL, criado_por TEXT, versao INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS auditoria (id INTEGER PRIMARY KEY AUTOINCREMENT, org_id TEXT, usuario TEXT, acao TEXT NOT NULL,
    detalhe TEXT, projeto_id TEXT, quando REAL NOT NULL);
CREATE INDEX IF NOT EXISTS ix_proj_org ON projetos(org_id);
CREATE INDEX IF NOT EXISTS ix_aud_org ON auditoria(org_id, quando);
"""


def _db():
    os.makedirs(DADOS, exist_ok=True)
    con = sqlite3.connect(os.path.join(DADOS, "aplicacao.db"), timeout=30, check_same_thread=False)
    con.row_factory = sqlite3.Row
    return con


def iniciar():
    with _lock, _db() as con:
        con.executescript(ESQUEMA)


def hash_senha(senha: str, sal: bytes | None = None) -> str:
    sal = sal or os.urandom(16)
    h = hashlib.scrypt(senha.encode(), salt=sal, n=2 ** 14, r=8, p=1, dklen=32)
    return sal.hex() + ":" + h.hex()


def conferir_senha(senha: str, armazenado: str) -> bool:
    sal, h = armazenado.split(":")
    return hmac.compare_digest(hash_senha(senha, bytes.fromhex(sal)).split(":")[1], h)


def criar_organizacao(nome_org: str, nome: str, email: str, senha: str) -> dict:
    if len(senha) < 8:
        raise ValueError("A senha precisa ter pelo menos 8 caracteres.")
    org, uid = uuid.uuid4().hex[:12], uuid.uuid4().hex[:12]
    with _lock, _db() as con:
        if con.execute("SELECT 1 FROM usuarios WHERE email = ?", (email.lower(),)).fetchone():
            raise ValueError("Já existe uma conta com este e-mail.")
        con.execute("INSERT INTO organizacoes VALUES (?,?,?)", (org, nome_org.strip(), time.time()))
        con.execute("INSERT INTO usuarios VALUES (?,?,?,?,?,?,?)", (uid, org, email.lower(), nome.strip(), hash_senha(senha), "admin", time.time()))
    auditar(org, email, "organizacao_criada", nome_org)
    return {"org_id": org, "usuario_id": uid}


def criar_usuario(org: str, nome: str, email: str, senha: str, perfil: str) -> str:
    if perfil not in ("admin", "editor", "leitor"):
        raise ValueError("Perfil inválido.")
    if len(senha) < 8:
        raise ValueError("A senha precisa ter pelo menos 8 caracteres.")
    uid = uuid.uuid4().hex[:12]
    with _lock, _db() as con:
        if con.execute("SELECT 1 FROM usuarios WHERE email = ?", (email.lower(),)).fetchone():
            raise ValueError("Já existe uma conta com este e-mail.")
        con.execute("INSERT INTO usuarios VALUES (?,?,?,?,?,?,?)", (uid, org, email.lower(), nome.strip(), hash_senha(senha), perfil, time.time()))
    return uid


def listar_usuarios(org: str) -> list[dict]:
    with _db() as con:
        return [dict(r) for r in con.execute("SELECT id, email, nome, perfil, criado FROM usuarios WHERE org_id = ? ORDER BY criado", (org,))]


def entrar(email: str, senha: str) -> str | None:
    with _db() as con:
        u = con.execute("SELECT * FROM usuarios WHERE email = ?", (email.lower(),)).fetchone()
    if not u or not conferir_senha(senha, u["senha"]):
        return None
    token = secrets.token_urlsafe(32)
    with _lock, _db() as con:
        con.execute("INSERT INTO sessoes VALUES (?,?,?)", (hashlib.sha256(token.encode()).hexdigest(), u["id"], time.time() + 12 * 3600))
    auditar(u["org_id"], u["email"], "login", None)
    return token


def sair(token: str):
    with _lock, _db() as con:
        con.execute("DELETE FROM sessoes WHERE token_hash = ?", (hashlib.sha256(token.encode()).hexdigest(),))


def usuario_da_sessao(token: str | None) -> dict | None:
    if not token:
        return None
    with _db() as con:
        r = con.execute("""SELECT u.id, u.email, u.nome, u.perfil, u.org_id, o.nome AS org_nome FROM sessoes s
            JOIN usuarios u ON u.id = s.usuario_id JOIN organizacoes o ON o.id = u.org_id
            WHERE s.token_hash = ? AND s.expira > ?""", (hashlib.sha256(token.encode()).hexdigest(), time.time())).fetchone()
    return dict(r) if r else None


def existe_usuario() -> bool:
    with _db() as con:
        return con.execute("SELECT COUNT(*) FROM usuarios").fetchone()[0] > 0


def auditar(org, usuario, acao, detalhe, projeto_id=None):
    with _lock, _db() as con:
        con.execute("INSERT INTO auditoria (org_id, usuario, acao, detalhe, projeto_id, quando) VALUES (?,?,?,?,?,?)",
                    (org, usuario, acao, detalhe if detalhe is None or isinstance(detalhe, str) else json.dumps(detalhe, ensure_ascii=False, default=str),
                     projeto_id, time.time()))


def listar_auditoria(org, limite=500, projeto_id=None):
    with _db() as con:
        if projeto_id:
            rows = con.execute("SELECT * FROM auditoria WHERE org_id = ? AND projeto_id = ? ORDER BY id DESC LIMIT ?", (org, projeto_id, limite))
        else:
            rows = con.execute("SELECT * FROM auditoria WHERE org_id = ? ORDER BY id DESC LIMIT ?", (org, limite))
        return [dict(r) for r in rows]


def pasta_projeto(org: str, pid: str) -> str:
    if not (org.isalnum() and pid.isalnum()):
        raise ValueError("identificador inválido")
    return os.path.join(DADOS, "orgs", org, pid)


def criar_projeto(org, nome, arquivo, usuario) -> str:
    pid = uuid.uuid4().hex[:12]
    os.makedirs(pasta_projeto(org, pid), exist_ok=True)
    with _lock, _db() as con:
        con.execute("INSERT INTO projetos (id, org_id, nome, arquivo, status, criado, atualizado, criado_por) VALUES (?,?,?,?,?,?,?,?)",
                    (pid, org, nome, arquivo, "recebido", time.time(), time.time(), usuario))
    return pid


def atualizar_projeto(pid, **campos):
    if not campos:
        return
    campos["atualizado"] = time.time()
    sets = ", ".join(f"{k} = ?" for k in campos)
    with _lock, _db() as con:
        con.execute(f"UPDATE projetos SET {sets} WHERE id = ?", (*campos.values(), pid))


def obter_projeto(org, pid) -> dict | None:
    with _db() as con:
        r = con.execute("SELECT * FROM projetos WHERE id = ? AND org_id = ?", (pid, org)).fetchone()
    return dict(r) if r else None


def listar_projetos(org) -> list[dict]:
    with _db() as con:
        return [dict(r) for r in con.execute("SELECT * FROM projetos WHERE org_id = ? ORDER BY atualizado DESC", (org,))]


def excluir_projeto(org, pid):
    shutil.rmtree(pasta_projeto(org, pid), ignore_errors=True)
    with _lock, _db() as con:
        con.execute("DELETE FROM projetos WHERE id = ? AND org_id = ?", (pid, org))


def excluir_organizacao(org):
    """LGPD: remove definitivamente arquivos, projetos, usuários e sessões da organização."""
    shutil.rmtree(os.path.join(DADOS, "orgs", org), ignore_errors=True)
    with _lock, _db() as con:
        uids = [r[0] for r in con.execute("SELECT id FROM usuarios WHERE org_id = ?", (org,))]
        for u in uids:
            con.execute("DELETE FROM sessoes WHERE usuario_id = ?", (u,))
        con.execute("DELETE FROM usuarios WHERE org_id = ?", (org,))
        con.execute("DELETE FROM projetos WHERE org_id = ?", (org,))
        con.execute("DELETE FROM auditoria WHERE org_id = ?", (org,))
        con.execute("DELETE FROM organizacoes WHERE id = ?", (org,))
