# -*- mode: python ; coding: utf-8 -*-
# Empacotamento com PyInstaller: python -m PyInstaller instalador/alryon.spec
import os
from PyInstaller.utils.hooks import collect_all, collect_submodules

RAIZ = os.path.abspath(os.path.join(SPECPATH, ".."))
datas, binarios, ocultos = [(os.path.join(RAIZ, "static"), "static")], [], []
for pacote in ("duckdb", "pyarrow", "python_calamine", "statsmodels", "sklearn", "scipy", "xlsxwriter", "xlrd"):
    d, b, h = collect_all(pacote)
    datas += d; binarios += b; ocultos += h
ocultos += collect_submodules("uvicorn") + collect_submodules("app") + ["multipart", "python_multipart", "cryptography"]

a = Analysis([os.path.join(SPECPATH, "iniciar.py")], pathex=[RAIZ], binaries=binarios, datas=datas,
             hiddenimports=ocultos, excludes=["tkinter", "matplotlib", "IPython", "pytest", "PyQt5", "PySide6"])
pyz = PYZ(a.pure)
icone = os.path.join(SPECPATH, "alryon.ico")
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="Alryon", console=True,
          icon=icone if os.path.exists(icone) else None)
coll = COLLECT(exe, a.binaries, a.datas, name="Alryon")
