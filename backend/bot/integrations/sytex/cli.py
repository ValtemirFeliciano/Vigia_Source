"""
Sytex CLI nesta máquina: instalar, entrar (login pessoal), atualizar e conferir o login.

Mesmo caminho do instalar-sytex-cli.bat (OneDrive/Documentos) e do projeto Verify:
- instalar: instalador oficial `irm https://cli.sytex.io/install.ps1 | iex` (grava o sytex.exe em %USERPROFILE%/.local/bin);
- entrar: `sytex login --organization Winity` abre o navegador; cada pessoa entra com a PRÓPRIA conta e o login
  fica no cofre do Windows daquele usuário (nada é gravado no projeto);
- conferir: `sytex whoami --output json` / `sytex doctor --output json` (só leitura).
Só biblioteca padrão: o verificador de ambiente usa este módulo antes de as dependências existirem.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Optional

ORGANIZACAO_PADRAO = "Winity"
INSTALADOR_OFICIAL = "irm https://cli.sytex.io/install.ps1 | iex"
_SEM_JANELA = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def localizar() -> Optional[str]:
    """SYTEX_EXE (.env), PATH ou %USERPROFILE%/.local/bin."""
    for cand in (os.environ.get("SYTEX_EXE"), shutil.which("sytex"),
                 str(Path.home() / ".local" / "bin" / "sytex.exe"), str(Path.home() / ".local" / "bin" / "sytex")):
        if cand and Path(cand).exists():
            return cand
    return None


def _rodar(args: list, timeout: int = 60) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, timeout=timeout, creationflags=_SEM_JANELA)


def _texto(r: subprocess.CompletedProcess) -> str:
    return ((r.stdout or b"") + (r.stderr or b"")).decode("utf-8", errors="replace").strip()


def status() -> dict:
    """{'instalado', 'caminho', 'logado', 'email', 'organizacao', 'versao_aviso', 'erro'} — só leitura."""
    info = {"instalado": False, "caminho": "", "logado": False, "email": "", "organizacao": "", "versao_aviso": "", "erro": ""}
    exe = localizar()
    if not exe:
        return info
    info.update(instalado=True, caminho=exe)
    try:
        r = _rodar([exe, "whoami", "--output", "json"])
        dados = json.loads((r.stdout or b"{}").decode("utf-8", errors="replace") or "{}") if r.returncode == 0 else {}
        if dados.get("email"):
            org = dados.get("organization") or {}
            info.update(logado=True, email=dados.get("email", ""),
                        organizacao=org.get("name", "") if isinstance(org, dict) else str(org))
        else:
            texto = _texto(r)
            try:  # o CLI responde {"error": {"message": "..."}} em JSON
                texto = json.loads(texto).get("error", {}).get("message", texto)
            except Exception:
                pass
            info["erro"] = " ".join(texto.split())[:200] or "sem sessão"
    except Exception as e:
        info["erro"] = str(e)[:200]
    try:
        r = _rodar([exe, "doctor", "--output", "json"])
        checks = json.loads((r.stdout or b"[]").decode("utf-8", errors="replace") or "[]")
        versao = next((c for c in checks if c.get("check") == "version"), None)
        if versao and not versao.get("ok"):
            info["versao_aviso"] = versao.get("detail", "versão desatualizada")
    except Exception:
        pass
    return info


def instalar(timeout_s: int = 600) -> str:
    """Roda o instalador oficial do Sytex CLI (PowerShell). Na 1ª execução o SmartScreen pode pedir confirmação."""
    r = _rodar(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", INSTALADOR_OFICIAL], timeout=timeout_s)
    if r.returncode != 0 or not localizar():
        raise RuntimeError(_texto(r)[-400:] or "o instalador terminou sem gravar o sytex.exe")
    return f"Sytex CLI instalado em {localizar()}"


def entrar(organizacao: str = ORGANIZACAO_PADRAO, timeout_s: int = 600) -> dict:
    """Login pessoal: abre a página do Sytex no navegador e espera a pessoa entrar com a conta dela."""
    exe = localizar()
    if not exe:
        raise RuntimeError("Sytex CLI não está instalado")
    r = _rodar([exe, "login", "--organization", organizacao], timeout=timeout_s)
    if r.returncode != 0:
        raise RuntimeError(_texto(r)[-300:] or "login não concluído")
    return status()


def atualizar(timeout_s: int = 300) -> str:
    exe = localizar()
    if not exe:
        raise RuntimeError("Sytex CLI não está instalado")
    r = _rodar([exe, "update"], timeout=timeout_s)
    # Tira as cores e as linhas "note:" (ex.: 403 do guia do hub), que não dizem nada sobre a atualização
    linhas = [l for l in re.sub(r"\x1b\[[0-9;]*m", "", _texto(r)).splitlines()
              if l.strip() and not l.strip().lower().startswith("note:")]
    if r.returncode != 0:
        raise RuntimeError(" ".join(linhas)[-300:] or "falha ao atualizar")
    versao = _texto(_rodar([exe, "--version"])).split()
    return f"Sytex CLI atualizado (versão {versao[-1]})" if versao else "Sytex CLI atualizado"
