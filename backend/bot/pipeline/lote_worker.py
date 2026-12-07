"""Liga o lote de sites (bot/pipeline/lote_servidor.py) ao worker-fly do servidor senjo.

O endpoint /vigia/executar-lote do main.py só chama executar_lote_worker() passando os "ganchos" que já existem no
worker (log, disparo do FLY, disparo do DocuSign, trava de aptidão, cache do painel). Assim o lote não duplica regra:
- Vivo: pasta pronta em 01 -> FLY (que decide sem frente / Liberar RFI / já lançado e cuida do Elaborar Kit);
  pasta já em 03 e etapa "docusign" -> DocuSign se a pasta estiver apta.
- TIM: PPI + NDD Forge (modo da configuração) e, na etapa "docusign", DocuSign se apta.
O DocuSign respeita o "Modo DocuSign" do painel e as travas do run_docusign.py (Elaborar Kit, [NDD], conferências,
RFI de outro site, envelope repetido). No servidor não existe modo interativo: o "modo" do lote é ignorado.
Etapas: "buscar" (só procura, não grava), "pastas", "fly" (Vivo FLY / TIM PPI+NDD), "docusign".
"""
from __future__ import annotations

import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional

from bot.pipeline import lote_servidor as ls

ETAPAS_LOTE = ("buscar", "pastas", "fly", "docusign")


@dataclass
class GanchosWorker:
    registrar_log: Callable[..., None]                 # registrar_log(nivel, origem, mensagem, operadora=, site_id=)
    disparar_fly: Callable[[Path], None]                # _disparar_fly_background(pasta_entrada)
    disparar_docusign: Callable[[str, Optional[str]], None]  # _disparar_docusign_background(pasta_nome, operadora)
    pasta_apta_docusign: Callable[[Path], bool]
    invalidar_cache: Callable[[], None] = lambda: None
    iniciar_thread: Optional[Callable[[Callable[[], None], str], None]] = None


def _thread_padrao(funcao: Callable[[], None], nome: str) -> None:
    threading.Thread(target=funcao, name=nome, daemon=True).start()


def _etapas_seguintes(resultados: List[ls.ResultadoLote], operadora: str, etapa: str, ganchos: GanchosWorker,
                      modo_ndd: str, **deps) -> None:
    """FLY / PPI+NDD / DocuSign das pastas prontas (roda em segundo plano)."""
    log = ganchos.registrar_log
    for res in resultados:
        if res.status != "PASTA PRONTA" or not res.pasta:
            continue
        sid = res.site.id_operadora
        try:
            if operadora == "VIVO":
                if res.etapa == "01_Entrada":
                    log("INFO", "LOTE", f"Lote: disparando o FLY para {res.pasta.name}", operadora="VIVO", site_id=sid)
                    ganchos.disparar_fly(res.pasta)
                elif res.etapa == "03_Pronto_para_Envio" and etapa == "docusign":
                    if ganchos.pasta_apta_docusign(res.pasta):
                        ganchos.disparar_docusign(res.pasta.name, "VIVO")
                    else:
                        log("WARN", "LOTE", f"Lote: {res.pasta.name} em 03 ainda não está apta ao DocuSign "
                            f"(Elaborar Kit, RFI ou bloqueio)", operadora="VIVO", site_id=sid)
            else:
                ls.preparar_ndd_tim(res, modo_ndd, **deps)
                log("OK" if res.ndd.startswith(("gerada", "já")) else "WARN", "LOTE",
                    f"Lote TIM {res.pasta.name}: NDD {res.ndd}" + (f" — {'; '.join(res.avisos[-3:])}" if res.avisos else ""),
                    operadora="TIM", site_id=sid)
                if etapa == "docusign":
                    if ganchos.pasta_apta_docusign(res.pasta):
                        ganchos.disparar_docusign(res.pasta.name, "TIM")
                    else:
                        log("WARN", "LOTE", f"Lote TIM {res.pasta.name}: DocuSign aguardando (sem [NDD] liberada ou bloqueio)",
                            operadora="TIM", site_id=sid)
        except Exception as e:
            log("ERRO", "LOTE", f"Lote {res.pasta.name}: falha na etapa seguinte: {type(e).__name__}: {e}",
                operadora=operadora, site_id=sid)
    ganchos.invalidar_cache()


def executar_lote_worker(operadora: str, etapa: str, sites: List[dict], fila: Path, ganchos: GanchosWorker,
                         modo_ndd: str = "conferencia", fonte: Optional[ls.FonteEmails] = None, **deps) -> dict:
    """Monta as pastas agora (resposta com o resultado de cada site) e agenda FLY/NDD/DocuSign em segundo plano.
    Sem acesso à caixa (credencial do Graph), devolve {"erro": ...} sem tocar em nenhuma pasta."""
    op = (operadora or "VIVO").strip().upper()
    et = (etapa or "pastas").strip().lower()
    if op not in ("VIVO", "TIM"):
        return {"erro": f"Operadora '{operadora}' fora do lote (só VIVO ou TIM)."}
    if et not in ETAPAS_LOTE:
        return {"erro": f"Etapa '{etapa}' inválida (use: {', '.join(ETAPAS_LOTE)})."}
    if fonte is None:
        if not ls.FonteGraph.disponivel():
            return {"erro": "O worker não tem acesso à caixa de e-mail (credencial do Microsoft Graph ausente). "
                            "Nenhuma pasta foi alterada."}
        fonte = ls.FonteGraph()

    def log_lote(nivel, mensagem, site_id):
        ganchos.registrar_log(nivel, "LOTE", mensagem, operadora=op, site_id=site_id)

    ganchos.registrar_log("INFO", "LOTE", f"Lote de {len(sites)} site(s) {op} iniciado (etapa: {et}).", operadora=op)
    resultados = ls.executar_lote(sites, op, fonte, fila, so_buscar=(et == "buscar"), ao_logar=log_lote)
    ganchos.invalidar_cache()

    agendados = []
    if et in ("fly", "docusign"):
        prontos = [r for r in resultados if r.status == "PASTA PRONTA"]
        if prontos:
            agendados = [r.pasta.name for r in prontos]
            (ganchos.iniciar_thread or _thread_padrao)(
                lambda: _etapas_seguintes(prontos, op, et, ganchos, modo_ndd, **deps), f"Lote_{op}_{len(prontos)}")
    contagem = {}
    for r in resultados:
        contagem[r.status] = contagem.get(r.status, 0) + 1
    return {"operadora": op, "etapa": et, "total": len(resultados), "contagem": contagem,
            "em_segundo_plano": agendados, "resultados": [r.resumo() for r in resultados],
            "observacao": "No servidor não há modo interativo: o DocuSign segue o 'Modo DocuSign' das Configurações."}
