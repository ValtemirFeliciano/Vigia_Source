# sytex

## Overview
Sytex CLI wrapper for downloading and extracting PPI (Projeto Executivo) archives using 7-Zip.

## Interface
- `baixar_ppi(...)` (`baixar_ppi.py`)
- `ErroSytex` (`cli.py`)
- `obter_executavel_sytex() -> Optional[str]` (`cli.py`)
- `sytex(*args) -> Any`, `normalizar(texto) -> str` (`cli.py`)

## Invariants
- Invokes external `sytex` CLI with `--output json` and retries up to 3 times if output is empty during CLI self-update.
- Raises `ErroSytex` on missing CLI binary, invalid JSON, non-zero exit code, or JSON error payload.

## Side Effects
- Executes subprocess calls to `sytex` CLI (`SYTEX_EXE`, `PATH`, or `~/.local/bin/sytex`) and extracts downloaded archives via 7-Zip.

## Verification
- Run: `pytest`
