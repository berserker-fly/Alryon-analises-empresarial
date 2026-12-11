import os
import shutil
import sys
import tempfile

import pytest

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, RAIZ)
sys.path.insert(0, os.path.join(RAIZ, "tools"))
os.environ.setdefault("ALRYON_DADOS", tempfile.mkdtemp(prefix="alryon_teste_"))

from app import armazenamento as arm, projeto as pj  # noqa: E402

arm.iniciar()


def rodar_pipeline(caminho, aprovar=None, extras=(), tipos=None, setor=None, opcoes=None, org="orgteste0001"):
    """Executa ingestão + aprovação de forma síncrona e devolve (org, pid, meta)."""
    pid = arm.criar_projeto(org, os.path.basename(caminho), os.path.basename(caminho), "teste")
    ext = os.path.splitext(caminho)[1]
    destino = os.path.join(pj.pasta(org, pid), "original" + ext)
    shutil.copy(caminho, destino)
    j = pj.novo_job(org, pid, "ingestao")
    pj.processar_upload(j, org, pid, destino, opcoes or {}, "teste")
    meta = pj.ler_meta(org, pid)
    if aprovar is None:
        aprovar = [a["id"] for a in meta["plano"]["acoes"] if a["padrao"]]
    aprovar = list(aprovar) + list(extras)
    s = setor or (meta["setor_sugerido"]["setor"] if not meta["setor_sugerido"]["perguntar"] else "generico")
    j = pj.novo_job(org, pid, "aprovacao")
    pj.aprovar(j, org, pid, aprovar, tipos or {}, s, "teste")
    return org, pid, pj.ler_meta(org, pid)


@pytest.fixture(scope="session")
def pasta_dados():
    d = tempfile.mkdtemp(prefix="alryon_bases_")
    yield d
    shutil.rmtree(d, ignore_errors=True)


@pytest.fixture(scope="session")
def bases(pasta_dados):
    import gerar_dados as g
    out = {}
    out["vendas_sujo"] = os.path.join(pasta_dados, "vendas_sujo.csv"); g.vendas(20000, out["vendas_sujo"], sujo=True)
    out["churn"] = os.path.join(pasta_dados, "churn.csv"); g.churn(20000, out["churn"])
    out["suporte"] = os.path.join(pasta_dados, "suporte.csv"); g.suporte(8000, out["suporte"])
    return out
