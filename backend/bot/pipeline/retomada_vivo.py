"""Retomada das pastas da Vivo paradas em 02_Pendencias por falta do template de energia (pedido de 04/11/2026).

Antes, o site da Vivo sem template ia para 02 e só andava com um e-mail novo. Agora, quando alguém coloca o
template (.xlsx) na pasta em 02, o vigia confere com o gatekeeper e, se for um template válido, move a pasta para
01_Entrada e roda o FLY (e depois o DocuSign, com a regra do 'Elaborar Kit').

A pasta que espera o template ganha .aguardando_template.txt com a "assinatura" dos .xlsx que já estavam lá.
Só retoma quando os .xlsx mudam e o novo passa no gatekeeper: assim, pastas que estão em 02 por outro motivo
(Vivo rejeitou, sem frente no FLY, erro no FLY) e já tinham template nunca são mandadas ao FLY sozinhas.
"""
from __future__ import annotations

import contextlib
import io
import json
import sys
from pathlib import Path

MARCADOR = ".aguardando_template.txt"
# Energia de responsabilidade do cliente (pedido de 09/11/2026): não tem template. Alguém aperta "Responsabilidade
# cliente" no app; a pasta ganha este marcador, a retomada leva ao FLY e o gatekeeper manda Tipo de Energia = Nenhum.
MARCADOR_CLIENTE = ".energia_responsabilidade_cliente.txt"


def metadados(pasta: Path) -> dict:
    arq = Path(pasta) / "metadados.json"
    if not arq.exists():
        return {}
    try:
        return json.loads(arq.read_text(encoding="utf-8"))
    except Exception as e:
        sys.stderr.write(f"[RETOMADA-VIVO] Aviso ao ler metadados de {pasta}: {e}\n")
        return {}


def assinatura_xlsx(pasta: Path) -> str:
    partes = []
    for f in sorted(Path(pasta).rglob("*.xlsx")):
        if f.name.startswith(("~", ".")):
            continue
        try:
            st = f.stat()
            partes.append(f"{f.relative_to(pasta)}|{st.st_size}|{int(st.st_mtime)}")
        except Exception as e:
            sys.stderr.write(f"[RETOMADA-VIVO] Aviso stat {f}: {e}\n")
            continue
    return ";".join(partes)


def _bloqueio_proprio(pasta: Path) -> bool:
    """Marcadores de outro motivo (ex.: .sem_frente_no_fly.txt): a pasta não espera só o template."""
    for f in Path(pasta).iterdir():
        n = f.name.lower()
        if n in (MARCADOR, ".sem_template_energia.txt", MARCADOR_CLIENTE):
            continue
        if n.startswith(".") and (n.startswith(".sem_") or "bloque" in n or "conferir" in n):
            return True
    return False


def espera_template(pasta: Path, meta: dict = None) -> bool:
    """Pasta da Vivo em 02 cujo único impeditivo é o template de energia."""
    meta = meta if meta is not None else metadados(pasta)
    if (meta.get("operadora") or "").upper() != "VIVO":
        return False
    if "rejeit" in str(meta.get("status_email") or "").lower():
        return False
    if (meta.get("tipo_pendencia") or "ENERGIA").upper() != "ENERGIA":
        return False
    return not _bloqueio_proprio(pasta)


def marcar_espera(pasta: Path, assinatura: str = None) -> None:
    try:
        (Path(pasta) / MARCADOR).write_text(assinatura_xlsx(pasta) if assinatura is None else assinatura,
                                            encoding="utf-8")
    except Exception as e:
        sys.stderr.write(f"[RETOMADA-VIVO] Aviso ao gravar marcador em {pasta}: {e}\n")


def responsabilidade_cliente(pasta: Path) -> bool:
    return (Path(pasta) / MARCADOR_CLIENTE).exists()


def marcar_responsabilidade_cliente(pasta: Path, usuario: str = "", nota: str = "") -> Path:
    """Libera a pasta sem template: a energia é do cliente (FLY com Tipo de Energia = Nenhum)."""
    from datetime import datetime
    arq = Path(pasta) / MARCADOR_CLIENTE
    arq.write_text("ENERGIA DE RESPONSABILIDADE DO CLIENTE - sem template de energia\n"
                   f"Liberado em: {datetime.now():%d/%m/%Y %H:%M:%S}" + (f" por {usuario}" if usuario else "") + "\n"
                   "No FLY: Tipo de Energia Instalada = Nenhum (UC, medidor, concessionária e cedente em branco).\n"
                   + (f"Nota: {nota}\n" if nota else ""), encoding="utf-8")
    return arq


def template_valido(pasta: Path) -> bool:
    from bot.pipeline.gatekeeper import validar_pasta_site
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            return bool(validar_pasta_site(Path(pasta)).valido)
    except Exception as e:
        sys.stderr.write(f"[RETOMADA-VIVO] Aviso ao validar template em {pasta}: {e}\n")
        return False


def pastas_com_template(dir_pendencias: Path, validar=template_valido) -> list:
    """Pastas em 02 que esperavam o template e agora têm um válido. Marca as que passam a esperar."""
    aptas = []
    dir_pendencias = Path(dir_pendencias)
    if not dir_pendencias.exists():
        return aptas
    for pasta in sorted(p for p in dir_pendencias.iterdir() if p.is_dir()):
        if not espera_template(pasta):
            continue
        if responsabilidade_cliente(pasta):  # liberada no app: segue sem template
            aptas.append(pasta)
            continue
        assinatura = assinatura_xlsx(pasta)
        marcador = pasta / MARCADOR
        if not marcador.exists():
            # Pasta antiga, de antes desta regra: se já tem template válido, está em 02 por outro motivo
            if not (assinatura and validar(pasta)):
                marcar_espera(pasta, assinatura)
            continue
        try:
            anterior = marcador.read_text(encoding="utf-8").strip()
        except Exception as e:
            sys.stderr.write(f"[RETOMADA-VIVO] Aviso ao ler marcador {marcador}: {e}\n")
            anterior = ""
        if assinatura == anterior:
            continue
        if validar(pasta):
            aptas.append(pasta)
        else:
            marcar_espera(pasta, assinatura)  # .xlsx novo que não é template: não confere de novo a cada ciclo
    return aptas
