"""API: autenticação, isolamento entre organizações (multi-tenant), perfis, SQL somente leitura."""
import time

import pytest
from fastapi.testclient import TestClient

from app.main import app


def cliente(empresa, email):
    c = TestClient(app)
    r = c.post("/api/auth/registrar", json={"empresa": empresa, "nome": "Teste", "email": email, "senha": "senha-forte-123"})
    assert r.status_code == 200, r.text
    return c


def esperar(c, jid):
    for _ in range(600):
        j = c.get(f"/api/jobs/{jid}").json()
        if j["status"] in ("concluido", "erro"):
            assert j["status"] == "concluido", j
            return j
        time.sleep(0.1)
    raise AssertionError("tarefa não terminou")


@pytest.fixture(scope="module")
def ambiente(bases):
    a = cliente("Empresa A", "a@empresa-a.test")
    b = cliente("Empresa B", "b@empresa-b.test")
    with open(bases["churn"], "rb") as f:
        r = a.post("/api/projetos", files={"arquivo": ("churn.csv", f, "text/csv")})
    assert r.status_code == 200, r.text
    pid = r.json()["projeto"]
    esperar(a, r.json()["job"])
    meta = a.get(f"/api/projetos/{pid}").json()["meta"]
    acoes = [x["id"] for x in meta["plano"]["acoes"] if x["padrao"]]
    r = a.post(f"/api/projetos/{pid}/aprovar", json={"acoes": acoes, "setor": meta["setor_sugerido"]["setor"]})
    esperar(a, r.json()["job"])
    return a, b, pid


def test_sem_sessao_nao_acessa(ambiente):
    _, _, pid = ambiente
    c = TestClient(app)
    assert c.get("/api/projetos").status_code == 401
    assert c.post(f"/api/projetos/{pid}/painel", json={}).status_code == 401


def test_outra_organizacao_nao_ve_o_projeto(ambiente):
    a, b, pid = ambiente
    assert pid in [p["id"] for p in a.get("/api/projetos").json()]
    assert pid not in [p["id"] for p in b.get("/api/projetos").json()]
    for metodo, url in [("get", f"/api/projetos/{pid}"), ("post", f"/api/projetos/{pid}/painel"),
                        ("post", f"/api/projetos/{pid}/linhas"), ("post", f"/api/projetos/{pid}/exportar/csv"),
                        ("post", f"/api/projetos/{pid}/chat")]:
        kw = {"json": {"pergunta": "total"} if url.endswith("chat") else {}} if metodo == "post" else {}
        assert getattr(b, metodo)(url, **kw).status_code == 404, url
    assert b.delete(f"/api/projetos/{pid}").status_code == 404


def test_identificador_malicioso_rejeitado(ambiente):
    a, _, _ = ambiente
    assert a.get("/api/projetos/..%2F..%2Fetc").status_code == 404
    assert a.get("/api/projetos/abc").status_code == 404


def test_perfil_leitor(ambiente):
    a, _, pid = ambiente
    assert a.post("/api/usuarios", json={"nome": "L", "email": "leitor@empresa-a.test", "senha": "senha-forte-123", "perfil": "leitor"}).status_code == 200
    l = TestClient(app)
    assert l.post("/api/auth/entrar", json={"email": "leitor@empresa-a.test", "senha": "senha-forte-123"}).status_code == 200
    assert l.post(f"/api/projetos/{pid}/painel", json={}).status_code == 200
    assert l.post(f"/api/projetos/{pid}/sql", json={"sql": "SELECT 1"}).status_code == 403
    assert l.delete(f"/api/projetos/{pid}").status_code == 403
    # leitor não pode revelar dados pessoais
    assert l.post(f"/api/projetos/{pid}/linhas", json={"revelar": True, "por_pagina": 3}).status_code == 403
    assert "CPF" in l.post(f"/api/projetos/{pid}/linhas", json={"por_pagina": 3}).json()["mascaradas"]


def test_sql_somente_leitura(ambiente):
    a, _, pid = ambiente
    ok = a.post(f"/api/projetos/{pid}/sql", json={"sql": "SELECT COUNT(*) AS n FROM fato"}).json()
    assert ok["linhas"][0][0] == 20000
    for ruim in ["DROP TABLE fato", "COPY fato TO '/tmp/x.csv'", "SELECT * FROM read_csv('/etc/passwd')",
                 "ATTACH '/tmp/x.db'", "INSTALL httpfs", "SELECT 1; DROP TABLE fato"]:
        r = a.post(f"/api/projetos/{pid}/sql", json={"sql": ruim})
        corpo = r.json()
        assert r.status_code >= 400 or corpo.get("erro"), (ruim, corpo)


def test_auditoria_registra_acoes(ambiente):
    a, _, pid = ambiente
    eventos = [e["acao"] for e in a.get(f"/api/auditoria?projeto={pid}").json()]
    assert "upload" in eventos and "plano_aprovado" in eventos


def test_chat_recusa_o_que_nao_sabe(ambiente):
    a, _, pid = ambiente
    r = a.post(f"/api/projetos/{pid}/chat", json={"pergunta": "quem ganhou a copa do mundo de 1970?"}).json()
    assert "não foi possível" in str(r).lower()
