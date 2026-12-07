"""
Controle do vigia pela app GUI (app_vigia.py): pausar, retomar e parar.

A app passa dois caminhos de arquivo nas variáveis de ambiente VIGIA_ARQUIVO_PAUSA e VIGIA_ARQUIVO_PARAR.
Os vigias chamam controle_app_vigia() a cada segundo da espera entre ciclos:
- PARAR existe: encerra como um Ctrl+C (KeyboardInterrupt), que os vigias já tratam saindo limpo.
  Só acontece entre ciclos, nunca no meio de um FLY ou DocuSign.
- PAUSA existe: fica parado aqui, sem ler e-mails, até o arquivo sumir.
Sem as variáveis (vigia aberto pelo .bat) não faz nada.
"""
import os
import sys
import time
from datetime import datetime
from pathlib import Path


def controle_app_vigia() -> None:
    arq_pausa = os.environ.get("VIGIA_ARQUIVO_PAUSA")
    arq_parar = os.environ.get("VIGIA_ARQUIVO_PARAR")
    if arq_parar and Path(arq_parar).exists():
        raise KeyboardInterrupt
    while arq_pausa and Path(arq_pausa).exists():
        if arq_parar and Path(arq_parar).exists():
            raise KeyboardInterrupt
        sys.stdout.write(f"\r  ⏸ [{datetime.now():%H:%M:%S}] Vigia PAUSADO pela app — nenhum e-mail é lido até retomar{' ' * 8}")
        sys.stdout.flush()
        time.sleep(1)


def esperar_com_controle(segundos: int) -> None:
    """time.sleep(segundos) que respeita pausar/parar da app, checando a cada segundo."""
    for _ in range(max(0, int(segundos))):
        controle_app_vigia()
        time.sleep(1)
    controle_app_vigia()
