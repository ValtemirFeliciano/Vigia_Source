import os
import sys
import time
import re
import shutil
import requests
import threading
import subprocess
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Optional, List
from contextlib import contextmanager, asynccontextmanager
from fastapi import FastAPI, HTTPException, Body
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
from playwright.sync_api import sync_playwright

sys.path.insert(0, "/app")
os.environ.setdefault("FLY_PROXY", "http://vpn-vivo:8888")

from bot.credenciais_fly import (
    obter_credenciais_fly,
    obter_info_credenciais_fly,
    salvar_credenciais_fly,
    obter_bloqueio_auth_fly,
    marcar_bloqueio_auth_fly,
    limpar_bloqueio_auth_fly,
    obter_storage_state_fly,
    salvar_storage_state_fly,
    limpar_storage_state_fly,
)
from bot.integrations.fly_api.cliente import (
    FlyApi, BASE, WORKFLOW_SITE_NOVO, FlyAuthCredenciaisInvalidasError
)
from bot.pipeline.espera_elaborar_kit import (
    decidir, classificar_posicao_estagio_fly, _padronizar_collo,
    MARCADOR as MARCADOR_KIT, LIBERADO as LIBERADO_KIT, MARCADOR_SEM_RFI
)
from bot.models import SolicitacaoRFI, EstagioNaoLiberarRFIError, TipoEnergia
from bot.integrations.fly_api.fluxo import executar_fluxo_fly_api, _erro_estagio
from bot.pipeline.email_parser import EmailRFIParser
from bot.pipeline.gatekeeper import validar_pasta_site
from bot.pipeline import db_vigia as db
from bot.pipeline import retomada_vivo
from bot.pipeline.regras_vigia import (
    MOTIVO_TIM_SEM_ID, ACAO_TIM_SEM_ID, MOTIVO_VIVO_SEM_ID, ACAO_VIVO_SEM_ID,
    MOTIVO_VIVO_SEM_TEMPLATE, ACAO_VIVO_SEM_TEMPLATE
)
from bot.pipeline.vigia_worker_core import (
    FILA_ROOT, DIR_ENTRADA, DIR_PENDENCIAS, DIR_PRONTO,
    LOG_BUFFER, registrar_log,
    _escrever_json_atomico, carregar_config_vigia, salvar_config_vigia,
    carregar_status_vigia, salvar_status_vigia,
    FLY_LOCK, trava_execucao_pasta_fly, trava_processamento_email,
    sanitizar_nome_item, localizar_pasta_nas_filas, listar_nomes_pastas_filas,
    salvar_anexos_na_pasta, extrair_identificadores_site, ler_metadados_pasta,
    verificar_email_ja_processado, listar_ids_ativos_processados,
    AnexoTriagem, TriagemRequest, TriagemResponse, ExecutarLoteRequest,
    criar_pendencia_sem_id, processar_fluxo_tim_triagem,
    invalidar_cache_painel, formatar_data_hora, converter_para_datetime,
    construir_dashboard_dados, construir_historico_tabela, construir_linha_tempo_site,
    ARQUIVO_RETRY_NDD, listar_pastas_retry_ndd_pendentes, executar_retry_ndd_pasta,
    resolver_email_caixa,
)


def tem_documento_rfi(pasta: Path) -> bool:
    if not pasta.exists():
        return False
    return any(
        f.is_file() and (
            re.search(r"RFI_V\d+", f.name, re.IGNORECASE)
            or "NOTIFICAÇÃO DE CONCLUSÃO DE OBRA" in f.name.upper()
            or "NOTIFICACAO DE CONCLUSAO DE OBRA" in f.name.upper()
        )
        for f in pasta.iterdir()
    )


def garantir_rfi(api: FlyApi, proc_id: str, pasta: Path, site_id: str) -> bool:
    """Garante a existência do PDF oficial na pasta (e padroniza nome COLLO se aplicável).
    Se faltar, tenta recuperar dos anexos do FLY. Se falhar, NUNCA libera o DocuSign."""
    if tem_documento_rfi(pasta):
        try:
            rfis = [f for f in pasta.iterdir() if f.is_file() and re.search(r"RFI_V\d+", f.name, re.IGNORECASE)]
            if rfis:
                _padronizar_collo(pasta, rfis[0])
        except Exception as e_collo:
            registrar_log("DEBUG", "FLY-API", f"Aviso ao padronizar COLLO em {pasta.name}: {e_collo}", operadora="VIVO", site_id=site_id)
        return True
    motivo = ""
    try:
        anexo = api.rfi_existente(proc_id)
        if anexo and anexo.get("id"):
            conteudo = api.baixar_anexo(anexo["id"])
            if conteudo and conteudo.startswith(b"%PDF"):
                nome_arq = sanitizar_nome_item(anexo.get("nomeArquivo") or "") or f"{site_id}_RFI_V001.pdf"
                arq_rfi = pasta / nome_arq
                arq_rfi.write_bytes(conteudo)
                try:
                    arq_rfi = _padronizar_collo(pasta, arq_rfi)
                except Exception as e_collo:
                    registrar_log("DEBUG", "FLY-API", f"Aviso ao padronizar COLLO baixado em {pasta.name}: {e_collo}", operadora="VIVO", site_id=site_id)
                registrar_log("OK", "FLY-API", f"PDF do RFI ({arq_rfi.name}) baixado com sucesso dos anexos.", operadora="VIVO", site_id=site_id)
                return True
            motivo = "Anexo no FLY não possui cabeçalho %PDF válido."
        else:
            motivo = "Nenhum documento RFI anexado no processo do FLY."
    except Exception as e:
        motivo = f"Erro na requisição ao baixar anexo RFI: {e}"

    (pasta / MARCADOR_SEM_RFI).write_text(
        f"DOCUSIGN BLOQUEADO: RFI AUSENTE\nSite: {site_id}\nMotivo: {motivo}\nRegistrado em: {datetime.now():%d/%m/%Y %H:%M:%S}\n",
        encoding="utf-8"
    )
    registrar_log("ERRO", "FLY-API", f"Falha de integridade: {motivo} DocuSign bloqueado.", operadora="VIVO", site_id=site_id)
    return False


def _registrar_resumo_filas_log(p_pend: List[str], p_pro: List[str], origem_msg: str = "GATEKEEPER") -> None:
    """Registra o diagnóstico detalhado das pastas em 02_Pendencias e 03_Pronto_para_Envio."""
    for p in p_pend:
        caminho = DIR_PENDENCIAS / p
        try:
            marcs = [f.name for f in caminho.iterdir() if f.name.startswith(".")]
        except Exception:
            marcs = []
        marc_str = ", ".join(marcs) if marcs else "Sem marcador explícito"
        registrar_log("WARN", origem_msg, f"Site em 02_Pendencias: {p} ({marc_str})", site_id=p)

    for p in p_pro:
        caminho = DIR_PRONTO / p
        if (caminho / MARCADOR_KIT).exists():
            registrar_log("INFO", "DOCUSIGN", f"Site em 03_Pronto_para_Envio: {p} (Aguardando etapa 'Elaborar Kit' no FLY)", operadora="VIVO", site_id=p)
        elif (caminho / MARCADOR_SEM_RFI).exists():
            registrar_log("ERRO", "DOCUSIGN", f"Site em 03_Pronto_para_Envio BLOQUEADO: {p} (Sem documento RFI oficial)", operadora="VIVO", site_id=p)
        elif (caminho / ".conferir_candidato_docusign_bloqueado.txt").exists():
            registrar_log("WARN", "DOCUSIGN", f"Site em 03_Pronto_para_Envio BLOQUEADO: {p} (Conferir candidato divergente)", operadora="TIM", site_id=p)
        elif (caminho / ".sem_ndd_docusign_bloqueado.txt").exists():
            registrar_log("WARN", "DOCUSIGN", f"Site em 03_Pronto_para_Envio BLOQUEADO: {p} (Aguardando inclusão de planilha [NDD])", operadora="TIM", site_id=p)
        else:
            registrar_log("OK", "DOCUSIGN", f"Site em 03_Pronto_para_Envio apto: {p}", site_id=p)


# ==============================================================
# MONITOR CONTÍNUO DE FILAS EM BACKGROUND
# ==============================================================
_monitor_iniciado = threading.Event()
_ultimo_estado_filas = None
_DOCUSIGN_LOCK = threading.Lock()
_PASTAS_EM_EXECUCAO_DOCUSIGN: set[str] = set()
_PASTAS_DOCUSIGN_GUARD = threading.Lock()
_PASTAS_EM_EXECUCAO_NDD: set[str] = set()
_PASTAS_NDD_GUARD = threading.Lock()


def pasta_apta_docusign(pasta: Path, cfg: Optional[dict] = None) -> bool:
    """Verifica se uma pasta em 03_Pronto_para_Envio está 100% apta e desbloqueada para o DocuSign."""
    if not pasta.exists() or not pasta.is_dir() or pasta.parent != DIR_PRONTO:
        return False
    cfg = cfg or carregar_config_vigia()
    perfil = (cfg.get("perfil") or "vivo_tim_ndd").strip().lower()
    modo_docu = (cfg.get("docu") or "direto").strip().lower()
    so_em_kit = bool(cfg.get("elaborar_kit", True))

    op, _, _, _ = extrair_identificadores_site(pasta)
    if op == "VIVO" and perfil == "tim":
        return False
    if op == "TIM" and perfil == "vivo":
        return False

    # Se estiver em modo rascunho (sem_enviar / interativo) e já tiver rascunho criado, não repete em loop
    if modo_docu in ("sem_enviar", "interativo") and (pasta / ".docusign_rascunho.txt").exists():
        return False

    # Verifica marcadores de bloqueio de regra
    for padrao in (".conferir_*_bloqueado.txt", ".sem_*_bloqueado.txt", ".erro_*_bloqueado.txt", ".rfi_de_outro_site_bloqueado.txt", ".pendencia_*.txt", ".bloqueado_*.txt"):
        if list(pasta.glob(padrao)):
            return False

    # Backoff de 15 min e limite de 12 tentativas para .docusign_falhou.txt
    arq_falha = pasta / ".docusign_falhou.txt"
    if arq_falha.exists():
        try:
            if (time.time() - arq_falha.stat().st_mtime) < 900:
                return False
            txt_falha = arq_falha.read_text(encoding="utf-8", errors="ignore")
            m_tent = re.search(r"tentativas[=:\s]+(\d+)", txt_falha, re.IGNORECASE)
            if m_tent and int(m_tent.group(1)) >= 12:
                return False
        except Exception:
            return False

    if op == "VIVO":
        if so_em_kit:
            if (pasta / MARCADOR_KIT).exists() or not (pasta / LIBERADO_KIT).exists():
                return False
        return tem_documento_rfi(pasta)

    if op == "TIM":
        return any(
            f.is_file() and not f.name.startswith((".", "~")) and f.name.upper().startswith("[NDD]")
            for f in pasta.iterdir()
        )

    return False


def _disparar_docusign_background(pasta_nome: str, operadora: Optional[str] = None) -> None:
    """Aciona o envio automático ao DocuSign em background respeitando trava por pasta e configurações."""
    if not carregar_status_vigia():
        return
    with _PASTAS_DOCUSIGN_GUARD:
        if pasta_nome in _PASTAS_EM_EXECUCAO_DOCUSIGN:
            return
        _PASTAS_EM_EXECUCAO_DOCUSIGN.add(pasta_nome)

    def _worker():
        try:
            pasta_alvo = DIR_PRONTO / pasta_nome
            if not pasta_apta_docusign(pasta_alvo):
                return
            disparar_docusign(ExecutarDocuSignRequest(
                pasta_nome=pasta_nome,
                operadora=operadora,
                motor="api",
                headless=True,
            ))
        except Exception as e:
            registrar_log("WARN", "DOCUSIGN-AUTO", f"Falha no disparo automático do DocuSign para {pasta_nome}: {e}", site_id=pasta_nome)
        finally:
            with _PASTAS_DOCUSIGN_GUARD:
                _PASTAS_EM_EXECUCAO_DOCUSIGN.discard(pasta_nome)

    threading.Thread(target=_worker, name=f"DocuSignAuto_{pasta_nome}", daemon=True).start()


def _disparar_retry_ndd_background(pasta_site: Path) -> None:
    """Executa retry automático do NDD Forge em background respeitando trava por pasta."""
    if not carregar_status_vigia():
        return
    pasta_nome = pasta_site.name
    with _PASTAS_NDD_GUARD:
        if pasta_nome in _PASTAS_EM_EXECUCAO_NDD:
            return
        _PASTAS_EM_EXECUCAO_NDD.add(pasta_nome)

    def _worker():
        try:
            executar_retry_ndd_pasta(pasta_site)
        except Exception as e:
            registrar_log("WARN", "TIM-NDDFORGE", f"Falha no retry automático do NDD Forge para {pasta_nome}: {e}", operadora="TIM", site_id=pasta_nome)
        finally:
            with _PASTAS_NDD_GUARD:
                _PASTAS_EM_EXECUCAO_NDD.discard(pasta_nome)

    threading.Thread(target=_worker, name=f"NddRetry_{pasta_nome}", daemon=True).start()


def _disparar_fly_background(pasta_entrada: Path) -> None:
    """Dispara a execução do FLY em background quando uma pasta Vivo é sanada na retomada."""
    def _worker():
        try:
            executar_fly_site(ExecutarFlyRequest(pasta_site=str(pasta_entrada)))
        except Exception as e:
            registrar_log("WARN", "RETOMADA-VIVO", f"Execução automática FLY pós-retomada para {pasta_entrada.name} não concluiu: {e}", operadora="VIVO", site_id=pasta_entrada.name)

    threading.Thread(target=_worker, name=f"FlyRetomada_{pasta_entrada.name}", daemon=True).start()


_ultimo_check_kit = 0.0
INTERVALO_CHECK_KIT_SEG = 900.0  # 15 minutos de intervalo mínimo no daemon
_ultimo_check_entrada = 0.0
INTERVALO_CHECK_ENTRADA_SEG = 900.0  # 15 minutos de intervalo mínimo para varrer 01_Entrada


def _processar_entrada_periodica() -> None:
    """Processa pastas paradas ou aguardando frente em 01_Entrada quando o Vigia está LIGADO."""
    if not DIR_ENTRADA.exists() or obter_bloqueio_auth_fly():
        return
    pastas = sorted(p for p in DIR_ENTRADA.iterdir() if p.is_dir())
    if not pastas:
        return
    registrar_log("INFO", "VIGIA-DAEMON", f"Conferência periódica de 01_Entrada iniciada ({len(pastas)} pasta(s)).", operadora="VIVO")
    for pasta in pastas:
        if not carregar_status_vigia() or obter_bloqueio_auth_fly():
            break
        if not pasta.exists():
            continue
        try:
            executar_fly_site(ExecutarFlyRequest(pasta_site=str(pasta)))
        except HTTPException as e_http:
            if e_http.status_code == 423:
                registrar_log("ERRO", "VIGIA-DAEMON", "Conferência de 01_Entrada interrompida por bloqueio de autenticação no FLY.", operadora="VIVO")
                break
            registrar_log("WARN", "VIGIA-DAEMON", f"01_Entrada/{pasta.name}: {e_http.detail}", operadora="VIVO", site_id=pasta.name)
        except Exception as e_p:
            registrar_log("WARN", "VIGIA-DAEMON", f"01_Entrada/{pasta.name}: {e_p}", operadora="VIVO", site_id=pasta.name)


def loop_monitoramento_filas():
    global _ultimo_estado_filas, _ultimo_check_kit, _ultimo_check_entrada
    time.sleep(1)
    registrar_log("INFO", "VIGIA-DAEMON", "Thread de monitoramento contínuo das filas iniciada.")
    while True:
        try:
            try:
                sanadas = retomada_vivo.pastas_com_template(DIR_PENDENCIAS)
                for p_sanada in sanadas:
                    nome_p = p_sanada.name
                    try:
                        with trava_execucao_pasta_fly(nome_p):
                            if not p_sanada.exists():
                                continue
                            p_entrada = DIR_ENTRADA / nome_p
                            if p_entrada.exists():
                                marc_conflito = p_sanada / ".conflito_destino_01_entrada.txt"
                                if not marc_conflito.exists():
                                    marc_conflito.write_text(
                                        f"Destino 01_Entrada/{nome_p} já existe; retomada automática pausada para evitar sobrescrita.\n",
                                        encoding="utf-8",
                                    )
                                    registrar_log("WARN", "RETOMADA-VIVO", f"Destino 01_Entrada/{nome_p} já existe; adiando retomada automática para evitar perda de arquivos.", operadora="VIVO", site_id=nome_p)
                                continue
                            shutil.move(str(p_sanada), str(p_entrada))
                            for padrao in (".*_bloqueado.txt", ".sem_*.txt", ".aguardando_*.txt", ".pendencia_*.txt", ".conflito_*.txt"):
                                for m in p_entrada.glob(padrao):
                                    m.unlink(missing_ok=True)
                    except RuntimeError:
                        continue
                    invalidar_cache_painel()
                    registrar_log("OK", "RETOMADA-VIVO", f"Site Vivo sanado com template! Movido para 01_Entrada e acionando FLY: {nome_p}", operadora="VIVO", site_id=nome_p)
                    _disparar_fly_background(DIR_ENTRADA / nome_p)
            except Exception as e_ret:
                registrar_log("WARN", "RETOMADA-VIVO", f"Erro ao verificar retomada de templates em 02_Pendencias: {e_ret}")

            p_ent, p_pend, p_pro, p_con = listar_nomes_pastas_filas()

            marcs_pend = []
            for p in p_pend:
                c = DIR_PENDENCIAS / p
                try:
                    m = sorted(f.name for f in c.iterdir() if f.name.startswith(".")) if c.exists() else []
                except Exception:
                    m = []
                marcs_pend.append((p, tuple(m)))

            estado_atual = (tuple(p_ent), tuple(p_pend), tuple(p_pro), tuple(p_con), tuple(marcs_pend))

            if estado_atual != _ultimo_estado_filas:
                _ultimo_estado_filas = estado_atual
                invalidar_cache_painel()
                msg_resumo = f"Status Filas: 01_Entrada ({len(p_ent)}) | 02_Pendencias ({len(p_pend)}) | 03_Pronto_Envio ({len(p_pro)}) | 04_Concluidos ({len(p_con)})"
                registrar_log("INFO", "VIGIA-DAEMON", msg_resumo)
                _registrar_resumo_filas_log(p_pend, p_pro)

            # Varredura automática de pastas aptas para DocuSign e retries do NDD Forge em 03_Pronto_para_Envio
            if carregar_status_vigia() and DIR_PRONTO.exists():
                cfg_atual = carregar_config_vigia()
                for pasta_ndd in listar_pastas_retry_ndd_pendentes(DIR_PRONTO):
                    _disparar_retry_ndd_background(pasta_ndd)
                for nome_pro in p_pro:
                    pasta_pro = DIR_PRONTO / nome_pro
                    if pasta_apta_docusign(pasta_pro, cfg_atual):
                        _disparar_docusign_background(nome_pro)

                # Conferência periódica de Elaborar Kit no FLY se houver pastas aguardando (máx 1x a cada 15 min)
                agora = time.time()
                if (agora - _ultimo_check_kit) >= INTERVALO_CHECK_KIT_SEG:
                    try:
                        tem_aguardando_kit = any(
                            (DIR_PRONTO / p / MARCADOR_KIT).exists() or (DIR_PRONTO / p / MARCADOR_SEM_RFI).exists()
                            for p in p_pro
                        )
                        if tem_aguardando_kit:
                            if FLY_LOCK.acquire(blocking=False):
                                FLY_LOCK.release()
                                _ultimo_check_kit = agora
                                threading.Thread(target=conferir_elaborar_kit, name="ConferirKitBg", daemon=True).start()
                    except Exception as e_kit:
                        registrar_log("DEBUG", "VIGIA-DAEMON", f"Aviso na conferência periódica de Elaborar Kit: {e_kit}")

                # Conferência periódica de 01_Entrada (pastas paradas ou aguardando frente no FLY, máx 1x a cada 15 min)
                if p_ent and (agora - _ultimo_check_entrada) >= INTERVALO_CHECK_ENTRADA_SEG and not obter_bloqueio_auth_fly():
                    try:
                        if FLY_LOCK.acquire(blocking=False):
                            FLY_LOCK.release()
                            _ultimo_check_entrada = agora
                            threading.Thread(target=_processar_entrada_periodica, name="ConferirEntradaBg", daemon=True).start()
                    except Exception as e_ent:
                        registrar_log("DEBUG", "VIGIA-DAEMON", f"Aviso na conferência periódica de 01_Entrada: {e_ent}")


        except Exception as ex:
            registrar_log("ERRO", "VIGIA-DAEMON", f"Erro na varredura de integridade: {ex}")

        time.sleep(25)


@asynccontextmanager
async def lifespan(app: FastAPI):
    registrar_log("INFO", "SISTEMA", "Worker API Vigia inicializando no servidor senjo (Linux Ubuntu).")
    try:
        db.init_db()
    except Exception as e:
        registrar_log("ERRO", "SISTEMA", f"Falha ao inicializar SQLite: {e}")

    if not _monitor_iniciado.is_set():
        _monitor_iniciado.set()
        t = threading.Thread(target=loop_monitoramento_filas, name="MonitorFilasVigia", daemon=True)
        t.start()
    yield


app = FastAPI(title="Worker API FLY & Vigia - Vivo & TIM", version="2.2.0", lifespan=lifespan)


@contextmanager
def sessao_fly_docker(headless: bool = True, ignorar_bloqueio: bool = False):
    """Abre sessão Playwright serializada por FLY_LOCK com reuso de storage_state e trava de auth."""
    with FLY_LOCK:
        if not ignorar_bloqueio:
            bloq = obter_bloqueio_auth_fly()
            if bloq:
                raise FlyAuthCredenciaisInvalidasError(
                    "Autenticação no FLY",
                    f"Acesso ao FLY bloqueado preventivamente desde {bloq.get('bloqueado_em')}: {bloq.get('motivo')}. Atualize as credenciais em Configurações.",
                    {"bloqueado_em": bloq.get("bloqueado_em"), "motivo": bloq.get("motivo")},
                )
        with sync_playwright() as p:
            browser = p.chromium.launch(
                headless=headless,
                proxy={"server": "http://vpn-vivo:8888"},
                args=["--no-sandbox", "--disable-setuid-sandbox", "--ignore-certificate-errors", "--disable-web-security"]
            )
            ctx_kwargs = {"ignore_https_errors": True}
            state_path = obter_storage_state_fly()
            if state_path:
                ctx_kwargs["storage_state"] = state_path
            context = browser.new_context(**ctx_kwargs)
            page = context.new_page()
            auth_falhou = False
            try:
                u_fly, s_fly = obter_credenciais_fly()
                api = FlyApi(page, usuario=u_fly, senha=s_fly, timeout_token_s=35)
                yield api
            except FlyAuthCredenciaisInvalidasError as e_auth:
                auth_falhou = True
                limpar_storage_state_fly()
                marcar_bloqueio_auth_fly(str(e_auth))
                registrar_log("ERRO", "FLY-AUTH", f"Bloqueio preventivo ativado: {e_auth}", operadora="VIVO")
                raise
            finally:
                if not auth_falhou:
                    try:
                        salvar_storage_state_fly(context)
                    except Exception:
                        pass
                try:
                    context.close()
                    browser.close()
                except Exception:
                    pass


@app.get("/", response_class=HTMLResponse)
def index_web_app():
    caminho = Path("/app/static/index.html")
    if caminho.exists():
        return caminho.read_text(encoding="utf-8")
    return "<h1>Vigia Winity API Online</h1>"


@app.get("/health")
def health():
    bloq = obter_bloqueio_auth_fly()
    try:
        t0 = time.time()
        r = requests.get(BASE, verify=False, timeout=8, proxies={"http": "http://vpn-vivo:8888", "https": "http://vpn-vivo:8888"})
        lat = int((time.time() - t0) * 1000)
        return {
            "status": "ONLINE" if r.status_code == 200 else "DEGRADED",
            "status_code": r.status_code,
            "latency_ms": lat,
            "portal": BASE,
            "fly_auth_bloqueada": bool(bloq),
            "fly_auth_bloqueio": bloq,
        }
    except Exception as e:
        return {
            "status": "OFFLINE",
            "error": str(e),
            "portal": BASE,
            "fly_auth_bloqueada": bool(bloq),
            "fly_auth_bloqueio": bloq,
        }


@app.get("/vigia/logs")
def obter_logs(desde_id: Optional[str] = None, limit: int = 150):
    logs = list(LOG_BUFFER)
    if desde_id:
        idx = -1
        for i, l in enumerate(logs):
            if l["id"] == desde_id:
                idx = i
                break
        if idx != -1:
            logs = logs[idx + 1:]
    return {
        "logs": logs[-limit:],
        "total": len(LOG_BUFFER),
        "servidor": "senjo (Linux Ubuntu)",
        "timestamp_servidor": datetime.now().strftime("%d/%m/%Y %H:%M:%S")
    }


@app.post("/vigia/varredura-manual")
def executar_varredura_manual():
    try:
        invalidar_cache_painel()
        p_ent, p_pend, p_pro, p_con = listar_nomes_pastas_filas()

        registrar_log("INFO", "OPERADOR", "Varredura solicitada sob demanda via Terminal Web.")
        try:
            requests.post("http://n8n:5678/webhook/executar-ciclo-vigia", timeout=5)
            registrar_log("INFO", "VIGIA-DAEMON", "Webhook do n8n acionado para varredura imediata de e-mails.")
        except Exception as e_wh:
            registrar_log("WARN", "VIGIA-DAEMON", f"Não foi possível contatar webhook local do n8n: {e_wh}")

        msg = f"Status Filas: 01_Entrada ({len(p_ent)}) | 02_Pendencias ({len(p_pend)}) | 03_Pronto_Envio ({len(p_pro)}) | 04_Concluidos ({len(p_con)})"
        registrar_log("OK", "VIGIA-DAEMON", msg)
        _registrar_resumo_filas_log(p_pend, p_pro)

        return {"status": "SUCESSO", "mensagem": msg}
    except Exception as e:
        registrar_log("ERRO", "VIGIA-DAEMON", f"Falha na varredura manual: {e}")
        return {"status": "ERRO", "erro": str(e)}


@app.get("/fly/consultar-estagio/{site_id}")
def consultar_estagio(site_id: str, id_detentora: Optional[str] = None):
    tentativas = 3
    for tentativa in range(1, tentativas + 1):
        try:
            with sessao_fly_docker(headless=True) as api:
                sigla_enc, procs = api.localizar(site_id, id_detentora or "")
                if not procs:
                    return {
                        "site_id": site_id,
                        "encontrado": False,
                        "estagio": "NÃO ENCONTRADO",
                        "pronto_docusign": False,
                        "acao": "CONFERIR",
                        "mensagem": f"Processo do site {site_id} não localizado no FLY"
                    }

                novos = [p for p in procs if p.get("workflowId") == WORKFLOW_SITE_NOVO]
                proc = novos[0] if novos else procs[0]

                acao, texto = decidir(proc)
                estagio = (proc.get("taskName") or "").strip()
                status = (proc.get("status") or "").strip()

                anexo = api.rfi_existente(proc.get("processInstanceId") or proc.get("id"))
                tem_rfi = bool(anexo)
                nome_rfi = anexo.get("nomeArquivo") if anexo else None

                return {
                    "site_id": site_id,
                    "sigla_encontrada": sigla_enc,
                    "encontrado": True,
                    "estagio": estagio,
                    "status_processo": status,
                    "workflow": proc.get("workflowId"),
                    "acao_recomendada": acao,
                    "detalhe": texto,
                    "pronto_docusign": (acao == "ENVIAR" and tem_rfi),
                    "tem_rfi_anexado": tem_rfi,
                    "nome_rfi": nome_rfi
                }
        except FlyAuthCredenciaisInvalidasError as e_auth:
            registrar_log("ERRO", "FLY-AUTH", f"Consulta estágio {site_id} bloqueada: {e_auth}", operadora="VIVO", site_id=site_id)
            raise HTTPException(status_code=423, detail=str(e_auth))
        except Exception as e:
            if tentativa == tentativas:
                registrar_log("ERRO", "FLY-API", f"Falha ao consultar estágio de {site_id}: {e}", operadora="VIVO", site_id=site_id)
                raise HTTPException(status_code=500, detail=str(e))
            time.sleep(2)


# -------------------------------------------------------------
# TRIAGEM E ENTRADA DE E-MAILS (N8N INTEGRATION)
# -------------------------------------------------------------
_RE_RESPOSTA = re.compile(
    r"^(?:\[externo\]\s*)?(?:res|re|enc|fw|fwd|resposta(?:\s+autom[aá]tica)?|reply|retificando|automatic\s+reply|out\s+of\s+office|aus[eê]ncia)\s*:",
    re.IGNORECASE,
)


ESPECIALISTAS_RFI = frozenset({
    "especialista@empresa.example",
    "especialista@empresa.example",
    "especialista@empresa.example",
    "especialista@empresa.example",
    "especialista@empresa.example",
    "especialista@empresa.example",
    "alexandre.marques@telsitesolutions.winity.com.br",
    "sylvio.pereira@remopt.winity.com.br",
})


def _eh_remetente_especialista(remetente: str) -> bool:
    """Aceita apenas remetentes que estejam na lista oficial de especialistas de RFI."""
    return (remetente or "").strip().lower() in ESPECIALISTAS_RFI


@app.post("/vigia/triagem", response_model=TriagemResponse)
def processar_triagem(req: TriagemRequest) -> TriagemResponse:
    msg_id = (req.internet_message_id or "").strip()
    assunto_limpo = (req.assunto or "").strip()

    try:
        cm_email = trava_processamento_email(msg_id)
        cm_email.__enter__()
    except RuntimeError:
        return TriagemResponse(
            status="DUPLICADO",
            motivo="E-mail já está em processamento concorrente.",
            internet_message_id=msg_id,
        )

    try:
        # 0. CHECAGEM DE IDEMPOTÊNCIA COM RECONCILIAÇÃO DE FILAS (Ponto B.1)
        reg_existente = verificar_email_ja_processado(msg_id)
        if reg_existente is not None:
            return TriagemResponse(
                status="DUPLICADO",
                operadora=reg_existente.get("operadora") or "",
                site_id=reg_existente.get("site_id") or "",
                id_winity=reg_existente.get("id_winity") or "",
                pasta=reg_existente.get("pasta_criada") or "",
                motivo="E-mail já processado anteriormente.",
                internet_message_id=msg_id,
            )

        # 0.1 REGRA CARDINAL DO VIGIA (MÓDULO 1): Apenas Submissões Iniciais!
        if _RE_RESPOSTA.search(assunto_limpo):
            motivo_resp = "E-mail de resposta ou réplica (prefixo detectado). O Vigia processa apenas submissões iniciais."
            db.registrar_email({
                "internet_message_id": msg_id,
                "conversation_id": req.conversation_id,
                "remetente": req.remetente,
                "assunto": req.assunto,
                "data_envio": req.data_envio,
                "operadora": "",
                "site_id": "",
                "id_winity": "",
                "status_email": "RESPOSTA_IGNORADA",
                "decisao_triagem": "IGNORADO",
                "pasta_criada": None,
                "motivo_descarte": motivo_resp,
            })
            registrar_log("INFO", "TRIAGEM", f"Descarte: E-mail com prefixo de resposta ignorado pelo Vigia ('{assunto_limpo[:65]}...')")
            return TriagemResponse(
                status="IGNORADO",
                motivo=motivo_resp,
                internet_message_id=msg_id,
            )

        # 0.1b REGRA DE REMETENTE: Apenas especialistas Winity (@winity.com.br / @*.winity.com.br)
        if not _eh_remetente_especialista(req.remetente):
            motivo_rem = f"Remetente fora da lista de especialistas Winity ({req.remetente}). Ignorado na triagem automática."
            db.registrar_email({
                "internet_message_id": msg_id,
                "conversation_id": req.conversation_id,
                "remetente": req.remetente,
                "assunto": req.assunto,
                "data_envio": req.data_envio,
                "operadora": "",
                "site_id": "",
                "id_winity": "",
                "status_email": "REMETENTE_IGNORADO",
                "decisao_triagem": "IGNORADO",
                "pasta_criada": None,
                "motivo_descarte": motivo_rem,
            })
            registrar_log("INFO", "TRIAGEM", f"Descarte: Remetente não especialista ignorado ({req.remetente}): '{assunto_limpo[:60]}'")
            return TriagemResponse(
                status="IGNORADO",
                motivo=motivo_rem,
                internet_message_id=msg_id,
            )

        # 0.2 JANELA RETROATIVA CONFIGURADA (Padrão: 36 horas)
        cfg_vigia = carregar_config_vigia()
        horas_retroativas = int(cfg_vigia.get("horas_retroativas", 36))
        if req.data_envio:
            try:
                dt_envio = converter_para_datetime(req.data_envio)
                if dt_envio:
                    if dt_envio.tzinfo is None:
                        dt_envio = dt_envio.replace(tzinfo=timezone.utc)
                    data_corte = datetime.now(timezone.utc) - timedelta(hours=horas_retroativas)
                    if dt_envio < data_corte:
                        motivo_janela = f"E-mail recebido em {req.data_envio} anterior à janela retroativa ({horas_retroativas} horas)."
                        registrar_log("INFO", "TRIAGEM", f"Descarte: E-mail recebido em {req.data_envio} anterior à janela retroativa ({horas_retroativas}h)")
                        return TriagemResponse(
                            status="IGNORADO",
                            motivo=motivo_janela,
                            internet_message_id=msg_id,
                        )
            except Exception as e_dt:
                registrar_log("WARN", "TRIAGEM", f"Formato de data_envio inválido ('{req.data_envio}'): {e_dt}")

        assunto_upper = assunto_limpo.upper()
        corpo_txt = req.corpo or ""

        id_vivo = EmailRFIParser.extrair_id_vivo(req.assunto, corpo_txt)
        id_tim = EmailRFIParser.extrair_id_tim(req.assunto, corpo_txt)
        id_claro = EmailRFIParser.extrair_id_claro(req.assunto, corpo_txt)
        id_winity = EmailRFIParser.extrair_id_parceira(req.assunto, corpo_txt)

        if "CLARO" in assunto_upper or id_claro:
            operadora = "CLARO"
        elif "TIM" in assunto_upper or id_tim:
            operadora = "TIM"
        elif "VIVO" in assunto_upper or id_vivo:
            operadora = "VIVO"
        else:
            operadora = "DESCONHECIDA"

        site_chave = id_vivo or id_tim or id_winity or "N/D"
        registrar_log("INFO", "TRIAGEM", f"Triagem: {req.assunto[:70]} | Op: {operadora}", operadora=operadora, site_id=site_chave)

        if operadora == "CLARO":
            db.registrar_email({
                "internet_message_id": msg_id,
                "conversation_id": req.conversation_id,
                "remetente": req.remetente,
                "assunto": req.assunto,
                "data_envio": req.data_envio,
                "operadora": "CLARO",
                "site_id": id_claro or site_chave,
                "id_winity": id_winity or "",
                "status_email": "CLARO_FORA_DE_ESCOPO",
                "decisao_triagem": "FORA_DE_ESCOPO",
                "pasta_criada": None,
                "motivo_descarte": "Fora de escopo",
            })
            registrar_log("INFO", "TRIAGEM", f"Site Claro descartado (fora de escopo): {req.assunto[:50]}", operadora="CLARO")
            return TriagemResponse(
                status="IGNORADO",
                operadora="CLARO",
                site_id=id_claro or "",
                id_winity=id_winity or "",
                motivo="Fora de escopo",
                internet_message_id=msg_id,
            )

        if operadora == "DESCONHECIDA":
            db.registrar_email({
                "internet_message_id": msg_id,
                "conversation_id": req.conversation_id,
                "remetente": req.remetente,
                "assunto": req.assunto,
                "data_envio": req.data_envio,
                "operadora": "DESCONHECIDA",
                "site_id": site_chave,
                "id_winity": id_winity or "",
                "status_email": "OPERADORA_DESCONHECIDA",
                "decisao_triagem": "IGNORADO",
                "pasta_criada": None,
                "motivo_descarte": "Operadora não identificada",
            })
            registrar_log("INFO", "TRIAGEM", f"E-mail descartado (nenhuma operadora VIVO/TIM identificada): {req.assunto[:50]}")
            return TriagemResponse(
                status="IGNORADO",
                operadora="DESCONHECIDA",
                motivo="Operadora não identificada",
                internet_message_id=msg_id,
            )

        # Regra 'Sem ID Não Some' (Ponto A.1)
        if operadora == "TIM" and not id_tim and not id_winity:
            return criar_pendencia_sem_id("TIM", req, MOTIVO_TIM_SEM_ID, ACAO_TIM_SEM_ID, ".sem_id_tim.txt")

        if operadora == "VIVO" and not id_vivo and not id_winity:
            return criar_pendencia_sem_id("VIVO", req, MOTIVO_VIVO_SEM_ID, ACAO_VIVO_SEM_ID, ".sem_id_vivo.txt")

        base_site = id_vivo if (operadora == "VIVO" and id_vivo) else (id_tim if (operadora == "TIM" and id_tim) else "SITE")
        winity_id = id_winity or "WINITY"
        nome_pasta = f"{winity_id}_{base_site}".strip("_")
        site_id_efetivo = (id_tim if operadora == "TIM" else id_vivo) or id_winity or nome_pasta

        if operadora == "TIM":
            pasta_destino = DIR_PRONTO / nome_pasta
            res_tim = processar_fluxo_tim_triagem(
                req=req,
                pasta_destino=pasta_destino,
                nome_pasta=nome_pasta,
                id_tim=id_tim,
                id_winity=id_winity,
                site_id_efetivo=site_id_efetivo,
            )
            if pasta_apta_docusign(pasta_destino):
                _disparar_docusign_background(pasta_destino.name, operadora="TIM")
            return res_tim

        elif operadora == "VIVO":
            with trava_execucao_pasta_fly(nome_pasta):
                pasta_destino = DIR_ENTRADA / nome_pasta
                salvar_anexos_na_pasta(pasta_destino, req.anexos, operadora="VIVO", site_id=site_id_efetivo)
                meta = {
                    "operadora": "VIVO", "id_vivo": id_vivo or "", "id_winity": id_winity or "",
                    "site_id": site_id_efetivo,
                    "assunto": req.assunto, "remetente": req.remetente or "", "data_envio": req.data_envio or "",
                    "internet_message_id": msg_id, "conversation_id": req.conversation_id or ""
                }
                _escrever_json_atomico(pasta_destino / "metadados.json", meta)

                gk = validar_pasta_site(pasta_destino)
                if gk.valido:
                    db.registrar_email({
                        "internet_message_id": msg_id,
                        "conversation_id": req.conversation_id,
                        "remetente": req.remetente,
                        "assunto": req.assunto,
                        "data_envio": req.data_envio,
                        "operadora": "VIVO",
                        "site_id": site_id_efetivo,
                        "id_winity": id_winity or "",
                        "status_email": "VIVO_APROVADO_GATEKEEPER",
                        "decisao_triagem": "APROVADO",
                        "pasta_criada": str(pasta_destino),
                        "motivo_descarte": None,
                    })
                    db.atualizar_site_esteira(
                        site_id=site_id_efetivo,
                        operadora="VIVO",
                        id_winity=id_winity or "",
                        pasta_atual=str(pasta_destino),
                        etapa_esteira="01_Entrada",
                        situacao="Aprovado no Gatekeeper - Aguardando FLY",
                    )
                    invalidar_cache_painel()
                    registrar_log("OK", "GATEKEEPER", f"Site Vivo aprovado no Gatekeeper: {nome_pasta}", operadora="VIVO", site_id=site_id_efetivo)
                    return TriagemResponse(
                        status="APROVADO",
                        operadora="VIVO",
                        site_id=site_id_efetivo,
                        id_winity=id_winity or "",
                        pasta=str(pasta_destino),
                        internet_message_id=msg_id,
                    )
                else:
                    pasta_pend = DIR_PENDENCIAS / nome_pasta
                    if pasta_pend.exists():
                        for item_antigo in pasta_destino.iterdir():
                            if item_antigo.is_file():
                                shutil.copy2(str(item_antigo), str(pasta_pend / item_antigo.name))
                        shutil.rmtree(pasta_destino)
                    else:
                        shutil.move(str(pasta_destino), str(pasta_pend))

                    falta_template = "template" in (gk.motivo_bloqueio or "").lower()
                    meta["tipo_pendencia"] = "ENERGIA" if falta_template else "GATEKEEPER"
                    meta["motivo_bloqueio"] = gk.motivo_bloqueio or MOTIVO_VIVO_SEM_TEMPLATE
                    meta["acao_recomendada"] = ACAO_VIVO_SEM_TEMPLATE if falta_template else ""
                    _escrever_json_atomico(pasta_pend / "metadados.json", meta)

                    marcador_nome = ".sem_template_energia.txt" if falta_template else ".pendencia_gatekeeper.txt"
                    (pasta_pend / marcador_nome).write_text(gk.motivo_bloqueio or "Pendência Gatekeeper", encoding="utf-8")
                    if falta_template:
                        retomada_vivo.marcar_espera(pasta_pend)

                    db.registrar_email({
                        "internet_message_id": msg_id,
                        "conversation_id": req.conversation_id,
                        "remetente": req.remetente,
                        "assunto": req.assunto,
                        "data_envio": req.data_envio,
                        "operadora": "VIVO",
                        "site_id": site_id_efetivo,
                        "id_winity": id_winity or "",
                        "status_email": "VIVO_RETIDO_GATEKEEPER",
                        "decisao_triagem": "PENDENCIA",
                        "pasta_criada": str(pasta_pend),
                        "motivo_descarte": gk.motivo_bloqueio,
                    })
                    db.atualizar_site_esteira(
                        site_id=site_id_efetivo,
                        operadora="VIVO",
                        id_winity=id_winity or "",
                        pasta_atual=str(pasta_pend),
                        etapa_esteira="02_Pendencias",
                        situacao=f"Retido no Gatekeeper: {gk.motivo_bloqueio}",
                    )
                    invalidar_cache_painel()
                    registrar_log("WARN", "GATEKEEPER", f"Site Vivo em 02_Pendencias ({gk.motivo_bloqueio}): {nome_pasta}", operadora="VIVO", site_id=site_id_efetivo)
                    return TriagemResponse(
                        status="PENDENCIA",
                        operadora="VIVO",
                        site_id=site_id_efetivo,
                        id_winity=id_winity or "",
                        pasta=str(pasta_pend),
                        motivo=gk.motivo_bloqueio or "",
                        internet_message_id=msg_id,
                    )

        return TriagemResponse(status="DESCONHECIDO", operadora=operadora, internet_message_id=msg_id)
    except Exception as e_fatal:
        registrar_log("ERRO", "TRIAGEM", f"Exceção inesperada na triagem ({assunto_limpo[:50]}): {e_fatal}")
        try:
            if msg_id:
                db.registrar_email({
                    "internet_message_id": msg_id,
                    "conversation_id": req.conversation_id,
                    "remetente": req.remetente,
                    "assunto": req.assunto,
                    "data_envio": req.data_envio,
                    "operadora": "",
                    "site_id": "",
                    "id_winity": "",
                    "status_email": "ERRO_TRIAGEM",
                    "decisao_triagem": "ERRO",
                    "pasta_criada": None,
                    "motivo_descarte": str(e_fatal),
                })
        except Exception:
            pass
        return TriagemResponse(
            status="ERRO",
            motivo=str(e_fatal),
            internet_message_id=msg_id,
        )
    finally:
        cm_email.__exit__(None, None, None)


# -------------------------------------------------------------
# EXECUÇÃO DO FLY VIVO (Pontos A.4 e C.3)
# -------------------------------------------------------------
class ExecutarFlyRequest(BaseModel):
    pasta_site: str


@app.post("/vigia/executar-fly")
def executar_fly_site(req: ExecutarFlyRequest):
    nome_seguro = sanitizar_nome_item(Path(req.pasta_site).name)
    loc = localizar_pasta_nas_filas(nome_seguro) if nome_seguro else None
    if not loc or loc[1] != "01_Entrada":
        raise HTTPException(status_code=404, detail="Pasta do site não encontrada em 01_Entrada")
    pasta = loc[0]

    try:
        cm_pasta = trava_execucao_pasta_fly(pasta.name)
        cm_pasta.__enter__()
    except RuntimeError:
        raise HTTPException(status_code=409, detail=f"Pasta {pasta.name} já está sendo processada no FLY")

    try:
        _, id_detentora, _, site_id = extrair_identificadores_site(pasta)

        gk = validar_pasta_site(pasta)
        if not gk.valido:
            registrar_log("WARN", "GATEKEEPER", f"Site {site_id} reprovado no Gatekeeper: {gk.motivo_bloqueio}", operadora="VIVO", site_id=site_id)
            raise HTTPException(status_code=400, detail=f"Gatekeeper falhou na revalidação: {gk.motivo_bloqueio}")

        decisao = gk.decisao_energia
        TENTATIVAS_MAX = 3
        ESPERAS = [5, 10, 20]
        proc_concluido = None
        res_concluido = None

        for tentativa in range(1, TENTATIVAS_MAX + 1):
            proc_atual = None
            estagio_atual = ""
            zona_atual = ""
            status_proc = ""

            # Passo 1 + Passo 2: Leitura prévia e execução do fluxo na mesma sessão Playwright
            try:
                with sessao_fly_docker(headless=True) as api_sessao:
                    sigla_loc, procs = api_sessao.localizar(site_id, id_detentora)
                    if not procs:
                        raise RuntimeError(f"Site {site_id} (detentora '{id_detentora}') não localizado no FLY")

                    novos = [p for p in procs if p.get("workflowId") == WORKFLOW_SITE_NOVO]
                    proc_atual = novos[0] if novos else procs[0]
                    estagio_atual = (proc_atual.get("taskName") or "").strip()
                    status_proc = (proc_atual.get("status") or "").strip().lower()

                    em_liberar_rfi = (
                        len(novos) == 1
                        and estagio_atual.lower() == "liberar rfi"
                        and status_proc == "em andamento"
                    )

                    if not em_liberar_rfi:
                        err_est = _erro_estagio(api_sessao, sigla_loc or site_id, procs, novos[0] if len(novos) == 1 else proc_atual)
                        zona_atual = err_est.zona

                        # 1) Estágios 1 a 5 (PRE_LIBERAR_RFI): Sem frente no FLY -> permanece em 01_Entrada
                        if zona_atual == "PRE_LIBERAR_RFI":
                            etapa_num = f"Etapa {err_est.indice_estagio + 1}/12" if err_est.indice_estagio >= 0 else "Etapa pré-RFI"
                            msg_sit = f"Sem frente no FLY — aguardando estágio 'Liberar RFI' (atual: '{estagio_atual}', {etapa_num})"
                            (pasta / ".sem_frente_no_fly.txt").write_text(
                                f"Situação: {msg_sit}\n"
                                f"Site: {site_id} / Detentora: {id_detentora}\n"
                                f"Estágio Detectado no FLY: {estagio_atual} ({err_est.estagio_oficial})\n"
                                f"Conferido em: {datetime.now():%d/%m/%Y %H:%M:%S}\n",
                                encoding="utf-8"
                            )
                            db.atualizar_site_esteira(
                                site_id=site_id,
                                operadora="VIVO",
                                id_winity=id_detentora,
                                pasta_atual=str(pasta),
                                etapa_esteira="01_Entrada",
                                estagio_fly=estagio_atual,
                                pronto_docusign=0,
                                marcadores=[".sem_frente_no_fly.txt"],
                                situacao=msg_sit,
                            )
                            invalidar_cache_painel()
                            registrar_log("INFO", "FLY", f"Site {site_id}: {msg_sit}. Mantido em 01_Entrada.", operadora="VIVO", site_id=site_id)
                            return {
                                "status": "PRE_LIBERAR_RFI",
                                "estagio": estagio_atual,
                                "pasta": str(pasta),
                                "mensagem": msg_sit,
                            }

                        # 2) Estágios 7+ (POS_LIBERAR_RFI): Já lançado no FLY -> move para 03_Pronto_para_Envio
                        if zona_atual == "POS_LIBERAR_RFI":
                            if (pasta / ".sem_frente_no_fly.txt").exists():
                                (pasta / ".sem_frente_no_fly.txt").unlink(missing_ok=True)

                            acao_kit, _ = decidir(proc_atual)
                            msg_sit_pos = f"Já lançado no FLY — aguardando estágio 'Elaborar Kit' (atual: '{estagio_atual}')"
                            (pasta / MARCADOR_SEM_RFI).write_text(
                                f"SITE_AVANCADO_SEM_RFI\n"
                                f"Situação: {msg_sit_pos}\n"
                                f"Site: {site_id}\n"
                                f"Estágio no FLY: {estagio_atual} ({err_est.estagio_oficial})\n",
                                encoding="utf-8"
                            )
                            (pasta / MARCADOR_KIT).write_text(
                                f"AGUARDANDO 'ELABORAR KIT' NO FLY - DOCUSIGN BLOQUEADO\n"
                                f"Situação: {msg_sit_pos}\n"
                                f"Conferido em: {datetime.now():%d/%m/%Y %H:%M:%S}\n",
                                encoding="utf-8"
                            )
                            pasta_destino = DIR_PRONTO / pasta.name
                            if pasta_destino.exists():
                                timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                                pasta_destino = DIR_PRONTO / f"{pasta.name}_{timestamp}"
                            shutil.move(str(pasta), str(pasta_destino))

                            pronto_ds = 0
                            marcadores_pos = [MARCADOR_KIT, MARCADOR_SEM_RFI]
                            so_em_kit_pos = bool(carregar_config_vigia().get("elaborar_kit", True))
                            # Se já está em Elaborar Kit ou posterior (estágios 9+ / Concluído), ou se elaborar_kit está desmarcado, baixa o RFI anexado e libera!
                            if acao_kit == "ENVIAR" or not so_em_kit_pos:
                                proc_id = proc_atual.get("processInstanceId") or proc_atual.get("id")
                                if garantir_rfi(api_sessao, proc_id, pasta_destino, site_id):
                                    (pasta_destino / MARCADOR_KIT).unlink(missing_ok=True)
                                    (pasta_destino / MARCADOR_SEM_RFI).unlink(missing_ok=True)
                                    (pasta_destino / LIBERADO_KIT).write_text(
                                        f"Liberado para o DocuSign em {datetime.now():%d/%m/%Y %H:%M:%S}: estágio '{estagio_atual}'\n",
                                        encoding="utf-8"
                                    )
                                    pronto_ds = 1
                                    marcadores_pos = [LIBERADO_KIT]
                                    msg_sit_pos = f"Já lançado no FLY ('{estagio_atual}') — RFI baixado e liberado para DocuSign"

                            try:
                                db.atualizar_site_esteira(
                                    site_id=site_id,
                                    operadora="VIVO",
                                    id_winity=id_detentora,
                                    pasta_atual=str(pasta_destino),
                                    etapa_esteira="03_Pronto_para_Envio",
                                    estagio_fly=estagio_atual,
                                    pronto_docusign=pronto_ds,
                                    marcadores=marcadores_pos,
                                    situacao=msg_sit_pos,
                                )
                            except Exception as e_db:
                                registrar_log("WARN", "DB", f"Aviso ao atualizar banco no POS_LIBERAR_RFI para {site_id}: {e_db}", site_id=site_id)

                            invalidar_cache_painel()
                            registrar_log("INFO", "FLY", f"Site {site_id}: {msg_sit_pos}. Movido para 03_Pronto_para_Envio.", operadora="VIVO", site_id=site_id)
                            if pronto_ds and pasta_apta_docusign(pasta_destino):
                                _disparar_docusign_background(pasta_destino.name, operadora="VIVO")
                            return {
                                "status": "POS_LIBERAR_RFI",
                                "estagio": estagio_atual,
                                "acao_kit": acao_kit,
                                "pronto_docusign": bool(pronto_ds),
                                "pasta": str(pasta_destino),
                                "mensagem": msg_sit_pos,
                            }

                        # 3) Processo cancelado ou estágio desconhecido (DESCONHECIDO) -> move para 02_Pendencias
                        msg_bloq = f"Bloqueado no FLY: estágio '{estagio_atual}' (status '{status_proc}') — conferir manualmente"
                        (pasta / ".bloqueado_nao_liberar_rfi.txt").write_text(
                            f"BLOQUEADO_NAO_LIBERAR_RFI\nSituação: {msg_bloq}\nConferido em: {datetime.now():%d/%m/%Y %H:%M:%S}\n",
                            encoding="utf-8"
                        )
                        pasta_pend = DIR_PENDENCIAS / pasta.name
                        if pasta_pend.exists():
                            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                            pasta_pend = DIR_PENDENCIAS / f"{pasta.name}_{timestamp}"
                        shutil.move(str(pasta), str(pasta_pend))
                        db.atualizar_site_esteira(
                            site_id=site_id,
                            operadora="VIVO",
                            id_winity=id_detentora,
                            pasta_atual=str(pasta_pend),
                            etapa_esteira="02_Pendencias",
                            estagio_fly=estagio_atual,
                            pronto_docusign=0,
                            marcadores=[".bloqueado_nao_liberar_rfi.txt"],
                            situacao=msg_bloq,
                        )
                        invalidar_cache_painel()
                        registrar_log("WARN", "FLY", f"Site {site_id}: {msg_bloq}. Movido para 02_Pendencias.", operadora="VIVO", site_id=site_id)
                        return {
                            "status": "BLOQUEADO_NAO_LIBERAR_RFI",
                            "estagio": estagio_atual,
                            "pasta": str(pasta_pend),
                            "mensagem": msg_bloq,
                        }

                    # Passo 2: Executar fluxo completo de liberação reaproveitando a mesma sessão
                    if (pasta / ".sem_frente_no_fly.txt").exists():
                        (pasta / ".sem_frente_no_fly.txt").unlink(missing_ok=True)

                    sol = SolicitacaoRFI(
                        site_id=site_id,
                        id_detentora=id_detentora,
                        decisao_energia=decisao,
                        arquivos_anexos=gk.arquivos_anexos or [],
                        pasta_site=pasta
                    )

                    registrar_log("INFO", "FLY", f"Iniciando preenchimento e conclusão da tarefa no FLY para {site_id}...", operadora="VIVO", site_id=site_id)
                    res = executar_fluxo_fly_api(sol, headless=True, sem_completar=False, api_existente=api_sessao)

                    if not res or not res.get("completado") or res.get("decisao") not in ("AUTOMATICO", "COMPLETAR"):
                        raise RuntimeError(f"Execução no FLY não completou a tarefa com sucesso: retorno={res}")

                    proc_concluido = proc_atual
                    res_concluido = res
                    break

            except FlyAuthCredenciaisInvalidasError as e_auth:
                registrar_log("ERRO", "FLY-AUTH", f"Execução FLY bloqueada para {site_id}: {e_auth}", operadora="VIVO", site_id=site_id)
                raise HTTPException(status_code=423, detail=str(e_auth))

            except EstagioNaoLiberarRFIError as e_estagio:
                registrar_log("WARN", "FLY", f"Site {site_id} não está em 'Liberar RFI': {e_estagio}", operadora="VIVO", site_id=site_id)
                raise HTTPException(status_code=400, detail=str(e_estagio))

            except Exception as e_fluxo:
                if tentativa == TENTATIVAS_MAX:
                    registrar_log("ERRO", "FLY", f"Falha definitiva no fluxo FLY de {site_id}: {e_fluxo}", operadora="VIVO", site_id=site_id)
                    raise HTTPException(status_code=500, detail=f"Erro após {TENTATIVAS_MAX} tentativas: {e_fluxo}")
                registrar_log("WARN", "FLY", f"Tentativa {tentativa}/{TENTATIVAS_MAX} falhou: {e_fluxo}. Aguardando {ESPERAS[tentativa-1]}s...", operadora="VIVO", site_id=site_id)
                time.sleep(ESPERAS[tentativa - 1])

        # Passo 3 (Fora do laço de retentativa - Achado 8): grava MARCADOR_KIT (se elaborar_kit ativo) antes do move e garante RFI
        so_em_kit = bool(carregar_config_vigia().get("elaborar_kit", True))
        if so_em_kit:
            (pasta / MARCADOR_KIT).write_text(
                f"AGUARDANDO 'ELABORAR KIT' NO FLY - DOCUSIGN BLOQUEADO\nSituação: Liberado no FLY, aguardando Elaborar Kit\nConferido em: {datetime.now():%d/%m/%Y %H:%M:%S}\n",
                encoding="utf-8"
            )
        else:
            (pasta / LIBERADO_KIT).write_text(
                f"Liberado em: {datetime.now():%d/%m/%Y %H:%M:%S} (elaborar_kit desativado no painel)\n",
                encoding="utf-8"
            )
        pasta_destino = DIR_PRONTO / pasta.name
        if pasta_destino.exists():
            shutil.rmtree(pasta_destino)
        shutil.move(str(pasta), str(pasta_destino))

        proc_id = proc_concluido.get("processInstanceId") or proc_concluido.get("id") if proc_concluido else ""
        if tem_documento_rfi(pasta_destino):
            try:
                rfis = [f for f in pasta_destino.iterdir() if f.is_file() and re.search(r"RFI_V\d+", f.name, re.IGNORECASE)]
                if rfis:
                    _padronizar_collo(pasta_destino, rfis[0])
            except Exception as e_collo:
                registrar_log("DEBUG", "FLY", f"Aviso ao padronizar COLLO em {pasta_destino.name}: {e_collo}", operadora="VIVO", site_id=site_id)
        else:
            try:
                with sessao_fly_docker(headless=True) as api_conf:
                    garantir_rfi(api_conf, proc_id, pasta_destino, site_id)
            except Exception as e_conf:
                (pasta_destino / MARCADOR_SEM_RFI).write_text(
                    f"DOCUSIGN BLOQUEADO: RFI AUSENTE\nSite: {site_id}\nMotivo: Falha ao abrir sessão de confirmação do RFI ({e_conf})\n",
                    encoding="utf-8"
                )
                registrar_log("WARN", "FLY", f"Aviso ao confirmar RFI pós-conclusão para {site_id}: {e_conf}", operadora="VIVO", site_id=site_id)

        pronto_pos_fly = 0 if so_em_kit else int(tem_documento_rfi(pasta_destino))
        db.atualizar_site_esteira(
            site_id=site_id,
            operadora="VIVO",
            id_winity=id_detentora,
            pasta_atual=str(pasta_destino),
            etapa_esteira="03_Pronto_para_Envio",
            estagio_fly="Liberado RFI",
            pronto_docusign=pronto_pos_fly,
            marcadores=[MARCADOR_KIT] if so_em_kit else [LIBERADO_KIT],
            situacao="Concluído no FLY - Aguardando Elaborar Kit" if so_em_kit else "Concluído no FLY - Liberado para DocuSign",
        )
        invalidar_cache_painel()
        registrar_log("OK", "FLY", f"Tarefa concluída com sucesso no FLY para {site_id}! Pasta movida para 03_Pronto_para_Envio.", operadora="VIVO", site_id=site_id)
        if not so_em_kit and pasta_apta_docusign(pasta_destino):
            _disparar_docusign_background(pasta_destino.name, operadora="VIVO")

        return {
            "status": "SUCESSO",
            "site_id": site_id,
            "pasta": str(pasta_destino),
            "detalhes": res_concluido
        }
    finally:
        cm_pasta.__exit__(None, None, None)


# -------------------------------------------------------------
# CONFERIR ELABORAR KIT (Sessão Única Reaproveitada - Ponto C.3)
# -------------------------------------------------------------
@app.post("/vigia/conferir-elaborar-kit")
def conferir_elaborar_kit():
    liberados = []
    aguardando = []
    erros = []

    candidatas: List[Path] = []
    if DIR_PRONTO.exists():
        for pasta in sorted(DIR_PRONTO.iterdir()):
            if not pasta.is_dir():
                continue
            if (pasta / MARCADOR_KIT).exists() or (pasta / MARCADOR_SEM_RFI).exists():
                candidatas.append(pasta)

    if not candidatas:
        return {"liberados": [], "aguardando": [], "erros": []}

    try:
        with sessao_fly_docker(headless=True) as api:
            for pasta in candidatas:
                marcador = pasta / MARCADOR_KIT
                marcador_sem_rfi = pasta / MARCADOR_SEM_RFI
                _, id_det, _, site_id = extrair_identificadores_site(pasta)

                try:
                    _, procs = api.localizar(site_id, id_det)
                    if not procs:
                        registrar_log("WARN", "CONFERIR-KIT", f"Site {site_id} não localizado no FLY.", operadora="VIVO", site_id=site_id)
                        continue
                    novos = [p for p in procs if p.get("workflowId") == WORKFLOW_SITE_NOVO]
                    proc = novos[0] if novos else procs[0]

                    acao, texto = decidir(proc)
                    estagio = (proc.get("taskName") or "").strip()

                    if acao == "ENVIAR":
                        proc_id = proc.get("processInstanceId") or proc.get("id")
                        rfi_ok = garantir_rfi(api, proc_id, pasta, site_id)
                        if rfi_ok:
                            if marcador.exists():
                                marcador.unlink(missing_ok=True)
                            if marcador_sem_rfi.exists():
                                marcador_sem_rfi.unlink(missing_ok=True)
                            (pasta / LIBERADO_KIT).write_text(f"Liberado em: {datetime.now():%d/%m/%Y %H:%M:%S}\n", encoding="utf-8")
                            liberados.append(pasta.name)
                            try:
                                db.atualizar_site_esteira(
                                    site_id=site_id,
                                    operadora="VIVO",
                                    id_winity=id_det or "",
                                    pasta_atual=str(pasta),
                                    etapa_esteira="03_Pronto_para_Envio",
                                    estagio_fly=estagio,
                                    pronto_docusign=1,
                                    marcadores=[LIBERADO_KIT],
                                    situacao=f"Já lançado no FLY ('{estagio}') — RFI baixado e liberado para DocuSign",
                                )
                            except Exception as e_db:
                                registrar_log("WARN", "DB", f"Aviso ao atualizar banco no conferir-kit para {site_id}: {e_db}", site_id=site_id)
                            invalidar_cache_painel()
                            registrar_log("OK", "CONFERIR-KIT", f"Site {site_id} atingiu '{estagio}' e RFI está validado. DOCUSIGN LIBERADO!", operadora="VIVO", site_id=site_id)
                            if pasta_apta_docusign(pasta):
                                _disparar_docusign_background(pasta.name, operadora="VIVO")
                        else:
                            erros.append({"site": pasta.name, "erro": "RFI ausente no FLY; mantido bloqueado"})
                    elif acao == "AGUARDAR":
                        aguardando.append({"site": pasta.name, "estagio": estagio})
                        registrar_log("INFO", "CONFERIR-KIT", f"Site {site_id} em '{estagio}'. Aguardando 'Elaborar Kit'.", operadora="VIVO", site_id=site_id)
                    else:
                        erros.append({"site": pasta.name, "estagio": estagio, "motivo": texto})
                        registrar_log("WARN", "CONFERIR-KIT", f"Site {site_id}: {texto}", operadora="VIVO", site_id=site_id)

                except Exception as ex:
                    msg_err = f"Erro ao conferir site {site_id}: {ex}"
                    erros.append({"site": pasta.name, "erro": str(ex)})
                    registrar_log("ERRO", "CONFERIR-KIT", msg_err, operadora="VIVO", site_id=site_id)
    except Exception as e_sessao:
        registrar_log("ERRO", "CONFERIR-KIT", f"Falha ao abrir sessão do FLY para conferir Elaborar Kit: {e_sessao}", operadora="VIVO")
        erros.append({"site": "SESSAO_FLY", "erro": str(e_sessao)})

    if liberados:
        invalidar_cache_painel()
        for nome_lib in liberados:
            _disparar_docusign_background(nome_lib, operadora="VIVO")

    return {
        "liberados": liberados,
        "aguardando": aguardando,
        "erros": erros
    }


# -------------------------------------------------------------
# ROTAS DO PAINEL WEB COM CACHE EM MEMÓRIA (Ponto C.1)
# -------------------------------------------------------------
@app.get("/vigia/dashboard-dados")
def obter_dashboard():
    return construir_dashboard_dados()


@app.get("/vigia/historico-tabela")
def obter_historico_tabela():
    return construir_historico_tabela()


# -------------------------------------------------------------
# ANEXAR, LISTAR E EXCLUIR ARQUIVOS (Pontos A.2, A.3 e C.3)
# -------------------------------------------------------------
class AnexarArquivoRequest(BaseModel):
    etapa: str
    pasta_nome: str
    nome_arquivo: str
    conteudo_base64: str


@app.post("/vigia/anexar-arquivo")
def anexar_arquivo_site(req: AnexarArquivoRequest):
    etapas_permitidas = ("01_Entrada", "02_Pendencias", "03_Pronto_para_Envio", "04_Concluidos")
    if req.etapa not in etapas_permitidas:
        raise HTTPException(status_code=400, detail="Etapa invalida")

    pasta_segura = sanitizar_nome_item(req.pasta_nome)
    arquivo_seguro = sanitizar_nome_item(req.nome_arquivo)
    if not pasta_segura or not arquivo_seguro:
        raise HTTPException(status_code=400, detail="Nome de pasta ou arquivo invalido")

    try:
        cm_pasta = trava_execucao_pasta_fly(pasta_segura)
        cm_pasta.__enter__()
    except RuntimeError:
        raise HTTPException(status_code=409, detail=f"Pasta {pasta_segura} está em execução no FLY")

    try:
        pasta_etapa = (FILA_ROOT / req.etapa / pasta_segura).resolve()
        if not pasta_etapa.is_relative_to(FILA_ROOT.resolve()) or not pasta_etapa.exists():
            raise HTTPException(status_code=404, detail="Pasta nao encontrada")

        salvos = salvar_anexos_na_pasta(
            pasta_etapa,
            [AnexoTriagem(nome=arquivo_seguro, conteudo_base64=req.conteudo_base64)],
            site_id=pasta_segura,
        )
        if not salvos:
            raise HTTPException(status_code=400, detail="Falha ao decodificar ou salvar o arquivo anexado")

        invalidar_cache_painel()
        registrar_log("INFO", "OPERADOR", f"Arquivo {arquivo_seguro} anexado na pasta {pasta_segura}.", site_id=pasta_segura)

        if req.etapa == "02_Pendencias" and retomada_vivo.espera_template(pasta_etapa):
            gk = validar_pasta_site(pasta_etapa)
            if gk.valido:
                pasta_entrada = DIR_ENTRADA / pasta_segura
                if pasta_entrada.exists():
                    registrar_log("WARN", "GATEKEEPER", f"Destino 01_Entrada/{pasta_segura} já existe; mantendo em 02_Pendencias.", site_id=pasta_segura)
                    return {"status": "ANEXADO", "mensagem": f"Arquivo {arquivo_seguro} salvo, mas pasta já existe em 01_Entrada"}
                shutil.move(str(pasta_etapa), str(pasta_entrada))
                for padrao in (".*_bloqueado.txt", ".sem_*.txt", ".aguardando_*.txt", ".pendencia_*.txt"):
                    for m in pasta_entrada.glob(padrao):
                        m.unlink(missing_ok=True)
                invalidar_cache_painel()
                registrar_log("OK", "GATEKEEPER", f"Site {pasta_segura} sanado, movido para 01_Entrada e acionando FLY!", site_id=pasta_segura)
                _disparar_fly_background(pasta_entrada)
                return {"status": "SANADO", "mensagem": "Arquivo anexado e site movido para 01_Entrada"}

        if req.etapa == "03_Pronto_para_Envio":
            if arquivo_seguro.upper().startswith("[NDD]"):
                (pasta_etapa / ARQUIVO_RETRY_NDD).unlink(missing_ok=True)
                if (pasta_etapa / ".sem_ndd_docusign_bloqueado.txt").exists():
                    (pasta_etapa / ".sem_ndd_docusign_bloqueado.txt").unlink(missing_ok=True)
                    registrar_log("OK", "OPERADOR", f"Marcador .sem_ndd_docusign_bloqueado.txt removido após inclusão de {arquivo_seguro}.", site_id=pasta_segura)
            if tem_documento_rfi(pasta_etapa) and (pasta_etapa / MARCADOR_SEM_RFI).exists():
                (pasta_etapa / MARCADOR_SEM_RFI).unlink(missing_ok=True)
                registrar_log("OK", "OPERADOR", f"Marcador {MARCADOR_SEM_RFI} removido após inclusão de {arquivo_seguro}.", site_id=pasta_segura)
            invalidar_cache_painel()
            if pasta_apta_docusign(pasta_etapa):
                _disparar_docusign_background(pasta_segura)
            return {"status": "ANEXADO", "mensagem": f"Arquivo {arquivo_seguro} salvo em 03_Pronto_para_Envio"}

        return {"status": "ANEXADO", "mensagem": f"Arquivo {arquivo_seguro} salvo com sucesso"}
    finally:
        cm_pasta.__exit__(None, None, None)


class EnergiaClienteRequest(BaseModel):
    pasta_nome: str
    operadora: Optional[str] = "VIVO"
    usuario: Optional[str] = ""


@app.post("/vigia/energia-responsabilidade-cliente")
@app.post("/vigia/energia-cliente")
def marcar_energia_responsabilidade_cliente(req: EnergiaClienteRequest):
    pasta_segura = sanitizar_nome_item(req.pasta_nome)
    if not pasta_segura:
        raise HTTPException(status_code=400, detail="Nome de pasta inválido")

    loc = localizar_pasta_nas_filas(pasta_segura)
    if not loc or loc[1] != "02_Pendencias":
        etapa_atual = loc[1] if loc else "não encontrada"
        raise HTTPException(
            status_code=409,
            detail=f"A pasta está em {etapa_atual}. Ação permitida apenas para pastas em 02_Pendencias por falta de template."
        )

    pasta_pend, etapa_pend = loc
    if not pasta_pend.exists():
        raise HTTPException(status_code=404, detail="Pasta não encontrada no disco")

    # Valida se a operadora é VIVO
    meta = retomada_vivo.metadados(pasta_pend)
    operadora = (meta.get("operadora") or req.operadora or "").upper()
    if operadora != "VIVO":
        raise HTTPException(status_code=400, detail="Energia de responsabilidade do cliente é permitida apenas para operadora VIVO")

    if not retomada_vivo.espera_template(pasta_pend, meta):
        raise HTTPException(
            status_code=400,
            detail="A pasta não está esperando apenas o template de energia (possui outro bloqueio ou foi rejeitada pela Vivo)"
        )

    try:
        cm_pasta = trava_execucao_pasta_fly(pasta_segura)
        cm_pasta.__enter__()
    except RuntimeError:
        raise HTTPException(status_code=409, detail=f"Pasta {pasta_segura} está em execução no FLY")

    try:
        usuario = (req.usuario or "").strip() or "operador"
        retomada_vivo.marcar_responsabilidade_cliente(pasta_pend, usuario=usuario)

        # Valida com o gatekeeper (com o marcador, deve vir válido com TipoEnergia.NENHUM)
        try:
            gk = validar_pasta_site(pasta_pend)
            if not gk.valido or not gk.decisao_energia or gk.decisao_energia.tipo != TipoEnergia.NENHUM:
                (pasta_pend / retomada_vivo.MARCADOR_CLIENTE).unlink(missing_ok=True)
                raise HTTPException(status_code=500, detail=f"Falha na validação do gatekeeper: {gk.motivo_bloqueio}")
        except HTTPException:
            raise
        except Exception as e_gk:
            (pasta_pend / retomada_vivo.MARCADOR_CLIENTE).unlink(missing_ok=True)
            raise HTTPException(status_code=500, detail=f"Erro interno ao validar com o gatekeeper: {e_gk}")

        # Move de 02_Pendencias para 01_Entrada
        pasta_entrada = DIR_ENTRADA / pasta_segura
        if pasta_entrada.exists():
            (pasta_pend / retomada_vivo.MARCADOR_CLIENTE).unlink(missing_ok=True)
            raise HTTPException(
                status_code=409,
                detail=f"Destino 01_Entrada/{pasta_segura} já existe. Remova ou renomeie a pasta de destino antes de liberar."
            )

        shutil.move(str(pasta_pend), str(pasta_entrada))
        for padrao in (".*_bloqueado.txt", ".sem_*.txt", ".aguardando_*.txt", ".pendencia_*.txt"):
            for m in pasta_entrada.glob(padrao):
                m.unlink(missing_ok=True)

        meta["energia"] = "NENHUM_CLIENTE"
        try:
            (pasta_entrada / "metadados.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass

        _, id_detentora, _, site_id = extrair_identificadores_site(pasta_entrada)
        try:
            db.atualizar_site_esteira(
                site_id=site_id or pasta_segura,
                operadora="VIVO",
                id_winity=id_detentora or "",
                pasta_atual=str(pasta_entrada),
                etapa_esteira="01_Entrada",
                situacao="Energia: responsabilidade do cliente — site movido para 01 e acionando FLY"
            )
        except Exception as e_db:
            registrar_log("WARN", "DB", f"Aviso ao atualizar banco para {pasta_segura}: {e_db}", site_id=pasta_segura)

        invalidar_cache_painel()
        registrar_log(
            "OK", "OPERADOR",
            f"Site {pasta_segura} liberado como energia do cliente (Tipo = Nenhum) por {usuario}. Movido para 01_Entrada e acionando FLY!",
            operadora="VIVO", site_id=pasta_segura
        )
    finally:
        # Solta a trava antes de disparar o background
        cm_pasta.__exit__(None, None, None)

    _disparar_fly_background(pasta_entrada)
    return {
        "status": "SANADO",
        "mensagem": f"Site {pasta_segura} liberado com energia do cliente. Movido para 01_Entrada e FLY acionado!"
    }


@app.get("/vigia/arquivos/{pasta_nome}")
def listar_arquivos_pasta(pasta_nome: str):
    loc = localizar_pasta_nas_filas(pasta_nome)
    if not loc:
        raise HTTPException(status_code=404, detail="Pasta não encontrada")

    pasta_alvo, etapa_alvo = loc
    arquivos = []
    try:
        itens = list(pasta_alvo.iterdir())
    except Exception as e:
        registrar_log("WARN", "ARQUIVOS", f"Erro ao listar arquivos de {pasta_alvo.name}: {e}", site_id=pasta_alvo.name)
        itens = []

    for f in sorted(itens, key=lambda x: (not x.name.startswith("."), x.name.lower())):
        if f.is_file():
            is_bloqueio = (f.name.startswith(".") and f.name.endswith(".txt")) or ("bloqueado" in f.name.lower())
            arquivos.append({
                "nome": f.name,
                "tamanho_kb": round(f.stat().st_size / 1024, 1),
                "is_bloqueio": is_bloqueio,
                "mtime": formatar_data_hora(ts=f.stat().st_mtime)
            })

    return {
        "pasta_nome": pasta_alvo.name,
        "etapa": etapa_alvo,
        "arquivos": arquivos
    }


class MoverPastaRequest(BaseModel):
    pasta_nome: str
    etapa_destino: str
    descricao: Optional[str] = None
    limpar_bloqueios: bool = True


@app.post("/vigia/mover-pasta")
def mover_pasta_stage(req: MoverPastaRequest):
    pasta_nome = sanitizar_nome_item(req.pasta_nome)
    etapa_dest = (req.etapa_destino or "").strip()
    filas_map = {
        "01_Entrada": DIR_ENTRADA,
        "02_Pendencias": DIR_PENDENCIAS,
        "03_Pronto_para_Envio": DIR_PRONTO,
        "04_Concluidos": FILA_ROOT / "04_Concluidos",
    }
    if not pasta_nome:
        raise HTTPException(status_code=400, detail="Nome de pasta inválido.")
    if etapa_dest not in filas_map:
        raise HTTPException(status_code=400, detail=f"Stage de destino inválido: {etapa_dest}")

    loc = localizar_pasta_nas_filas(pasta_nome)
    if not loc:
        raise HTTPException(status_code=404, detail="Pasta não encontrada nas filas.")
    pasta_origem, etapa_origem = loc
    dir_dest = filas_map[etapa_dest]
    dir_dest.mkdir(parents=True, exist_ok=True)
    desc = (req.descricao or "").strip()

    with trava_execucao_pasta_fly(pasta_nome):
        if etapa_origem == etapa_dest:
            pasta_final = pasta_origem
        else:
            pasta_final = dir_dest / pasta_origem.name
            if pasta_final.exists():
                pasta_final = dir_dest / f"{pasta_origem.name}_{datetime.now():%Y%m%d_%H%M%S}"
            shutil.move(str(pasta_origem), str(pasta_final))

        if req.limpar_bloqueios:
            for padrao in (".*_bloqueado.txt", ".sem_*.txt", ".pendencia_*.txt", ".aguardando_*.txt", ".bloqueado_*.txt", ".conflito_*.txt"):
                for m in pasta_final.glob(padrao):
                    m.unlink(missing_ok=True)

        if desc:
            (pasta_final / ".movido_manual.txt").write_text(
                f"Situação: {desc}\nMovido manualmente de {etapa_origem} para {etapa_dest} em {datetime.now():%d/%m/%Y %H:%M:%S}\n",
                encoding="utf-8",
            )
            meta = ler_metadados_pasta(pasta_final)
            meta["descricao_manual"] = desc
            meta["movido_manual_em"] = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
            try:
                _escrever_json_atomico(pasta_final / "metadados.json", meta)
            except Exception:
                pass

        op, id_winity, _, site_id = extrair_identificadores_site(pasta_final)
        try:
            db.atualizar_site_esteira(
                site_id=site_id or pasta_final.name,
                operadora=op or "VIVO",
                id_winity=id_winity or "",
                pasta_atual=str(pasta_final),
                etapa_esteira=etapa_dest,
                pronto_docusign=0 if etapa_dest == "04_Concluidos" else None,
                situacao=desc or f"Movido manualmente para {etapa_dest}",
            )
        except Exception:
            pass

    invalidar_cache_painel()
    registrar_log(
        "OK",
        "OPERADOR",
        f"Pasta {pasta_final.name} movida de {etapa_origem} para {etapa_dest}" + (f" ({desc})" if desc else ""),
        operadora=op,
        site_id=site_id or pasta_final.name,
    )
    return {
        "status": "SUCESSO",
        "pasta_nome": pasta_final.name,
        "etapa_origem": etapa_origem,
        "etapa_destino": etapa_dest,
        "descricao": desc,
    }


class ExcluirArquivoRequest(BaseModel):
    pasta_nome: str
    nome_arquivo: str


@app.post("/vigia/excluir-arquivo")
def excluir_arquivo_pasta(req: ExcluirArquivoRequest):
    pasta_nome = sanitizar_nome_item(req.pasta_nome)
    nome_arquivo = sanitizar_nome_item(req.nome_arquivo)
    if not pasta_nome or not nome_arquivo:
        raise HTTPException(status_code=400, detail="Nome de pasta ou arquivo inválido")

    loc = localizar_pasta_nas_filas(pasta_nome)
    if not loc:
        raise HTTPException(status_code=404, detail="Pasta não encontrada")

    pasta_alvo, _ = loc
    arq = (pasta_alvo / nome_arquivo).resolve()
    if not arq.is_relative_to(pasta_alvo.resolve()) or not arq.exists():
        raise HTTPException(status_code=404, detail="Arquivo não encontrado na pasta")

    is_bloqueio = (arq.name.startswith(".") and arq.name.endswith(".txt")) or ("bloqueado" in arq.name.lower())
    try:
        arq.unlink()
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Erro ao excluir arquivo: {e}")

    invalidar_cache_painel()
    if is_bloqueio:
        if nome_arquivo == MARCADOR_KIT and pasta_alvo.parent == DIR_PRONTO:
            (pasta_alvo / LIBERADO_KIT).write_text(
                f"Liberado manualmente pelo operador em {datetime.now():%d/%m/%Y %H:%M:%S}\n",
                encoding="utf-8"
            )
        registrar_log("INFO", "OPERADOR", f"Bloqueio manual '{nome_arquivo}' removido na pasta {pasta_nome}.", site_id=pasta_nome)
        if pasta_alvo.parent == DIR_PRONTO and pasta_apta_docusign(pasta_alvo):
            _disparar_docusign_background(pasta_nome)
    else:
        registrar_log("INFO", "OPERADOR", f"Arquivo '{nome_arquivo}' excluído na pasta {pasta_nome}.", site_id=pasta_nome)

    return {"status": "SUCESSO", "mensagem": f"Arquivo '{nome_arquivo}' excluído com sucesso."}


# -------------------------------------------------------------
# EXECUÇÃO DOCUSIGN SOB DEMANDA E AUTOMÁTICA
# -------------------------------------------------------------
class ExecutarDocuSignRequest(BaseModel):
    pasta_nome: Optional[str] = None
    operadora: Optional[str] = None
    motor: Optional[str] = "api"
    headless: Optional[bool] = True
    modo: Optional[str] = None


@app.post("/vigia/executar-docusign")
def disparar_docusign(req: ExecutarDocuSignRequest):
    cfg = carregar_config_vigia()
    modo_efetivo = (req.modo or cfg.get("docu") or "direto").strip().lower()
    so_em_kit = bool(cfg.get("elaborar_kit", True))
    sem_enviar_flag = modo_efetivo in ("sem_enviar", "interativo")

    cmd = [
        "python", "/app/run_docusign.py",
        "--fila-dir", str(FILA_ROOT),
        "--motor", req.motor or "api"
    ]
    if req.headless:
        cmd.append("--headless")
    if sem_enviar_flag:
        cmd.extend(["--sem-enviar", "--sem-mover"])
    if req.pasta_nome:
        nome_limpo = sanitizar_nome_item(req.pasta_nome)
        cmd.extend(["--site", nome_limpo])
        if not so_em_kit:
            pasta_alvo = DIR_PRONTO / nome_limpo
            if (pasta_alvo / MARCADOR_KIT).exists():
                (pasta_alvo / MARCADOR_KIT).unlink(missing_ok=True)
    if req.operadora:
        cmd.extend(["--operadora", req.operadora])

    env_ds = {
        **os.environ,
        "DOCUSIGN_SO_EM_ELABORAR_KIT": "true" if so_em_kit else "false",
    }

    site_ident = req.pasta_nome or "TODOS_APTOS"
    registrar_log(
        "INFO",
        "DOCUSIGN",
        f"Disparando DocuSign para {site_ident} (modo={modo_efetivo}, elaborar_kit={so_em_kit})...",
        site_id=site_ident,
    )

    try:
        with _DOCUSIGN_LOCK:
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=300, env=env_ds)
        saida = (res.stdout or "") + (res.stderr or "")
        nao_enviado = ("NÃO ENVIADO" in saida) or ("NAO ENVIADO" in saida)
        sucesso = (res.returncode == 0) and (not nao_enviado) and (
            "04_Concluidos" in saida
            or "Rascunho criado" in saida
            or "Processamento do DocuSign concluído com sucesso" in saida
        )
        if not sucesso and req.pasta_nome:
            pasta_falha = DIR_PRONTO / sanitizar_nome_item(req.pasta_nome)
            if pasta_falha.exists() and not any(pasta_falha.glob(".*_bloqueado.txt")):
                m_res = re.search(r"Resultado\s*:\s*(.+)", saida)
                motivo_ds = m_res.group(1).strip() if m_res else "Envio DocuSign não concluído"
                (pasta_falha / ".erro_docusign_bloqueado.txt").write_text(
                    f"DOCUSIGN NÃO ENVIADO\nSituação: {motivo_ds}\nConferido em: {datetime.now():%d/%m/%Y %H:%M:%S}\n",
                    encoding="utf-8",
                )
        if sucesso and sem_enviar_flag and req.pasta_nome:
            pasta_rasc = DIR_PRONTO / sanitizar_nome_item(req.pasta_nome)
            if pasta_rasc.exists():
                (pasta_rasc / ".docusign_rascunho.txt").write_text(
                    f"Rascunho criado sem enviar (modo {modo_efetivo}) em {datetime.now():%d/%m/%Y %H:%M:%S}\n",
                    encoding="utf-8",
                )
        invalidar_cache_painel()

        if sucesso:
            msg_ok = (
                f"Rascunho DocuSign criado (modo {modo_efetivo}, sem enviar) para {site_ident}!"
                if sem_enviar_flag
                else f"DocuSign enviado com sucesso para {site_ident}!"
            )
            registrar_log("OK", "DOCUSIGN", msg_ok, site_id=site_ident)
        else:
            linhas_falha = [l.strip() for l in saida.splitlines() if "falha" in l.lower() or "erro" in l.lower() or "bloqueado" in l.lower() or "aviso" in l.lower()]
            resumo = linhas_falha[-1] if linhas_falha else f"Código {res.returncode}"
            registrar_log("WARN", "DOCUSIGN", f"Retorno DocuSign {site_ident}: {resumo}", site_id=site_ident)

        return {
            "status": "SUCESSO" if sucesso else "FALHA",
            "modo": modo_efetivo,
            "elaborar_kit": so_em_kit,
            "returncode": res.returncode,
            "saida": saida[-3000:] if len(saida) > 3000 else saida
        }
    except subprocess.TimeoutExpired:
        registrar_log("ERRO", "DOCUSIGN", f"Timeout DocuSign para {site_ident} (>300s).", site_id=site_ident)
        return {"status": "TIMEOUT", "mensagem": "DocuSign excedeu o tempo limite de 300s"}
    except Exception as e:
        registrar_log("ERRO", "DOCUSIGN", f"Exceção ao disparar DocuSign: {e}", site_id=site_ident)
        return {"status": "ERRO", "mensagem": str(e)}


# -------------------------------------------------------------
# CONFIGURAÇÕES E DEDUPLICAÇÃO PARA O N8N (Pontos B.1, B.2, C.2)
# -------------------------------------------------------------
@app.get("/vigia/config")
def obter_configuracoes():
    cfg = carregar_config_vigia()
    horas = int(cfg.get("horas_retroativas", 36))
    corte_iso = (datetime.now(timezone.utc) - timedelta(hours=horas)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        **cfg,
        "caixa_email": resolver_email_caixa(cfg.get("caixa", "eder")),
        "data_corte_iso": corte_iso,
        "ids_processados": listar_ids_ativos_processados(limite=500),
    }


@app.post("/vigia/config")
def salvar_configuracoes(cfg: dict = Body(...)):
    dados_atuais = salvar_config_vigia(cfg)
    return {"status": "SUCESSO", "config": dados_atuais}


# -------------------------------------------------------------
# GESTÃO DE CREDENCIAIS DO FLY (VIVO)
# -------------------------------------------------------------
class FlyCredenciaisRequest(BaseModel):
    usuario: str
    senha: Optional[str] = None


class TestarLoginFlyRequest(BaseModel):
    usuario: Optional[str] = None
    senha: Optional[str] = None


@app.get("/vigia/fly-credenciais")
def endpoint_obter_fly_credenciais():
    """Retorna metadados seguros sobre as credenciais ativas do FLY (sem expor a senha)."""
    bloq = obter_bloqueio_auth_fly()
    return {**obter_info_credenciais_fly(), "auth_bloqueada": bool(bloq), "bloqueio_auth": bloq}


@app.post("/vigia/fly-credenciais")
def endpoint_salvar_fly_credenciais(req: FlyCredenciaisRequest):
    """Atualiza as credenciais do FLY com persistência em disco e memória."""
    u = (req.usuario or "").strip()
    if not u:
        raise HTTPException(status_code=422, detail="O campo usuário não pode ser vazio.")
    info = salvar_credenciais_fly(u, req.senha)
    registrar_log(
        "INFO",
        "CONFIG",
        f"Credenciais do FLY atualizadas para usuário '{u}' (fonte: {info.get('fonte', 'arquivo')})",
        operadora="VIVO"
    )
    return {"status": "SUCESSO", **info}


@app.post("/vigia/testar-login-fly")
def endpoint_testar_login_fly(req: TestarLoginFlyRequest):
    """Testa autenticação no portal FLY (Keycloak Vivo) sem salvar previamente."""
    u = (req.usuario or "").strip()
    s = (req.senha or "").strip() if req.senha is not None else ""

    if not u or not s:
        u_cfg, s_cfg = obter_credenciais_fly()
        u = u or u_cfg
        s = s or s_cfg

    if not u:
        return {"sucesso": False, "mensagem": "Informe o usuário do FLY para testar."}
    if not s:
        return {"sucesso": False, "mensagem": "Nenhuma senha informada ou configurada para o FLY."}

    # Execução serializada para não colidir com execuções do robô
    with FLY_LOCK:
        try:
            with sync_playwright() as p:
                proxy_kwargs = {}
                proxy_url = os.environ.get("FLY_PROXY", "http://vpn-vivo:8888")
                if os.name != "nt" or "FLY_PROXY" in os.environ:
                    proxy_kwargs["proxy"] = {"server": proxy_url}

                browser = p.chromium.launch(
                    headless=True,
                    args=["--no-sandbox", "--disable-setuid-sandbox", "--ignore-certificate-errors", "--disable-web-security"],
                    **proxy_kwargs
                )
                context = browser.new_context(ignore_https_errors=True)
                page = context.new_page()
                try:
                    page.goto("https://fly.vivo.com.br/panel/sci-fcu/list", wait_until="domcontentloaded", timeout=30000)
                    for _ in range(10):
                        page.wait_for_timeout(500)
                        if "/realms/fly/" in page.url or page.locator("#username").count() > 0:
                            break

                    if "/realms/fly/" in page.url or page.locator("#username").count() > 0:
                        page.fill("#username", u)
                        page.fill("#password", s)
                        page.click("#kc-login")
                        try:
                            page.wait_for_url(lambda url: "/realms/fly/" not in url, timeout=25000)
                        except Exception:
                            msg_erro = ""
                            for sel in [".alert-error", "#input-error", ".kc-feedback-text", "span.kc-feedback-text"]:
                                if page.locator(sel).count() > 0:
                                    try:
                                        msg_erro = page.locator(sel).first.inner_text().strip()
                                        if msg_erro:
                                            break
                                    except Exception:
                                        pass
                            if msg_erro:
                                registrar_log("AVISO", "FLY-AUTH", f"Teste de login FLY falhou para '{u}': {msg_erro}", operadora="VIVO")
                                return {"sucesso": False, "mensagem": f"Keycloak Vivo recusou o login: {msg_erro}"}
                            registrar_log("AVISO", "FLY-AUTH", f"Teste de login FLY falhou para '{u}': timeout ou credenciais rejeitadas", operadora="VIVO")
                            return {"sucesso": False, "mensagem": "Login não concluiu: verifique se as credenciais estão corretas ou se a VPN está ativa."}

                    u_cfg, s_cfg = obter_credenciais_fly()
                    if u == u_cfg and s == s_cfg:
                        limpar_bloqueio_auth_fly()
                        salvar_storage_state_fly(context)
                    registrar_log("INFO", "FLY-AUTH", f"Teste de login FLY concluído com SUCESSO para '{u}'", operadora="VIVO")
                    return {"sucesso": True, "mensagem": f"Login no portal FLY autenticado com sucesso para o usuário {u}!"}
                finally:
                    try:
                        context.close()
                        browser.close()
                    except Exception:
                        pass
        except Exception as e:
            registrar_log("ERRO", "FLY-AUTH", f"Erro no teste de login FLY para '{u}': {e}", operadora="VIVO")
            return {"sucesso": False, "mensagem": f"Erro ao conectar ao FLY: {e}"}



class EmailsNovosRequest(BaseModel):
    ids: List[str] = []


@app.post("/vigia/emails-novos")
def filtrar_emails_novos(req: EmailsNovosRequest):
    processados = set(listar_ids_ativos_processados(limite=1000))
    nao_processados = [i for i in (req.ids or []) if i and i.strip() not in processados]
    return {"nao_processados": nao_processados, "total_processados_ativos": len(processados)}


# -------------------------------------------------------------
# STATUS DO VIGIA (LIGADO / DESLIGADO)
# -------------------------------------------------------------
class VigiaStatusRequest(BaseModel):
    ligar: bool


@app.get("/vigia/status")
def obter_status_vigia():
    ativo = carregar_status_vigia()
    return {"ativo": ativo, "sucesso": True}


@app.post("/vigia/status")
def alterar_status_vigia(req: VigiaStatusRequest):
    ativo = salvar_status_vigia(req.ligar)
    status_str = "LIGADO" if ativo else "DESLIGADO"
    return {"ativo": ativo, "sucesso": True, "status": status_str}


# -------------------------------------------------------------
# LINHA DO TEMPO DO SITE (Ponto A.3 e D.1)
# -------------------------------------------------------------
@app.get("/vigia/linha-tempo/{pasta_nome}")
def obter_linha_tempo_site(pasta_nome: str):
    return construir_linha_tempo_site(pasta_nome)


# -------------------------------------------------------------
# LOTE DE SITES SOB DEMANDA (Padrão {winity}_{operadora} - Ponto A.4)
# -------------------------------------------------------------
@app.post("/vigia/executar-lote")
def processar_lote_sites(req: ExecutarLoteRequest):
    """Lote completo (bot/pipeline/lote_worker.py, 06/11/2026): busca o e-mail de cada site na caixa (Graph), baixa os
    anexos, monta a pasta com data e metadados e agenda FLY / PPI+NDD / DocuSign com as funções do próprio worker."""
    from bot.pipeline.lote_worker import GanchosWorker, executar_lote_worker
    cfg = carregar_config_vigia()
    saida = executar_lote_worker(
        req.operadora, req.etapa, [{"id_winity": s.id_winity, "id_operadora": s.id_operadora} for s in req.sites],
        FILA_ROOT,
        GanchosWorker(
            registrar_log=registrar_log,
            disparar_fly=_disparar_fly_background,
            disparar_docusign=lambda nome, op=None: _disparar_docusign_background(nome, operadora=op),
            pasta_apta_docusign=lambda pasta: pasta_apta_docusign(pasta, cfg),
            invalidar_cache=invalidar_cache_painel,
        ),
        modo_ndd=(cfg.get("ndd") or "conferencia"),
    )
    if saida.get("erro"):
        raise HTTPException(status_code=503 if "acesso" in saida["erro"] else 400, detail=saida["erro"])
    return saida
