"""
Cliente Python do NDD Forge.

Não existe mais lógica de NDD em Python: este módulo só chama o CLI oficial do
NDD Forge (projeto TypeScript, empacotado em `ndd-forge-cli.mjs`) via Node.js e
lê a resposta JSON. Assim a regra de extração, as transformações e o
preenchimento do Excel são exatamente os mesmos do app web — um único código.

Contrato com o CLI (ver src/cli/ndd-forge-cli.ts no projeto NDD Forge):
  entrada : --pdf, --saida, --tipo bts|collo, --modo schema|livre, [--modelo], [--data-rfi dd/mm/aaaa]
            chave do Gemini pela variável de ambiente GEMINI_API_KEY
  saída   : stderr = log do pipeline | stdout = 1 linha JSON
  exit    : 0 ok | 1 argumentos | 2 extração | 3 Excel

Onde o CLI é procurado (primeiro que existir):
  1. parâmetro `cli_dir`
  2. variável de ambiente NDD_FORGE_CLI_DIR
  3. pasta `vendor/` ao lado deste arquivo
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

TIMEOUT_PADRAO_S = 420  # o CLI espera até 150s por tentativa no Gemini e tem retentativas em 503
# Modo de resposta da IA (= seletor LIVRE/SCHEMA do app). O robô usa SCHEMA: campos fixos e citação
# literal do PDF antes de cada valor. Para voltar ao LIVRE sem mexer no código: variável NDD_FORGE_MODO=livre
MODO_PADRAO = "schema"
# Falhas passageiras da IA (vale esperar e tentar de novo): sobrecarga 503, cota 429, erro interno 500,
# tempo esgotado e falha de rede. Textos vêm de descreverErroHttp/postGemini do NDD Forge (gemini.ts).
RE_IA_INDISPONIVEL = re.compile(r"\b(503|429|500)\b|sobrecarreg|tempo esgotado|falha de rede|overload|unavailable", re.IGNORECASE)


@dataclass
class ResultadoNdd:
    ok: bool
    arquivo: str = ""
    avisos: list[str] = field(default_factory=list)
    erro: str = ""
    etapa: str = ""          # argumentos | extracao | excel | ambiente | timeout
    dados: dict = field(default_factory=dict)
    modelo: str = ""
    modo: str = ""
    versao: str = ""
    log: str = ""            # stderr completo do CLI, para diagnóstico

    @property
    def ia_indisponivel(self) -> bool:
        """True quando falhou por indisponibilidade passageira da IA (503/429/500/timeout/rede): vale tentar de novo depois."""
        if self.ok:
            return False
        return self.etapa == "timeout" or (self.etapa in ("extracao", "inesperado") and bool(RE_IA_INDISPONIVEL.search(self.erro)))


def localizar_cli(cli_dir: Optional[str | Path] = None) -> Path:
    candidatos = [cli_dir, os.environ.get("NDD_FORGE_CLI_DIR"), Path(__file__).parent / "vendor"]
    for c in candidatos:
        if c and (Path(c) / "ndd-forge-cli.mjs").exists():
            return Path(c) / "ndd-forge-cli.mjs"
    raise FileNotFoundError(
        "ndd-forge-cli.mjs não encontrado (procurei em cli_dir, NDD_FORGE_CLI_DIR e vendor/). "
        "Gere com 'npm run build:cli' no projeto NDD Forge e rode o atualizador."
    )


def localizar_node() -> str:
    node = os.environ.get("NODE_EXE") or shutil.which("node")
    if not node:
        raise FileNotFoundError("Node.js não encontrado no PATH (ou defina NODE_EXE). Instale o Node 18+.")
    return node


def gerar_ndd(
    arquivo_pdf: str | Path,
    pasta_saida: str | Path,
    tipo: str = "bts",
    data_rfi: Optional[str] = None,
    modelo: Optional[str] = None,
    modo: Optional[str] = None,
    prompt_arquivo: Optional[str | Path] = None,
    api_key: Optional[str] = None,
    cli_dir: Optional[str | Path] = None,
    timeout_s: int = TIMEOUT_PADRAO_S,
    ao_logar: Optional[Callable[[str], None]] = print,
) -> ResultadoNdd:
    """Gera a planilha [NDD] a partir do PDF do PPI. Nunca levanta exceção: o erro vem em ResultadoNdd."""
    try:
        cli = localizar_cli(cli_dir)
        node = localizar_node()
    except FileNotFoundError as e:
        return ResultadoNdd(ok=False, etapa="ambiente", erro=str(e))

    cmd = [node, str(cli), "--pdf", str(arquivo_pdf), "--saida", str(pasta_saida),
           "--tipo", "collo" if str(tipo).lower() == "collo" else "bts",
           "--modo", (modo or os.environ.get("NDD_FORGE_MODO") or MODO_PADRAO).lower()]
    if data_rfi:
        cmd += ["--data-rfi", data_rfi]
    if modelo:
        cmd += ["--modelo", modelo]
    if prompt_arquivo:  # só para testar prompt candidato; o robô não usa
        cmd += ["--prompt-arquivo", str(prompt_arquivo)]

    env = os.environ.copy()
    if api_key:
        env["GEMINI_API_KEY"] = api_key

    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env,
                            encoding="utf-8", errors="replace")

    # stderr é lido em paralelo (log ao vivo) para o pipe não encher e travar o processo
    linhas_log: list[str] = []

    def _ler_stderr():
        for linha in proc.stderr:
            linha = linha.rstrip("\n")
            linhas_log.append(linha)
            if ao_logar:
                ao_logar(f"              {linha}")

    t = threading.Thread(target=_ler_stderr, daemon=True)
    t.start()
    # Timeout por Timer (e não communicate(timeout)), porque communicate fecharia o stderr que a thread está lendo
    estourou = threading.Event()
    def _matar():
        estourou.set()
        proc.kill()
    timer = threading.Timer(timeout_s, _matar)
    timer.start()
    try:
        stdout = proc.stdout.read()
        proc.wait()
    finally:
        timer.cancel()
    t.join(10)
    log = "\n".join(linhas_log)
    if estourou.is_set():
        return ResultadoNdd(ok=False, etapa="timeout", erro=f"NDD Forge não respondeu em {timeout_s}s", log=log)

    linhas = [l for l in (stdout or "").splitlines() if l.strip()]
    try:
        resp = json.loads(linhas[-1])
    except (IndexError, json.JSONDecodeError):
        return ResultadoNdd(ok=False, etapa="inesperado", log=log,
                            erro=f"Resposta inválida do CLI (exit {proc.returncode}): {(stdout or '')[-300:]}")

    return ResultadoNdd(
        ok=bool(resp.get("ok")) and proc.returncode == 0,
        arquivo=resp.get("arquivo", ""),
        avisos=list(resp.get("avisos") or []),
        erro=resp.get("erro", ""),
        etapa=resp.get("etapa", ""),
        dados=resp.get("dados") or {},
        modelo=resp.get("modelo", ""),
        modo=resp.get("modo", ""),
        versao=resp.get("versao", ""),
        log=log,
    )


def versao_cli(cli_dir: Optional[str | Path] = None) -> str:
    try:
        r = subprocess.run([localizar_node(), str(localizar_cli(cli_dir)), "--versao"],
                           capture_output=True, encoding="utf-8", timeout=30)
        return json.loads(r.stdout.strip().splitlines()[-1]).get("versao", "?")
    except Exception as e:
        return f"indisponível ({e})"
