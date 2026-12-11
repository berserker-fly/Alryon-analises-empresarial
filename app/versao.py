"""Versão do programa. O instalador grava app/_versao.py com o número publicado."""
try:
    from ._versao import VERSAO  # noqa: F401
except ImportError:  # execução a partir do código-fonte
    VERSAO = "desenvolvimento"
