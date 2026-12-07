"""
Núcleo compartilhado do Worker Vigia (Configurações, Logs, Filas, Cache, Idempotência e Concorrência).
Extraído para eliminar redundâncias (DRY), proteger contra Path Traversal e concorrência no FLY.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import sys
import threading
import time
from collections import deque
from contextlib import contextmanager
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Optional, List, Dict, Any, Tuple
from pydantic import BaseModel

from bot.pipeline import db_vigia as db
from bot.pipeline.espera_elaborar_kit import MARCADOR as MARCADOR_KIT

# ==============================================================
# 1. CAMINHOS E DIRETÓRIOS (Ponto B.2 e A.3)
# ==============================================================
FILA_ROOT = Path(os.environ.get("VIGIA_FILA_ROOT", "/data/fila_processamento"))
DIR_ENTRADA = FILA_ROOT / "01_Entrada"
DIR_PENDENCIAS = FILA_ROOT / "02_Pendencias"
DIR_PRONTO = FILA_ROOT / "03_Pronto_para_Envio"
DIR_CONCLUIDOS = FILA_ROOT / "04_Concluidos"

DIR_DB = Path(os.environ.get("VIGIA_DIR_DB", "/data/db"))

# Evita criar C:\data no Windows quando importado sem variáveis de ambiente de teste
if os.name != "nt" or "VIGIA_FILA_ROOT" in os.environ or "VIGIA_DIR_DB" in os.environ:
    for _d in (DIR_ENTRADA, DIR_PENDENCIAS, DIR_PRONTO, DIR_CONCLUIDOS, DIR_DB):
        try:
            _d.mkdir(parents=True, exist_ok=True)
        except Exception as _e:
            sys.stderr.write(f"[VIGIA-BOOT] Aviso ao criar diretório {_d}: {_e}\n")

ARQUIVO_CONFIG_VIGIA = DIR_DB / "config_vigia.json"
ARQUIVO_STATUS_VIGIA = DIR_DB / "status_vigia.json"
LOG_FILE = DIR_DB / "vigia.log"

# Ordem de precedência semântica: Concluídos > Pronto > Pendências > Entrada
FILAS_ORDENADAS: List[Tuple[Path, str]] = [
    (DIR_CONCLUIDOS, "04_Concluidos"),
    (DIR_PRONTO, "03_Pronto_para_Envio"),
    (DIR_PENDENCIAS, "02_Pendencias"),
    (DIR_ENTRADA, "01_Entrada"),
]

# Ordem cronológica das etapas para o Dashboard
FILAS_POR_ETAPA: List[Tuple[Path, str]] = [
    (DIR_ENTRADA, "01_Entrada"),
    (DIR_PENDENCIAS, "02_Pendencias"),
    (DIR_PRONTO, "03_Pronto_para_Envio"),
    (DIR_CONCLUIDOS, "04_Concluidos"),
]

# ==============================================================
# 2. SISTEMA DE LOGS ESTRUTURADOS (Ponto D.2)
# ==============================================================
LOG_BUFFER: deque = deque(maxlen=2000)


def registrar_log(
    nivel: str,
    origem: str,
    mensagem: str,
    operadora: str = "",
    site_id: str = "",
    extra: Optional[dict] = None,
) -> dict:
    agora = datetime.now()
    log_id = f"log_{int(time.time() * 1000)}_{len(LOG_BUFFER)}"
    item = {
        "id": log_id,
        "timestamp": agora.strftime("%H:%M:%S"),
        "data_hora": agora.strftime("%d/%m/%Y %H:%M:%S"),
        "nivel": (nivel or "INFO").upper(),
        "origem": (origem or "SISTEMA").upper(),
        "operadora": operadora.upper() if operadora else "",
        "site_id": site_id.upper() if site_id else "",
        "mensagem": str(mensagem),
        "extra": extra or {},
    }
    LOG_BUFFER.append(item)
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        linha_txt = (
            f"{item['data_hora']} [{item['nivel']}] "
            f"[{item['operadora'] or '-'}] [{item['origem']}] {item['mensagem']}\n"
        )
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(linha_txt)
    except Exception as e_log:
        sys.stderr.write(f"[LOG-FALLBACK] Falha ao gravar em {LOG_FILE}: {e_log}\n")
    return item


# ==============================================================
# 3. GRAVAÇÃO ATÔMICA E CONFIGURAÇÕES (Ponto B.2 e D.2)
# ==============================================================
_CONFIG_LOCK = threading.Lock()


def _escrever_json_atomico(caminho: Path, dados: dict) -> None:
    caminho.parent.mkdir(parents=True, exist_ok=True)
    tmp = caminho.with_suffix(f".tmp.{threading.get_ident()}")
    conteudo = json.dumps(dados, indent=2, ensure_ascii=False)
    tmp.write_text(conteudo, encoding="utf-8")
    os.replace(str(tmp), str(caminho))


CAIXAS_EMAIL_MAP = {
    "eder": "especialista@empresa.example",
    "oficial": "especialista@empresa.example",
    "pessoal": "especialista@empresa.example",
}


def resolver_email_caixa(caixa: Optional[str]) -> str:
    """Resolve o identificador de caixa da configuração para o endereço de e-mail no Graph."""
    val = str(caixa or "").strip()
    if val.lower() in CAIXAS_EMAIL_MAP:
        return CAIXAS_EMAIL_MAP[val.lower()]
    if "@" in val:
        return val
    return "especialista@empresa.example"


def carregar_config_vigia() -> dict:
    padrao = {
        "perfil": "vivo_tim_ndd",
        "caixa": "eder",
        "docu": "direto",
        "ndd": "autonomo",
        "elaborar_kit": True,
        "intervalo_min": 2,
        "horas_retroativas": 36,
    }
    if ARQUIVO_CONFIG_VIGIA.exists():
        try:
            dados = json.loads(ARQUIVO_CONFIG_VIGIA.read_text(encoding="utf-8"))
            if isinstance(dados, dict):
                padrao.update(dados)
        except Exception as e:
            registrar_log("ERRO", "CONFIG", f"Erro ao ler {ARQUIVO_CONFIG_VIGIA}: {e}. Usando configuração padrão.")
    try:
        padrao["horas_retroativas"] = max(1, int(padrao.get("horas_retroativas", 36)))
    except (ValueError, TypeError):
        registrar_log("WARN", "CONFIG", f"Valor inválido de horas_retroativas ({padrao.get('horas_retroativas')}); usando 36h.")
        padrao["horas_retroativas"] = 36
    return padrao


def salvar_config_vigia(cfg: dict) -> dict:
    with _CONFIG_LOCK:
        dados_atuais = carregar_config_vigia()
        if isinstance(cfg, dict):
            cfg_limpo = {k: v for k, v in cfg.items() if k not in ("ids_processados", "data_corte_iso")}
            dados_atuais.update(cfg_limpo)
        try:
            dados_atuais["horas_retroativas"] = max(1, int(dados_atuais.get("horas_retroativas", 36)))
        except (ValueError, TypeError):
            dados_atuais["horas_retroativas"] = 36
        _escrever_json_atomico(ARQUIVO_CONFIG_VIGIA, dados_atuais)
    registrar_log(
        "INFO",
        "CONFIG",
        f"Configurações atualizadas: NDD={dados_atuais.get('ndd')}, "
        f"DocuSign={dados_atuais.get('docu')}, JanelaRetroativa={dados_atuais.get('horas_retroativas')}h",
    )
    return dados_atuais


def carregar_status_vigia() -> bool:
    if ARQUIVO_STATUS_VIGIA.exists():
        try:
            dados = json.loads(ARQUIVO_STATUS_VIGIA.read_text(encoding="utf-8"))
            return bool(dados.get("ativo", True))
        except Exception as e:
            registrar_log("WARN", "CONFIG", f"Erro ao ler {ARQUIVO_STATUS_VIGIA}: {e}")
    return True


def salvar_status_vigia(ligar: bool) -> bool:
    with _CONFIG_LOCK:
        _escrever_json_atomico(ARQUIVO_STATUS_VIGIA, {"ativo": bool(ligar)})
    status_str = "LIGADO" if ligar else "DESLIGADO"
    registrar_log("INFO", "VIGIA", f"Status do Vigia alterado para: {status_str}")
    return bool(ligar)


# ==============================================================
# 4. CONCORRÊNCIA E SERIALIZAÇÃO DO FLY E TRIAGEM (Ponto C.3 e B.1)
# ==============================================================
FLY_LOCK = threading.RLock()
_PASTAS_FLY_LOCK = threading.Lock()
_PASTAS_FLY_ATIVAS: set[str] = set()

_EMAILS_LOCK = threading.Lock()
_EMAILS_EM_ANDAMENTO: set[str] = set()


@contextmanager
def trava_execucao_pasta_fly(pasta_nome: str):
    chave = Path(pasta_nome).name
    with _PASTAS_FLY_LOCK:
        if chave in _PASTAS_FLY_ATIVAS:
            raise RuntimeError(f"PASTA_EM_EXECUCAO:{chave}")
        _PASTAS_FLY_ATIVAS.add(chave)
    try:
        yield
    finally:
        with _PASTAS_FLY_LOCK:
            _PASTAS_FLY_ATIVAS.discard(chave)


@contextmanager
def trava_processamento_email(internet_message_id: str):
    """Impede que duas requisições simultâneas com o mesmo internet_message_id processem em paralelo."""
    chave = (internet_message_id or "").strip()
    if not chave:
        yield
        return
    with _EMAILS_LOCK:
        if chave in _EMAILS_EM_ANDAMENTO:
            raise RuntimeError(f"EMAIL_EM_ANDAMENTO:{chave}")
        _EMAILS_EM_ANDAMENTO.add(chave)
    try:
        yield
    finally:
        with _EMAILS_LOCK:
            _EMAILS_EM_ANDAMENTO.discard(chave)


# ==============================================================
# 5. LOCALIZAÇÃO E VARREDURA UNIFICADA DE FILAS (Ponto A.3)
# ==============================================================
def sanitizar_nome_item(nome: str) -> str:
    limpo = Path(nome or "").name.strip()
    if not limpo or limpo in (".", ".."):
        return ""
    return limpo


def localizar_pasta_nas_filas(pasta_nome: str) -> Optional[Tuple[Path, str]]:
    """Localiza uma pasta pelo nome nas 4 filas (ordem 04 -> 03 -> 02 -> 01) com proteção de Path Traversal."""
    nome_seguro = sanitizar_nome_item(pasta_nome)
    if not nome_seguro:
        return None
    raiz_resolvida = FILA_ROOT.resolve()
    for dir_fila, chave_etapa in FILAS_ORDENADAS:
        if not dir_fila.exists():
            continue
        candidato = (dir_fila / nome_seguro).resolve()
        if candidato.is_relative_to(raiz_resolvida) and candidato.is_dir():
            return candidato, chave_etapa
    return None


def localizar_pasta_por_message_id(internet_message_id: str) -> Optional[Tuple[Path, str]]:
    """Procura nas 4 filas qualquer pasta cujo metadados.json contenha o internet_message_id (cobre pastas renomeadas)."""
    msg_id = (internet_message_id or "").strip()
    if not msg_id:
        return None
    for dir_fila, chave_etapa in FILAS_ORDENADAS:
        if not dir_fila.exists():
            continue
        try:
            for p in dir_fila.iterdir():
                if not p.is_dir():
                    continue
                meta_arq = p / "metadados.json"
                if meta_arq.exists():
                    try:
                        dados = json.loads(meta_arq.read_text(encoding="utf-8"))
                        if isinstance(dados, dict) and (dados.get("internet_message_id") or "").strip() == msg_id:
                            return p, chave_etapa
                    except Exception:
                        continue
        except Exception:
            continue
    return None


def listar_nomes_pastas_filas() -> Tuple[List[str], List[str], List[str], List[str]]:
    """Retorna tupla (p_ent, p_pend, p_pro, p_con) ordenada com os nomes das pastas em cada fila."""
    def _listar(d: Path) -> List[str]:
        if not d.exists():
            return []
        try:
            return sorted(p.name for p in d.iterdir() if p.is_dir())
        except Exception as e:
            registrar_log("WARN", "FILAS", f"Falha ao listar diretório {d}: {e}")
            return []

    return (
        _listar(DIR_ENTRADA),
        _listar(DIR_PENDENCIAS),
        _listar(DIR_PRONTO),
        _listar(DIR_CONCLUIDOS),
    )


# ==============================================================
# 6. SALVAMENTO SEGURO DE ANEXOS (Ponto A.2)
# ==============================================================
def salvar_anexos_na_pasta(
    pasta: Path,
    anexos: list,
    operadora: str = "",
    site_id: str = "",
) -> List[str]:
    """Decodifica e grava anexos Base64 na pasta do site de forma atômica, validada e imune a Path Traversal."""
    pasta.mkdir(parents=True, exist_ok=True)
    pasta_resolvida = pasta.resolve()
    salvos: List[str] = []

    for a in anexos or []:
        nome_bruto = getattr(a, "nome", None) or (a.get("nome") if isinstance(a, dict) else "")
        b64_bruto = getattr(a, "conteudo_base64", None) or (a.get("conteudo_base64") if isinstance(a, dict) else "")
        nome_seguro = sanitizar_nome_item(nome_bruto or "")
        if not nome_seguro or not b64_bruto:
            continue

        try:
            destino = (pasta / nome_seguro).resolve()
            if not destino.is_relative_to(pasta_resolvida):
                registrar_log(
                    "ERRO",
                    "SEGURANCA",
                    f"Tentativa de Path Traversal bloqueada no anexo '{nome_bruto}'",
                    operadora=operadora,
                    site_id=site_id,
                )
                continue

            b64_limpo = "".join(str(b64_bruto).split())
            conteudo_bytes = base64.b64decode(b64_limpo, validate=True)
            tmp_arq = destino.with_suffix(destino.suffix + f".tmp.{threading.get_ident()}")
            tmp_arq.write_bytes(conteudo_bytes)
            os.replace(str(tmp_arq), str(destino))
            salvos.append(nome_seguro)
        except Exception as e:
            registrar_log(
                "WARN",
                "ANEXOS",
                f"Falha ao salvar anexo '{nome_seguro}' em {pasta.name}: {e}",
                operadora=operadora,
                site_id=site_id,
            )

    return salvos


# ==============================================================
# 7. RESOLUÇÃO UNIFICADA DE IDENTIFICADORES (Ponto A.4)
# ==============================================================
_RE_WINITY_ID = re.compile(r"^[A-Z]{5}\d{3}(?:COLLO\d*|_[A-Z])?$", re.IGNORECASE)
_RE_TIM_ID = re.compile(r"^(?:SN-[A-Z0-9]+|[1-9][A-Z]{2}-[A-Z0-9]+|T[A-Z]{2}[A-Z0-9]+|I[A-Z]{2}[A-Z0-9]+)$", re.IGNORECASE)
_RE_VIVO_ID = re.compile(r"^[A-Z]{2}[A-Z0-9]{3}$", re.IGNORECASE)
_RE_COLLO = re.compile(r"(?:^|[^a-zA-Z])COL{1,2}O\d*(?:[^a-zA-Z]|$)", re.IGNORECASE)


def ler_metadados_pasta(pasta: Path) -> dict:
    meta_json = pasta / "metadados.json"
    if not meta_json.exists():
        return {}
    try:
        dados = json.loads(meta_json.read_text(encoding="utf-8"))
        return dados if isinstance(dados, dict) else {}
    except Exception as e:
        registrar_log("WARN", "METADADOS", f"metadados.json inválido em {pasta.name}: {e}", site_id=pasta.name)
        return {}


def extrair_identificadores_site(pasta: Path, meta: Optional[dict] = None) -> Tuple[str, str, str, str]:
    """
    Resolve de forma consistente (operadora, id_winity, id_operadora, site_id)
    a partir de metadados.json e do nome da pasta, independente da ordem {winity}_{op} ou {op}_{winity}.
    """
    if meta is None:
        meta = ler_metadados_pasta(pasta)

    nome_pasta = pasta.name
    op = (meta.get("operadora") or "").strip().upper()
    if not op:
        if "TIM" in nome_pasta.upper() or "SN-" in nome_pasta.upper():
            op = "TIM"
        elif "CLARO" in nome_pasta.upper():
            op = "CLARO"
        else:
            op = "VIVO"

    id_winity = (meta.get("id_winity") or meta.get("id_detentora") or "").strip()
    id_operadora = (
        meta.get("id_vivo")
        or meta.get("id_tim")
        or meta.get("id_claro")
        or meta.get("id_operadora")
        or ""
    ).strip()

    if id_winity.upper() == "WINITY":
        id_winity = ""
    if id_operadora.upper() == "SITE":
        id_operadora = ""

    if not id_winity or not id_operadora:
        partes = [p for p in nome_pasta.split("_") if p and p.upper() not in ("SITE", "WINITY", "TIM", "VIVO")]
        if len(partes) >= 2:
            p0, p1 = partes[0], partes[-1]
            if len(partes) >= 3 and len(partes[1]) == 1 and partes[1].isalpha():
                p0 = f"{partes[0]}_{partes[1]}"

            if _RE_WINITY_ID.match(p0) or (len(partes[0]) == 8 and partes[0][:2].isalpha()):
                if not id_winity:
                    id_winity = p0
                if not id_operadora:
                    id_operadora = p1
            elif _RE_WINITY_ID.match(p1) or (len(p1) == 8 and p1[:2].isalpha()):
                if not id_winity:
                    id_winity = p1
                if not id_operadora:
                    id_operadora = p0
            elif _RE_VIVO_ID.match(p0) or _RE_TIM_ID.match(p0):
                if not id_operadora:
                    id_operadora = p0
                if not id_winity:
                    id_winity = p1
            elif _RE_VIVO_ID.match(p1) or _RE_TIM_ID.match(p1):
                if not id_operadora:
                    id_operadora = p1
                if not id_winity:
                    id_winity = p0
            else:
                if not id_winity:
                    id_winity = p0
                if not id_operadora:
                    id_operadora = p1

    site_id_meta = (meta.get("site_id") or "").strip()
    if site_id_meta.upper() in ("SITE", "WINITY"):
        site_id_meta = ""
    site_id = id_operadora or site_id_meta or id_winity or nome_pasta
    return op, id_winity, id_operadora, site_id


# ==============================================================
# 8. IDEMPOTÊNCIA COM RECONCILIAÇÃO DE FILAS (Ponto B.1)
# ==============================================================
def _pasta_email_ainda_existe(pasta_criada: Optional[str], internet_message_id: str) -> bool:
    """Verifica se a pasta vinculada ao e-mail ainda existe pelo nome original ou (se renomeada) pelo internet_message_id."""
    if pasta_criada:
        if localizar_pasta_nas_filas(Path(pasta_criada).name) is not None:
            return True
    if internet_message_id and localizar_pasta_por_message_id(internet_message_id) is not None:
        return True
    return False


def verificar_email_ja_processado(internet_message_id: str) -> Optional[Dict[str, Any]]:
    """
    Verifica se o internet_message_id já foi processado no SQLite.
    Se o registro apontar para uma pasta que o operador excluiu manualmente de todas as 4 filas
    (e não apenas renomeou), marca como 'LIBERADO_REPROCESSO' preservando o histórico e permite reprocessar.
    """
    msg_id = (internet_message_id or "").strip()
    if not msg_id:
        return None

    reg = db.obter_email_processado(msg_id)
    if not reg:
        return None

    decisao = (reg.get("decisao_triagem") or "").upper()
    if decisao == "LIBERADO_REPROCESSO":
        return None
    if decisao in ("IGNORADO", "FORA_DE_ESCOPO", "ERRO") and not reg.get("pasta_criada"):
        return reg

    pasta_criada = reg.get("pasta_criada")
    if pasta_criada:
        if not _pasta_email_ainda_existe(pasta_criada, msg_id):
            db.marcar_email_reprocessavel(msg_id)
            return None

    return reg


def listar_ids_ativos_processados(limite: int = 500) -> List[str]:
    """
    Leitura pura (sem DELETE/UPDATE em GET): retorna os internet_message_id já processados
    cujas pastas continuam ativas (por nome ou por metadados.json) ou que foram descartados/erro.
    """
    registros = db.listar_emails_processados(limite=limite)
    ativos: List[str] = []
    for r in registros:
        mid = (r.get("internet_message_id") or "").strip()
        if not mid:
            continue
        decisao = (r.get("decisao_triagem") or "").upper()
        if decisao == "LIBERADO_REPROCESSO":
            continue
        if decisao in ("IGNORADO", "FORA_DE_ESCOPO", "ERRO") and not r.get("pasta_criada"):
            ativos.append(mid)
            continue
        pasta_criada = r.get("pasta_criada")
        if pasta_criada:
            if _pasta_email_ainda_existe(pasta_criada, mid):
                ativos.append(mid)
        else:
            ativos.append(mid)
    return ativos


# ==============================================================
# 9. MODELOS PYDANTIC PADRONIZADOS (Ponto D.3 e B.4)
# ==============================================================
class AnexoTriagem(BaseModel):
    nome: str
    conteudo_base64: str


class TriagemRequest(BaseModel):
    internet_message_id: Optional[str] = ""
    conversation_id: Optional[str] = ""
    assunto: str
    remetente: Optional[str] = ""
    data_envio: Optional[str] = ""
    corpo: Optional[str] = ""
    anexos: List[AnexoTriagem] = []


class TriagemResponse(BaseModel):
    status: str
    operadora: str = ""
    site_id: str = ""
    id_winity: str = ""
    pasta: str = ""
    motivo: str = ""
    internet_message_id: str = ""


class SiteLoteItem(BaseModel):
    id_winity: str
    id_operadora: str


class ExecutarLoteRequest(BaseModel):
    operadora: str
    etapa: Optional[str] = "pastas"
    modo: Optional[str] = "direto"
    sites: List[SiteLoteItem]


# ==============================================================
# 10. TRATAMENTO UNIFICADO "SEM ID NÃO SOME" E TIM (Ponto A.1 e D.1)
# ==============================================================
def criar_pendencia_sem_id(
    operadora: str,
    req: TriagemRequest,
    motivo: str,
    acao: str,
    marcador_arquivo: str,
) -> TriagemResponse:
    """Cria pasta em 02_Pendencias quando e-mail Vivo ou TIM não possui ID identificável."""
    op = operadora.upper()
    if req.internet_message_id and req.internet_message_id.strip():
        sufixo = hashlib.sha1(req.internet_message_id.strip().encode("utf-8")).hexdigest()[:8].upper()
    else:
        sufixo = datetime.now().strftime("%Y%m%d_%H%M%S")

    nome_pasta_pend = f"SITE_{op}_{sufixo}"
    pasta_pend = DIR_PENDENCIAS / nome_pasta_pend
    salvar_anexos_na_pasta(pasta_pend, req.anexos, operadora=op, site_id=nome_pasta_pend)

    chave_id_op = "id_tim" if op == "TIM" else "id_vivo"
    meta = {
        "operadora": op,
        chave_id_op: "",
        "id_winity": "",
        "assunto": req.assunto,
        "remetente": req.remetente or "",
        "data_envio": req.data_envio or "",
        "internet_message_id": req.internet_message_id or "",
        "conversation_id": req.conversation_id or "",
        "status_email": f"Submissão {op} sem ID",
        "tipo_pendencia": "ID",
        "motivo_bloqueio": motivo,
        "acao_recomendada": acao,
    }
    _escrever_json_atomico(pasta_pend / "metadados.json", meta)
    (pasta_pend / marcador_arquivo).write_text(f"{motivo}\n{acao}\n", encoding="utf-8")

    db.registrar_email({
        "internet_message_id": req.internet_message_id,
        "conversation_id": req.conversation_id,
        "remetente": req.remetente,
        "assunto": req.assunto,
        "data_envio": req.data_envio,
        "operadora": op,
        "site_id": nome_pasta_pend,
        "id_winity": "",
        "status_email": f"Submissão {op} sem ID",
        "decisao_triagem": "PENDENCIA_SEM_ID",
        "pasta_criada": str(pasta_pend),
        "motivo_descarte": motivo,
    })

    invalidar_cache_painel()
    registrar_log(
        "WARN",
        "TRIAGEM",
        f"Site {op} sem ID no assunto nem no corpo: movido para 02_Pendencias ({nome_pasta_pend})",
        operadora=op,
        site_id=nome_pasta_pend,
    )
    return TriagemResponse(
        status="PENDENCIA",
        operadora=op,
        site_id=nome_pasta_pend,
        pasta=str(pasta_pend),
        motivo=motivo,
        internet_message_id=req.internet_message_id or "",
    )


ARQUIVO_RETRY_NDD = ".ndd_forge_retry.json"
ATRASOS_RETRY_NDD_SEG = (600, 1800, 7200)  # 10 min, 30 min e 2h (3 tentativas)
_ROTULOS_ATRASO_NDD = {600: "10 min", 1800: "30 min", 7200: "2h"}


def _tem_planilha_ndd(pasta_site: Path) -> bool:
    """Retorna True se a pasta já possuir uma planilha [NDD] válida."""
    if not pasta_site.exists():
        return False
    return any(
        f.is_file() and not f.name.startswith((".", "~")) and f.name.upper().startswith("[NDD]")
        for f in pasta_site.iterdir()
    )


def _localizar_pdf_ppi_pasta(pasta_site: Path) -> Optional[Path]:
    """Localiza o PDF do PPI na pasta do site (prioriza subpastas de candidato, depois raiz sem 'RFI')."""
    if not pasta_site.exists():
        return None
    candidatos_sub = []
    for sub in sorted(pasta_site.iterdir()):
        if sub.is_dir() and not sub.name.startswith("."):
            for pdf in sorted(sub.rglob("*.pdf")):
                if pdf.is_file():
                    candidatos_sub.append(pdf)
    if candidatos_sub:
        nao_rfi = [p for p in candidatos_sub if "RFI" not in p.name.upper()]
        return nao_rfi[0] if nao_rfi else candidatos_sub[0]

    pdfs_raiz = [
        f for f in sorted(pasta_site.iterdir())
        if f.is_file() and f.suffix.lower() == ".pdf" and "RELATORIO DE RFI" not in f.name.upper() and "RELATÓRIO DE RFI" not in f.name.upper()
    ]
    if pdfs_raiz:
        preferidos = [p for p in pdfs_raiz if any(k in p.name.upper() for k in ("PROJETO", "PPI", "EXECUTIVO"))]
        return preferidos[0] if preferidos else pdfs_raiz[0]
    return None


def formatar_data_rfi_br(data_raw: Optional[str]) -> str:
    """Converte data/hora do e-mail (ISO UTC ou DD/MM/AAAA) para DD/MM/AAAA no fuso de Brasília (UTC-3)."""
    if not data_raw:
        return ""
    s = str(data_raw).strip()
    if not s or s == "-":
        return ""
    dt = converter_para_datetime(s)
    if dt:
        if dt.tzinfo is None and "T" in s.upper():
            dt = dt.replace(tzinfo=timezone.utc)
        if dt.tzinfo is not None:
            dt = dt.astimezone(timezone(timedelta(hours=-3)))
        return dt.strftime("%d/%m/%Y")
    return s


def _carregar_metadados_retry(pasta_site: Path) -> Tuple[str, str, str, str]:
    """Extrai (tipo, id_tim, id_parceira, data_rfi) de metadados.json para retry do NDD Forge."""
    meta = {}
    meta_path = pasta_site / "metadados.json"
    if meta_path.exists():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8", errors="ignore"))
        except Exception:
            meta = {}
    assunto = str(meta.get("assunto") or meta.get("email_assunto") or "")
    tipo = "collo" if _RE_COLLO.search(assunto) else "bts"
    id_tim = str(meta.get("id_tim") or meta.get("id_operadora") or meta.get("site_id") or "")
    id_parceira = str(meta.get("id_winity") or "WINITY")
    data_rfi = formatar_data_rfi_br(meta.get("data_envio") or meta.get("data_aprovacao_rfi") or "")
    return tipo, id_tim, id_parceira, data_rfi


def agendar_retry_ndd_forge(
    pasta_site: Path,
    arquivo_pdf: Optional[Path],
    tipo: str,
    id_tim: str,
    id_parceira: str,
    data_rfi: str,
    erro: str,
    tentativas_feitas: int = 0,
) -> None:
    """Agenda até 3 novas tentativas do NDD Forge (10 min, 30 min, 2h) após falha na geração."""
    retry_path = pasta_site / ARQUIVO_RETRY_NDD
    marcador_path = pasta_site / ".sem_ndd_docusign_bloqueado.txt"
    max_tent = len(ATRASOS_RETRY_NDD_SEG)

    if tentativas_feitas >= max_tent:
        marcador_txt = (
            f"PPI baixado, mas NDD Forge falhou após {tentativas_feitas} tentativas automáticas "
            f"(10m, 30m, 2h) — último erro: {erro}. Aguardando NDD manual."
        )
        marcador_path.write_text(marcador_txt, encoding="utf-8")
        _escrever_json_atomico(retry_path, {
            "tentativas": tentativas_feitas,
            "max_tentativas": max_tent,
            "esgotado": True,
            "proximo_retry_ts": None,
            "arquivo_pdf": str(arquivo_pdf) if arquivo_pdf else "",
            "tipo": tipo,
            "id_tim": id_tim,
            "id_parceira": id_parceira,
            "data_rfi": data_rfi,
            "ultimo_erro": erro,
        })
        registrar_log(
            "WARN",
            "TIM-NDDFORGE",
            f"Retries automáticos do NDD Forge esgotados ({tentativas_feitas}/{max_tent}) para {pasta_site.name}: {erro}",
            operadora="TIM",
            site_id=id_tim or pasta_site.name,
        )
        return

    atraso = ATRASOS_RETRY_NDD_SEG[tentativas_feitas]
    rotulo = _ROTULOS_ATRASO_NDD.get(atraso, f"{int(atraso // 60)} min")
    proximo_ts = time.time() + atraso
    proxima_num = tentativas_feitas + 1

    marcador_txt = (
        f"PPI baixado, mas NDD Forge falhou ({erro}). "
        f"Nova tentativa automática ({proxima_num}/{max_tent}) agendada em {rotulo}."
    )
    marcador_path.write_text(marcador_txt, encoding="utf-8")
    _escrever_json_atomico(retry_path, {
        "tentativas": tentativas_feitas,
        "max_tentativas": max_tent,
        "esgotado": False,
        "proximo_retry_ts": proximo_ts,
        "arquivo_pdf": str(arquivo_pdf) if arquivo_pdf else "",
        "tipo": tipo,
        "id_tim": id_tim,
        "id_parceira": id_parceira,
        "data_rfi": data_rfi,
        "ultimo_erro": erro,
    })
    registrar_log(
        "WARN",
        "TIM-NDDFORGE",
        f"NDD Forge falhou para {pasta_site.name} ({erro}). Retry {proxima_num}/{max_tent} agendado em {rotulo}.",
        operadora="TIM",
        site_id=id_tim or pasta_site.name,
    )


def listar_pastas_retry_ndd_pendentes(dir_pronto: Path) -> List[Path]:
    """Retorna pastas em 03_Pronto_para_Envio com retry automático do NDD Forge vencido."""
    if not dir_pronto.exists():
        return []
    agora = time.time()
    pendentes: List[Path] = []
    for pasta in sorted(dir_pronto.iterdir()):
        if not pasta.is_dir():
            continue
        marcador_path = pasta / ".sem_ndd_docusign_bloqueado.txt"
        retry_path = pasta / ARQUIVO_RETRY_NDD

        if _tem_planilha_ndd(pasta):
            marcador_path.unlink(missing_ok=True)
            retry_path.unlink(missing_ok=True)
            continue

        if not marcador_path.exists():
            retry_path.unlink(missing_ok=True)
            continue

        if not retry_path.exists():
            try:
                txt_marc = marcador_path.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                continue
            if "NDD Forge falhou" not in txt_marc and "Erro ao acionar NDD Forge" not in txt_marc:
                continue
            pdf_ppi = _localizar_pdf_ppi_pasta(pasta)
            if not pdf_ppi:
                continue
            tipo, id_tim, id_parceira, data_rfi = _carregar_metadados_retry(pasta)
            atraso = ATRASOS_RETRY_NDD_SEG[0]
            proximo_ts = marcador_path.stat().st_mtime + atraso
            _escrever_json_atomico(retry_path, {
                "tentativas": 0,
                "max_tentativas": len(ATRASOS_RETRY_NDD_SEG),
                "esgotado": False,
                "proximo_retry_ts": proximo_ts,
                "arquivo_pdf": str(pdf_ppi),
                "tipo": tipo,
                "id_tim": id_tim,
                "id_parceira": id_parceira,
                "data_rfi": data_rfi,
                "ultimo_erro": txt_marc.strip(),
            })

        try:
            estado = json.loads(retry_path.read_text(encoding="utf-8", errors="ignore"))
        except Exception:
            continue

        if estado.get("esgotado"):
            continue
        tentativas = int(estado.get("tentativas") or 0)
        max_tent = int(estado.get("max_tentativas") or len(ATRASOS_RETRY_NDD_SEG))
        proximo_ts = estado.get("proximo_retry_ts")
        if tentativas < max_tent and proximo_ts is not None and agora >= float(proximo_ts):
            pendentes.append(pasta)
    return pendentes


def executar_retry_ndd_pasta(pasta_site: Path) -> None:
    """Executa uma tentativa automática agendada do NDD Forge para uma pasta TIM."""
    if not pasta_site.exists():
        return
    marcador_path = pasta_site / ".sem_ndd_docusign_bloqueado.txt"
    retry_path = pasta_site / ARQUIVO_RETRY_NDD

    if _tem_planilha_ndd(pasta_site):
        marcador_path.unlink(missing_ok=True)
        retry_path.unlink(missing_ok=True)
        return
    if not retry_path.exists():
        return

    try:
        estado = json.loads(retry_path.read_text(encoding="utf-8", errors="ignore"))
    except Exception:
        return

    if estado.get("esgotado"):
        return

    cfg_tim = carregar_config_vigia()
    if cfg_tim.get("perfil") not in ("vivo_tim_ndd", "tim") or cfg_tim.get("ndd") == "manual":
        return

    tentativas = int(estado.get("tentativas") or 0)
    max_tent = int(estado.get("max_tentativas") or len(ATRASOS_RETRY_NDD_SEG))
    if tentativas >= max_tent:
        return

    pdf_str = str(estado.get("arquivo_pdf") or "")
    pdf_ppi = Path(pdf_str) if pdf_str and Path(pdf_str).exists() else _localizar_pdf_ppi_pasta(pasta_site)
    tipo = str(estado.get("tipo") or "bts")
    id_tim = str(estado.get("id_tim") or "")
    id_parceira = str(estado.get("id_parceira") or "WINITY")
    data_rfi = formatar_data_rfi_br(str(estado.get("data_rfi") or ""))
    site_log = id_tim or pasta_site.name

    if not pdf_ppi or not pdf_ppi.exists():
        agendar_retry_ndd_forge(
            pasta_site, None, tipo, id_tim, id_parceira, data_rfi,
            "PDF do PPI não encontrado para retry", tentativas_feitas=max_tent,
        )
        invalidar_cache_painel()
        return

    tentativa_num = tentativas + 1
    registrar_log(
        "INFO",
        "TIM-NDDFORGE",
        f"Executando retry automático {tentativa_num}/{max_tent} do NDD Forge para {pasta_site.name} ({pdf_ppi.name})...",
        operadora="TIM",
        site_id=site_log,
    )
    try:
        from bot.integrations.ndd_forge import gerar_ndd_na_pasta_site
        dec = gerar_ndd_na_pasta_site(
            pasta_site=pasta_site,
            arquivo_pdf=pdf_ppi,
            tipo=tipo,
            id_tim=id_tim,
            id_parceira=id_parceira,
            data_rfi=data_rfi,
            autonomo=(cfg_tim.get("ndd") == "autonomo"),
        )
        if dec.gerado:
            marcador_path.unlink(missing_ok=True)
            retry_path.unlink(missing_ok=True)
            registrar_log(
                "OK",
                "TIM-NDDFORGE",
                f"Retry {tentativa_num}/{max_tent} gerou planilha NDD com sucesso: {Path(dec.arquivo).name}",
                operadora="TIM",
                site_id=site_log,
            )
        else:
            agendar_retry_ndd_forge(
                pasta_site, pdf_ppi, tipo, id_tim, id_parceira, data_rfi,
                str(dec.erro or "Erro desconhecido"), tentativas_feitas=tentativa_num,
            )
    except Exception as e_ndd:
        agendar_retry_ndd_forge(
            pasta_site, pdf_ppi, tipo, id_tim, id_parceira, data_rfi,
            str(e_ndd), tentativas_feitas=tentativa_num,
        )
    invalidar_cache_painel()


def processar_fluxo_tim_triagem(
    req: TriagemRequest,
    pasta_destino: Path,
    nome_pasta: str,
    id_tim: Optional[str],
    id_winity: Optional[str],
    site_id_efetivo: str,
) -> TriagemResponse:
    """Executa a triagem de submissão inicial da TIM (NDD anexa, COLLO ou Sytex PPI + NDD Forge)."""
    msg_id = (req.internet_message_id or "").strip()
    corpo_txt = req.corpo or ""
    winity_id = id_winity or "WINITY"

    salvar_anexos_na_pasta(pasta_destino, req.anexos, operadora="TIM", site_id=site_id_efetivo)
    meta = {
        "operadora": "TIM",
        "id_tim": id_tim or "",
        "id_winity": id_winity or "",
        "site_id": site_id_efetivo,
        "assunto": req.assunto,
        "remetente": req.remetente or "",
        "data_envio": req.data_envio or "",
        "internet_message_id": msg_id,
        "conversation_id": req.conversation_id or "",
    }
    _escrever_json_atomico(pasta_destino / "metadados.json", meta)

    tem_ndd = any(
        f.is_file() and f.name.upper().startswith("[NDD]")
        for f in pasta_destino.iterdir()
    )
    if tem_ndd and (pasta_destino / ".sem_ndd_docusign_bloqueado.txt").exists():
        (pasta_destino / ".sem_ndd_docusign_bloqueado.txt").unlink(missing_ok=True)

    is_collo = bool(_RE_COLLO.search(f"{req.assunto} {corpo_txt}"))

    if is_collo:
        if not tem_ndd:
            from bot.integrations.ndd_forge.esteira import escolher_pdf_ppi, gerar_ndd_na_pasta_site
            from bot.integrations.sharepoint_ppi import buscar_ppi_collo_sharepoint

            pdf_ppi = escolher_pdf_ppi(pasta_destino)
            motivo_sp = ""
            if not pdf_ppi:
                registrar_log("INFO", "TIM-COLLO", f"Buscando PPI COLLO no SharePoint para {winity_id} ({id_tim or site_id_efetivo})...", operadora="TIM", site_id=site_id_efetivo)
                try:
                    res_sp = buscar_ppi_collo_sharepoint(winity_id, id_tim or site_id_efetivo, pasta_destino)
                    if res_sp.encontrado and res_sp.caminho_local:
                        pdf_ppi = res_sp.caminho_local
                        registrar_log("OK", "TIM-COLLO", f"PPI COLLO baixado do SharePoint: {res_sp.nome_arquivo}", operadora="TIM", site_id=site_id_efetivo)
                    else:
                        motivo_sp = res_sp.motivo
                except Exception as e_sp:
                    motivo_sp = f"erro ao consultar SharePoint ({e_sp})"

            cfg_tim = carregar_config_vigia()
            usar_ndd_forge = cfg_tim.get("perfil") in ("vivo_tim_ndd", "tim") and cfg_tim.get("ndd") != "manual"
            if pdf_ppi and usar_ndd_forge:
                try:
                    registrar_log("INFO", "TIM-NDDFORGE", f"Executando NDD Forge (COLLO) para {pdf_ppi.name}...", operadora="TIM", site_id=site_id_efetivo)
                    data_rfi_br = formatar_data_rfi_br(req.data_envio)
                    dec = gerar_ndd_na_pasta_site(
                        pasta_site=pasta_destino,
                        arquivo_pdf=pdf_ppi,
                        tipo="collo",
                        id_tim=id_tim or "",
                        id_parceira=winity_id or "",
                        data_rfi=data_rfi_br,
                        autonomo=(cfg_tim.get("ndd") == "autonomo"),
                    )
                    if dec.gerado:
                        (pasta_destino / ".sem_ndd_docusign_bloqueado.txt").unlink(missing_ok=True)
                        (pasta_destino / ARQUIVO_RETRY_NDD).unlink(missing_ok=True)
                        registrar_log("OK", "TIM-NDDFORGE", f"Planilha NDD COLLO gerada com sucesso: {Path(dec.arquivo).name}", operadora="TIM", site_id=site_id_efetivo)
                    else:
                        agendar_retry_ndd_forge(
                            pasta_site=pasta_destino,
                            arquivo_pdf=pdf_ppi,
                            tipo="collo",
                            id_tim=id_tim or "",
                            id_parceira=winity_id or "",
                            data_rfi=data_rfi_br,
                            erro=str(dec.erro or "Erro desconhecido"),
                            tentativas_feitas=0,
                        )
                except Exception as e_ndd:
                    agendar_retry_ndd_forge(
                        pasta_site=pasta_destino,
                        arquivo_pdf=pdf_ppi,
                        tipo="collo",
                        id_tim=id_tim or "",
                        id_parceira=winity_id or "",
                        data_rfi=formatar_data_rfi_br(req.data_envio),
                        erro=str(e_ndd),
                        tentativas_feitas=0,
                    )
            elif pdf_ppi:
                marcador_txt = f"Site TIM COLLO com PPI ({pdf_ppi.name}). Modo NDD Manual ativo — aguardando inclusão manual da planilha [NDD]."
                (pasta_destino / ".sem_ndd_docusign_bloqueado.txt").write_text(marcador_txt, encoding="utf-8")
                registrar_log("INFO", "TIM-COLLO", f"PPI COLLO salvo ({pdf_ppi.name}); NDD Manual configurada.", operadora="TIM", site_id=site_id_efetivo)
            else:
                marcador_txt = f"Site TIM COLLO sem NDD. {motivo_sp or 'Aguardando inclusão manual da planilha [NDD].'}"
                (pasta_destino / ".sem_ndd_docusign_bloqueado.txt").write_text(marcador_txt, encoding="utf-8")
                registrar_log("WARN", "TIM-COLLO", f"Site TIM COLLO sem NDD: {nome_pasta}. {motivo_sp}", operadora="TIM", site_id=site_id_efetivo)
        else:
            registrar_log("OK", "TRIAGEM", f"Site TIM COLLO com NDD anexo: {nome_pasta}", operadora="TIM", site_id=site_id_efetivo)
    elif not tem_ndd:
        registrar_log("INFO", "TIM-SYTEX", f"Consultando PPI no Sytex para {winity_id}...", operadora="TIM", site_id=site_id_efetivo)
        try:
            from bot.integrations.sytex.baixar_ppi import baixar_ppi
            codigo_busca = winity_id if winity_id != "WINITY" else site_id_efetivo
            res_ppi = baixar_ppi(codigo_site=codigo_busca, destino=str(pasta_destino), extrair_arquivo=True)
            if res_ppi.get("ok"):
                ppis = res_ppi.get("ppis", [])
                for ppi in ppis:
                    for p in (ppi.get("pdfs") or []):
                        p_path = Path(p)
                        if p_path.exists() and p_path.parent != pasta_destino:
                            try:
                                shutil.copy(str(p_path), str(pasta_destino))
                            except Exception as e_cp:
                                registrar_log("WARN", "TIM-SYTEX", f"Falha ao copiar PDF do PPI ({p_path.name}): {e_cp}", operadora="TIM", site_id=site_id_efetivo)

                letra_email_match = (
                    re.search(r"(?<![A-Z0-9])[A-Z]{5}\d{1,3}[_\-]([A-Z])(?=[_\s\-]|$)", req.assunto.upper())
                    or re.search(r"[_\-]([A-Z])$", (winity_id or "").upper())
                )
                letra_email = letra_email_match.group(1) if letra_email_match else ""
                letra_sytex = (ppis[0].get("candidato") or "").upper() if ppis else ""
                if letra_email and letra_sytex and letra_email != letra_sytex:
                    aviso_candidato = (
                        f"ATENÇÃO - CONFERIR CANDIDATO: o e-mail indica candidato {letra_email}, mas o PPI "
                        f"concluído no Sytex é do candidato {letra_sytex} (tarefa {ppis[0].get('tarefa')}). "
                        f"DocuSign bloqueado para conferência."
                    )
                    (pasta_destino / ".conferir_candidato_docusign_bloqueado.txt").write_text(aviso_candidato, encoding="utf-8")
                    registrar_log("WARN", "TIM-SYTEX", f"Divergência de candidato ({letra_email} vs {letra_sytex}). DocuSign bloqueado.", operadora="TIM", site_id=site_id_efetivo)

                registrar_log("OK", "TIM-SYTEX", f"PPI baixado do Sytex para {nome_pasta}. Iniciando NDD Forge...", operadora="TIM", site_id=site_id_efetivo)

                pdf_ppi = next(
                    (Path(p) for ppi in ppis for p in (ppi.get("pdfs") or [ppi.get("arquivo", "")])
                     if p and str(p).lower().endswith(".pdf") and Path(p).exists()),
                    None
                )
                cfg_tim = carregar_config_vigia()
                usar_ndd_forge = cfg_tim.get("perfil") in ("vivo_tim_ndd", "tim") and cfg_tim.get("ndd") != "manual"
                if not usar_ndd_forge:
                    marcador_txt = "PPI baixado do Sytex. Modo NDD Manual ativo nas configurações — aguardando inclusão manual da planilha [NDD]."
                    (pasta_destino / ".sem_ndd_docusign_bloqueado.txt").write_text(marcador_txt, encoding="utf-8")
                    registrar_log("INFO", "TIM-NDDFORGE", f"PPI baixado para {nome_pasta}; NDD Manual configurada (aguardando planilha [NDD]).", operadora="TIM", site_id=site_id_efetivo)
                elif pdf_ppi:
                    try:
                        from bot.integrations.ndd_forge import gerar_ndd_na_pasta_site
                        registrar_log("INFO", "TIM-NDDFORGE", f"Executando NDD Forge para {pdf_ppi.name}...", operadora="TIM", site_id=site_id_efetivo)
                        data_rfi_br = formatar_data_rfi_br(req.data_envio)
                        dec = gerar_ndd_na_pasta_site(
                            pasta_site=pasta_destino,
                            arquivo_pdf=pdf_ppi,
                            tipo="collo" if is_collo else "bts",
                            id_tim=id_tim or "",
                            id_parceira=winity_id or "",
                            data_rfi=data_rfi_br,
                            autonomo=(cfg_tim.get("ndd") == "autonomo"),
                        )
                        if dec.gerado:
                            (pasta_destino / ".sem_ndd_docusign_bloqueado.txt").unlink(missing_ok=True)
                            (pasta_destino / ARQUIVO_RETRY_NDD).unlink(missing_ok=True)
                            registrar_log("OK", "TIM-NDDFORGE", f"Planilha NDD gerada com sucesso pela IA: {Path(dec.arquivo).name}", operadora="TIM", site_id=site_id_efetivo)
                        else:
                            agendar_retry_ndd_forge(
                                pasta_site=pasta_destino,
                                arquivo_pdf=pdf_ppi,
                                tipo="collo" if is_collo else "bts",
                                id_tim=id_tim or "",
                                id_parceira=winity_id or "",
                                data_rfi=data_rfi_br,
                                erro=str(dec.erro or "Erro desconhecido"),
                                tentativas_feitas=0,
                            )
                    except Exception as e_ndd:
                        agendar_retry_ndd_forge(
                            pasta_site=pasta_destino,
                            arquivo_pdf=pdf_ppi,
                            tipo="collo" if is_collo else "bts",
                            id_tim=id_tim or "",
                            id_parceira=winity_id or "",
                            data_rfi=formatar_data_rfi_br(req.data_envio),
                            erro=str(e_ndd),
                            tentativas_feitas=0,
                        )
                else:
                    marcador_txt = "PPI baixado, mas nenhum PDF encontrado para gerar NDD. Aguardando NDD manual."
                    (pasta_destino / ".sem_ndd_docusign_bloqueado.txt").write_text(marcador_txt, encoding="utf-8")
                    registrar_log("WARN", "TIM-NDDFORGE", "PPI baixado sem PDF para o NDD Forge.", operadora="TIM", site_id=site_id_efetivo)
            else:
                marcador_txt = f"Aguardando PPI no Sytex e NDD ({res_ppi.get('erro')})."
                (pasta_destino / ".sem_ndd_docusign_bloqueado.txt").write_text(marcador_txt, encoding="utf-8")
                registrar_log("WARN", "TIM-SYTEX", f"PPI não encontrado no Sytex ({res_ppi.get('erro')}): {nome_pasta}", operadora="TIM", site_id=site_id_efetivo)
        except Exception as e:
            marcador_txt = f"Erro ao consultar Sytex: {e}. Aguardando NDD."
            (pasta_destino / ".sem_ndd_docusign_bloqueado.txt").write_text(marcador_txt, encoding="utf-8")
            registrar_log("WARN", "TIM-SYTEX", f"Falha ao chamar Sytex CLI: {e}", operadora="TIM", site_id=site_id_efetivo)
    else:
        registrar_log("OK", "TRIAGEM", f"Site TIM com NDD anexo recebido: {nome_pasta}", operadora="TIM", site_id=site_id_efetivo)

    db.registrar_email({
        "internet_message_id": msg_id,
        "conversation_id": req.conversation_id,
        "remetente": req.remetente,
        "assunto": req.assunto,
        "data_envio": req.data_envio,
        "operadora": "TIM",
        "site_id": site_id_efetivo,
        "id_winity": id_winity or "",
        "status_email": "TIM_PRONTO_ENVIO",
        "decisao_triagem": "PRONTO_ENVIO",
        "pasta_criada": str(pasta_destino),
        "motivo_descarte": None,
    })
    db.atualizar_site_esteira(
        site_id=site_id_efetivo,
        operadora="TIM",
        id_winity=id_winity or "",
        pasta_atual=str(pasta_destino),
        etapa_esteira="03_Pronto_para_Envio",
        situacao="Pronto para Envio (TIM)",
    )
    invalidar_cache_painel()
    return TriagemResponse(
        status="PRONTO_ENVIO",
        operadora="TIM",
        site_id=site_id_efetivo,
        id_winity=id_winity or "",
        pasta=str(pasta_destino),
        internet_message_id=msg_id,
    )


# ==============================================================
# 11. CACHE EM MEMÓRIA COM TTL CURTO PARA PAINEL WEB (Ponto C.1)
# ==============================================================
_CACHE_LOCK = threading.Lock()
_CACHE_PAINEL: Dict[str, Any] = {
    "dashboard_ts": 0.0,
    "dashboard_data": None,
    "tabela_ts": 0.0,
    "tabela_data": None,
}
CACHE_TTL_S = 5.0


def invalidar_cache_painel() -> None:
    with _CACHE_LOCK:
        _CACHE_PAINEL["dashboard_ts"] = 0.0
        _CACHE_PAINEL["dashboard_data"] = None
        _CACHE_PAINEL["tabela_ts"] = 0.0
        _CACHE_PAINEL["tabela_data"] = None


def converter_para_datetime(data_str: str) -> Optional[datetime]:
    """Converte strings de data/hora em formatos variados (ISO, DD/MM/AAAA, RFC, etc.) para datetime."""
    if not data_str:
        return None
    s = str(data_str).strip()
    if not s or s == "-":
        return None

    # 1. Se formato com barras (DD/MM/AAAA ou YYYY/MM/DD)
    if "/" in s:
        partes = s.split()
        data_part = partes[0]
        hora_part = partes[1] if len(partes) > 1 else "00:00"
        d_partes = data_part.split("/")
        if len(d_partes) == 3:
            dia, mes, ano = d_partes
            h_partes = hora_part.split(":")
            h = int(h_partes[0]) if len(h_partes) > 0 and h_partes[0].isdigit() else 0
            m = int(h_partes[1]) if len(h_partes) > 1 and h_partes[1].isdigit() else 0
            sec = int(h_partes[2]) if len(h_partes) > 2 and h_partes[2].isdigit() else 0
            if len(ano) == 4 and len(dia) <= 2:
                try:
                    return datetime(int(ano), int(mes), int(dia), h, m, sec)
                except Exception:
                    pass
            elif len(dia) == 4:
                try:
                    return datetime(int(dia), int(mes), int(ano), h, m, sec)
                except Exception:
                    pass

    # 2. ISO 8601 (fromisoformat)
    limpo = s.replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(limpo)
    except ValueError:
        pass

    # 3. Formatos strptime comuns
    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%d",
        "%d-%m-%Y %H:%M:%S",
        "%d-%m-%Y %H:%M",
        "%d-%m-%Y",
    ):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue

    return None


def formatar_data_hora(ts: Optional[float] = None, iso_str: str = "") -> str:
    try:
        if iso_str:
            dt = converter_para_datetime(iso_str)
            if dt:
                return dt.strftime("%d/%m/%Y %H:%M")
            s = str(iso_str).strip()
            if s and s != "-":
                return s[:16]
        elif ts:
            dt = datetime.fromtimestamp(ts)
            return dt.strftime("%d/%m/%Y %H:%M")
    except Exception as e:
        registrar_log("DEBUG", "FORMATADOR", f"Data inválida ({iso_str or ts}): {e}")
    return "-"


def construir_dashboard_dados() -> dict:
    agora = time.monotonic()
    with _CACHE_LOCK:
        if _CACHE_PAINEL["dashboard_data"] is not None and (agora - _CACHE_PAINEL["dashboard_ts"]) < CACHE_TTL_S:
            return _CACHE_PAINEL["dashboard_data"]

    pastas = {}
    for d, chave in FILAS_POR_ETAPA:
        lista_pastas = []
        if d.exists():
            try:
                diretorios = [x for x in d.iterdir() if x.is_dir()]
            except Exception as e:
                registrar_log("WARN", "DASHBOARD", f"Erro ao listar fila {chave}: {e}")
                diretorios = []

            for p in diretorios:
                try:
                    mtime = p.stat().st_mtime
                    arquivos = []
                    for f in p.iterdir():
                        if f.is_file():
                            try:
                                arquivos.append({
                                    "nome": f.name,
                                    "tamanho_kb": round(f.stat().st_size / 1024, 1),
                                })
                            except Exception as e_arq:
                                registrar_log("DEBUG", "DASHBOARD", f"Erro stat arquivo {f.name}: {e_arq}")
                    lista_pastas.append({
                        "pasta_nome": p.name,
                        "mtime": mtime,
                        "arquivos": arquivos,
                    })
                except Exception as e_p:
                    registrar_log("DEBUG", "DASHBOARD", f"Erro ao ler pasta {p.name}: {e_p}")
                    continue
            lista_pastas.sort(key=lambda x: x.get("mtime", 0), reverse=True)
            for item in lista_pastas:
                item.pop("mtime", None)
        pastas[chave] = lista_pastas

    resultado = {"pastas": pastas, "timestamp": datetime.now().isoformat()}
    with _CACHE_LOCK:
        _CACHE_PAINEL["dashboard_ts"] = time.monotonic()
        _CACHE_PAINEL["dashboard_data"] = resultado
    return resultado


_PRIORIDADE_MARCADORES = (
    ".aguardando_elaborar_kit_docusign_bloqueado.txt",
    ".sem_frente_no_fly.txt",
    ".bloqueado_nao_liberar_rfi.txt",
    ".sem_template_energia.txt",
    ".aguardando_template.txt",
    ".sem_id_vivo.txt",
    ".sem_id_tim.txt",
    ".conferir_candidato_docusign_bloqueado.txt",
    ".conferir_ndd_docusign_bloqueado.txt",
    ".sem_ndd_docusign_bloqueado.txt",
    ".sem_rfi_docusign_bloqueado.txt",
    ".rfi_outro_site_docusign_bloqueado.txt",
    ".erro_docusign_bloqueado.txt",
    ".pendencia_docusign.txt",
)

_RE_ESTAGIO_ATUAL = re.compile(
    r"\(atual:\s*'([^']+)'\)|Est[aá]gio(?:\s+Detectado\s+no\s+FLY|\s+no\s+FLY)?\s*:\s*([^\n(]+)",
    re.IGNORECASE,
)
_RE_ESTAGIO_FLY = re.compile(r"est[aá]gio\s+'([^']+)'", re.IGNORECASE)
_RE_RUIDO_FORGE = re.compile(
    r"\s*gerada automaticamente pelo NDD Forge\s*\([^\n]*\)\.?",
    re.IGNORECASE,
)


def _selecionar_marcador_principal(marcadores: List[Path]) -> Optional[Path]:
    if not marcadores:
        return None
    por_nome = {m.name: m for m in marcadores}
    for nome in _PRIORIDADE_MARCADORES:
        if nome in por_nome:
            return por_nome[nome]
    return sorted(marcadores, key=lambda m: m.name)[0]


def normalizar_detalhe_esteira(
    chave_etapa: str,
    marcador_nome: str = "",
    texto_bruto: str = "",
    tem_energia_cliente: bool = False,
) -> Tuple[str, str, str]:
    """Retorna (ultimo_detalhe_curto, detalhe_completo, estagio_fly) padronizados para tabela e gaveta."""
    bruto = (texto_bruto or "").strip()
    low = bruto.lower()
    m_est = _RE_ESTAGIO_ATUAL.search(bruto) or _RE_ESTAGIO_FLY.search(bruto)
    estagio_fly = ""
    if m_est:
        estagio_fly = next((g.strip(" '\"") for g in m_est.groups() if g and g.strip()), "")

    detalhe_completo = _RE_RUIDO_FORGE.sub(" gerada automaticamente.", bruto).strip()

    if marcador_nome == ".aguardando_elaborar_kit_docusign_bloqueado.txt":
        if any(k in low for k in ("cancelad", "desconhecido", "duplicad")):
            return "Conferir processo no FLY", detalhe_completo or "Conferir processo no FLY.", estagio_fly
        return "Lançado no FLY — Elaborar Kit", detalhe_completo or "Lançado no FLY — aguardando estágio 'Elaborar Kit'.", estagio_fly
    if marcador_nome == ".sem_frente_no_fly.txt":
        return "Sem frente no FLY", detalhe_completo or "Aguardando estágio 'Liberar RFI' no FLY.", estagio_fly
    if marcador_nome == ".bloqueado_nao_liberar_rfi.txt":
        return "Conferir processo no FLY", detalhe_completo or "Processo bloqueado no FLY.", estagio_fly
    if marcador_nome in (".sem_template_energia.txt", ".aguardando_template.txt"):
        return "Sem template de energia", detalhe_completo or "Falta template de medição/energia (.xlsx).", estagio_fly
    if marcador_nome in (".sem_id_vivo.txt", ".sem_id_tim.txt"):
        return "Sem ID da operadora", detalhe_completo or "E-mail sem ID da operadora identificado.", estagio_fly
    if marcador_nome == ".conferir_candidato_docusign_bloqueado.txt":
        return "Conferir candidato divergente", detalhe_completo or "Candidato divergente entre e-mail e Sytex.", estagio_fly
    if marcador_nome == ".conferir_ndd_docusign_bloqueado.txt":
        return "Conferir NDD gerada", detalhe_completo or "NDD gerada para conferência.", estagio_fly
    if marcador_nome == ".sem_ndd_docusign_bloqueado.txt":
        if "collo" in low or "colo" in low:
            return "Site TIM COLLO sem NDD", detalhe_completo or "Site TIM COLLO sem NDD.", estagio_fly
        if "ppi" in low and "aguardando" in low:
            return "Aguardando PPI no Sytex", detalhe_completo or "Aguardando PPI no Sytex.", estagio_fly
        if any(k in low for k in ("retry", "próxima", "tentativa", "falha", "erro")):
            curto = "Falha no NDD Forge (em retry)" if ("retry" in low or "próxima" in low) else "Falha no NDD Forge (manual)"
            return curto, detalhe_completo or curto, estagio_fly
        return "PPI baixado — aguardando NDD", detalhe_completo or "PPI baixado — aguardando NDD.", estagio_fly
    if marcador_nome == ".sem_rfi_docusign_bloqueado.txt":
        return "Sem documento RFI oficial", detalhe_completo or "Documento RFI oficial não encontrado na pasta.", estagio_fly
    if marcador_nome == ".rfi_outro_site_docusign_bloqueado.txt":
        return "RFI de outro site na pasta", detalhe_completo or "Documento RFI pertence a outro site.", estagio_fly
    if marcador_nome in (".erro_docusign_bloqueado.txt", ".pendencia_docusign.txt"):
        return "Falha no envio DocuSign", detalhe_completo or "Falha ao enviar envelope no DocuSign.", estagio_fly

    if marcador_nome == ".movido_manual.txt":
        limpo = re.sub(r"\s+", " ", bruto.split("|")[0]).strip(" .—-")
        curto = (limpo[:34] + "…") if len(limpo) > 35 else (limpo or "Movido manualmente")
        return curto, detalhe_completo or curto, estagio_fly

    if not marcador_nome:
        if chave_etapa == "01_Entrada" and tem_energia_cliente:
            return "Energia: resp. do cliente", "Energia: responsabilidade do cliente — aguardando FLY.", estagio_fly
        if chave_etapa == "01_Entrada":
            return "Aguardando processamento no FLY", "Aguardando processamento no FLY.", estagio_fly
        if chave_etapa == "02_Pendencias":
            return "Retido no Gatekeeper", "Retido no Gatekeeper.", estagio_fly
        if chave_etapa == "03_Pronto_para_Envio":
            return "Pronto para DocuSign", "Pronto para assinatura (Aguardando DocuSign).", estagio_fly
        if chave_etapa == "04_Concluidos":
            if "ndd gerada automaticamente" in low:
                return "NDD gerada automaticamente", detalhe_completo or "NDD gerada automaticamente.", estagio_fly
            return "Concluído", detalhe_completo or "Processo finalizado com sucesso.", estagio_fly

    if "ndd gerada" in low:
        return "NDD gerada automaticamente", detalhe_completo, estagio_fly
    if "collo sem ndd" in low:
        return "Site TIM COLLO sem NDD", detalhe_completo, estagio_fly

    limpo = re.sub(r"\s*\((?:atual|est[aá]gio)[^)]*\)", "", detalhe_completo, flags=re.IGNORECASE).strip(" .—-")
    curto = (limpo[:34] + "…") if len(limpo) > 35 else (limpo or marcador_nome or "-")
    return curto, detalhe_completo or curto, estagio_fly


def construir_historico_tabela() -> List[dict]:
    agora = time.monotonic()
    with _CACHE_LOCK:
        if _CACHE_PAINEL["tabela_data"] is not None and (agora - _CACHE_PAINEL["tabela_ts"]) < CACHE_TTL_S:
            return _CACHE_PAINEL["tabela_data"]

    itens: List[dict] = []
    pastas_processadas: set[str] = set()

    nomes_etapas = {
        "01_Entrada": "01 · Entrada",
        "02_Pendencias": "02 · Pendências",
        "03_Pronto_para_Envio": "03 · Pronto Envio",
        "04_Concluidos": "04 · Concluídos",
    }

    situacoes_padrao = {
        "01_Entrada": "Em andamento",
        "02_Pendencias": "Erro",
        "03_Pronto_para_Envio": "Aguardando",
        "04_Concluidos": "Concluído",
    }

    ufs = "AC|AL|AP|AM|BA|CE|DF|ES|GO|MA|MT|MS|MG|PA|PB|PR|PE|PI|RJ|RN|RS|RO|RR|SC|SP|SE|TO"
    re_cid_uf = re.compile(rf"([A-Za-zÀ-ÿ\s]{{3,30}})[-_\s]+({ufs})(?:[^A-Za-z0-9]|$)")
    re_uf_solo = re.compile(rf"(?:^|[^A-Za-z0-9])({ufs})(?:[^A-Za-z0-9]|$)")

    for d, chave_etapa in FILAS_ORDENADAS:
        if not d.exists():
            continue

        try:
            diretorios = [x for x in d.iterdir() if x.is_dir()]
        except Exception as e:
            registrar_log("WARN", "TABELA", f"Erro ao listar {chave_etapa}: {e}")
            continue

        for p in diretorios:
            try:
                nome_pasta = p.name
                if nome_pasta in pastas_processadas:
                    continue
                pastas_processadas.add(nome_pasta)

                mtime = p.stat().st_mtime
                dt_formatada = formatar_data_hora(ts=mtime)

                meta = ler_metadados_pasta(p)
                op, id_winity, id_operadora, site_id = extrair_identificadores_site(p, meta)

                municipio = (meta.get("municipio") or "").strip()
                uf = (meta.get("uf") or "").strip()
                assunto = meta.get("assunto") or ""

                if not municipio or not uf:
                    texto_analise = f"{assunto} {nome_pasta}"
                    m_cid_uf = re_cid_uf.search(texto_analise)
                    if m_cid_uf:
                        if not municipio:
                            municipio = m_cid_uf.group(1).strip(" _-")
                        if not uf:
                            uf = m_cid_uf.group(2).upper()
                    else:
                        m_uf_solo = re_uf_solo.search(texto_analise)
                        if m_uf_solo and not uf:
                            uf = m_uf_solo.group(1).upper()

                if municipio and uf:
                    municipio_uf = f"{municipio}/{uf}"
                elif uf:
                    municipio_uf = uf
                elif municipio:
                    municipio_uf = municipio
                else:
                    municipio_uf = "-"

                data_envio = meta.get("data_envio")
                if data_envio:
                    dt_formatada = formatar_data_hora(iso_str=data_envio)

                situacao = situacoes_padrao.get(chave_etapa, "Aguardando")
                detalhe_bruto = ""
                marcador_nome = ""

                marcadores = (
                    list(p.glob(".*_bloqueado.txt"))
                    + list(p.glob(".sem_*.txt"))
                    + list(p.glob(".pendencia_*.txt"))
                    + list(p.glob(".bloqueado_*.txt"))
                )
                if not marcadores and (p / ".movido_manual.txt").exists():
                    marcadores = [p / ".movido_manual.txt"]
                marcador = _selecionar_marcador_principal(marcadores)
                if marcador is not None:
                    marcador_nome = marcador.name
                    try:
                        conteudo_m = marcador.read_text(encoding="utf-8").strip()
                        linhas_m = [ln.strip() for ln in conteudo_m.splitlines() if ln.strip()]
                        sit_linha = next((ln.split("Situação:", 1)[1].strip() for ln in linhas_m if ln.startswith("Situação:")), "")
                        if marcador_nome == ".conferir_ndd_docusign_bloqueado.txt":
                            itens_conf = []
                            em_conferir = False
                            for ln in linhas_m:
                                if ln.lower().startswith("conferir:"):
                                    em_conferir = True
                                    continue
                                if em_conferir:
                                    if ln.startswith("- "):
                                        itens_conf.append(ln[2:].strip())
                                    elif ln.lower().startswith("depois de conferir"):
                                        break
                            detalhe_bruto = "\n".join(f"• {i}" for i in itens_conf) if itens_conf else (sit_linha or (linhas_m[0] if linhas_m else marcador.name))
                        else:
                            detalhe_bruto = sit_linha or (linhas_m[0] if linhas_m else marcador.name)
                            est_extra = next((ln for ln in linhas_m if ln.lower().startswith("estágio")), "")
                            if est_extra and est_extra.lower() not in detalhe_bruto.lower():
                                detalhe_bruto = f"{detalhe_bruto} | {est_extra}"
                    except Exception:
                        detalhe_bruto = marcador.name
                    if chave_etapa == "01_Entrada":
                        situacao = "Aguardando"
                    elif chave_etapa == "02_Pendencias":
                        situacao = "Erro"
                    elif chave_etapa == "03_Pronto_para_Envio":
                        situacao = "Aguardando"
                else:
                    if chave_etapa == "01_Entrada":
                        situacao = "Em andamento"
                    elif chave_etapa == "02_Pendencias":
                        situacao = "Erro"
                    elif chave_etapa == "03_Pronto_para_Envio":
                        situacao = "Aguardando"
                    elif chave_etapa == "04_Concluidos":
                        situacao = "Concluído"

                detalhe, detalhe_completo, estagio_fly = normalizar_detalhe_esteira(
                    chave_etapa=chave_etapa,
                    marcador_nome=marcador_nome,
                    texto_bruto=detalhe_bruto,
                    tem_energia_cliente=(p / ".energia_responsabilidade_cliente.txt").exists(),
                )

                itens.append({
                    "id": f"{chave_etapa}_{nome_pasta}",
                    "data_hora": dt_formatada,
                    "operadora": op,
                    "site_id": site_id or nome_pasta,
                    "id_winity": id_winity or "-",
                    "id_operadora": id_operadora or "-",
                    "municipio_uf": municipio_uf,
                    "situacao": situacao,
                    "etapa_atual": nomes_etapas.get(chave_etapa, chave_etapa),
                    "ultimo_detalhe": detalhe,
                    "detalhe_completo": detalhe_completo,
                    "estagio_fly": estagio_fly,
                    "assunto": assunto,
                    "pasta_nome": nome_pasta,
                    "etapa_pasta": chave_etapa,
                })
            except Exception as e_item:
                registrar_log("WARN", "TABELA", f"Erro ao processar linha da pasta {p.name}: {e_item}")
                continue

    with _CACHE_LOCK:
        _CACHE_PAINEL["tabela_ts"] = time.monotonic()
        _CACHE_PAINEL["tabela_data"] = itens
    return itens


def construir_linha_tempo_site(pasta_nome: str) -> dict:
    """Constrói a linha do tempo auditável de um site consultando as 4 filas."""
    loc = localizar_pasta_nas_filas(pasta_nome)
    if not loc:
        return {"pasta": pasta_nome, "eventos": []}

    pasta_alvo, _ = loc
    eventos = []
    meta = ler_metadados_pasta(pasta_alvo)

    data_email = meta.get("data_envio")
    if data_email:
        dt_str = formatar_data_hora(iso_str=data_email)
        op = meta.get("operadora", "Operadora")
        rem = meta.get("remetente", "")
        eventos.append({
            "data_hora": dt_str,
            "etapa": "Entrada",
            "status": f"E-mail {op} recebido",
            "detalhe": f"Remetente: {rem}" if rem else "",
        })

    tem_energia = any("template" in f.name.lower() or "medidor" in f.name.lower() for f in pasta_alvo.iterdir() if f.is_file())
    if tem_energia:
        eventos.append({
            "data_hora": formatar_data_hora(ts=pasta_alvo.stat().st_mtime),
            "etapa": "Gatekeeper",
            "status": "Template de Energia validado",
            "detalhe": "Critérios técnicos atendidos",
        })
    elif (pasta_alvo / ".sem_template_energia.txt").exists():
        eventos.append({
            "data_hora": formatar_data_hora(ts=(pasta_alvo / ".sem_template_energia.txt").stat().st_mtime),
            "etapa": "Gatekeeper",
            "status": "Bloqueado: sem template de energia",
            "detalhe": "Retido em 02_Pendencias",
        })

    zip_sytex = list(pasta_alvo.glob("*PROJETO_EXECUTIVO*.zip")) + list(pasta_alvo.glob("*PROJETO EXECUTIVO*.pdf"))
    if zip_sytex:
        arq = zip_sytex[0]
        eventos.append({
            "data_hora": formatar_data_hora(ts=arq.stat().st_mtime),
            "etapa": "Sytex",
            "status": "PPI baixado com sucesso",
            "detalhe": arq.name,
        })

    xlsx_ndd = [f for f in pasta_alvo.iterdir() if f.is_file() and f.name.upper().startswith("[NDD]") and f.suffix.lower() == ".xlsx"]
    if xlsx_ndd:
        arq_ndd = xlsx_ndd[0]
        eventos.append({
            "data_hora": formatar_data_hora(ts=arq_ndd.stat().st_mtime),
            "etapa": "NDD Forge",
            "status": "Planilha [NDD] gerada pela IA",
            "detalhe": arq_ndd.name,
        })

    if (pasta_alvo / ".sem_frente_no_fly.txt").exists():
        arq_sf = pasta_alvo / ".sem_frente_no_fly.txt"
        try:
            det_sf = arq_sf.read_text(encoding="utf-8").strip().splitlines()[0]
            if det_sf.startswith("Situação:"):
                det_sf = det_sf.split("Situação:", 1)[1].strip()
        except Exception:
            det_sf = "Aguardando avanço da Vivo para 'Liberar RFI'"
        eventos.append({
            "data_hora": formatar_data_hora(ts=arq_sf.stat().st_mtime),
            "etapa": "FLY",
            "status": "Sem frente no FLY (anterior a 'Liberar RFI')",
            "detalhe": det_sf,
        })

    if (pasta_alvo / ".energia_responsabilidade_cliente.txt").exists():
        arq_cli = pasta_alvo / ".energia_responsabilidade_cliente.txt"
        eventos.append({
            "data_hora": formatar_data_hora(ts=arq_cli.stat().st_mtime),
            "etapa": "Operador",
            "status": "Energia definida como responsabilidade do cliente",
            "detalhe": "Dispensado template (.xlsx) · FLY preenche Tipo de Energia Instalada = Nenhum",
        })

    if (pasta_alvo / ".conferir_ndd_docusign_bloqueado.txt").exists():
        eventos.append({
            "data_hora": formatar_data_hora(ts=(pasta_alvo / ".conferir_ndd_docusign_bloqueado.txt").stat().st_mtime),
            "etapa": "Conferência",
            "status": "Aguardando conferência da NDD",
            "detalhe": "Para liberar, marque conferido no painel",
        })
    elif (pasta_alvo / MARCADOR_KIT).exists():
        arq_kit = pasta_alvo / MARCADOR_KIT
        try:
            txt_kit = arq_kit.read_text(encoding="utf-8")
            m_sit = re.search(r"^Situação:\s*(.*)$", txt_kit, re.MULTILINE)
            det_kit = m_sit.group(1).strip() if m_sit else "DocuSign retido até avanço da Vivo para 'Elaborar Kit'"
        except Exception:
            det_kit = "DocuSign retido até avanço da Vivo para 'Elaborar Kit'"
        eventos.append({
            "data_hora": formatar_data_hora(ts=arq_kit.stat().st_mtime),
            "etapa": "FLY",
            "status": "Aguardando estágio 'Elaborar Kit'",
            "detalhe": det_kit,
        })
    elif (pasta_alvo / ".elaborar_kit_conferido.txt").exists():
        arq_lib = pasta_alvo / ".elaborar_kit_conferido.txt"
        eventos.append({
            "data_hora": formatar_data_hora(ts=arq_lib.stat().st_mtime),
            "etapa": "FLY",
            "status": "Estágio 'Elaborar Kit' confirmado",
            "detalhe": "Liberado para envio ao DocuSign",
        })

    diag_log = FILA_ROOT / "05_Diagnostico" / f"docusign_{pasta_alvo.name}.log"
    if diag_log.exists():
        try:
            conteudo_log = diag_log.read_text(encoding="utf-8", errors="ignore")
            m_ja_env = re.search(r"Envelope\s+([a-f0-9\-]{36})\s+\|\s+status\s+(\w+)", conteudo_log)
            if m_ja_env:
                eventos.append({
                    "data_hora": formatar_data_hora(ts=diag_log.stat().st_mtime),
                    "etapa": "DocuSign",
                    "status": f"Já assinado no DocuSign ({m_ja_env.group(2)})",
                    "detalhe": f"Envelope {m_ja_env.group(1)} concluído anteriormente",
                })
        except Exception as e_diag:
            registrar_log("DEBUG", "LINHA-TEMPO", f"Falha ao ler log de diagnóstico DocuSign de {pasta_alvo.name}: {e_diag}")

    rfi_oficial = list(pasta_alvo.glob("*_RFI_V*.pdf")) + list(pasta_alvo.glob("NOTIFICAÇÃO*.pdf"))
    if rfi_oficial and any(f.name.endswith(".docusign_enviado.txt") for f in pasta_alvo.iterdir()):
        eventos.append({
            "data_hora": formatar_data_hora(ts=rfi_oficial[0].stat().st_mtime),
            "etapa": "DocuSign",
            "status": "Enviado com sucesso",
            "detalhe": "Envelope registrado",
        })

    return {"pasta": pasta_alvo.name, "eventos": eventos}
