"""Seção 6 — Camada preditiva com regras de segurança.

• Previsão: ETS (statsmodels) com backtest em janela deslizante (MAPE, MAE, RMSE) e intervalo de 95%.
• Anomalias: z-score robusto (mediana/MAD) sobre a série, com membro que mais explica o desvio.
• Classificação de risco (churn/cancelamento): gradient boosting + validação cruzada (AUC) + importância por permutação.
• RFM: segmentação determinística por quintis.
Quando não há histórico/eventos suficientes, devolve {"ok": False, "motivo": ...} — nunca uma previsão duvidosa.
"""
from __future__ import annotations

import math
import warnings
from datetime import date, timedelta

import numpy as np

from .analise import VAZIO, _proximo, serie_temporal
from .util import jsonable, qi, ql

MIN_PONTOS = {"mes": 24, "semana": 52, "dia": 90}
SAZONALIDADE = {"mes": 12, "semana": 52, "dia": 7}
HORIZONTE = {"mes": 6, "semana": 8, "dia": 14}
MIN_EVENTOS = 100


def _serie_para_previsao(con, data_col, medida, where):
    """Escolhe a granularidade mais agregada que tenha histórico suficiente; descarta o último período parcial."""
    for grao in ("mes", "semana", "dia"):
        s = serie_temporal(con, data_col, medida, where, grao)
        pts = s["pontos"]
        if s.get("ultimo_parcial") and pts:
            pts = pts[:-1]
        if len(pts) >= MIN_PONTOS[grao]:
            return grao, pts
    return None, None


def _ets(y, m, sazonal):
    import pandas as pd
    from statsmodels.tsa.exponential_smoothing.ets import ETSModel
    y = pd.Series(np.asarray(y, dtype=float), index=pd.RangeIndex(len(y)))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        mod = ETSModel(y, error="add", trend="add", damped_trend=True,
                       seasonal="add" if sazonal else None, seasonal_periods=m if sazonal else None,
                       initialization_method="estimated")
        return mod.fit(disp=False, maxiter=400)


def prever(con, data_col: str | None, medida: dict, where: str, eventos: int) -> dict:
    if not data_col:
        return {"ok": False, "motivo": "Não há coluna de data na base: não é possível fazer previsão temporal."}
    if medida["aditiva"] and medida["id"] == "registros" and eventos < MIN_EVENTOS:
        return {"ok": False, "motivo": f"Só {eventos} eventos na base (mínimo {MIN_EVENTOS}). Histórico insuficiente."}
    grao, pts = _serie_para_previsao(con, data_col, medida, where)
    if not grao:
        return {"ok": False, "motivo": "Histórico insuficiente para previsão segura: são necessários pelo menos "
                                       "24 meses, 52 semanas ou 90 dias de dados contínuos (sem contar o período parcial)."}
    y = np.array([(p["valor"] if p["valor"] is not None else np.nan) for p in pts], dtype=float)
    if np.isnan(y).mean() > 0.1:
        return {"ok": False, "motivo": "Mais de 10% dos períodos não têm valor calculável; previsão não é confiável."}
    y = np.nan_to_num(y, nan=np.nanmedian(y))
    m = SAZONALIDADE[grao]
    h = HORIZONTE[grao]
    # sazonal só se houver histórico para validar o MESMO modelo em >= 2 cortes de backtest
    sazonal = grao != "semana" and len(y) >= 2 * m + 2 * h
    treino_min = 2 * m if sazonal else 12
    k = min(6, (len(y) - treino_min) // h)
    erros, reais, previstos = [], [], []
    for i in range(k, 0, -1):
        corte = len(y) - i * h
        try:
            fit = _ets(y[:corte], m, sazonal)
            fc = np.asarray(fit.forecast(h))
        except Exception:
            continue
        real = y[corte:corte + h]
        erros.extend(real - fc[:len(real)])
        reais.extend(real)
        previstos.extend(fc[:len(real)])
    if len(erros) < h:
        return {"ok": False, "motivo": "Não foi possível validar o modelo (backtest falhou); previsão não emitida."}
    erros, reais = np.array(erros), np.array(reais)
    mae = float(np.mean(np.abs(erros)))
    rmse = float(np.sqrt(np.mean(erros ** 2)))
    nz = np.abs(reais) > 1e-9
    mape = float(np.mean(np.abs(erros[nz] / reais[nz]))) if nz.any() else None
    if mape is not None and mape > 0.5:
        return {"ok": False, "motivo": f"Erro de backtest muito alto (MAPE {mape*100:.0f}%). A série é instável demais para prever com segurança.",
                "backtest": {"mape": mape, "mae": mae, "rmse": rmse}}
    fit = _ets(y, m, sazonal)
    pred = fit.get_prediction(start=len(y), end=len(y) + h - 1)
    sf = pred.summary_frame(alpha=0.05)
    media = sf["mean"].to_numpy()
    lo = sf["pi_lower"].to_numpy()
    hi = sf["pi_upper"].to_numpy()
    if medida["unidade"] in ("inteiro", "moeda") and (y >= 0).all():
        lo = np.maximum(lo, 0)
    d = date.fromisoformat(pts[-1]["periodo"][:10])
    futuros = []
    for i in range(h):
        d = _proximo(d, grao)
        futuros.append({"periodo": d.isoformat(), "previsto": float(media[i]), "min95": float(lo[i]), "max95": float(hi[i])})
    confiab = "alta" if mape is not None and mape <= 0.1 else "média" if mape is not None and mape <= 0.25 else "baixa"
    return {
        "ok": True, "rotulo": "ESTIMATIVA — não é fato", "medida": medida["id"], "grao": grao,
        "modelo": f"ETS aditivo com tendência amortecida{' e sazonalidade ' + str(m) if sazonal else ''} (statsmodels)",
        "historico": [{"periodo": p["periodo"], "valor": p["valor"]} for p in pts],
        "previsao": futuros,
        "backtest": {"mape": mape, "mae": mae, "rmse": rmse, "dobras": k, "horizonte": h,
                     "metodo": f"origem deslizante: {k} cortes, prevendo {h} períodos à frente a cada corte"},
        "confiabilidade": confiab, "horizonte_confiavel": h,
        "limitacoes": [
            "Assume que o padrão histórico continua; mudanças de preço, mercado ou operação não estão no modelo.",
            f"Intervalo de 95% calculado pelo modelo; horizonte avaliado: {h} período(s).",
            "Último período incompleto excluído do treino." if pts else "",
        ],
    }


def anomalias(con, data_col: str | None, medida: dict, dims: list[str], where: str) -> dict:
    if not data_col:
        return {"ok": False, "motivo": "Sem coluna de data."}
    grao = "dia"
    s = serie_temporal(con, data_col, medida, where, "dia")
    pts = s["pontos"]
    if len(pts) < 60:
        s = serie_temporal(con, data_col, medida, where, "mes")
        pts, grao = s["pontos"], "mes"
        if len(pts) < 12:
            return {"ok": False, "motivo": "Série curta demais para detectar anomalias com segurança (mín. 60 dias ou 12 meses)."}
    if s.get("ultimo_parcial"):
        pts = pts[:-1]
    y = np.array([p["valor"] if p["valor"] is not None else np.nan for p in pts], dtype=float)
    janela = 28 if grao == "dia" else 6
    limiar = 5.0 if grao == "dia" else 3.5  # séries diárias de valores têm cauda pesada
    achados = []
    for i in range(janela, len(y)):
        hist = y[i - janela:i]
        hist = hist[~np.isnan(hist)]
        if len(hist) < janela * 0.7 or np.isnan(y[i]):
            continue
        med = float(np.median(hist))
        mad = float(np.median(np.abs(hist - med)))
        if mad == 0:
            continue
        z = 0.6745 * (y[i] - med) / mad
        if abs(z) >= limiar:
            achados.append({"periodo": pts[i]["periodo"], "valor": float(y[i]), "esperado": med, "z": float(z),
                            "tipo": "pico" if z > 0 else "queda"})
    achados.sort(key=lambda a: -abs(a["z"]))
    achados = achados[:10]
    # explicação provável: membro com maior desvio vs. sua mediana na janela anterior
    for a in achados:
        a["explicacao"] = _explicar_anomalia(con, data_col, medida, dims, where, a["periodo"], grao, janela)
    return {"ok": True, "grao": grao, "metodo": f"z-score robusto (mediana e MAD de {janela} períodos anteriores), |z| ≥ {str(limiar).replace('.', ',')}",
            "anomalias": achados, "serie": [{"periodo": p["periodo"], "valor": p["valor"]} for p in pts]}


def _explicar_anomalia(con, data_col, medida, dims, where, periodo, grao, janela):
    if not medida["aditiva"]:
        return None
    d0 = date.fromisoformat(periodo[:10])
    d1 = _proximo(d0, grao) - timedelta(days=1)
    h0 = d0 - (timedelta(days=janela) if grao == "dia" else timedelta(days=31 * janela))
    melhor = None
    for dim in dims[:5]:
        rows = con.execute(f"""WITH cur AS (SELECT COALESCE(CAST({qi(dim)} AS VARCHAR), {ql(VAZIO)}) k, {medida['sql']} v FROM fato
                WHERE {where} AND CAST({qi(data_col)} AS DATE) BETWEEN DATE '{d0}' AND DATE '{d1}' GROUP BY 1),
            hist AS (SELECT COALESCE(CAST({qi(dim)} AS VARCHAR), {ql(VAZIO)}) k, {medida['sql']} / {janela}.0 v FROM fato
                WHERE {where} AND CAST({qi(data_col)} AS DATE) >= DATE '{h0}' AND CAST({qi(data_col)} AS DATE) < DATE '{d0}' GROUP BY 1)
            SELECT COALESCE(cur.k, hist.k), COALESCE(cur.v, 0), COALESCE(hist.v, 0) FROM cur FULL JOIN hist ON cur.k = hist.k""").fetchall()
        for k, v, hv in rows:
            dv = float(v) - float(hv)
            if melhor is None or abs(dv) > abs(melhor["desvio"]):
                melhor = {"dimensao": dim, "membro": k, "valor": float(v), "media_historica": float(hv), "desvio": dv}
    return melhor


def risco_classificacao(con, alvo: dict, papeis: dict, tipos: dict) -> dict:
    """Modelo de risco para medidas de taxa com numerador por status (churn, cancelamento, atraso)."""
    num = alvo.get("numerador")
    if not num:
        return {"ok": False, "motivo": "Não há medida de evento (ex.: cancelamento) para modelar risco."}
    col = num["coluna"]
    vals = ", ".join(ql(v) for v in num["valores"])
    pos, neg = con.execute(f"SELECT COUNT(*) FILTER (WHERE {qi(col)} IN ({vals})), COUNT(*) FILTER (WHERE {qi(col)} NOT IN ({vals}) AND {qi(col)} IS NOT NULL) FROM fato").fetchone()
    if pos < MIN_EVENTOS or neg < MIN_EVENTOS:
        return {"ok": False, "motivo": f"Eventos insuficientes para treinar com segurança ({pos} positivos, {neg} negativos; mínimo {MIN_EVENTOS} de cada)."}
    vazam = ("cancel", "churn", "motivo", "desligam", "encerr", "baixa", "status", "situacao", "rescis")
    from .util import norm
    feats_cat = [c for c, p in papeis.items() if p["papel"] in ("categoria", "dimensao", "regiao", "responsavel", "sim_nao")
                 and c != col and 2 <= p["distintos"] <= 200 and not any(v in norm(c) for v in vazam)]
    feats_num = [c for c, p in papeis.items() if p["papel"] in ("moeda", "quantidade", "medida", "duracao", "percentual", "custo")
                 and c != col and not any(v in norm(c) for v in vazam)]
    if not feats_cat and not feats_num:
        return {"ok": False, "motivo": "Sem variáveis explicativas utilizáveis (excluídas as que vazariam o resultado)."}
    sel = ", ".join([f"CAST({qi(c)} AS VARCHAR) AS {qi(c)}" for c in feats_cat] + [qi(c) for c in feats_num])
    df = con.execute(f"SELECT __registro, CASE WHEN {qi(col)} IN ({vals}) THEN 1 ELSE 0 END AS y, {sel} FROM fato "
                     f"WHERE {qi(col)} IS NOT NULL USING SAMPLE reservoir(200000 ROWS) REPEATABLE (11)").df()
    import pandas as pd
    from sklearn.ensemble import HistGradientBoostingClassifier
    from sklearn.inspection import permutation_importance
    from sklearn.model_selection import StratifiedKFold, cross_val_predict, train_test_split
    from sklearn.metrics import roc_auc_score
    X = pd.DataFrame(index=df.index)
    for c in feats_cat:
        X[c] = df[c].fillna(VAZIO).astype("category")
    for c in feats_num:
        X[c] = pd.to_numeric(df[c], errors="coerce")
    y = df["y"].to_numpy()
    # detecção de vazamento: variável que sozinha separa quase perfeitamente
    removidas = []
    for c in list(X.columns):
        try:
            m1 = HistGradientBoostingClassifier(max_iter=50, categorical_features="from_dtype", random_state=0)
            p = cross_val_predict(m1, X[[c]], y, cv=3, method="predict_proba")[:, 1]
            if roc_auc_score(y, p) > 0.98:
                removidas.append(c)
                X = X.drop(columns=[c])
        except Exception:
            pass
    if X.shape[1] == 0:
        return {"ok": False, "motivo": "Todas as variáveis candidatas pareciam vazar o resultado; modelo não treinado.", "removidas": removidas}
    modelo = HistGradientBoostingClassifier(max_iter=200, learning_rate=0.08, categorical_features="from_dtype", random_state=0)
    cv = StratifiedKFold(5, shuffle=True, random_state=0)
    proba = cross_val_predict(modelo, X, y, cv=cv, method="predict_proba")[:, 1]
    auc = float(roc_auc_score(y, proba))
    Xtr, Xte, ytr, yte = train_test_split(X, y, test_size=0.25, stratify=y, random_state=0)
    modelo.fit(Xtr, ytr)
    imp = permutation_importance(modelo, Xte, yte, n_repeats=5, random_state=0, scoring="roc_auc")
    importancias = sorted(({"variavel": c, "importancia": float(m), "desvio": float(s)}
                           for c, m, s in zip(X.columns, imp.importances_mean, imp.importances_std)), key=lambda x: -x["importancia"])
    modelo.fit(X, y)
    df["risco"] = modelo.predict_proba(X)[:, 1]
    # ranking de risco entre os que ainda NÃO tiveram o evento
    ativos = df[df["y"] == 0].sort_values("risco", ascending=False).head(50)
    top = [{"registro": int(r["__registro"]), "risco": float(r["risco"]),
            **{c: (None if pd.isna(r[c]) else (str(r[c]) if c in feats_cat else float(r[c]))) for c in X.columns[:6]}}
           for _, r in ativos.iterrows()]
    qualidade = "boa" if auc >= 0.75 else "moderada" if auc >= 0.65 else "fraca"
    return {"ok": auc >= 0.6, "rotulo": "ESTIMATIVA — probabilidade, não certeza", "evento": alvo["nome"],
            "modelo": "Gradient boosting (scikit-learn HistGradientBoostingClassifier)",
            "auc_cv": auc, "qualidade": qualidade, "amostra": int(len(df)), "positivos": int(y.sum()),
            "importancias": importancias[:12], "variaveis_removidas_vazamento": removidas,
            "maiores_riscos": top,
            "motivo": None if auc >= 0.6 else f"AUC de validação {auc:.2f} < 0,60: o modelo não discrimina bem; risco individual não exibido.",
            "metodo": "AUC por validação cruzada estratificada 5 dobras; importância por permutação em 25% de teste."}


def rfm(con, cliente: str | None, data_col: str | None, valor: str | None, where: str) -> dict:
    if not (cliente and data_col and valor):
        return {"ok": False, "motivo": "RFM requer coluna de cliente, data e valor monetário."}
    n = con.execute(f"SELECT COUNT(DISTINCT {qi(cliente)}) FROM fato WHERE {where}").fetchone()[0]
    if n < 50:
        return {"ok": False, "motivo": f"Só {n} clientes distintos; RFM precisa de pelo menos 50."}
    rows = con.execute(f"""WITH base AS (SELECT {qi(cliente)} c, MAX(CAST({qi(data_col)} AS DATE)) ult, COUNT(*) f, SUM({qi(valor)}) m
            FROM fato WHERE {where} AND {qi(cliente)} IS NOT NULL AND {qi(data_col)} IS NOT NULL GROUP BY 1),
        ref AS (SELECT MAX(ult) r FROM base),
        q AS (SELECT c, date_diff('day', ult, (SELECT r FROM ref)) rec, f, m,
              6 - NTILE(5) OVER (ORDER BY date_diff('day', ult, (SELECT r FROM ref))) AS R,
              NTILE(5) OVER (ORDER BY f) AS F, NTILE(5) OVER (ORDER BY m) AS M FROM base),
        s AS (SELECT *, CASE WHEN R >= 4 AND F >= 4 THEN 'Campeões' WHEN R >= 3 AND F >= 3 THEN 'Leais'
                              WHEN R >= 4 AND F <= 2 THEN 'Novos/Promissores' WHEN R <= 2 AND F >= 3 THEN 'Em risco'
                              WHEN R <= 2 AND F <= 2 THEN 'Hibernando' ELSE 'Precisam de atenção' END seg FROM q)
        SELECT seg, COUNT(*), SUM(m), AVG(rec), AVG(f) FROM s GROUP BY 1 ORDER BY 3 DESC""").fetchall()
    tot = sum(r[2] or 0 for r in rows) or 1
    return {"ok": True, "clientes": n, "metodo": "Quintis (NTILE 5) de Recência (dias desde a última compra até a data máx. da base), Frequência e Valor.",
            "segmentos": [{"segmento": r[0], "clientes": r[1], "valor": jsonable(r[2]), "pct_valor": (r[2] or 0) / tot,
                           "recencia_media": jsonable(r[3]), "frequencia_media": jsonable(r[4])} for r in rows]}
