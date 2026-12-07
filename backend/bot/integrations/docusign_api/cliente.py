"""Cliente da API do DocuSign pela sessão do navegador (Playwright).

Dois caminhos, ambos com os cookies do perfil .docusign_profile (validado em 16/10/2026):
- leitura: apps.docusign.com/api/send/api/accounts/<conta>/... (só cookies);
- escrita: apps.docusign.com/api/esign/na4/restapi/v2.1/accounts/<conta>/..., o mesmo que a tela usa,
  com Bearer (cookie __Secure-@1ds_auth_token) + x-csrf-token (cookie x-csrf-token).
  Pela base de leitura, POST dá 403 (CSRF) ou trava.

Sequência de um envio (reproduz a tela, ~10s):
  escolher_modelo -> criar_rascunho (modelo + assunto + documento) -> posicionar_campos -> enviar.
"""
from __future__ import annotations

import base64
import datetime as _dt
import re
import time
import unicodedata
from pathlib import Path
from typing import Optional
from urllib.parse import quote

from bot.config import DOCUSIGN_ACCOUNT_ID
from .campos import CAMPOS_WINITY, CAMPOS_OPERADORA, DESLOCAMENTO_EXTRA_X, MAX_ASSINANTES_OPERADORA

URL_APP = "https://apps.docusign.com"
URL_INICIAL = f"{URL_APP}/send/documents"
STATUS_JA_ENVIADO = {"sent", "delivered", "completed"}

# Instabilidade do DocuSign (19/10/2026): o proxy do site devolve HTTP 400 "UNSPECIFIED_ERROR" embrulhando
# 503/504/"A task was canceled", ou o próprio 5xx. Essas respostas são repetidas com espera.
ESPERAS_INSTABILIDADE = (10, 30, 60)
_RE_INSTAVEL = re.compile(r"\b50[234]\b|Service Unavailable|Gateway Time-?out|task was canceled|timed? ?out", re.IGNORECASE)


def resposta_instavel(status: int, texto: str) -> bool:
    """True = falha temporária do DocuSign (vale tentar de novo), não erro do nosso pedido."""
    if status in (429, 500, 502, 503, 504):
        return True
    return status == 400 and bool(_RE_INSTAVEL.search(texto or ""))


def sessao_recusada(status: int, texto: str) -> bool:
    """True = o DocuSign não aceitou a sessão: 401 (token expirado) ou 403 "Not logged in"."""
    return status == 401 or (status == 403 and "not logged in" in (texto or "").lower())


class DocuSignApiErro(RuntimeError):
    """Erro de uma etapa da API (a etapa vai para o diagnóstico)."""

    def __init__(self, etapa: str, mensagem: str):
        super().__init__(mensagem)
        self.etapa = etapa


def limpar_assunto(assunto: str) -> str:
    """Tira o prefixo 'Complete com o/a Docusign:' que o DocuSign coloca no assunto."""
    return re.sub(r"^\s*complete\s+com\s+(o|a)\s+docusign\s*:\s*", "", assunto or "", flags=re.IGNORECASE).strip()


def _normalizar_assunto(assunto: str) -> str:
    """Assunto limpo, sem acento, maiúsculo e com espaços simples (para comparar envelopes)."""
    txt = unicodedata.normalize("NFD", limpar_assunto(assunto))
    txt = "".join(c for c in txt if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", txt).strip().upper()


_RE_ID_WINITY = re.compile(r"(?<![A-Z])[A-Z]{5}\d{3}(?!\d)")
_RE_ID_OPERADORA = re.compile(r"(?<![A-Z0-9])[A-Z0-9]{2}-[A-Z0-9]{5,7}(?![A-Z0-9])")


def _ids_do_assunto(assunto: str) -> tuple[str, str]:
    """(ID Winity base, ID da operadora) do assunto, ex.: ('SELGR002', 'SZ-LGARK5'). Vazio se não houver."""
    a = limpar_assunto(assunto).upper()
    m1, m2 = _RE_ID_WINITY.search(a), _RE_ID_OPERADORA.search(a)
    return (m1.group(0) if m1 else "", m2.group(0) if m2 else "")


def termos_busca_assunto(assunto: str) -> list[str]:
    """Termos curtos que a busca do DocuSign aceita: ID Winity base (ex.: MSRBS003) e ID da operadora
    (ex.: SN-RRRSI1). Sem nenhum, usa o maior trecho sem espaço do assunto."""
    a = limpar_assunto(assunto).upper()
    termos = []
    m = re.search(r"(?<![A-Z])[A-Z]{5}\d{3}(?!\d)", a)
    if m:
        termos.append(m.group(0))
    m = re.search(r"(?<![A-Z0-9])[A-Z0-9]{2}-[A-Z0-9]{5,7}(?![A-Z0-9])", a)
    if m:
        termos.append(m.group(0))
    if not termos:
        pedacos = [p for p in re.split(r"[\s\[\]]+", a) if p]
        termos.append(max(pedacos, key=len) if pedacos else a)
    return termos


class DocuSignApi:
    def __init__(self, page, conta: str = DOCUSIGN_ACCOUNT_ID, base_escrita_regiao: str = "na4", ao_expirar=None):
        """ao_expirar: função que refaz o login pela tela (usada se o token continuar inválido após recarregar)."""
        self.page = page
        self.ao_expirar = ao_expirar
        self.conta = conta
        self.base_leitura = f"{URL_APP}/api/send/api/accounts/{conta}"
        self.base_escrita = f"{URL_APP}/api/esign/{base_escrita_regiao}/restapi/v2.1/accounts/{conta}"
        self.ultima_etapa = "Início"

    # ------------------------------------------------------------------ sessão / HTTP
    def sessao_ativa(self) -> bool:
        """Abre o DocuSign com o perfil. False = caiu no login (sessão expirada).
        A passagem por account.docusign.com/oauth é só redirecionamento: expirada é quando o formulário de
        login aparece. Com os cookies presentes, uma leitura na API confirma a sessão (MSCMP018 22/10/2026:
        cookies velhos, página em branco e GET -> 403 "Not logged in")."""
        self.page.goto(URL_INICIAL, wait_until="domcontentloaded", timeout=60000)
        for _ in range(30):
            url = self.page.url
            if "apps.docusign.com" in url and self._cookie("x-csrf-token") and self._cookie("__Secure-@1ds_auth_token"):
                return self._sessao_responde()
            if "account.docusign.com" in url and self._formulario_login_visivel():
                return False
            time.sleep(1)
        return "apps.docusign.com" in self.page.url and self._sessao_responde()

    def _formulario_login_visivel(self) -> bool:
        try:
            return self.page.locator("input[type='email'], input[name='email'], input[type='password']").first.is_visible()
        except Exception:
            return False

    def _sessao_responde(self) -> bool:
        """Leitura mínima na API: False se o DocuSign recusar a sessão (401/403 'Not logged in')."""
        desde = (_dt.date.today() - _dt.timedelta(days=1)).isoformat()
        try:
            r = self.page.request.get(f"{self.base_leitura}/envelopes?from_date={desde}&count=1", timeout=60000)
        except Exception:
            return True  # rede instável não é sessão expirada; as chamadas seguintes repetem
        return not sessao_recusada(r.status, "" if r.ok else r.text())

    def _cookie(self, nome: str) -> str:
        for c in self.page.context.cookies(URL_APP):
            if c["name"] == nome:
                return c["value"]
        return ""

    def _cabecalhos(self, corpo_json: bool) -> dict:
        h = {
            "Accept": "application/json",
            "Authorization": f"Bearer {self._cookie('__Secure-@1ds_auth_token')}",
            "x-csrf-token": self._cookie("x-csrf-token"),
            "x-docusign-widget-id": "@ds/prepare",
        }
        if corpo_json:
            h["Content-Type"] = "application/json"
        return h

    def _com_repeticao(self, descricao: str, chamada, repetir: bool):
        """Executa a chamada; se o DocuSign estiver instável (5xx/504 embrulhado), espera e tenta de novo."""
        esperas = ESPERAS_INSTABILIDADE if repetir else ()
        for tentativa in range(len(esperas) + 1):
            try:
                r = chamada()
                texto = "" if r.ok else r.text()
            except Exception as e:  # timeout/conexão do Playwright
                r, texto = None, str(e)
                if not repetir or not _RE_INSTAVEL.search(texto):
                    raise
            if r is not None and (r.ok or not resposta_instavel(r.status, texto)):
                return r
            if tentativa < len(esperas):
                print(f"   ⏳ [DocuSign instável] {descricao}: {texto[:90]} — nova tentativa em {esperas[tentativa]}s "
                      f"({tentativa + 1}/{len(esperas)})")
                time.sleep(esperas[tentativa])
        if r is None:
            raise DocuSignApiErro(self.ultima_etapa, f"{descricao}: DocuSign instável ({texto[:200]})")
        return r

    def _renovar_sessao(self, tentativa: int) -> bool:
        """Token expirado com cookie ainda presente (401 AUTHORIZATION_INVALID_TOKEN, SELGR002 20/10/2026).
        1ª vez: recarrega o DocuSign para o site renovar o token. 2ª vez: refaz o login (ao_expirar)."""
        if tentativa == 0:
            print("   🔑 [DocuSign] Token da sessão expirado: recarregando o DocuSign para renovar...")
            ok = self.sessao_ativa()
            time.sleep(3)  # o site renova o token logo depois de abrir
            return ok or self.ao_expirar is not None
        if tentativa == 1 and self.ao_expirar is not None:
            print("   🔑 [DocuSign] Token continua inválido: refazendo o login...")
            self.ao_expirar()
            return self.sessao_ativa()
        return False

    def _com_sessao_valida(self, chamada):
        """Repete a chamada se o DocuSign recusar a sessão (401 ou 403 "Not logged in"): nada foi
        criado/alterado, então repetir é seguro."""
        r = chamada()
        for tentativa in range(2):
            if not sessao_recusada(r.status, "" if r.ok else r.text()) or not self._renovar_sessao(tentativa):
                break
            r = chamada()
        return r

    def _get(self, caminho: str) -> dict:
        r = self._com_sessao_valida(lambda: self._com_repeticao(
            f"GET {caminho.split('?')[0]}",
            lambda: self.page.request.get(f"{self.base_leitura}/{caminho}", timeout=90000), repetir=True))
        if not r.ok:
            raise DocuSignApiErro(self.ultima_etapa, f"GET {caminho.split('?')[0]} -> HTTP {r.status}: {r.text()[:300]}")
        return r.json()

    def _escrever(self, metodo: str, caminho: str, corpo=None) -> dict:
        # Só PUT é repetido (idempotente: documento, status, lixeira). POST (criar envelope/campos) não:
        # se a resposta se perder, repetir poderia duplicar. A falha descarta o rascunho e o vigia tenta o site depois.
        # Os cabeçalhos (Bearer/CSRF) são lidos dos cookies a cada tentativa: depois de renovar a sessão vão os novos.
        r = self._com_sessao_valida(lambda: self._com_repeticao(
            f"{metodo} {caminho.split('?')[0]}",
            lambda: self.page.request.fetch(f"{self.base_escrita}/{caminho}", method=metodo, data=corpo,
                                            headers=self._cabecalhos(corpo is not None), timeout=120000),
            repetir=(metodo == "PUT")))
        try:
            j = r.json()
        except Exception:
            j = {"texto": r.text()[:300]}
        if not r.ok:
            raise DocuSignApiErro(self.ultima_etapa, f"{metodo} {caminho.split('?')[0]} -> HTTP {r.status}: {str(j)[:400]}")
        return j

    # ------------------------------------------------------------------ etapas
    def escolher_modelo(self, uf: str, operadora: str) -> dict:
        """Mesma regra da tela: busca pela UF; TIM = nome com TIM e NDD e sem NTP; VIVO = VIVO e sem TIM.
        Prefere o modelo cujo nome traz a UF como palavra (ou a regional T<UF>, ex.: TSP)."""
        self.ultima_etapa = f"Seleção de Modelo ({operadora} - {uf})"
        op, uf = (operadora or "VIVO").upper(), (uf or "").upper().strip()
        if not uf:
            raise DocuSignApiErro(self.ultima_etapa, "UF do site não identificada.")
        modelos = self._get(f"templates?search_text={uf}&count=100").get("envelopeTemplates", [])

        def da_operadora(nome: str) -> bool:
            n = nome.upper()
            if op == "TIM":
                return "TIM" in n and "NDD" in n and "NTP" not in n
            return op in n and "TIM" not in n

        aptos = [m for m in modelos if da_operadora(m.get("name", ""))]
        exatos = [m for m in aptos if re.search(rf"(?<![A-Z])T?{uf}(?![A-Z])", m["name"].upper())]
        escolhido = (exatos or aptos or [None])[0]
        if not escolhido:
            raise DocuSignApiErro(self.ultima_etapa, f"Modelo da {op} para a UF {uf} não encontrado (busca '{uf}': {[m.get('name') for m in modelos]}).")
        return escolhido

    def envelopes_com_assunto(self, assunto: str, dias: int = 365) -> list[dict]:
        """Envelopes já enviados/assinados para o mesmo site (anti-duplicidade). Conta como o mesmo site:
        - assunto igual (sem acento/maiúscula), ou
        - mesmo ID Winity base E mesmo ID da operadora, mesmo com assunto diferente: envio manual do
          SELGR002 em 13/10 ("..._SELGR002COLLO1_LAGARTO") x robô em 20/10 ("..._SELGR002_Lagarto_SZ-LGARK5")."""
        self.ultima_etapa = "Verificação de Envio Anterior"
        desde = (_dt.date.today() - _dt.timedelta(days=dias)).isoformat()
        alvo = _normalizar_assunto(assunto)
        id_winity, id_operadora = _ids_do_assunto(assunto)
        encontrados = {}
        # A busca do DocuSign com o assunto INTEIRO devolve sempre 0 (espaços/colchetes): por isso
        # o reenvio duplicado de MSRBS003_A e MSCMP013_A em 20/10/2026. Busca por um termo curto
        # (ID Winity e ID da operadora) e compara o assunto completo aqui.
        for termo in termos_busca_assunto(assunto):
            j = self._get(f"envelopes?from_date={desde}&search_text={quote(termo)}&status=sent,delivered,completed&count=100")
            for e in j.get("envelopes", []) or []:
                if e.get("status") not in STATUS_JA_ENVIADO:
                    continue
                outro = e.get("emailSubject", "")
                mesmo_site = bool(id_winity and id_operadora) and _ids_do_assunto(outro) == (id_winity, id_operadora)
                if _normalizar_assunto(outro) == alvo or mesmo_site:
                    encontrados[e["envelopeId"]] = e
        return list(encontrados.values())

    def criar_rascunho(self, template_id: str, assunto: str, documento: Path) -> str:
        """Rascunho a partir do modelo (destinatários, cópias, ordem e configurações do modelo) + documento."""
        self.ultima_etapa = "Criação do Envelope a partir do Modelo"
        env = self._escrever("POST", "envelopes", {"templateId": template_id, "emailSubject": assunto, "status": "created"})
        env_id = env.get("envelopeId")
        if not env_id:
            raise DocuSignApiErro(self.ultima_etapa, f"Resposta sem envelopeId: {str(env)[:200]}")
        self.ultima_etapa = "Upload do Documento"
        documento = Path(documento)
        self._escrever("PUT", f"envelopes/{env_id}/documents", {"documents": [{
            "documentId": "1", "name": documento.name, "fileExtension": documento.suffix.lstrip(".").lower(),
            "documentBase64": base64.b64encode(documento.read_bytes()).decode()}]})
        return env_id

    def assinantes(self, env_id: str) -> tuple[Optional[dict], list[dict]]:
        """(assinante Winity, assinantes da operadora) do envelope."""
        signers = self._get(f"envelopes/{env_id}/recipients").get("signers", [])
        winity = [s for s in signers if "winity" in (s.get("email") or "").lower() or "yuzo" in (s.get("name") or "").lower()]
        outros = [s for s in signers if s not in winity]
        outros.sort(key=lambda s: (int(s.get("routingOrder") or 0), int(s.get("recipientId") or 0)))
        return (winity[0] if winity else None), outros[:MAX_ASSINANTES_OPERADORA]

    @staticmethod
    def _tab(rotulo, ancora, dx, dy, escala):
        t = {"tabLabel": rotulo, "documentId": "1", "anchorString": ancora, "anchorUnits": "pixels",
             "anchorXOffset": str(dx), "anchorYOffset": str(dy), "anchorCaseSensitive": "false",
             "anchorMatchWholeWord": "true", "anchorHorizontalAlignment": "left", "anchorIgnoreIfNotPresent": "false"}
        if escala:
            t["scaleValue"] = escala
        return t

    def _criar_campos(self, env_id: str, assinante: dict, campos, dx_extra: int = 0):
        corpo = {}
        for tipo, rotulo, ancora, dx, dy, escala in campos:
            corpo.setdefault(tipo, []).append(self._tab(rotulo, ancora, dx + dx_extra, dy, escala))
        self._escrever("POST", f"envelopes/{env_id}/recipients/{assinante['recipientId']}/tabs", corpo)

    def posicionar_campos(self, env_id: str, operadora: str) -> list[str]:
        """Substitui o AutoPlace: campos por âncora para Winity e para cada assinante da operadora.
        Devolve a lista de campos posicionados (para log). Erro se alguma âncora não for achada."""
        self.ultima_etapa = "Posicionamento das Rubricas (âncoras)"
        op = (operadora or "VIVO").upper()
        campos_op = CAMPOS_OPERADORA.get(op)
        if not campos_op:
            raise DocuSignApiErro(self.ultima_etapa, f"Sem layout de campos para a operadora {op}.")
        winity, operadores = self.assinantes(env_id)
        if not winity:
            raise DocuSignApiErro(self.ultima_etapa, "Assinante da Winity (Yuzo) não está no modelo.")
        if not operadores:
            raise DocuSignApiErro(self.ultima_etapa, f"Nenhum assinante da {op} no modelo.")
        campos_winity = CAMPOS_WINITY.get(op, CAMPOS_WINITY["VIVO"])
        self._criar_campos(env_id, winity, campos_winity)
        for i, s in enumerate(operadores):
            self._criar_campos(env_id, s, campos_op, DESLOCAMENTO_EXTRA_X[i])
        return self.conferir_campos(env_id, esperados=len(campos_winity) + len(campos_op) * len(operadores))

    def conferir_campos(self, env_id: str, esperados: int) -> list[str]:
        """Campo com página e posição = âncora encontrada no documento."""
        rec = self._get(f"envelopes/{env_id}/recipients?include_tabs=true")
        ok, linhas = 0, []
        for s in rec.get("signers", []):
            for lista in (s.get("tabs") or {}).values():
                for t in lista:
                    achou = bool(t.get("pageNumber")) and t.get("xPosition") not in (None, "")
                    ok += achou
                    linhas.append(f"{s.get('signingGroupName') or s.get('name')}: {t.get('tabLabel')} "
                                  f"(pág {t.get('pageNumber')}, x={t.get('xPosition')}, y={t.get('yPosition')})"
                                  + ("" if achou else "  <-- âncora não encontrada"))
        if ok < esperados:
            raise DocuSignApiErro(self.ultima_etapa, f"Só {ok} de {esperados} campos foram posicionados:\n  " + "\n  ".join(linhas))
        return linhas

    def enviar(self, env_id: str) -> str:
        """Envia o rascunho e confirma no servidor. Devolve o status final (sent/delivered)."""
        self.ultima_etapa = "Envio do Envelope"
        self._escrever("PUT", f"envelopes/{env_id}", {"status": "sent"})
        for _ in range(10):
            status = self.status(env_id)
            if status in STATUS_JA_ENVIADO:
                return status
            time.sleep(2)
        raise DocuSignApiErro(self.ultima_etapa, f"Envelope {env_id} não confirmou o envio (status: {status}).")

    def status(self, env_id: str) -> str:
        return self._get(f"envelopes/{env_id}").get("status", "")

    def descartar(self, env_id: str) -> bool:
        """Manda um rascunho criado por nós para a lixeira (Itens excluídos). Não lança erro."""
        try:
            self._escrever("PUT", "folders/recyclebin", {"envelopeIds": [env_id]})
            return True
        except Exception:
            return False

    @staticmethod
    def url_edicao(env_id: str) -> str:
        return f"{URL_APP}/send/prepare/{env_id}/add-fields"
