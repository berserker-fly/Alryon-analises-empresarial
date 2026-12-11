"""Regras de segurança da previsão: recusa com histórico curto; intervalo e backtest quando prevê."""
import duckdb
import pandas as pd

from app import preditivo
from app.medidas import contagem


def _con(datas):
    c = duckdb.connect()
    c.register("df", pd.DataFrame({"Data": pd.to_datetime(datas)}))
    c.execute("CREATE TABLE fato AS SELECT * FROM df")
    return c


def test_recusa_historico_curto():
    c = _con(pd.date_range("2025-01-01", periods=60, freq="D").repeat(5))
    r = preditivo.prever(c, "Data", contagem(), "TRUE", 300)
    assert r["ok"] is False and "insuficiente" in r["motivo"].lower()


def test_recusa_sem_data():
    r = preditivo.prever(duckdb.connect(), None, contagem(), "TRUE", 10_000)
    assert r["ok"] is False


def test_previsao_tem_intervalo_e_backtest():
    import numpy as np
    rng = np.random.default_rng(1)
    datas = []
    for i, d in enumerate(pd.date_range("2022-01-01", "2025-12-31", freq="D")):
        datas += [d] * int(50 + 10 * np.sin(i / 58) + rng.integers(0, 5))
    c = _con(datas)
    r = preditivo.prever(c, "Data", contagem(), "TRUE", len(datas))
    assert r["ok"], r
    assert r["backtest"]["mape"] is not None
    for p in r["previsao"]:
        assert p["min95"] <= p["previsto"] <= p["max95"]
    assert "ESTIMATIVA" in r["rotulo"]
