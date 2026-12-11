"""Teste de carga documentado: gera uma base sintética de N linhas, roda o pipeline completo
(ingestão → perfil/plano → aprovação → painel) e mede tempo por etapa e pico de memória (RSS).

Uso:  python tools/teste_carga.py 1000000 5000000 --saida docs/teste_carga.json
Nenhum volume é anunciado como suportado sem uma linha deste relatório.
"""
import argparse
import json
import os
import platform
import shutil
import sys
import tempfile
import threading
import time

import psutil

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, RAIZ)
sys.path.insert(0, os.path.join(RAIZ, "tools"))


class Pico:
    def __init__(self):
        self.p = psutil.Process()
        self.max = 0
        self._parar = threading.Event()
        threading.Thread(target=self._rodar, daemon=True).start()

    def _rodar(self):
        while not self._parar.is_set():
            self.max = max(self.max, self.p.memory_info().rss)
            time.sleep(0.05)

    def reiniciar(self):
        self.max = self.p.memory_info().rss

    def parar(self):
        self._parar.set()


def rodar(n: int, pasta: str) -> dict:
    os.environ["ALRYON_DADOS"] = os.path.join(pasta, "dados")
    import gerar_dados as g
    from app import armazenamento as arm, projeto as pj
    arm.DADOS = os.environ["ALRYON_DADOS"]
    arm.iniciar()
    arq = os.path.join(pasta, f"vendas_{n}.csv")
    t = time.time(); g.vendas(n, arq); t_gerar = time.time() - t
    tam = os.path.getsize(arq)
    org = "orgcarga0001"
    pid = arm.criar_projeto(org, "carga", os.path.basename(arq), "carga")
    destino = os.path.join(pj.pasta(org, pid), "original.csv")
    shutil.move(arq, destino)
    pico = Pico()
    etapas = {}

    pico.reiniciar(); t = time.time()
    pj.processar_upload(pj.novo_job(org, pid, "i"), org, pid, destino, {}, "carga")
    etapas["ingestao_perfil_plano"] = {"segundos": round(time.time() - t, 1), "pico_rss_mb": round(pico.max / 2**20)}
    meta = pj.ler_meta(org, pid)

    pico.reiniciar(); t = time.time()
    pj.aprovar(pj.novo_job(org, pid, "a"), org, pid, [a["id"] for a in meta["plano"]["acoes"] if a["padrao"]], {}, "vendas", "carga")
    etapas["aprovacao_tipagem_reconciliacao_modelo"] = {"segundos": round(time.time() - t, 1), "pico_rss_mb": round(pico.max / 2**20)}
    meta = pj.ler_meta(org, pid)

    pico.reiniciar(); t = time.time()
    p = pj.painel(org, pid, {})
    etapas["painel_completo"] = {"segundos": round(time.time() - t, 1), "pico_rss_mb": round(pico.max / 2**20)}

    pico.reiniciar(); t = time.time()
    pf = pj.painel(org, pid, {"Região": ["Sul"]})
    etapas["painel_com_filtro"] = {"segundos": round(time.time() - t, 1), "pico_rss_mb": round(pico.max / 2**20)}
    pico.parar()
    rec = meta["reconciliacao"]
    return {
        "linhas": n, "arquivo_mb": round(tam / 2**20, 1), "gerar_arquivo_s": round(t_gerar, 1), "etapas": etapas,
        "total_s": round(sum(e["segundos"] for e in etapas.values()), 1),
        "pico_rss_mb": max(e["pico_rss_mb"] for e in etapas.values()),
        "reconciliacao": rec["equacao"], "reconcilia": rec["fecha"] and rec["conservacao_ok"],
        "consistencia_painel": p["consistencia"]["ok"] and pf["consistencia"]["ok"],
        "registros_painel": p["kpis"]["registros"],
    }


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("linhas", type=int, nargs="+")
    ap.add_argument("--saida", default=os.path.join(RAIZ, "docs", "teste_carga.json"))
    a = ap.parse_args()
    maquina = {"cpus": os.cpu_count(), "ram_gb": round(psutil.virtual_memory().total / 2**30, 1),
               "python": platform.python_version(), "so": platform.platform()}
    res = json.load(open(a.saida)) if os.path.exists(a.saida) else {"maquina": maquina, "execucoes": []}
    res["maquina"] = maquina
    for n in a.linhas:
        pasta = tempfile.mkdtemp(prefix=f"carga_{n}_")
        try:
            # processo isolado por volume para medir memória sem herança do anterior
            import subprocess
            cod = ("import json,sys; sys.path.insert(0, %r); from teste_carga import rodar; "
                   "print('RESULTADO' + json.dumps(rodar(%d, %r)))") % (os.path.join(RAIZ, "tools"), n, pasta)
            r = subprocess.run([sys.executable, "-c", cod], capture_output=True, text=True, cwd=RAIZ)
            linha = next((l for l in r.stdout.splitlines() if l.startswith("RESULTADO")), None)
            if not linha:
                print(r.stdout[-2000:], r.stderr[-4000:])
                raise SystemExit(f"falhou em {n} linhas")
            out = json.loads(linha[len("RESULTADO"):])
            out["data"] = time.strftime("%Y-%m-%d %H:%M")
            res["execucoes"] = [e for e in res["execucoes"] if e["linhas"] != n] + [out]
            print(json.dumps(out, ensure_ascii=False))
        finally:
            shutil.rmtree(pasta, ignore_errors=True)
    res["execucoes"].sort(key=lambda e: e["linhas"])
    os.makedirs(os.path.dirname(a.saida), exist_ok=True)
    json.dump(res, open(a.saida, "w"), ensure_ascii=False, indent=1)
