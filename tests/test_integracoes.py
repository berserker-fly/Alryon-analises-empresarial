"""Integração via token: servidor IXC SIMULADO (mesmo contrato da API webservice v1: Basic id:token,
cabeçalho ixcsoft: listar, qtype/query/oper/grid_param, paginação page/rp, resposta {total, registros}).
Não substitui um teste contra um IXC real — ver docs."""
import base64
import json
import random
import sqlite3
import time
from datetime import date, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient

from app import armazenamento as arm, integracoes as integ
from app.main import app

TOKEN = "tk-" + "9f8e7d6c5b4a" * 3
CIDADES = ["Campinas", "Limeira", "Jundiaí", "Americana"]


def _base_ixc():
    rnd = random.Random(7)
    regs = []
    for i in range(1, 2501):
        regs.append({"id": str(i), "id_cliente": str(1000 + i), "status": rnd.choice(["A", "A", "A", "C", "I"]),
                     "cidade": rnd.choice(CIDADES), "valor": f"{rnd.choice([99.9, 129.9, 199.9]):.2f}",
                     "data_ativacao": (date(2023, 1, 1) + timedelta(days=rnd.randrange(900))).isoformat(),
                     "data_cancelamento": "0000-00-00", "contrato": f"{i:06d}"})
    return regs


BASE = _base_ixc()
CHAMADAS = []


def _casa(reg, tb, op, p):
    v = reg.get(tb.split(".")[-1], "")
    if op == "=":
        return v == p
    if op == "!=":
        return v != p
    if op == "L":
        return p.lower() in v.lower()
    a, b = (float(v), float(p)) if v.replace(".", "").isdigit() and p.replace(".", "").isdigit() else (v, p)
    return {">": a > b, ">=": a >= b, "<": a < b, "<=": a <= b}[op]


def servidor_ixc(req: httpx.Request) -> httpx.Response:
    CHAMADAS.append(req)
    esperado = "Basic " + base64.b64encode(f"12:{TOKEN}".encode()).decode()
    if req.headers.get("authorization") != esperado:
        return httpx.Response(401, text="Unauthorized")
    if req.headers.get("ixcsoft") != "listar" or not req.url.path.startswith("/webservice/v1/"):
        return httpx.Response(200, json={"type": "error", "message": "Requisição inválida"})
    corpo = json.loads(req.content)
    conds = [{"TB": corpo["qtype"], "OP": corpo["oper"], "P": corpo["query"]}] + json.loads(corpo.get("grid_param") or "[]")
    sel = [r for r in BASE if all(_casa(r, c["TB"], c["OP"], c["P"]) for c in conds)]
    pg, rp = int(corpo["page"]), int(corpo["rp"])
    return httpx.Response(200, json={"page": str(pg), "total": str(len(sel)), "registros": sel[(pg - 1) * rp: pg * rp]})


@pytest.fixture(autouse=True)
def transporte():
    integ._TRANSPORTE = httpx.MockTransport(servidor_ixc)
    yield
    integ._TRANSPORTE = None


def cliente(empresa, email):
    c = TestClient(app)
    assert c.post("/api/auth/registrar", json={"empresa": empresa, "nome": "T", "email": email, "senha": "senha-forte-123"}).status_code == 200
    return c


def esperar(c, jid):
    for _ in range(600):
        j = c.get(f"/api/jobs/{jid}").json()
        if j["status"] != "executando":
            return j
        time.sleep(0.1)
    raise AssertionError("tarefa não terminou")


CONFIG = {"url_base": "https://ixc.provedor-ficticio.test", "tabela": "cliente_contrato",
          "filtros": [{"campo": "status", "operador": "=", "valor": "A"}, {"campo": "cidade", "operador": "!=", "valor": "Americana"}],
          "periodo": {"campo": "data_ativacao", "de": "2023-06-01", "ate": "2024-12-31"}}


def esperado_filtrado():
    return [r for r in BASE if r["status"] == "A" and r["cidade"] != "Americana" and "2023-06-01" <= r["data_ativacao"] <= "2024-12-31"]


@pytest.fixture(scope="module")
def adm():
    return cliente("Provedor X", "adm@provedor-x.test")


def test_corpo_ixc_envia_filtros_na_origem():
    cfg = integ.validar_config("ixc", CONFIG)
    c = integ.corpo_ixc(cfg, 3, 1000)
    assert (c["qtype"], c["oper"], c["query"]) == ("cliente_contrato.status", "=", "A")
    assert json.loads(c["grid_param"]) == [
        {"TB": "cliente_contrato.cidade", "OP": "!=", "P": "Americana"},
        {"TB": "cliente_contrato.data_ativacao", "OP": ">=", "P": "2023-06-01"},
        {"TB": "cliente_contrato.data_ativacao", "OP": "<=", "P": "2024-12-31"}]
    assert c["page"] == "3" and c["rp"] == "1000"


def test_token_cifrado_e_nunca_devolvido(adm):
    r = adm.post("/api/integracoes", json={"nome": "IXC contratos", "tipo": "ixc", "config": CONFIG,
                                          "segredo": {"usuario_id": "12", "token": TOKEN}})
    assert r.status_code == 200, r.text
    lista = adm.get("/api/integracoes").json()
    assert TOKEN not in json.dumps(lista)
    assert lista[0]["token_cadastrado"] is True
    with sqlite3.connect(f"{arm.DADOS}/aplicacao.db") as con:
        bruto = con.execute("SELECT segredo FROM integracoes").fetchall()
    assert all(TOKEN not in s[0] for s in bruto)
    assert TOKEN not in json.dumps(adm.get("/api/auditoria").json())


def test_testar_conexao(adm):
    r = adm.post("/api/integracoes/testar", json={"tipo": "ixc", "config": CONFIG, "segredo": {"usuario_id": "12", "token": TOKEN}}).json()
    assert r["ok"] and r["total_informado_pela_api"] == len(esperado_filtrado())
    assert "valor" in r["colunas"]
    ruim = adm.post("/api/integracoes/testar", json={"tipo": "ixc", "config": CONFIG, "segredo": {"usuario_id": "12", "token": "errado"}})
    assert ruim.status_code == 400 and "recusou o token" in ruim.json()["detail"]


def test_sincronizar_reconciliar_e_analisar(adm):
    iid = adm.get("/api/integracoes").json()[0]["id"]
    CHAMADAS.clear()
    j = esperar(adm, adm.post(f"/api/integracoes/{iid}/sincronizar").json()["job"])
    assert j["status"] == "concluido", j
    pid = j["projeto"]
    esp = esperado_filtrado()
    assert len(CHAMADAS) == -(-len(esp) // 1000)          # paginou de 1000 em 1000
    meta = adm.get(f"/api/projetos/{pid}").json()["meta"]
    oi = meta["origem_integracao"]
    assert oi["fecha"] and oi["registros_recebidos"] == len(esp) == oi["total_informado_pela_api"]
    assert meta["status"] == "aguardando_aprovacao"        # dados de API também passam pelo plano aprovado
    assert meta["plano"]["tipos"]["contrato"]["tipo"] == "texto"   # zeros à esquerda preservados
    # "0000-00-00" do IXC é apontado como falha de conversão de data, não ignorado
    assert meta["plano"]["tipos"]["data_cancelamento"]["tipo"] == "texto"
    assert any(a["coluna"] == "data_cancelamento" and "Nenhum valor" in a["descricao"] for a in meta["plano"]["achados"])
    acoes = [a["id"] for a in meta["plano"]["acoes"] if a["padrao"]]
    r = adm.post(f"/api/projetos/{pid}/aprovar", json={"acoes": acoes, "setor": "retencao"})
    assert esperar(adm, r.json()["job"])["status"] == "concluido"
    p = adm.post(f"/api/projetos/{pid}/painel", json={}).json()
    assert p["kpis"]["registros"] == len(esp)
    soma = sum(float(r["valor"]) for r in esp)
    assert p["kpis"]["soma::valor"] == pytest.approx(soma, abs=0.005)
    assert p["consistencia"]["ok"]


def test_resincronizar_reaplica_plano_aprovado(adm):
    it = adm.get("/api/integracoes").json()[0]
    adm.put(f"/api/integracoes/{it['id']}", json={"nome": it["nome"], "tipo": "ixc", "config": it["config"],
                                                  "segredo": {}, "reaplicar_plano": True})   # token em branco = mantém
    BASE.append({"id": "9999", "id_cliente": "1", "status": "A", "cidade": "Campinas", "valor": "50.00",
                 "data_ativacao": "2024-01-01", "data_cancelamento": "0000-00-00", "contrato": "009999"})
    try:
        j = esperar(adm, adm.post(f"/api/integracoes/{it['id']}/sincronizar").json()["job"])
        assert j["status"] == "concluido", j
        p = adm.post(f"/api/projetos/{j['projeto']}/painel", json={}).json()
        assert p["kpis"]["registros"] == len(esperado_filtrado())
        hist = adm.get(f"/api/integracoes").json()[0]
        assert hist["ultimo_status"] == "ok" and hist["ultimo_resumo"]["plano_reaplicado"]
    finally:
        BASE.pop()


def test_outra_empresa_nao_ve_nem_usa(adm):
    iid = adm.get("/api/integracoes").json()[0]["id"]
    b = cliente("Outra", "b@outra.test")
    assert b.get("/api/integracoes").json() == []
    assert b.post(f"/api/integracoes/{iid}/sincronizar").status_code == 404
    assert b.post("/api/integracoes/testar", json={"id": iid}).status_code == 404
    assert b.delete(f"/api/integracoes/{iid}").status_code == 404


def test_leitor_nao_cadastra(adm):
    adm.post("/api/usuarios", json={"nome": "L", "email": "l@provedor-x.test", "senha": "senha-forte-123", "perfil": "leitor"})
    l = TestClient(app)
    l.post("/api/auth/entrar", json={"email": "l@provedor-x.test", "senha": "senha-forte-123"})
    assert l.post("/api/integracoes", json={"tipo": "ixc", "config": CONFIG, "segredo": {"token": "x"}}).status_code == 403
    assert l.post(f"/api/integracoes/{adm.get('/api/integracoes').json()[0]['id']}/sincronizar").status_code == 403


def test_bloqueia_rede_interna_e_http(monkeypatch):
    integ._TRANSPORTE = None
    monkeypatch.delenv("ALRYON_PERMITIR_REDE_INTERNA", raising=False)
    monkeypatch.delenv("ALRYON_PERMITIR_HTTP", raising=False)
    for url in ["https://127.0.0.1", "https://localhost:8443", "https://10.0.0.5", "https://169.254.169.254", "http://ixc.exemplo.com.br",
                "https://usuario:senha@ixc.exemplo.com.br", "file:///etc/passwd"]:
        with pytest.raises(integ.ErroIntegracao):
            integ.verificar_url(url)
    monkeypatch.setenv("ALRYON_PERMITIR_REDE_INTERNA", "1")
    integ.verificar_url("https://10.0.0.5")


def test_api_rest_generica_paginada():
    dados = [{"codigo": f"{i:04d}", "cliente": {"nome": f"C{i}", "uf": "SP"}, "valor": i * 1.5} for i in range(1, 251)]

    def srv(req):
        if req.headers.get("authorization") != "Bearer abc":
            return httpx.Response(401)
        pg, lim = int(req.url.params["page"]), int(req.url.params["limit"])
        sel = [d for d in dados if req.url.params.get("uf", "SP") == d["cliente"]["uf"]]
        return httpx.Response(200, json={"data": {"items": sel[(pg - 1) * lim: pg * lim]}, "meta": {"total": len(sel)}})
    integ._TRANSPORTE = httpx.MockTransport(srv)
    cfg = integ.validar_config("rest", {"url": "https://api.ficticia.test/v1/vendas", "paginacao": "pagina", "tamanho_pagina": 100,
                                        "caminho_registros": "data.items", "campo_total": "meta.total",
                                        "filtros": [{"campo": "uf", "valor": "SP"}]})
    import tempfile, csv, os
    d = tempfile.mkdtemp()
    rec = integ.extrair_para_csv("rest", cfg, {"token": "abc"}, os.path.join(d, "x.csv"))
    assert rec["fecha"] and rec["registros_recebidos"] == 250 == rec["total_informado_pela_api"]
    linhas = list(csv.reader(open(os.path.join(d, "x.csv"), encoding="utf-8"), delimiter=";"))
    assert linhas[0] == ["codigo", "cliente.nome", "cliente.uf", "valor"]
    assert linhas[1] == ["0001", "C1", "SP", "1.5"]
