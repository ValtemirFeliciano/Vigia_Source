"""Cliente da API do FLY (Vivo) pela sessão do navegador (Playwright).

O FLY é um app Angular; tudo o que a tela faz é uma chamada JSON com token Bearer do Keycloak
(realm 'fly', client 'fly-frontend-vivo', ~30 min). O token é lido das requisições da própria página,
que o renova sozinha. Endpoints tirados do código do app (bundles 4702.js / 90.js, 16/10/2026):

  busca         GET   /sci/api/v1/sci?query=...                       (ufSigla=ik="X" é "contém")
  detalhe       GET   /sci/api/v1/sci/{sciId}
  data servidor GET   /sci/api/v1/dataAtual                           ({result:{dataAtual:"dd/mm/aaaa"}})
  tarefa        GET   /camundaapi/camunda/process-instances/{pid}     (tasks[0].id = taskId)
  apropriar     POST  /camundaapi/camunda/tasks/{taskId}/claim        {userId: login}
  liberação RFI GET   /sci/api/v1/liberacaoRfi/{sciId}
                POST  /sci/api/v1/liberacaoRfi/{sciId}  (cria)  |  PATCH (altera)
  gerar RFI doc GET   /sci/api/v1/liberacaoRfi/{sciId}/pdfRfi         (CRIA um anexo <UFSigla>_RFI_Vnnn.pdf)
  anexos        GET   /anexo/api/v1/anexos?query=pasta=={pid}
                POST  /anexo/api/v1/anexos   multipart file + metadata
                GET   /anexo/api/v1/anexos/{id}/download
  completar     POST  /camundaapi/camunda/tasks/{taskId}/complete     {variables:{...}, withVariablesInReturn:true}

Regras que na tela são do front e aqui são aplicadas em Python:
  - data da RFI entre (data do servidor - 30 dias) e a data do servidor;
  - Liberação RFI: DEFINITIVA exige UC, medidor e concessionária; PROVISÓRIA exige cedente;
  - "Confirma que anexou o Relatório Fotográfico" obrigatório.
"""
from __future__ import annotations

import base64
import datetime as _dt
import json
import mimetypes
import re
import time
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Optional
from bot.credenciais_fly import obter_credenciais_fly

BASE = "https://fly.vivo.com.br"
URL_LISTA = BASE + "/panel/sci-fcu/list"

FILTRO_WINITY = ('(processoEmpresaEscopo==WINITY) and (workflowId==ampliacao_sharing or '
                 'workflowId==site_novo_sharing) and taskName!=("Abrir SCI")')
WORKFLOW_SITE_NOVO = "site_novo_sharing"
TASK_LIBERAR_RFI = "LiberarRFITask"
TASKNAME_LIBERAR_RFI = "Liberar RFI"
DIAS_RETROATIVOS_DATA_RFI = 30
RE_RFI_GERADO = re.compile(r"_RFI_V\d+", re.IGNORECASE)
RE_VERSAO = re.compile(r"_V\d{3}(?=\.[^.]+$)", re.IGNORECASE)


class FlyApiErro(RuntimeError):
    """Erro de uma etapa da API (a etapa vai para o diagnóstico)."""

    def __init__(self, etapa: str, mensagem: str, detalhe: Optional[dict] = None):
        super().__init__(mensagem)
        self.etapa = etapa
        self.detalhe = detalhe or {}


class FlyAuthCredenciaisInvalidasError(FlyApiErro):
    """Erro explícito de credencial inválida ou senha expirada no Keycloak (dispara bloqueio preventivo)."""


def normalizar_nome_anexo(nome: str) -> str:
    """Nome comparável: sem os sufixos de versão que o FLY acrescenta (_V001), sem acento e sem caixa."""
    nome = nome or ""
    while RE_VERSAO.search(nome):
        nome = RE_VERSAO.sub("", nome, count=1)
    nome = unicodedata.normalize("NFKD", nome)
    nome = "".join(c for c in nome if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", nome).strip().lower()


def data_iso_fly(data_br: str) -> str:
    """'dd/mm/aaaa' -> o que o p-calendar do FLY envia: meia-noite de Brasília em ISO UTC."""
    d = _dt.datetime.strptime(data_br, "%d/%m/%Y")
    return (d + _dt.timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def data_br_de_iso(valor: Optional[str]) -> str:
    """ISO do FLY ('2026-10-15T03:00:00.000Z' ou '2026-10-15') -> 'dd/mm/aaaa' no fuso de Brasília."""
    if not valor:
        return ""
    s = str(valor)
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})(?:T(\d{2}):(\d{2}))?", s)
    if not m:
        return s
    d = _dt.datetime(int(m[1]), int(m[2]), int(m[3]), int(m[4] or 0), int(m[5] or 0))
    if m[4] is not None and s.endswith("Z"):
        d -= _dt.timedelta(hours=3)
    return d.strftime("%d/%m/%Y")


def ajustar_data_rfi(data_br: Optional[str], hoje_servidor: _dt.date) -> tuple:
    """Mesma regra do calendário da tela: entre hoje-30 dias e hoje.
    Data antiga vira o dia mais antigo permitido; data futura ou inválida vira hoje.
    Retorna (data dd/mm/aaaa, ajustada?)."""
    minimo = hoje_servidor - _dt.timedelta(days=DIAS_RETROATIVOS_DATA_RFI)
    try:
        d = _dt.datetime.strptime((data_br or "").strip(), "%d/%m/%Y").date()
    except ValueError:
        return hoje_servidor.strftime("%d/%m/%Y"), True
    if d < minimo:
        return minimo.strftime("%d/%m/%Y"), True
    if d > hoje_servidor:
        return hoje_servidor.strftime("%d/%m/%Y"), True
    return d.strftime("%d/%m/%Y"), False


class FlyApi:
    def __init__(self, page, usuario: str = "", senha: str = "", timeout_token_s: int = 40):
        """page: página Playwright do perfil .fly_profile (ou de uma janela já logada via CDP).
        usuario/senha (FLY_USER/FLY_PASS) só são usados se a sessão do Keycloak tiver expirado."""
        self.page = page
        self._token: Optional[str] = None
        self.ultima_etapa = "Autenticação no FLY"
        if not usuario or not senha:
            u_auto, s_auto = obter_credenciais_fly()
            usuario = usuario or u_auto
            senha = senha or s_auto
        self._usuario = usuario
        self._senha = senha
        page.on("request", self._capturar_token)
        page.goto(URL_LISTA, wait_until="domcontentloaded", timeout=60000)

        def _na_tela_login() -> bool:
            try:
                if "/realms/fly/" in (page.url or ""):
                    return True
                return page.locator("#username").count() > 0
            except Exception:
                return False

        for _ in range(12):
            page.wait_for_timeout(500)
            if self._token or _na_tela_login():
                break
        if not self._token and _na_tela_login():
            self._login(usuario, senha)
        inicio = time.time()
        while not self._token and time.time() - inicio < timeout_token_s:
            page.wait_for_timeout(500)
        if not self._token:
            raise FlyApiErro(self.ultima_etapa, "Sem token do FLY: sessão expirada ou VPN desconectada")

    # ------------------------------------------------------------------ sessão / HTTP
    def _login(self, usuario: str, senha: str):
        if not (usuario and senha):
            u_auto, s_auto = obter_credenciais_fly()
            usuario = usuario or u_auto
            senha = senha or s_auto
        if not (usuario and senha):
            raise FlyApiErro(self.ultima_etapa, "Sessão do FLY expirada e credenciais do FLY não configuradas")
        self.page.fill("#username", usuario)
        self.page.fill("#password", senha)
        self.page.click("#kc-login")
        try:
            self.page.wait_for_url(lambda url: "/realms/fly/" not in url, timeout=30000)
        except Exception:
            url_atual = (self.page.url or "").upper()
            pediu_nova_senha = "UPDATE_PASSWORD" in url_atual
            if not pediu_nova_senha:
                try:
                    pediu_nova_senha = self.page.locator("#password-new, input[name='password-new']").count() > 0
                except Exception:
                    pass
            if pediu_nova_senha:
                raise FlyAuthCredenciaisInvalidasError(
                    self.ultima_etapa,
                    "Senha do FLY expirada: Keycloak solicitou alteração obrigatória de senha.",
                )
            msg_erro = ""
            for seletor in [".alert-error", "#input-error", ".kc-feedback-text", "span.kc-feedback-text"]:
                try:
                    if self.page.locator(seletor).count() > 0:
                        msg_erro = self.page.locator(seletor).first.inner_text().strip()
                        if msg_erro:
                            break
                except Exception:
                    pass
            if msg_erro:
                msg_low = msg_erro.lower()
                if any(k in msg_low for k in (
                    "invalid username or password",
                    "usuário ou senha",
                    "nome de usuário ou senha",
                    "senha inválid",
                    "account is disabled",
                    "conta desativada",
                    "temporarily locked",
                    "expired",
                    "expirou",
                )):
                    raise FlyAuthCredenciaisInvalidasError(self.ultima_etapa, f"Falha no login Keycloak do FLY: {msg_erro}")
                raise FlyApiErro(self.ultima_etapa, f"Falha no login Keycloak do FLY: {msg_erro}")
            raise FlyApiErro(self.ultima_etapa, "Login no Keycloak do FLY não concluiu (usuário/senha ou indisponibilidade?)")

    def _capturar_token(self, req):
        # request.headers não traz Authorization nesta versão do Playwright: usar all_headers().
        if not req.url.startswith(BASE + "/") or ("/api/" not in req.url and "camundaapi" not in req.url):
            return
        try:
            auth = req.all_headers().get("authorization", "")
        except Exception:
            return
        if auth.startswith("Bearer "):
            self._token = auth  # a página renova sozinha; guardamos sempre o mais recente

    @property
    def claims(self) -> Dict[str, Any]:
        return json.loads(base64.urlsafe_b64decode(self._token.split(".")[1] + "=="))

    @property
    def login(self) -> str:
        return self.claims.get("preferred_username", "")

    def _garantir_token(self):
        if self.claims.get("exp", 0) - time.time() < 90:
            self.page.goto(URL_LISTA, wait_until="domcontentloaded", timeout=60000)
            self.page.wait_for_timeout(3000)

    def _req(self, metodo: str, caminho: str, params: Optional[dict] = None, corpo=None, multipart=None,
             esperado=(200, 201, 204), timeout: int = 90000):
        self._garantir_token()
        h = {"Authorization": self._token, "Accept": "application/json"}
        # ignore_https_errors por chamada: numa janela conectada por CDP o contexto não traz a opção
        # e o certificado da Vivo falha ("unable to verify the first certificate").
        kw: Dict[str, Any] = {"method": metodo, "headers": h, "timeout": timeout, "ignore_https_errors": True}
        if params:
            kw["params"] = params
        if multipart is not None:
            kw["multipart"] = multipart
        elif corpo is not None:
            h["Content-Type"] = "application/json"
            kw["data"] = json.dumps(corpo)
        try:
            r = self.page.request.fetch(BASE + caminho, **kw)
        except Exception as e:
            # a mensagem do Playwright inclui os cabeçalhos (com o token): não propagar
            msg = str(e).split("Call log:")[0].strip()
            raise FlyApiErro(self.ultima_etapa, f"{metodo} {caminho} falhou: {msg[:300]}") from None
        if r.status not in esperado:
            raise FlyApiErro(self.ultima_etapa, f"{metodo} {caminho} -> HTTP {r.status}: {r.text()[:300]}",
                             {"metodo": metodo, "caminho": caminho, "status": r.status, "corpo_enviado": corpo,
                              "resposta": r.text()[:2000]})
        return r

    def _json(self, metodo: str, caminho: str, **kw):
        r = self._req(metodo, caminho, **kw)
        txt = r.text()
        return json.loads(txt) if txt.strip() else {}

    @staticmethod
    def _result(js):
        return js.get("result", js) if isinstance(js, dict) else js

    # ------------------------------------------------------------------ busca
    def processos(self, sigla: str) -> List[Dict[str, Any]]:
        """Processos da Winity com a UFSigla EXATA (o 'ik' da API é 'contém')."""
        res = self._result(self._json("GET", "/sci/api/v1/sci", params={
            "pageindex": 0, "pagesize": 50, "sort": "id,ASC", "query": f'ufSigla=ik="{sigla}" and {FILTRO_WINITY}'}))
        itens = res.get("content", []) if isinstance(res, dict) else res
        return [i for i in itens if (i.get("ufSigla") or "").upper() == sigla.strip().upper()]

    def processos_por_detentora(self, id_detentora: str) -> List[Dict[str, Any]]:
        det = id_detentora.strip().upper()
        res = self._result(self._json("GET", "/sci/api/v1/sci", params={
            "pageindex": 0, "pagesize": 50, "sort": "id,ASC", "query": f'idDetentora=ik="{det}" and {FILTRO_WINITY}'}))
        itens = res.get("content", []) if isinstance(res, dict) else res
        return [i for i in itens if (i.get("idDetentora") or "").upper() == det]

    @staticmethod
    def detentora_base(id_detentora: Optional[str]) -> str:
        """ID Detentora como o FLY guarda: sem o sufixo COLLO e sem a letra do candidato
        (GORCX003_COLLO1 -> GORCX003, MTNVM004_B -> MTNVM004)."""
        det = (id_detentora or "").strip().upper()
        det = re.sub(r"[\s_\-]+[A-Z]$", "", det)          # MTRSR070_B, GORCX003_COLLO1_B
        det = re.sub(r"[\s_\-]*COLLO\d*$", "", det)       # GORCX003_COLLO1, GORCX003COLLO
        return re.sub(r"[\s_\-]+[A-Z]$", "", det)

    @staticmethod
    def _mesma_detentora(a: str, b: str) -> bool:
        return bool(a) and bool(b) and a.replace("O", "0") == b.replace("O", "0")

    @staticmethod
    def _cancelado(p: Dict[str, Any]) -> bool:
        return (p.get("status") or "").strip().lower().startswith("cancelad")

    def _por_detentora(self, det: str, motivo: str) -> tuple:
        """Site da detentora no FLY, desconsiderando processos cancelados; exige um site só.
        Retorna (sigla, processos_do_site) ou ("", [])."""
        for d in dict.fromkeys([det, det.replace("O", "0")]):
            procs = [p for p in self.processos_por_detentora(d) if not self._cancelado(p)]
            if not procs:
                continue
            siglas = sorted({(p.get("ufSigla") or "").upper() for p in procs})
            if len(siglas) > 1:
                # ex.: PACMT003 tem PACM6 e PACVI (candidatos A/B): não dá para escolher pelo ID Detentora
                raise FlyApiErro(self.ultima_etapa, f"ID Detentora {d} tem {len(siglas)} sites ativos no FLY "
                                 f"({', '.join(siglas)}) e {motivo}; conferir o ID Vivo")
            # devolve todos os processos dessa sigla (inclusive a Ampliação), como a busca por UFSigla
            return siglas[0], self.processos(siglas[0]) or procs
        return "", []

    def localizar(self, site_id: str, id_detentora: Optional[str] = None) -> tuple:
        """UFSigla (e variações O<->0), conferida contra o ID Detentora; se não bater, busca pelo ID Detentora.
        Retorna (sigla_encontrada, processos_do_site). Lista vazia = site não está no FLY."""
        self.ultima_etapa = f"Filtrar e Pesquisar Site ({site_id})"
        s = (site_id or "").strip().upper()
        det = self.detentora_base(id_detentora)
        tentativas = [s]
        if "O" in s:
            tentativas.append(s.replace("O", "0"))
        if "0" in s and not re.search(r"0+\d+$", s):
            tentativas.append(s.replace("0", "O"))
        for t in tentativas:
            if not t or not (procs := self.processos(t)):
                continue
            if not det:
                return t, procs
            # Vale a detentora do processo Site Novo (a Ampliação pode ser de outra, ex.: GOU45).
            ref = [p for p in procs if p.get("workflowId") == WORKFLOW_SITE_NOVO] or procs
            if not any(self._mesma_detentora(self.detentora_base(p.get("idDetentora")), det) for p in ref):
                # UFSigla de OUTRO site (RSVTA, 29/09/2026: e-mail RSVTA, template e detentora RSCXS007 = RSSUI)
                outras = ", ".join(sorted({p.get("idDetentora") or "?" for p in ref}))
                sigla_det, procs_det = self._por_detentora(det, f"a UFSigla '{t}' é da detentora {outras}")
                if procs_det:
                    self.sigla_corrigida = (t, sigla_det, f"é da detentora {outras}")
                    return sigla_det, procs_det
                raise FlyApiErro(self.ultima_etapa, f"UFSigla '{t}' é da detentora {outras} no FLY, não de {det}, "
                                 f"e {det} não tem processo ativo no FLY; conferir o ID Vivo e o ID Winity")
            if all(self._cancelado(p) for p in ref):
                # Site recadastrado com outra sigla (MTW13W, 21/10/2026: MTW13 cancelado, MT13W ativo, ambos MTNVM004)
                sigla_det, procs_det = self._por_detentora(det, f"a UFSigla '{t}' está cancelada")
                if procs_det and sigla_det != t:
                    self.sigla_corrigida = (t, sigla_det, "está cancelada")
                    return sigla_det, procs_det
            return t, procs
        if det:
            sigla_det, procs_det = self._por_detentora(det, f"a UFSigla '{s}' não foi encontrada")
            if procs_det:
                return sigla_det, procs_det
        # Fallback para pastas/metadados com ID Vivo e ID Winity invertidos (ex.: ESMRD003_ESJET, PAMJX004_A_PAMJ5)
        s_det = self.detentora_base(s)
        if s_det:
            sigla_inv, procs_inv = self._por_detentora(s_det, f"a UFSigla '{s}' foi buscada como ID Detentora")
            if procs_inv:
                self.sigla_corrigida = (s, sigla_inv, "ID Vivo/Winity invertido na pasta")
                return sigla_inv, procs_inv
        if det and det != s:
            procs_det_sigla = self.processos(det)
            if procs_det_sigla:
                self.sigla_corrigida = (s, det, "ID Vivo/Winity invertido na pasta")
                return det, procs_det_sigla
        return s, []

    def detalhe(self, sci_id) -> Dict[str, Any]:
        return self._result(self._json("GET", f"/sci/api/v1/sci/{sci_id}"))

    def data_servidor(self) -> _dt.date:
        try:
            r = self._result(self._json("GET", "/sci/api/v1/dataAtual"))
            return _dt.datetime.strptime(r["dataAtual"], "%d/%m/%Y").date()
        except Exception:
            return _dt.date.today()

    # ------------------------------------------------------------------ tarefa (Camunda)
    def tarefa(self, process_instance_id: str) -> Dict[str, Any]:
        pi = self._result(self._json("GET", f"/camundaapi/camunda/process-instances/{process_instance_id}"))
        tasks = (pi or {}).get("tasks") or []
        if not tasks:
            raise FlyApiErro(self.ultima_etapa, "Processo sem tarefa ativa no Camunda", {"process_instance": pi})
        return tasks[0]

    @staticmethod
    def dono_tarefa(t: Dict[str, Any]) -> str:
        """A API do FLY devolve 'assigneeName' (vazio = tarefa do grupo); 'assignee' fica por compatibilidade."""
        return (t.get("assignee") or t.get("assigneeName") or "").strip()

    def eh_meu(self, dono: str) -> bool:
        c = self.claims
        return dono.lower() in {(c.get("preferred_username") or "").lower(), (c.get("name") or "").lower()} - {""}

    def apropriar(self, process_instance_id: str) -> Dict[str, Any]:
        """Claim da tarefa para o login do token. Não faz nada se já for do robô; erro se for de outra pessoa."""
        self.ultima_etapa = "Apropriar Tarefa no FLY"
        t = self.tarefa(process_instance_id)
        dono = self.dono_tarefa(t)
        if dono and self.eh_meu(dono):
            return t
        if dono:
            raise FlyApiErro(self.ultima_etapa, f"Tarefa apropriada por outro usuário ({dono}); não vou tomar a tarefa")
        self._req("POST", f"/camundaapi/camunda/tasks/{t['id']}/claim", corpo={"userId": self.login})
        t2 = self.tarefa(process_instance_id)
        if not self.eh_meu(self.dono_tarefa(t2)):
            raise FlyApiErro(self.ultima_etapa, "Claim respondeu OK mas a tarefa não ficou com o robô",
                             {"tarefa": {k: v for k, v in t2.items() if k != "buttons"}})
        return t2

    # ------------------------------------------------------------------ liberação RFI
    def liberacao_rfi(self, sci_id) -> Optional[Dict[str, Any]]:
        try:
            return self._result(self._json("GET", f"/sci/api/v1/liberacaoRfi/{sci_id}")) or None
        except FlyApiErro as e:
            if e.detalhe.get("status") == 404:
                return None
            raise

    @staticmethod
    def diferencas_liberacao(corpo: Dict[str, Any], gravado: Optional[Dict[str, Any]]) -> Dict[str, tuple]:
        gravado = gravado or {}
        dif = {}
        for k, v in corpo.items():
            g = gravado.get(k)
            if k == "dataRfi":
                if data_br_de_iso(g) != data_br_de_iso(v):
                    dif[k] = (v, g)
            elif (v or None) != (g or None):
                dif[k] = (v, g)
        return dif

    def salvar_liberacao_rfi(self, sci_id, corpo: Dict[str, Any]) -> tuple:
        """POST se ainda não existe, PATCH se existe (igual ao botão Salvar). Relê e confere campo a campo.
        Retorna (gravado, mudou). Se já estava igual, não grava nada (mudou=False)."""
        self.ultima_etapa = "Preencher Seção Liberação RFI"
        atual = self.liberacao_rfi(sci_id)
        if atual and atual.get("id") and not self.diferencas_liberacao(corpo, atual):
            return atual, False
        metodo = "PATCH" if atual and atual.get("id") else "POST"
        self._req(metodo, f"/sci/api/v1/liberacaoRfi/{sci_id}", corpo=corpo)
        gravado = self.liberacao_rfi(sci_id) or {}
        diferencas = self.diferencas_liberacao(corpo, gravado)
        if diferencas:
            raise FlyApiErro(self.ultima_etapa, f"Liberação RFI não ficou como enviado: {diferencas}",
                             {"enviado": corpo, "gravado": gravado})
        return gravado, True

    def rfi_existente(self, process_instance_id: str) -> Optional[Dict[str, Any]]:
        """Último anexo <UFSigla>_RFI_Vnnn.pdf gerado pelo FLY no processo (maior id), ou None."""
        rfis = [a for a in self.anexos(process_instance_id)
                if RE_RFI_GERADO.search(a.get("nomeArquivo", "")) and a.get("nomeArquivo", "").lower().endswith(".pdf")
                and (a.get("tipoDocumento") or "").upper() == "RFI"]
        return max(rfis, key=lambda a: a.get("id") or 0) if rfis else None

    def gerar_rfi_doc(self, sci_id, destino: Path, reaproveitar: Optional[Dict[str, Any]] = None) -> Path:
        """ESCRITA: o FLY gera o PDF e o guarda como anexo (<UFSigla>_RFI_Vnnn.pdf). Baixa para a pasta do site.
        reaproveitar: anexo RFI já existente (Liberação RFI sem mudança) -> só baixa, não gera versão nova."""
        self.ultima_etapa = "Gerar Documento RFI ('Gerar RFI Doc')"
        if reaproveitar:
            anexo = reaproveitar
        else:
            anexo = self._result(self._json("GET", f"/sci/api/v1/liberacaoRfi/{sci_id}/pdfRfi", timeout=180000))
        if not isinstance(anexo, dict) or not anexo.get("id"):
            raise FlyApiErro(self.ultima_etapa, f"Resposta inesperada do pdfRfi: {str(anexo)[:300]}")
        nome = anexo.get("nomeArquivo") or f"RFI_{sci_id}.pdf"
        if not RE_RFI_GERADO.search(nome):
            raise FlyApiErro(self.ultima_etapa, f"Nome do RFI gerado fora do padrão _RFI_Vnnn: {nome}")
        conteudo = self.baixar_anexo(anexo["id"])
        if not conteudo.startswith(b"%PDF"):
            raise FlyApiErro(self.ultima_etapa, f"Download do RFI {nome} não é um PDF")
        destino = Path(destino)
        destino.mkdir(parents=True, exist_ok=True)
        caminho = destino / nome
        caminho.write_bytes(conteudo)
        return caminho

    # ------------------------------------------------------------------ anexos
    def anexos(self, process_instance_id: str) -> List[Dict[str, Any]]:
        res = self._result(self._json("GET", "/anexo/api/v1/anexos", params={
            "pageindex": 0, "pagesize": 500, "sort": "id,ASC", "query": f"pasta=={process_instance_id}"}))
        return res.get("content", []) if isinstance(res, dict) else (res or [])

    def baixar_anexo(self, anexo_id) -> bytes:
        return self._req("GET", f"/anexo/api/v1/anexos/{anexo_id}/download", timeout=180000).body()

    def anexar(self, process_instance_id: str, caminho: Path) -> Dict[str, Any]:
        caminho = Path(caminho)
        mime = mimetypes.guess_type(caminho.name)[0] or "application/octet-stream"
        metadata = {"pasta": process_instance_id, "nomeArquivo": caminho.name, "tipoConteudo": mime,
                    "nomeTabela": "anexos", "usuarioInclusao": self.login}
        r = self._req("POST", "/anexo/api/v1/anexos", timeout=180000, multipart={
            "file": {"name": caminho.name, "mimeType": mime, "buffer": caminho.read_bytes()},
            "metadata": {"name": "blob", "mimeType": "application/json",
                         "buffer": json.dumps(metadata).encode("utf-8")},
        })
        return self._result(r.json())

    def anexar_sem_duplicar(self, process_instance_id: str, arquivos: List[Path]) -> Dict[str, List[str]]:
        """Envia só o que ainda não está no processo (compara sem o _Vnnn) e confere relendo a lista."""
        self.ultima_etapa = f"Upload de Anexos ({len(arquivos)} arquivos)"
        existentes = {normalizar_nome_anexo(a.get("nomeArquivo", "")) for a in self.anexos(process_instance_id)}
        enviados, pulados = [], []
        for arq in arquivos:
            if normalizar_nome_anexo(Path(arq).name) in existentes:
                pulados.append(Path(arq).name)
                continue
            self.anexar(process_instance_id, Path(arq))
            enviados.append(Path(arq).name)
        depois = {normalizar_nome_anexo(a.get("nomeArquivo", "")) for a in self.anexos(process_instance_id)}
        faltando = [n for n in enviados if normalizar_nome_anexo(n) not in depois]
        if faltando:
            raise FlyApiErro(self.ultima_etapa, f"Anexos enviados que não aparecem no FLY: {faltando}")
        return {"enviados": enviados, "ja_existiam": pulados}

    # ------------------------------------------------------------------ completar
    def variaveis(self, process_instance_id: str) -> Dict[str, Any]:
        return self._result(self._json("GET", "/camundaapi/camunda/variables",
                                       params={"processInstanceId": process_instance_id})) or {}

    def priorizacao_fcu(self, numero_sci: str) -> Optional[Dict[str, Any]]:
        try:
            return self._result(self._json("GET", f"/sci/api/v1/priorizacao/fcu/{numero_sci}")) or None
        except FlyApiErro:
            return None

    def completar(self, sci: Dict[str, Any], variaveis: Dict[str, Any]) -> Dict[str, Any]:
        """Complete da tarefa atual e confirmação de que o processo saiu da etapa."""
        self.ultima_etapa = "Completar Tarefa ('Completar')"
        pid = sci["processInstanceId"]
        t = self.tarefa(pid)
        if t.get("taskDefinitionKey") != TASK_LIBERAR_RFI:
            raise FlyApiErro(self.ultima_etapa, f"Tarefa atual é {t.get('taskDefinitionKey')}, não {TASK_LIBERAR_RFI}")
        if not self.eh_meu(self.dono_tarefa(t)):
            raise FlyApiErro(self.ultima_etapa, "Tarefa não está apropriada pelo robô")
        self._req("POST", f"/camundaapi/camunda/tasks/{t['id']}/complete",
                  corpo={"variables": variaveis, "withVariablesInReturn": True}, timeout=180000)
        for _ in range(10):
            depois = self.detalhe(sci["id"])
            if (depois.get("taskName") or "").strip().lower() != TASKNAME_LIBERAR_RFI.lower():
                return depois
            self.page.wait_for_timeout(1500)
        raise FlyApiErro(self.ultima_etapa, "Complete respondeu OK mas o processo continua em 'Liberar RFI'")
