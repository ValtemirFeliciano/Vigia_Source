"""DocuSign da Vivo só com o site em 'Elaborar Kit' no FLY (regra anunciada em 26/10/2026).

Chave DOCUSIGN_SO_EM_ELABORAR_KIT (ligada por padrão desde 30/10/2026; =false no .env desliga). Ligada:
  - depois do FLY a pasta fica em 03_Pronto_para_Envio com MARCADOR (o run_docusign.py não envia);
  - o vigia confere o estágio pela API do FLY (só leitura) a cada FLY_CONFERIR_KIT_MIN minutos:
      Aceitar Site / Revisar RFI          -> continua esperando
      Elaborar Kit ou depois / concluído  -> baixa o RFI do FLY se a pasta não tiver, grava LIBERADO e envia
      cancelado / antes do RFI            -> fica bloqueado para conferência
  - pastas com .sem_rfi_docusign_bloqueado.txt (site que chegou adiantado no FLY) entram na mesma conferência:
    o RFI que já está anexado no FLY é baixado. O DocuSign já recusa envio repetido (envelopes_com_assunto).
"""
from __future__ import annotations

import json
import re
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Optional

from bot.models import classificar_posicao_estagio_fly

MARCADOR = ".aguardando_elaborar_kit_docusign_bloqueado.txt"
LIBERADO = ".elaborar_kit_conferido.txt"
MARCADOR_SEM_RFI = ".sem_rfi_docusign_bloqueado.txt"
INDICE_ELABORAR_KIT = 8          # bot/models.py: 6 Aceitar Site, 7 Revisar RFI, 8 Elaborar Kit ...
ENVIAR, AGUARDAR, CONFERIR = "ENVIAR", "AGUARDAR", "CONFERIR"
RE_DOC_FLY = re.compile(r"RFI_V\d+|NOTIFICA[ÇC][ÃA]O DE CONCLUS[ÃA]O DE OBRA", re.IGNORECASE)


def ligado() -> bool:
    from bot import config
    return bool(getattr(config, "DOCUSIGN_SO_EM_ELABORAR_KIT", False))


def decidir(processo: Optional[dict]) -> tuple:
    """(ação, texto) pelo processo Site Novo Sharing do FLY."""
    if not processo:
        return CONFERIR, "processo Site Novo Sharing não encontrado no FLY"
    estagio = (processo.get("taskName") or "").strip()
    status = (processo.get("status") or "").strip().lower()
    if status.startswith("cancelad"):
        return CONFERIR, f"processo cancelado no FLY (estágio '{estagio}')"
    if status.startswith("conclu"):
        return ENVIAR, f"processo concluído no FLY (estágio '{estagio}')"
    zona, indice, _ = classificar_posicao_estagio_fly(estagio)
    if indice >= INDICE_ELABORAR_KIT:
        return ENVIAR, f"estágio '{estagio}'"
    if zona == "POS_LIBERAR_RFI":
        return AGUARDAR, f"estágio '{estagio}'"
    if zona in ("PRE_LIBERAR_RFI", "LIBERAR_RFI"):
        return CONFERIR, f"estágio '{estagio}' (antes do RFI liberado)"
    return AGUARDAR, f"estágio '{estagio}' (não mapeado)"


def _ler(caminho: Path) -> str:
    try:
        return caminho.read_text(encoding="utf-8")
    except Exception:
        return ""


def estagio_anotado(pasta: Path) -> str:
    """Última situação gravada no marcador (para registrar no histórico só quando muda)."""
    m = re.search(r"^Situação: (.*)$", _ler(Path(pasta) / MARCADOR), re.MULTILINE)
    return m.group(1).strip() if m else ""


def marcar_aguardando(pasta: Path, situacao: str = "aguardando a primeira conferência no FLY", conferir: bool = False):
    titulo = ("CONFERIR NO FLY - DOCUSIGN BLOQUEADO" if conferir
              else "AGUARDANDO 'ELABORAR KIT' NO FLY - DOCUSIGN BLOQUEADO")
    (Path(pasta) / MARCADOR).write_text(
        f"{titulo}\n"
        f"Situação: {situacao}\n"
        f"Conferido em: {datetime.now():%d/%m/%Y %H:%M:%S}\n"
        "O vigia confere o estágio pela API do FLY e envia sozinho quando o site chegar em 'Elaborar Kit'.\n",
        encoding="utf-8")


def liberado(pasta: Path) -> bool:
    return (Path(pasta) / LIBERADO).exists() and not (Path(pasta) / MARCADOR).exists()


def _metadados(pasta: Path) -> dict:
    try:
        return json.loads((Path(pasta) / "metadados.json").read_text(encoding="utf-8"))
    except Exception:
        return {}


def _eh_vivo(pasta: Path) -> bool:
    op = (_metadados(pasta).get("operadora") or "").upper()
    return op == "VIVO" or (not op and not any(f.name.upper().startswith("[NDD]") for f in Path(pasta).iterdir()))


def pastas_para_conferir(dir_pronto_envio: Path) -> list:
    """Pastas da Vivo em 03 esperando o estágio: com MARCADOR, ou com .sem_rfi (chegou adiantada) e ainda não liberada."""
    if not Path(dir_pronto_envio).exists():
        return []
    return [p for p in sorted(Path(dir_pronto_envio).iterdir()) if p.is_dir() and not liberado(p)
            and ((p / MARCADOR).exists() or ((p / MARCADOR_SEM_RFI).exists() and _eh_vivo(p)))]


def tem_documento_fly(pasta: Path) -> bool:
    return any(f.is_file() and RE_DOC_FLY.search(f.name) for f in Path(pasta).iterdir())


def _padronizar_collo(pasta: Path, rfi: Path) -> Path:
    """Mesmo nome que o orquestrador dá ao RFI de COLLO na pasta 3 (NOTIFICAÇÃO DE CONCLUSÃO DE OBRA_...)."""
    from bot.rules.document_naming import extrair_dados_site_para_docusign, gerar_nome_documento_docusign
    dados = extrair_dados_site_para_docusign(pasta)
    if dados.get("operadora") != "VIVO" or not dados.get("eh_collo"):
        return rfi
    nome = gerar_nome_documento_docusign(operadora="VIVO", id_operadora=dados.get("id_operadora", ""),
                                         id_winity=dados.get("id_winity", ""), municipio=dados.get("municipio", ""),
                                         eh_collo=True) + ".pdf"
    destino = pasta / nome
    if destino.exists():
        return rfi
    rfi.rename(destino)
    return destino


def conferir_pasta(api, pasta: Path) -> tuple:
    """Confere uma pasta no FLY (só leitura; o download do RFI anexado não cria nada no FLY).
    Retorna (ação, texto). ENVIAR deixa a pasta pronta: documento na pasta, LIBERADO gravado, bloqueios removidos."""
    from bot.integrations.fly_api.cliente import WORKFLOW_SITE_NOVO
    meta = _metadados(pasta)
    sigla = meta.get("id_vivo") or meta.get("id_operadora") or meta.get("site_id") or ""
    det = meta.get("id_detentora") or meta.get("id_winity") or ""
    if not sigla and not det:
        return CONFERIR, "metadados.json sem ID Vivo e sem ID Winity"
    _, procs = api.localizar(sigla, det)
    novos = [p for p in procs if p.get("workflowId") == WORKFLOW_SITE_NOVO]
    if len(novos) > 1:
        return CONFERIR, f"{len(novos)} processos Site Novo Sharing no FLY"
    acao, texto = decidir(novos[0] if novos else None)
    if acao != ENVIAR:
        return acao, texto
    if not tem_documento_fly(pasta):
        anexo = api.rfi_existente(novos[0]["processInstanceId"])
        if not anexo:
            return CONFERIR, f"{texto}, mas sem RFI (_RFI_Vnnn.pdf) anexado no FLY"
        conteudo = api.baixar_anexo(anexo["id"])
        if not conteudo.startswith(b"%PDF"):
            return CONFERIR, f"{texto}, mas o RFI anexado no FLY ({anexo.get('nomeArquivo')}) não é PDF"
        rfi = pasta / anexo["nomeArquivo"]
        rfi.write_bytes(conteudo)
        rfi = _padronizar_collo(pasta, rfi)
        texto += f"; RFI baixado do FLY: {rfi.name}"
    (pasta / LIBERADO).write_text(f"Liberado para o DocuSign em {datetime.now():%d/%m/%Y %H:%M:%S}: {texto}\n",
                                  encoding="utf-8")
    for nome in (MARCADOR, MARCADOR_SEM_RFI):
        try:
            (pasta / nome).unlink()
        except FileNotFoundError:
            pass
    return ENVIAR, texto


def conferir_pastas(pastas: list, abrir_api, registrar=None) -> list:
    """Abre a sessão do FLY uma vez e confere todas as pastas. abrir_api: context manager que devolve um FlyApi.
    registrar(pasta, ação, texto): chamado quando a situação muda (histórico). Devolve [(pasta, ação, texto)]."""
    resultados = []
    if not pastas:
        return resultados
    with abrir_api() as api:
        for pasta in pastas:
            antes = estagio_anotado(pasta)
            try:
                acao, texto = conferir_pasta(api, pasta)
            except Exception as e:
                # FLY instável / site não localizado: mantém como está e tenta na próxima conferência
                resultados.append((pasta, AGUARDAR, f"conferência falhou: {str(e)[:200]}"))
                continue
            if acao != ENVIAR:
                marcar_aguardando(pasta, texto, conferir=acao == CONFERIR)
            if registrar and (acao == ENVIAR or texto != antes):
                registrar(pasta, acao, texto)
            resultados.append((pasta, acao, texto))
    return resultados


@contextmanager
def sessao_fly(headless: bool = True):
    """FlyApi na mesma sessão que o motor de API usa (FLY_CDP_URL ou perfil .fly_profile)."""
    from playwright.sync_api import sync_playwright
    from bot.credenciais_fly import obter_credenciais_fly
    from bot.integrations.fly_api.cliente import FlyApi
    from bot.integrations.fly_api.fluxo import _abrir_pagina
    usuario, senha = obter_credenciais_fly()
    with sync_playwright() as p:
        page, fechar = _abrir_pagina(p, headless)
        try:
            yield FlyApi(page, usuario=usuario, senha=senha)
        finally:
            try:
                fechar()
            except Exception:
                pass


class Agenda:
    """Intervalo entre conferências (o ciclo do vigia é de 30 s; o FLY não precisa ser consultado tanto)."""

    def __init__(self, minutos: int):
        self.intervalo = max(1, minutos) * 60
        self.ultima: Optional[float] = None   # a primeira conferência é logo no primeiro ciclo

    def hora(self, agora: Optional[float] = None) -> bool:
        agora = time.time() if agora is None else agora
        if self.ultima is not None and agora - self.ultima < self.intervalo:
            return False
        self.ultima = agora
        return True
