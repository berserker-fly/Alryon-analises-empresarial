"""Iniciador do Alryon para quem instalou pelo instalador.

- Guarda os dados na pasta do usuário (Windows: %LOCALAPPDATA%\\Alryon\\dados).
- Liga o servidor SOMENTE neste computador (127.0.0.1), sem expor nada na rede.
- Abre o navegador automaticamente. Se o Alryon já estiver aberto, só abre o navegador.
"""
import json
import multiprocessing
import os
import socket
import sys
import threading
import time
import urllib.request
import webbrowser

PORTAS = [8765, 8766, 8767, 8768, 8769]


def pasta_dados():
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    elif sys.platform == "darwin":
        base = os.path.expanduser("~/Library/Application Support")
    else:
        base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    p = os.path.join(base, "Alryon", "dados")
    os.makedirs(p, exist_ok=True)
    return p


def ja_rodando(porta):
    """Devolve a versão do Alryon que responde nesta porta (ou None se não houver)."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{porta}/api/saude", timeout=1) as r:
            d = json.loads(r.read())
            return (d.get("versao") or "antiga") if d.get("ok") else None
    except Exception:
        return None


def fechar_versoes_antigas():
    """Encerra outros processos Alryon.exe deste usuário (versão antiga deixada aberta)."""
    try:
        import psutil
    except ImportError:
        return 0
    eu = os.getpid()
    pai = os.getppid()
    n = 0
    for pr in psutil.process_iter(["pid", "name"]):
        try:
            if pr.info["pid"] in (eu, pai) or (pr.info["name"] or "").lower() not in ("alryon.exe", "alryon"):
                continue
            pr.terminate()
            pr.wait(timeout=10)
            n += 1
        except Exception:
            pass
    return n


def porta_livre(porta):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        if sys.platform != "win32":  # mesmo comportamento do servidor (porta recém-liberada pode ser reutilizada)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", porta))
            return True
        except OSError:
            return False


def main():
    for fluxo in (sys.stdout, sys.stderr):
        try:
            fluxo.reconfigure(errors="replace")
        except Exception:
            pass
    from app.versao import VERSAO
    for p in PORTAS:
        v = ja_rodando(p)
        if v is None:
            continue
        if v == VERSAO:
            print("O Alryon já está aberto. Abrindo o navegador...")
            webbrowser.open(f"http://127.0.0.1:{p}/")
            time.sleep(2)
            return
        print(f"Uma versão anterior do Alryon ({v}) estava aberta. Fechando para abrir a versão {VERSAO}...")
        fechar_versoes_antigas()
        for _ in range(20):
            if ja_rodando(p) is None:
                break
            time.sleep(0.5)
    porta = next((p for p in PORTAS if porta_livre(p)), None)
    if porta is None:
        input("Não encontrei uma porta livre (8765-8769). Feche outros programas e tente de novo. [Enter]")
        return
    os.environ.setdefault("ALRYON_DADOS", pasta_dados())
    import uvicorn
    from app.main import app

    url = f"http://127.0.0.1:{porta}/"

    def abrir():
        for _ in range(120):
            if ja_rodando(porta):
                webbrowser.open(url)
                return
            time.sleep(0.5)
    threading.Thread(target=abrir, daemon=True).start()
    print("=" * 64)
    print("  ALRYON — Análises Empresariais")
    print(f"  Versão: {VERSAO}")
    print(f"  Aberto em: {url}")
    print(f"  Seus dados ficam em: {os.environ['ALRYON_DADOS']}")
    print("  NÃO feche esta janela enquanto estiver usando o programa.")
    print("  Para encerrar o Alryon, feche esta janela.")
    print("=" * 64)
    uvicorn.run(app, host="127.0.0.1", port=porta, log_level="warning")


if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()
