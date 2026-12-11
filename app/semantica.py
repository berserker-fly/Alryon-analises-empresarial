"""Etapa 3 — Compreensão semântica: setor do negócio e papel de cada coluna.

Classificação por regras transparentes (palavras-chave em nomes de colunas e valores), com grau
de confiança e as evidências que a sustentam. Confiança baixa → o sistema pergunta ao usuário.
"""
from __future__ import annotations

from .util import norm, qi

SETORES = {
    "vendas": {"nome": "Vendas / Comercial", "palavras": {
        "venda": 3, "vendas": 3, "vendedor": 3, "receita": 2, "faturamento": 3, "pedido": 2, "ticket": 1,
        "produto": 2, "sku": 1, "cliente": 1, "comissao": 2, "desconto": 2, "margem": 2, "nf": 2, "nota": 1,
        "preco": 2, "unitario": 2, "quantidade": 1, "meta": 2, "oportunidade": 2, "proposta": 2, "funil": 2}},
    "retencao": {"nome": "Retenção / Churn", "palavras": {
        "churn": 4, "cancelamento": 4, "cancelado": 3, "retencao": 4, "ativo": 1, "inativo": 2,
        "assinatura": 3, "plano": 2, "contrato": 2, "recuperado": 3, "reversao": 3, "permanencia": 3,
        "adesao": 2, "mensalidade": 2, "assinante": 3, "fidelidade": 2, "motivo": 1}},
    "suporte": {"nome": "Suporte / Atendimento", "palavras": {
        "chamado": 4, "chamados": 4, "protocolo": 3, "sla": 3, "atendimento": 3, "atendente": 3,
        "abertura": 2, "fechamento": 2, "resolucao": 3, "tma": 4, "tmr": 4, "csat": 4, "nps": 3,
        "reabertura": 4, "reaberto": 3, "prioridade": 2, "fila": 2, "incidente": 3, "ticket": 2, "solicitacao": 2}},
    "financeiro": {"nome": "Financeiro", "palavras": {
        "despesa": 3, "pagamento": 3, "vencimento": 3, "fatura": 3, "boleto": 3, "inadimplencia": 4,
        "juros": 3, "saldo": 2, "credito": 2, "debito": 2, "centro": 1, "custo": 1, "aging": 4, "pago": 2,
        "lancamento": 3, "conta": 1, "receber": 3, "pagar": 3, "multa": 2, "parcela": 2, "atraso": 2, "baixa": 1}},
    "logistica": {"nome": "Logística", "palavras": {
        "entrega": 4, "frete": 4, "transportadora": 4, "rota": 3, "despacho": 3, "rastreio": 4,
        "coleta": 3, "motorista": 3, "veiculo": 3, "embarque": 3, "remessa": 3, "destino": 2, "origem": 1, "prazo": 1}},
    "estoque": {"nome": "Estoque", "palavras": {
        "estoque": 4, "sku": 2, "armazem": 4, "deposito": 3, "ruptura": 4, "giro": 4, "lote": 3,
        "inventario": 4, "almoxarifado": 4, "saldo": 1, "entrada": 1, "saida": 1, "minimo": 2, "reposicao": 3}},
    "rh": {"nome": "Recursos Humanos", "palavras": {
        "funcionario": 4, "colaborador": 4, "admissao": 4, "demissao": 4, "desligamento": 4, "cargo": 3,
        "salario": 3, "departamento": 2, "matricula": 2, "ferias": 3, "falta": 2, "faltas": 3,
        "absenteismo": 4, "contratacao": 3, "turnover": 4, "vaga": 3, "gestor": 1}},
    "marketing": {"nome": "Marketing", "palavras": {
        "campanha": 4, "clique": 3, "cliques": 4, "impressoes": 4, "ctr": 4, "cpc": 4, "cpl": 4,
        "lead": 3, "leads": 4, "conversao": 2, "conversoes": 3, "investimento": 2, "roas": 4, "midia": 3,
        "canal": 1, "utm": 4, "anuncio": 3, "alcance": 3, "engajamento": 3}},
    "operacoes": {"nome": "Operações / Campo", "palavras": {
        "os": 3, "ordem": 2, "servico": 2, "tecnico": 3, "instalacao": 3, "manutencao": 3, "equipamento": 3,
        "visita": 3, "agendamento": 3, "agendada": 2, "produtividade": 3, "retrabalho": 4, "execucao": 2,
        "recolhimento": 3, "ativos": 1, "onu": 3, "roteador": 3, "equipe": 2}},
}

PAPEIS = {
    "data": "Data", "chave": "Chave/identificador", "dimensao": "Dimensão", "medida": "Medida",
    "moeda": "Valor monetário", "quantidade": "Quantidade", "percentual": "Percentual",
    "status": "Status", "responsavel": "Responsável", "regiao": "Região/Local", "categoria": "Categoria",
    "sim_nao": "Indicador Sim/Não", "duracao": "Duração", "texto": "Texto livre", "sensivel": "Dado pessoal (LGPD)",
    "meta": "Meta", "custo": "Custo", "vazia": "Vazia", "ignorar": "Ignorar",
}

K_CHAVE = {"id", "codigo", "cod", "cpf", "cnpj", "contrato", "pedido", "protocolo", "matricula", "numero", "n",
           "nº", "chamado", "os", "nf", "nota", "registro", "ticket"}
K_RESP = {"vendedor", "responsavel", "tecnico", "atendente", "analista", "consultor", "gerente", "colaborador",
          "funcionario", "operador", "agente", "executivo", "representante", "supervisor", "motorista", "gestor", "equipe"}
K_REGIAO = {"cidade", "uf", "estado", "regiao", "bairro", "municipio", "filial", "loja", "unidade", "pais", "zona",
            "praca", "localidade", "polo", "regional", "cep"}
K_CAT = {"categoria", "tipo", "segmento", "produto", "plano", "canal", "motivo", "origem", "grupo", "classe",
         "departamento", "setor", "familia", "marca", "linha", "modalidade", "forma", "prioridade", "nivel",
         "campanha", "cargo", "servico", "cliente", "fornecedor", "area", "fila", "assunto"}
K_STATUS = {"status", "situacao", "estagio", "fase", "etapa"}
K_QTD = {"qtd", "quantidade", "volume", "unidades", "itens", "qtde", "quant", "pecas", "cliques", "impressoes",
         "leads", "conversoes", "visitas", "faltas", "horas"}
K_DUR = {"tempo", "duracao", "tma", "tmr", "dias", "minutos", "lead", "prazo", "sla"}
K_META = {"meta", "objetivo", "orcado", "orcamento", "previsto", "planejado", "target"}
K_CUSTO = {"custo", "despesa", "investimento", "gasto", "cmv"}


def classificar_setor(colunas: list[str], amostras: dict[str, list[str]]) -> dict:
    pontos = {s: 0.0 for s in SETORES}
    evid = {s: [] for s in SETORES}
    for c in colunas:
        tk = set(norm(c).split())
        for s, cfg in SETORES.items():
            for p, w in cfg["palavras"].items():
                if p in tk:
                    pontos[s] += w
                    evid[s].append(f"coluna '{c}' contém '{p}'")
    # valores (status)
    for c, vals in amostras.items():
        txt = " ".join(norm(v) for v in vals)
        for s, termos in {"retencao": ["cancelad", "churn", "inativ"], "suporte": ["resolvid", "em atendimento", "reaberto"],
                          "financeiro": ["vencid", "inadimpl", "pago", "em aberto"], "rh": ["desligad", "admitid"],
                          "logistica": ["entregue", "em transito", "extraviad"]}.items():
            for t in termos:
                if t in txt:
                    pontos[s] += 1.5
                    evid[s].append(f"valores de '{c}' incluem '{t}…'")
    ranking = sorted(pontos.items(), key=lambda x: -x[1])
    total = sum(v for _, v in ranking) or 1
    top, segundo = ranking[0], ranking[1]
    confianca = 0.0
    if top[1] > 0:
        dominancia = top[1] / total
        forca = min(1.0, top[1] / 8)
        margem = (top[1] - segundo[1]) / top[1]
        confianca = round(min(1.0, 0.5 * dominancia + 0.3 * forca + 0.2 * margem), 2)
    setor = top[0] if top[1] >= 3 else "generico"
    return {
        "setor": setor,
        "nome": SETORES[setor]["nome"] if setor in SETORES else "Genérico (setor não identificado)",
        "confianca": confianca if setor != "generico" else 0.0,
        "perguntar": setor == "generico" or confianca < 0.45,
        "evidencias": evid.get(setor, [])[:8],
        "ranking": [{"setor": s, "nome": SETORES[s]["nome"], "pontos": p} for s, p in ranking[:5] if p > 0],
    }


def papeis_colunas(con, tipos: dict, perfil: dict) -> dict:
    perfis = {p["coluna"]: p for p in perfil["colunas"]}
    total = perfil["total"] or 1
    out = {}
    for c, t in tipos.items():
        tf = t.get("tipo_final", t["tipo"])
        p = perfis[c]
        tk = set(norm(c).split())
        try:  # distintos e preenchidos da base PROCESSADA (após o plano), não do bruto
            distintos, preench = con.execute(f"SELECT COUNT(DISTINCT {qi(c)}), COUNT({qi(c)}) FROM fato").fetchone()
            p = dict(p, distintos=distintos, preenchidos=preench)
        except Exception:
            distintos = p["distintos"]
        papel, motivo = "dimensao", "texto de baixa cardinalidade"
        if tf == "vazia" or p["preenchidos"] == 0:
            papel, motivo = "vazia", "sem valores"
        elif t.get("padrao") in ("cpf", "cnpj", "email", "telefone"):
            papel, motivo = "sensivel", f"padrão {t['padrao'].upper()} (LGPD)"
        elif tf in ("data", "datahora"):
            papel, motivo = "data", "tipo data"
        elif tf == "percentual":
            papel, motivo = "percentual", "valores em %"
        elif tf in ("inteiro", "decimal", "moeda"):
            if tk & K_CHAVE and (distintos / max(1, p["preenchidos"]) > 0.5 or tf == "inteiro"):
                papel, motivo = "chave", "nome de identificador"
            elif tk & K_META:
                papel, motivo = "meta", "nome indica meta/orçado"
            elif tk & K_CUSTO:
                papel, motivo = "custo", "nome indica custo/despesa"
            elif tf == "moeda":
                papel, motivo = "moeda", "valor monetário"
            elif tk & K_DUR:
                papel, motivo = "duracao", "nome indica tempo/duração"
            elif tk & K_QTD:
                papel, motivo = "quantidade", "nome indica quantidade"
            elif tf == "inteiro" and distintos / max(1, p["preenchidos"]) > 0.98 and p["preenchidos"] > 50:
                papel, motivo = "chave", "inteiro único por linha"
            elif tf == "inteiro" and distintos <= 12 and (tk & (K_CAT | K_STATUS)):
                papel, motivo = "categoria", "código categórico"
            else:
                papel, motivo = "medida", "numérico"
        else:  # texto
            if t.get("padrao") == "sim_nao":
                papel, motivo = "sim_nao", "valores Sim/Não"
            elif t.get("padrao") == "codigo" or (tk & K_CHAVE and distintos / max(1, p["preenchidos"]) > 0.3):
                papel, motivo = "chave", "código/identificador"
            elif tk & K_STATUS:
                papel, motivo = "status", "nome de status/situação"
            elif tk & K_RESP:
                papel, motivo = "responsavel", "nome de responsável"
            elif tk & K_REGIAO:
                papel, motivo = "regiao", "nome de local/região"
            elif distintos / max(1, p["preenchidos"]) > 0.9 and distintos > 50:
                papel, motivo = ("chave", "texto único por linha") if (p["max_len"] or 0) <= 40 else ("texto", "texto livre")
            elif tk & K_CAT:
                papel, motivo = "categoria", "nome de categoria"
            elif distintos <= max(60, total * 0.02):
                papel, motivo = "dimensao", "texto de baixa cardinalidade"
            elif (p["max_len"] or 0) > 60:
                papel, motivo = "texto", "texto longo"
            else:
                papel, motivo = "dimensao", "texto (alta cardinalidade)"
        out[c] = {"papel": papel, "rotulo": PAPEIS[papel], "motivo": motivo, "tipo": tf, "distintos": distintos}
    return out


def colunas_por_papel(papeis: dict, *ps) -> list[str]:
    return [c for c, p in papeis.items() if p["papel"] in ps]


def amostras_texto(con, tipos: dict, limite: int = 30) -> dict:
    out = {}
    for c, t in tipos.items():
        if t.get("tipo_final", t["tipo"]) == "texto":
            out[c] = [r[0] for r in con.execute(
                f"SELECT {qi(c)} FROM fato WHERE {qi(c)} IS NOT NULL GROUP BY 1 ORDER BY COUNT(*) DESC LIMIT {limite}").fetchall()]
    return out
