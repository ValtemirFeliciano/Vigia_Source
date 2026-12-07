"""Regras da triagem do vigia (Módulo 1) usadas pelos dois vigias: run_outlook_sync.py e vigia_azure/run_vigia_azure.py.

O vigia só pega e-mail novo (submissão) e independe de aceite da operadora; aceite/rejeição são do Módulo 2
(regras do usuário, 06/11/2026; skill regras-negocio-rfi).
"""
from __future__ import annotations

import contextlib
import io
import shutil
import tempfile
from pathlib import Path

# Andamento da TIM gravado pelo vigia na PEDENCIAS_BOT: status -> (pendência aberta?, categoria)
ETAPAS_TIM_PEDENCIAS = {
    "Pendente NDD Manual (Site COLLO)": (True, "PENDENCIA_TECNICA"),
    "PPI Baixado (Aguardando NDD)": (True, "PENDENCIA_DOCUMENTAL"),
    "Aguardando PPI no Sytex": (True, "PENDENCIA_DOCUMENTAL"),
    "NDD Gerado (Conferir)": (True, "CONFERIR_NDD"),
    "NDD Gerado Automaticamente": (False, None),
}
MOTIVO_TIM_SEM_ID = "Submissão TIM sem ID TIM nem ID Winity no assunto"
ACAO_TIM_SEM_ID = "Conferir o e-mail e criar a pasta pelo lote TIM (FLY_Lote/TIM)"
MOTIVO_VIVO_SEM_ID = "Submissão Vivo com template, mas sem ID Vivo nem ID Winity no assunto"
ACAO_VIVO_SEM_ID = "Conferir o e-mail e processar pelo lote Vivo (FLY_Lote/VIVO) com os IDs certos"
MOTIVO_VIVO_SEM_TEMPLATE = "Falta anexo do Template de Energia (.xlsx) - Único impeditivo para o FLY"
ACAO_VIVO_SEM_TEMPLATE = "Cobrar emissor pelo envio do template de medição/energia (ou colocar o template na pasta em 02)"


def template_pelo_conteudo(reader, anexos_obj, dir_trabalho: Path) -> str:
    """Nome do .xlsx do e-mail que é template de energia pelo conteúdo (mesmo critério do gatekeeper); '' se nenhum.
    Um .xlsx válido com nome fora do padrão (sem "template", ou com "provisória") não pode mandar o site para 02."""
    from bot.pipeline.gatekeeper import validar_pasta_site
    planilhas = [a for a in anexos_obj if Path(str(getattr(a, "FileName", "") or "")).suffix.lower() in (".xlsx", ".xlsm")]
    if not planilhas:
        return ""
    dir_trabalho = Path(dir_trabalho)
    dir_trabalho.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="triagem_template_", dir=dir_trabalho))
    try:
        reader.salvar_anexos(planilhas, tmp)
        with contextlib.redirect_stdout(io.StringIO()):
            res = validar_pasta_site(tmp)
        return res.template_path.name if res.valido and res.template_path else ""
    except Exception:
        return ""
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
