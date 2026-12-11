"""Teste da interface no navegador contra um Alryon já rodando (usado no Windows pelo GitHub Actions).

Uso: python tools/teste_interface.py http://127.0.0.1:8765 pasta_das_fotos planilha.csv
Falha (código 1) se alguma tela não carregar ou se houver erro de JavaScript.
"""
import os
import sys

from playwright.sync_api import sync_playwright

URL, FOTOS, PLANILHA = sys.argv[1], sys.argv[2], sys.argv[3]
os.makedirs(FOTOS, exist_ok=True)
erros, falhas = [], []


def checar(cond, msg):
    print(("OK    " if cond else "FALHA ") + msg)
    if not cond:
        falhas.append(msg)


with sync_playwright() as pw:
    exe = os.environ.get("ALRYON_CHROMIUM")
    b = pw.chromium.launch(executable_path=exe) if exe else pw.chromium.launch()
    p = b.new_page(viewport={"width": 1440, "height": 1000})
    p.on("pageerror", lambda e: erros.append(str(e)))
    p.goto(URL)
    p.wait_for_selector("#f-registrar:not(.hidden), #f-entrar:not(.hidden)")
    if p.is_visible("[data-auth=registrar]"):
        p.click("[data-auth=registrar]")
    p.fill("#re", "Empresa Teste"); p.fill("#rn", "Pessoa Teste")
    p.fill("#rm", "teste@exemplo.com"); p.fill("#rs", "senha-forte-123")
    p.click("#f-registrar button[type=submit]")
    p.wait_for_selector("#dz", timeout=30000)
    p.screenshot(path=f"{FOTOS}/01_projetos.png")
    n_paletas = p.eval_on_selector_all("#sel-palette option", "os => os.length")
    checar(n_paletas == 8, f"seletor tem as 8 paletas (encontradas {n_paletas})")
    esperado = os.environ.get("ALRYON_VERSAO_ESPERADA")
    if esperado:
        checar(p.text_content("#t-versao").strip() == f"Versão {esperado}", f"rodapé mostra a versão {esperado}")

    # aba Usuários, LGPD e auditoria (logo após o cadastro, sem projeto)
    p.click("#nav [data-v=admin]")
    p.wait_for_selector("text=Usuários da organização", timeout=30000)
    p.wait_for_timeout(800)
    p.screenshot(path=f"{FOTOS}/02_admin_sem_projeto.png", full_page=True)
    txt = p.inner_text("#view")
    checar("teste@exemplo.com" in txt, "admin: lista de usuários carregou")
    checar("Auditoria" in txt and "Não foi possível" not in txt, "admin: auditoria carregou")

    # planilha → plano → aprovação → painel
    p.click("#nav [data-v=projetos]")
    p.wait_for_selector("#dz")
    p.set_input_files("#file", PLANILHA)
    p.wait_for_selector("#ap-ok", timeout=180000)
    p.screenshot(path=f"{FOTOS}/03_plano.png", full_page=True)
    if p.eval_on_selector("#ap-setor", "s => s.value === ''"):
        p.select_option("#ap-setor", "generico")
    p.click("#ap-ok")
    p.wait_for_selector(".narr", timeout=300000)
    p.wait_for_timeout(1000)
    p.screenshot(path=f"{FOTOS}/04_executiva.png", full_page=True)
    checar(p.is_visible(".kpi-card"), "visão executiva com KPIs")

    for v in ["tendencia", "segmentacao", "diagnostico", "previsao", "alertas", "detalhe", "qualidade", "modelo", "chat", "integracoes", "admin"]:
        p.click(f"#nav [data-v={v}]")
        p.wait_for_timeout(2500)
        p.screenshot(path=f"{FOTOS}/v_{v}.png", full_page=True)
        t = p.inner_text("#view")
        checar(len(t.strip()) > 40 and "Não foi possível montar" not in t and "Carregando" not in t[:40], f"tela '{v}' carregou")
    txt = p.inner_text("#view")
    checar("upload" in txt and "plano_aprovado" in txt, "admin com projeto: auditoria mostra upload e aprovação")
    b.close()

checar(not erros, "sem erros de JavaScript" + (f": {erros}" if erros else ""))
sys.exit(1 if falhas else 0)
