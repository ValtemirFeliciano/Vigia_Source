"""Uso exclusivo do perfil .docusign_profile entre processos (vigia, lotes, run_docusign manual).

Dois Chromium no mesmo perfil disputam os cookies da sessão: em 21/10/2026 o lote VIVO fez login enquanto o
vigia enviava o MSTRS008 e o login não ficou gravado (SPJXX001 voltou para a tela de e-mail).
Quem chega depois espera o outro terminar.
"""
from __future__ import annotations

import os
import time
from contextlib import contextmanager
from pathlib import Path

ESPERA_MAXIMA_S = 20 * 60


@contextmanager
def perfil_exclusivo(profile_dir: Path, espera_maxima_s: float = ESPERA_MAXIMA_S):
    arquivo = Path(profile_dir).parent / (Path(profile_dir).name + ".lock")
    f = open(arquivo, "a+b")
    inicio, avisou = time.time(), False
    try:
        while not _travar(f):
            if time.time() - inicio > espera_maxima_s:
                raise TimeoutError(f"Perfil do DocuSign ocupado por outro processo há mais de {espera_maxima_s // 60:.0f} min.")
            if not avisou:
                print("⏳ [DocuSign] Outro processo (vigia/lote) está usando o DocuSign: aguardando ele terminar...")
                avisou = True
            time.sleep(3)
        if avisou:
            print(f"[DocuSign] Perfil liberado após {time.time() - inicio:.0f}s.")
        yield
    finally:
        _destravar(f)
        f.close()


if os.name == "nt":
    import msvcrt

    def _travar(f) -> bool:
        try:
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            return False

    def _destravar(f):
        try:
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
else:
    import fcntl

    def _travar(f) -> bool:
        try:
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            return False

    def _destravar(f):
        try:
            fcntl.flock(f.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
