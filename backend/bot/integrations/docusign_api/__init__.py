"""Envio ao DocuSign pela API do site, usando a sessão do perfil persistente do navegador.

Substitui os cliques do bot/pages/docusign_page.py (motor "tela"). Detalhes e validação em
docs/MAPEAMENTO_DOCUSIGN_2026-10-16.md (seções 6 e 9).
"""
from .cliente import DocuSignApi, DocuSignApiErro
from .campos import CAMPOS_WINITY, CAMPOS_OPERADORA

__all__ = ["DocuSignApi", "DocuSignApiErro", "CAMPOS_WINITY", "CAMPOS_OPERADORA"]
