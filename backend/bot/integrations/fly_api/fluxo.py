"""Fluxo "Liberar RFI" do FLY pela API: mesmo contrato de run_bot.executar_fluxo_fly (motor de tela).

Retorno: {"decisao": AUTOMATICO|COMPLETAR|SALVAR_SEM_COMPLETAR|NEGAR, "completado": bool, "site_id": str}
Estágio errado: EstagioNaoLiberarRFIError (com .zona decidida pelos fatos do processo, não pelo nome).
Outro erro: a exceção sobe com .etapa_falha, .caminho_print (JSON de diagnóstico) e .caminho_trace.
"""
from __future__ import annotations

import datetime as _dt
import json
import os
from pathlib import Path
from typing import Optional

from bot.credenciais_fly import obter_credenciais_fly
from bot.models import EstagioNaoLiberarRFIError, SolicitacaoRFI, TipoEnergia, classificar_posicao_estagio_fly
from bot.rules.energy_rules import normalizar_valor_campo
from .cliente import (BASE, RE_RFI_GERADO, TASKNAME_LIBERAR_RFI, WORKFLOW_SITE_NOVO, FlyApi, FlyApiErro,
                      ajustar_data_rfi, data_iso_fly)

PROJECT_ROOT = Path(__file__).resolve().parents[3]
VALOR_NAO_DISPONIVEL = "ainda não disponivel"   # mesmo texto que o robô de tela grava
# Campos do sciJson exatamente como a tela grava (conferido nas variáveis do Camunda de BAMPE e PACVI, 16/10/2026)
CAMPOS_SCI_JSON = ["number", "workflowId", "processoGrupo", "assignedTo", "addAssigneeList", "status",
                   "idEngenharia", "cadSysIdAccBpo", "solSysIdAccBpo", "motivoparalisacao", "nomeDemandaAevSci",
                   "demandaAevSci", "nomeSituacao", "situacao", "dataLiberacaoAntecipada", "numeroContratoSapRe",
                   "estado", "diasUpload"]


def montar_corpo_liberacao_rfi(decisao, data_rfi_br: str) -> dict:
    """Corpo do Salvar da sanfona LIBERAÇÃO RFI (getRawValue do formulário do FLY)."""
    corpo = {
        "liberacaoRfi": True,
        "dataRfi": data_iso_fly(data_rfi_br),
        "confirmaAnexoRelatorioFotografico": True,
        "tipoEnergiaInstalada": None,
        "unidadeConsumidora": None, "medidor": None, "concessionaria": None, "cedenteEnergia": None,
        "motivo": None, "dataPrevisaoLiberacaoRfi": None, "dataPrevisaoResolucaoMotivo": None,
    }
    if decisao.tipo == TipoEnergia.NENHUM:
        corpo.update(tipoEnergiaInstalada="NENHUM")  # responsabilidade do cliente: UC, medidor, concessionária e cedente vazios
    elif decisao.tipo == TipoEnergia.DEFINITIVA:
        concessionaria = normalizar_valor_campo(decisao.concessionaria)
        if not concessionaria:
            raise FlyApiErro("Preencher Seção Liberação RFI",
                             "Energia DEFINITIVA sem concessionária no template: o FLY exige o campo")
        corpo.update(tipoEnergiaInstalada="DEFINITIVA",
                     unidadeConsumidora=normalizar_valor_campo(decisao.numero_uc) or VALOR_NAO_DISPONIVEL,
                     medidor=normalizar_valor_campo(decisao.numero_medidor) or VALOR_NAO_DISPONIVEL,
                     concessionaria=concessionaria)
    else:
        corpo.update(tipoEnergiaInstalada="PROVISORIA", cedenteEnergia=decisao.cedente or "WINITY S.A")
    return corpo


def montar_variaveis_completar(sci: dict, prio: Optional[dict]) -> dict:
    """Variáveis que o botão 'Completar Tarefa' da tela envia ao Camunda (SciFcuFormComponent.completeTask)."""
    sci_json = {k: ("" if sci.get(k) is None else sci.get(k)) for k in CAMPOS_SCI_JSON}
    sci_json["diasUpload"] = sci.get("diasUpload") or 0
    fcu = (prio or {}).get("fcu")
    dias = (prio or {}).get("dias")

    def texto(v):  # a tela manda {type} sem "value" quando o valor é undefined
        return {"type": "string", "value": v} if v is not None else {"type": "string"}
    return {
        "sciJson": {"type": "json", "value": sci_json},
        "fcu": texto(fcu),
        "carimbo": {"type": "string", "value": (prio or {}).get("carimbo") or ""},
        "dias": texto(dias),
        "sci_fcu_priorizacao_aprovado": {"type": "boolean", "value": False},
        "is_fluxo_priorizacao_fcu": {"type": "boolean", "value": bool(fcu) and sci.get("situacao") == "FCU_COM_VALOR"},
        "is_fcu_na_priorizacao": {"type": "boolean", "value": fcu is not None},
        "status_validacao_tecnica": {"type": "boolean", "value": True},
        "tipo_revisao": {"type": "string", "value": ""},
    }


def _zona_pelos_fatos(api: FlyApi, proc: dict) -> str:
    """POS se o RFI já foi liberado (anexo _RFI_Vnnn ou Liberação RFI gravada como Sim), senão PRE."""
    try:
        if any(RE_RFI_GERADO.search(a.get("nomeArquivo", "")) for a in api.anexos(proc["processInstanceId"])):
            return "POS_LIBERAR_RFI"
        lib = api.liberacao_rfi(proc["id"])
        if lib and lib.get("liberacaoRfi") is True:
            return "POS_LIBERAR_RFI"
    except FlyApiErro:
        pass
    return "PRE_LIBERAR_RFI"


def _erro_estagio(api: FlyApi, sigla: str, procs: list, alvo: Optional[dict]) -> EstagioNaoLiberarRFIError:
    detalhes = [{"fluxo": p.get("workflowId", ""), "estagio": p.get("taskName", ""), "status": p.get("status", ""),
                 "numero": str(p.get("id", "")), "site_id": p.get("ufSigla", ""), "texto_bruto": ""} for p in procs]
    estagio = (alvo or {}).get("taskName") or "Desconhecido"
    e = EstagioNaoLiberarRFIError(site_id=sigla, estagio_resumido=estagio,
                                  fluxo=(alvo or {}).get("workflowId", ""), detalhes_tarefas=detalhes,
                                  texto_linha="; ".join(f"{d['fluxo']}: {d['estagio']}" for d in detalhes))
    if not alvo:
        return e
    status = (alvo.get("status") or "").strip().lower()
    if status.startswith("cancelad"):
        zona = "DESCONHECIDO"                  # processo cancelado: conferência manual (vai para 02)
    elif status.startswith("conclu"):
        zona = "POS_LIBERAR_RFI"               # processo encerrado (ex.: BAMPE 'Cadastrar projeto SAP')
    else:
        zona_oficial, _, _ = classificar_posicao_estagio_fly(estagio)
        if zona_oficial == "POS_LIBERAR_RFI":
            zona = "POS_LIBERAR_RFI"
        else:
            zona = _zona_pelos_fatos(api, alvo)    # em andamento: vale o fato (RFI gerado ou liberação gravada)

    if zona != e.zona:
        e.zona = zona
        e.indice_estagio = {"POS_LIBERAR_RFI": 6, "PRE_LIBERAR_RFI": 1}.get(zona, -1)
        e.estagio_oficial = estagio.upper()
    return e


def _abrir_pagina(p, headless: bool):
    """FLY_CDP_URL: usa uma janela já logada (abrir_navegador_fly.bat). Senão, perfil .fly_profile."""
    cdp = os.getenv("FLY_CDP_URL", "").strip()
    if cdp:
        browser = p.chromium.connect_over_cdp(cdp)
        ctx = browser.contexts[0]
        # reaproveita a aba do FLY (navegar numa aba nova criada por CDP pode travar); não fecha a janela do operador
        abas = [pg for pg in ctx.pages if "fly.vivo.com.br" in pg.url]
        page = abas[0] if abas else ctx.new_page()
        return page, (lambda: None)
    proxy_url = os.getenv("FLY_PROXY", "").strip()
    kw_ctx = {"headless": headless, "ignore_https_errors": True}
    if proxy_url:
        kw_ctx["proxy"] = {"server": proxy_url}
        kw_ctx["args"] = ["--no-sandbox", "--disable-setuid-sandbox", "--ignore-certificate-errors", "--disable-web-security"]
    ctx = p.chromium.launch_persistent_context(str(PROJECT_ROOT / ".fly_profile"), **kw_ctx)
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    return page, ctx.close


def _diagnostico(dir_diag: Path, prefixo: str, site_id: str, dados: dict) -> str:
    dir_diag.mkdir(parents=True, exist_ok=True)
    ts = _dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    caminho = dir_diag / f"{prefixo}_{site_id}_{ts}.json"
    caminho.write_text(json.dumps(dados, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    return str(caminho)


def executar_fluxo_fly_api(solicitacao: SolicitacaoRFI, headless: bool = True, dir_diagnostico: Path = None,
                           sem_completar: bool = False, interativo: bool = False,
                           api_existente=None) -> dict:
    from playwright.sync_api import sync_playwright

    dir_diag = Path(dir_diagnostico or PROJECT_ROOT / "fila_processamento" / "05_Diagnostico")
    site = solicitacao.site_id
    decisao = solicitacao.decisao_energia
    print("\n==================================================================")
    print(f"  EXECUTANDO NO FLY PELA API ({BASE})")
    print(f"  Site ID: {site} | Detentora: {solicitacao.id_detentora or '-'}")
    print(f"  Energia: {decisao.tipo.value} | Data RFI: {decisao.data_rfi or 'hoje'} | Anexos: {len(solicitacao.arquivos_anexos)}")
    print(f"  Sem completar: {sem_completar} | Interativo: {interativo}")
    print("==================================================================")

    def _executar_com_api(api: FlyApi) -> dict:
        print(f"[FLY-API] Sessão ativa como '{api.login}'.")

        sigla, procs = api.localizar(site, solicitacao.id_detentora)
        if not procs:
            raise RuntimeError(f"Site '{site}' não foi encontrado na tabela do FLY após aplicação dos filtros.")
        corrigida = getattr(api, "sigla_corrigida", None)
        if corrigida:
            print(f"⚠️ [FLY-API] UFSigla '{corrigida[0]}' {corrigida[2]} no FLY; site localizado pelo ID Winity "
                  f"({api.detentora_base(solicitacao.id_detentora)}) como '{sigla}'.")
        elif sigla != site.upper():
            print(f"[FLY-API] Site localizado no FLY como '{sigla}'.")
        novos = [x for x in procs if x.get("workflowId") == WORKFLOW_SITE_NOVO]
        if len(novos) > 1:
            raise FlyApiErro(api.ultima_etapa, f"{sigla}: {len(novos)} processos Site Novo Sharing; conferir manualmente")
        alvo = novos[0] if novos else None
        for x in procs:
            print(f"         - {x.get('workflowId')}: {x.get('taskName')} (SCI {x.get('id')})")
        if (not alvo or (alvo.get("taskName") or "").strip().lower() != TASKNAME_LIBERAR_RFI.lower()
                or (alvo.get("status") or "").strip().lower() != "em andamento"):
            raise _erro_estagio(api, sigla, procs, alvo)
        print(f"[FLY-API] [OK] Processo Site Novo Sharing (SCI {alvo['id']}) em 'Liberar RFI'.")

        pid = alvo["processInstanceId"]
        api.apropriar(pid)
        print("[FLY-API] [OK] Tarefa apropriada.")

        data_br, ajustada = ajustar_data_rfi(decisao.data_rfi, api.data_servidor())
        if ajustada:
            print(f"⚠️ [FLY-API] Data '{decisao.data_rfi}' fora da janela aceita pelo FLY (30 dias). Usando {data_br}.")
        decisao.data_rfi = data_br
        _, mudou = api.salvar_liberacao_rfi(alvo["id"], montar_corpo_liberacao_rfi(decisao, data_br))
        print(f"[FLY-API] [OK] Liberação RFI {'salva e conferida' if mudou else 'já estava igual no FLY'} (data {data_br}).")

        arquivos = [a for a in solicitacao.arquivos_anexos
                    if Path(a).suffix.lower() != ".json" and not Path(a).name.startswith((".", "~"))
                    and not RE_RFI_GERADO.search(Path(a).name)]
        res = api.anexar_sem_duplicar(pid, arquivos)
        print(f"[FLY-API] [OK] Anexos: {len(res['enviados'])} enviado(s), {len(res['ja_existiam'])} já existia(m).")

        destino = solicitacao.pasta_site or (Path(arquivos[0]).parent if arquivos else dir_diag)
        # rodada repetida com a mesma Liberação RFI: reaproveita o RFI já gerado (não cria _V002)
        existente = None if mudou else api.rfi_existente(pid)
        rfi = api.gerar_rfi_doc(alvo["id"], destino, reaproveitar=existente)
        print(f"[FLY-API] [OK] RFI {'reaproveitado' if existente else 'gerado'} e salvo: {rfi.name}")

        decisao_op, completado = "AUTOMATICO", not sem_completar
        if interativo:
            print("\n" + "=" * 70)
            print(f"👀 [CONFERÊNCIA - Site: {sigla}]  {BASE}/panel/sci-fcu/edit/{alvo['id']}")
            print(f"   • Energia: {decisao.tipo.value} | Data RFI: {data_br} | RFI: {rfi.name}")
            print(f"   • Anexos enviados: {', '.join(res['enviados']) or '-'}")
            print("  [C] Completar Tarefa  [S] Salvar sem completar  [N] Negar")
            print("=" * 70)
            while True:
                try:
                    resp = input("\nOpção [C, S ou N, ENTER para S]: ").strip().upper()
                except (KeyboardInterrupt, EOFError):
                    resp = "N"
                if resp in ("C", "COMPLETAR"):
                    decisao_op, completado = "COMPLETAR", True  # C completa mesmo com --sem-completar (igual à tela)
                    break
                if resp in ("S", "SIM", ""):
                    decisao_op, completado = "SALVAR_SEM_COMPLETAR", False
                    break
                if resp in ("N", "NAO", "NÃO"):
                    decisao_op, completado = "NEGAR", False
                    break
                print("Opção inválida! Digite C, S ou N.")
        elif sem_completar:
            decisao_op, completado = "SALVAR_SEM_COMPLETAR", False
            print("[MODO SEGURO] ⏸️ 'Completar' não executado; tarefa preenchida e apropriada no FLY.")

        if decisao_op in ("AUTOMATICO", "COMPLETAR") and completado:
            sci = api.detalhe(alvo["id"])
            depois = api.completar(sci, montar_variaveis_completar(sci, api.priorizacao_fcu(sci.get("number", ""))))
            decisao_op = "COMPLETAR"
            print(f"[FLY-API] [SUCESSO] Tarefa completada. Etapa agora: '{depois.get('taskName')}'.")

        return {"decisao": decisao_op, "completado": completado, "site_id": sigla}

    def _rodar_com_diagnostico(api: FlyApi) -> dict:
        try:
            return _executar_com_api(api)
        except EstagioNaoLiberarRFIError as e:
            e.etapa_falha = "Validação de Estágio (Liberar RFI)"
            e.caminho_print = _diagnostico(dir_diag, "ESTAGIO_INCORRETO", site, {
                "site": site, "zona": e.zona, "estagio": e.estagio_resumido, "processos": e.detalhes_tarefas})
            e.caminho_trace = ""
            print(f"[FLY-API] Estágio '{e.estagio_resumido}' [{e.zona}] - não é 'Liberar RFI'.")
            raise
        except Exception as e:
            etapa = getattr(e, "etapa", None) or (api.ultima_etapa if api else "Autenticação no FLY")
            e.etapa_falha = etapa
            e.caminho_print = _diagnostico(dir_diag, "ERRO", site, {
                "site": site, "etapa": etapa, "erro": str(e), "detalhe": getattr(e, "detalhe", {})})
            e.caminho_trace = ""
            print(f"\n[DIAGNÓSTICO] ⚠️ Falha na etapa '{etapa}': {e}")
            raise

    if api_existente is not None:
        return _rodar_com_diagnostico(api_existente)

    with sync_playwright() as p:
        api, fechar = _abrir_pagina(p, headless)
        try:
            return _rodar_com_diagnostico(api)
        finally:
            try:
                fechar()
            except Exception:
                pass
