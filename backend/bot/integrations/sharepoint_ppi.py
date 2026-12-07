"""
Busca automática de PDFs de PPI para sites TIM COLLO no SharePoint (01 - Site Book).

Usa Microsoft Graph (client_credentials) com as credenciais compartilhadas da Winity
(%USERPROFILE%/.winity/azure_graph.json ou /opt/corp/configs/winity/azure_graph.json),
mantendo o fluxo padrão do Sytex intacto e aplicando proteção anti-âncora.
"""
from __future__ import annotations

import json
import os
import re
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import requests

SHAREPOINT_HOST = "oneinfraestrutura.sharepoint.com"
SHAREPOINT_SITE_PATH = "/sites/operations"
SITE_BOOK_REL_PATH = "Implantação/02 - Sites/01 - Site Book"


@dataclass
class ResultadoSharePointPPI:
    encontrado: bool
    caminho_local: Optional[Path] = None
    nome_arquivo: str = ""
    caminho_sharepoint: str = ""
    motivo: str = ""
    rejeitados: Tuple[str, ...] = ()


def _sem_acento(txt: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", txt or "") if unicodedata.category(c) != "Mn")


def _alnum(txt: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", _sem_acento(txt).upper())


def localizar_config_azure() -> Optional[Path]:
    candidatos = [
        os.environ.get("WINITY_AZURE_CONFIG", ""),
        "/opt/corp/configs/winity/azure_graph.json",
        "/data/db/azure_graph.json",
        str(Path.home() / ".winity" / "azure_graph.json"),
    ]
    for c in candidatos:
        if c and Path(c).is_file():
            return Path(c)
    return None


def extrair_base_e_collo(id_winity: str) -> Tuple[str, str]:
    """Ex.: 'SPLNS002_COLLO1' -> ('SPLNS002', '1'); 'SPMRP003_COLLO2' -> ('SPMRP003', '2')."""
    s = _sem_acento(id_winity).upper().strip()
    m_collo = re.search(r"COL{1,2}O\s*(\d*)", s)
    num_collo = m_collo.group(1) if m_collo else ""
    base = re.sub(r"[\s_\-]*COL{1,2}O\d*.*$", "", s)
    base = re.sub(r"[\s_\-]+[A-Z]$", "", base).strip("_- ")
    return base, num_collo


def subpasta_collo_compativel(nome_pasta: str, num_collo: str = "") -> bool:
    """Aceita apenas subpastas de COLLO TIM compatíveis (rejeita OLD, VIVO, CLARO e outro número de COLLO)."""
    s = _sem_acento(nome_pasta).upper().strip()
    tokens = set(re.findall(r"[A-Z0-9]+", s))
    if "OLD" in tokens or "VIVO" in tokens or "CLARO" in tokens:
        return False
    m_col = re.search(r"COL{1,2}O[\s_\-]*(\d*)", s)
    if not m_col:
        return False
    num_pasta = m_col.group(1)
    if num_collo and num_pasta and num_pasta != num_collo:
        return False
    return True


def avaliar_pdf_collo(
    nome_pdf: str,
    id_tim: str = "",
    num_collo: str = "",
) -> Tuple[bool, int, str]:
    """
    Avalia se um PDF encontrado em subpasta COLLO é realmente o PPI do COLLO (e não da âncora).
    Retorna (aceito, score, motivo_rejeicao).
    """
    nome_up = _sem_acento(nome_pdf).upper()
    if not nome_up.endswith(".PDF"):
        return False, -1, "não é PDF"

    for proibido in ("RFI", "GABINETE", "SONDAGEM", "CADEADO", "CONTRATO", "TEMPLATE", "MEMORIA CALCULO"):
        if re.search(rf"(?<![A-Z]){re.escape(proibido)}(?![A-Z])", nome_up):
            return False, -1, f"documento do tipo {proibido}, não é PPI"

    if not (re.search(r"(?<![A-Z])PPI(?![A-Z])", nome_up) or "PROJETO EXECUTIVO" in nome_up):
        return False, -1, "nome do arquivo não indica PPI"

    if "VIVO" in re.findall(r"[A-Z0-9]+", nome_up) or "CLARO" in re.findall(r"[A-Z0-9]+", nome_up):
        return False, -1, "arquivo identificado como VIVO/CLARO (âncora)"

    id_tim_up = _sem_acento(id_tim).upper().strip()
    id_tim_alnum = _alnum(id_tim_up)
    sufixo_tim = re.sub(r"^(?:S[NRTZ]|4G)-", "", id_tim_up)
    sufixo_alnum = _alnum(sufixo_tim)

    tem_id_tim = bool(id_tim_alnum and (id_tim_alnum in _alnum(nome_up) or (len(sufixo_alnum) >= 5 and sufixo_alnum in _alnum(nome_up))))
    m_collo_arq = re.search(r"COL{1,2}O[\s_\-]*(\d*)", nome_up)
    tem_collo = bool(m_collo_arq)

    if m_collo_arq and num_collo and m_collo_arq.group(1) and m_collo_arq.group(1) != num_collo:
        return False, -1, f"arquivo pertence ao COLLO {m_collo_arq.group(1)}, esperado COLLO {num_collo}"

    # Proteção anti-âncora (ex.: SPPSS001-A_SP4IP_PPI_Rev03.pdf dentro de COLLO 1 - TIM)
    if not tem_id_tim and not tem_collo:
        return False, -1, "arquivo sem ID TIM e sem indicação de COLLO no nome (provável PPI da âncora)"

    score = 0
    if tem_id_tim:
        score += 100
    if tem_collo:
        score += 40
    if "PPI" in nome_up:
        score += 20
    m_rev = re.search(r"REV[\s._\-]*(\d+)", nome_up)
    if m_rev:
        score += min(int(m_rev.group(1)), 99)
    return True, score, ""


class SharePointGraphClient:
    """Cliente mínimo de leitura do SharePoint via Microsoft Graph."""

    def __init__(self, config_path: Optional[Path] = None):
        self.config_path = config_path or localizar_config_azure()
        self._token: str = ""
        self._token_exp: float = 0.0
        self._drive_id: str = ""

    def _obter_token(self) -> str:
        if self._token and time.time() < self._token_exp - 60:
            return self._token
        if not self.config_path or not self.config_path.is_file():
            raise RuntimeError("Credenciais Azure Graph (azure_graph.json) não encontradas.")
        cfg = json.loads(self.config_path.read_text(encoding="utf-8"))
        resp = requests.post(
            f"https://login.microsoftonline.com/{cfg['tenant_id']}/oauth2/v2.0/token",
            data={
                "client_id": cfg["client_id"],
                "client_secret": cfg["client_secret"],
                "scope": "https://graph.microsoft.com/.default",
                "grant_type": "client_credentials",
            },
            timeout=20,
        )
        resp.raise_for_status()
        js = resp.json()
        self._token = js["access_token"]
        self._token_exp = time.time() + int(js.get("expires_in", 3599))
        return self._token

    def _get_json(self, url: str) -> Dict[str, Any]:
        tok = self._obter_token()
        r = requests.get(url, headers={"Authorization": f"Bearer {tok}"}, timeout=25)
        r.raise_for_status()
        return r.json()

    def drive_id(self) -> str:
        if self._drive_id:
            return self._drive_id
        site = self._get_json(f"https://graph.microsoft.com/v1.0/sites/{SHAREPOINT_HOST}:{SHAREPOINT_SITE_PATH}")
        drives = self._get_json(f"https://graph.microsoft.com/v1.0/sites/{site['id']}/drives").get("value", [])
        alvo = next(
            (d for d in drives if "Shared%20Documents" in d.get("webUrl", "") or d.get("name", "").lower() in ("documents", "documentos")),
            None,
        )
        if not alvo:
            raise RuntimeError("Drive 'Documents' não localizado no SharePoint Operations.")
        self._drive_id = alvo["id"]
        return self._drive_id

    def item_por_caminho(self, rel_path: str) -> Optional[Dict[str, Any]]:
        from urllib.parse import quote
        did = self.drive_id()
        tok = self._obter_token()
        url = f"https://graph.microsoft.com/v1.0/drives/{did}/root:/{quote(rel_path)}"
        r = requests.get(url, headers={"Authorization": f"Bearer {tok}"}, timeout=25)
        if r.status_code == 404:
            return None
        r.raise_for_status()
        return r.json()

    def listar_filhos(self, item_id: str) -> List[Dict[str, Any]]:
        did = self.drive_id()
        itens: List[Dict[str, Any]] = []
        url: Optional[str] = (
            f"https://graph.microsoft.com/v1.0/drives/{did}/items/{item_id}/children"
            "?$top=200&$select=id,name,folder,size,lastModifiedDateTime"
        )
        while url:
            js = self._get_json(url)
            itens.extend(js.get("value", []))
            url = js.get("@odata.nextLink")
        return itens

    def baixar_arquivo(self, item_id: str, destino: Path) -> Path:
        did = self.drive_id()
        tok = self._obter_token()
        url = f"https://graph.microsoft.com/v1.0/drives/{did}/items/{item_id}/content"
        r = requests.get(url, headers={"Authorization": f"Bearer {tok}"}, stream=True, timeout=60)
        r.raise_for_status()
        destino.parent.mkdir(parents=True, exist_ok=True)
        tmp = destino.with_suffix(destino.suffix + ".tmp")
        try:
            with tmp.open("wb") as f:
                for chunk in r.iter_content(chunk_size=65536):
                    if chunk:
                        f.write(chunk)
            os.replace(str(tmp), str(destino))
        except Exception:
            tmp.unlink(missing_ok=True)
            raise
        return destino


def buscar_ppi_collo_sharepoint(
    id_winity: str,
    id_tim: str,
    pasta_destino: Path,
    cliente: Optional[SharePointGraphClient] = None,
    log: Callable[[str], None] = print,
) -> ResultadoSharePointPPI:
    """
    Busca o PPI de um site TIM COLLO dentro da pasta da âncora no SharePoint (01 - Site Book).
    Nunca confunde com o PPI da âncora; se não houver PDF válido, retorna encontrado=False com motivo claro.
    """
    base_winity, num_collo = extrair_base_e_collo(id_winity)
    if not base_winity:
        return ResultadoSharePointPPI(False, motivo="ID Winity vazio para busca no SharePoint.")

    cli = cliente or SharePointGraphClient()
    pasta_site_sp = cli.item_por_caminho(f"{SITE_BOOK_REL_PATH}/{base_winity}")
    if not pasta_site_sp:
        book = cli.item_por_caminho(SITE_BOOK_REL_PATH)
        if book:
            for f in cli.listar_filhos(book["id"]):
                if "folder" in f and base_winity in _sem_acento(f["name"]).upper():
                    pasta_site_sp = f
                    break
    if not pasta_site_sp:
        return ResultadoSharePointPPI(False, motivo=f"Pasta da âncora '{base_winity}' não encontrada no Site Book.")

    candidatos_validos: List[Tuple[int, str, str, str, str]] = []
    rejeitados: List[str] = []

    def _varrer_subpasta_collo(item_id: str, caminho_atual: str, depth: int = 0) -> None:
        if depth > 2:
            return
        for it in cli.listar_filhos(item_id):
            nome = it["name"]
            cam = f"{caminho_atual}/{nome}"
            if "folder" in it:
                _varrer_subpasta_collo(it["id"], cam, depth + 1)
            elif nome.lower().endswith(".pdf"):
                ok, score, mot = avaliar_pdf_collo(nome, id_tim=id_tim, num_collo=num_collo)
                if ok:
                    candidatos_validos.append((score, it.get("lastModifiedDateTime", ""), it["id"], nome, cam))
                else:
                    rejeitados.append(f"{nome} ({mot})")

    for raiz_rel in (
        f"{SITE_BOOK_REL_PATH}/{pasta_site_sp['name']}/03 - Civil Works/1. PPI",
        f"{SITE_BOOK_REL_PATH}/{pasta_site_sp['name']}/03 - Civil Works/7. RELATÓRIOS e FOTOS",
    ):
        pasta_cw = cli.item_por_caminho(raiz_rel)
        if not pasta_cw:
            continue
        for sub in cli.listar_filhos(pasta_cw["id"]):
            if "folder" in sub and subpasta_collo_compativel(sub["name"], num_collo=num_collo):
                _varrer_subpasta_collo(sub["id"], f"{raiz_rel}/{sub['name']}")

    if not candidatos_validos:
        if rejeitados:
            motivo = f"PPI COLLO não localizado no SharePoint; arquivos descartados na pasta COLLO: {'; '.join(rejeitados[:3])}"
        else:
            motivo = f"Nenhuma subpasta/PDF de PPI COLLO localizado no SharePoint para {base_winity}."
        return ResultadoSharePointPPI(False, motivo=motivo, rejeitados=tuple(rejeitados))

    candidatos_validos.sort(key=lambda x: (x[0], x[1]), reverse=True)
    _, _, item_id_escolhido, nome_escolhido, caminho_sp = candidatos_validos[0]

    destino_arquivo = Path(pasta_destino) / nome_escolhido
    cli.baixar_arquivo(item_id_escolhido, destino_arquivo)
    log(f"[SHAREPOINT-PPI] PPI COLLO baixado de '{caminho_sp}' -> {destino_arquivo.name}")
    return ResultadoSharePointPPI(
        encontrado=True,
        caminho_local=destino_arquivo,
        nome_arquivo=nome_escolhido,
        caminho_sharepoint=caminho_sp,
        motivo="PPI COLLO obtido do SharePoint Site Book.",
        rejeitados=tuple(rejeitados),
    )
