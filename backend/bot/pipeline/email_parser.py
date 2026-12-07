"""
Parser inteligente de e-mails de RFI da Vivo / Winity / Parceiras.
Responsável por extrair IDs dos sites, status de aprovação/rejeição e classificar anexos
sem depender da API do Outlook (pode ser testado de forma pura e determinística).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


class StatusEmail(Enum):
    APROVADO = "APROVADO"
    ACEITAVEL_COM_OBSERVACOES = "ACEITAVEL_COM_OBSERVACOES"
    ACEITAVEL_RESSALVA_NAO_IMPEDITIVA = "ACEITAVEL_RESSALVA_NAO_IMPEDITIVA"
    REJEITADO = "REJEITADO"
    SUBMISSAO_SOLICITACAO = "SUBMISSAO_SOLICITACAO"
    DESCONHECIDO = "DESCONHECIDO"


@dataclass
class DadosEmailSite:
    id_vivo: str
    id_parceira: str
    municipio: str
    uf: str
    status: StatusEmail
    motivo_rejeicao: str = ""
    assunto: str = ""
    remetente: str = ""
    data_envio: str = ""
    anexo_template_energia: Optional[str] = None
    outros_anexos: List[str] = field(default_factory=list)
    operadora: str = "VIVO"
    data_aprovacao_rfi: Optional[str] = None
    tipo_pendencia: str = ""
    qual_pendencia: str = ""
    conversation_id: str = ""
    ressalva_impeditiva: bool = False
    id_tim: str = ""
    id_claro: str = ""

    @property
    def deve_seguir_para_fly(self) -> bool:
        """Indica se o e-mail autoriza avançar para o cadastro de energia no FLY (exige ser Vivo e ter ID Vivo)."""
        if self.operadora.upper() in ("TIM", "CLARO"):
            return False
        status_permitidos = (
            StatusEmail.SUBMISSAO_SOLICITACAO,
            StatusEmail.APROVADO,
            StatusEmail.ACEITAVEL_COM_OBSERVACOES,
            StatusEmail.ACEITAVEL_RESSALVA_NAO_IMPEDITIVA,
        )
        return self.operadora.upper() == "VIVO" and bool(self.id_vivo) and self.status in status_permitidos

    @property
    def deve_seguir_para_docusign_tim(self) -> bool:
        """Indica se o e-mail autoriza avançar diretamente para o DocuSign da TIM (sem FLY)."""
        if self.operadora.upper() != "TIM":
            return False
        status_permitidos = (
            StatusEmail.SUBMISSAO_SOLICITACAO,
            StatusEmail.APROVADO,
            StatusEmail.ACEITAVEL_COM_OBSERVACOES,
            StatusEmail.ACEITAVEL_RESSALVA_NAO_IMPEDITIVA,
        )
        return bool(self.id_tim or self.id_parceira or self.id_vivo) and self.status in status_permitidos

    @property
    def eh_claro(self) -> bool:
        """Indica se o e-mail pertence à Claro (fora de escopo do robô)."""
        return self.operadora.upper() == "CLARO"

    @property
    def eh_collo(self) -> bool:
        """Indica se o e-mail se refere a um site do tipo COLLO / COLO (fora do escopo do Sytex)."""
        texto = f"{self.assunto} {self.corpo_recente}".upper()
        return bool(re.search(r"\bCOL{1,2}O\s*\d*\b", texto))


class EmailRFIParser:
    """Extrai entidades e decisões a partir do Assunto, Corpo e Anexos dos e-mails de RFI."""

    # Padrões para capturar o ID VIVO no assunto ou corpo
    # Ex: ID VIVO_SP7RL, ID VIVO_SP0Q2, ID VIVO_RJBQP, ID VIVO_MTW20, _VIVO_SPGYA
    REGEX_ID_VIVO = [
        re.compile(r"(?:ID[_\s\-]+VIVO[_\s\-:]+|_VIVO[_\s\-:]+|VIVO[_\s\-:]+)\s*([A-Z0-9]{3,8})", re.IGNORECASE),
        re.compile(r"\((SP[A-Z0-9]{2,5}|RO[A-Z0-9]{2,5}|RJ[A-Z0-9]{2,5}|MG[A-Z0-9]{2,5}|MT[A-Z0-9]{2,5}|[A-Z]{2}[A-Z0-9]{2,5})\)", re.IGNORECASE),
        re.compile(r"site\s+([A-Z0-9]{3,6})\s+est[aá]\s+aceit[aá]vel", re.IGNORECASE),
    ]

    # Padrões para capturar o ID TIM no assunto ou corpo
    # Ex: ID TIM_SZ-ECFSK4, ID TIM_NLTSFM02, ID_TIM - SN-UIRPI2, ID TIM_4G-CCSMJ6
    _RE_SUFIXO_CANDIDATO_TIM = re.compile(r"-(?:CANDIDAT[A-Z]*|COL{1,2}O\d*)$", re.IGNORECASE)
    REGEX_ID_TIM = [
        re.compile(r"(?:ID[_\s\-]+TIM[_\s\-:]+|_TIM[_\s\-:]+|TIM[_\s\-:]+)[_\s\-]*((?:4G|S[NRTZ])-[A-Z0-9]{3,10}|[A-Z0-9]{4,12})(?![A-Z0-9])", re.IGNORECASE),
        re.compile(r"\b(4G-[A-Z0-9]{3,10})\b", re.IGNORECASE),
        re.compile(r"\b(S[NRTZ]-[A-Z0-9]{3,10})\b", re.IGNORECASE),
        re.compile(r"\((TIM[_\s\-]*[A-Z0-9]{3,12})\)", re.IGNORECASE),
    ]

    # Padrões para capturar o ID CLARO no assunto ou corpo
    # Ex: ID CLARO_RJANG49, ID CLARO_MTPVT18, ID_CLARO_MACDO13, ID CLARO MTROI35
    REGEX_ID_CLARO = [
        re.compile(r"(?:ID[_\s\-]+CLARO[_\s\-:]+|_CLARO[_\s\-:]+|CLARO[_\s\-:]+)\s*([A-Z0-9\-]{4,15})", re.IGNORECASE),
        re.compile(r"\b([A-Z]{2}[A-Z]{3}\d{2})\b", re.IGNORECASE),
        re.compile(r"\((CLARO[_\s\-]*[A-Z0-9\-]{3,15})\)", re.IGNORECASE),
    ]

    # Padrão para capturar ID da Parceira (Winity, etc.), ex: BACLD002, SPNGT001, SPCMP014, SPWXW001
    REGEX_ID_PARCEIRA = [
        re.compile(r"RELAT[ÓO]RIO\s+DE\s+(?:RFI[_\s]+)?([A-Z0-9]{6,10})", re.IGNORECASE),
        re.compile(r"(?:ID[_\s]+WINITY[_\s]+|WINITY[_\s]+)([A-Z0-9]{6,10})", re.IGNORECASE),
        re.compile(r"RFI[_\s]+([A-Z0-9]{6,10})", re.IGNORECASE),
        re.compile(r"(?:^|[\s_/\-])([A-Z]{2}[A-Z0-9]{4,8})(?:[\s_/\-]|$)", re.IGNORECASE),
    ]

    # Padrão para capturar Município e UF (apenas UFs válidas brasileiras)
    UFS_BRASIL = "AC|AL|AP|AM|BA|CE|DF|ES|GO|MA|MT|MS|MG|PA|PB|PR|PE|PI|RJ|RN|RS|RO|RR|SC|SP|SE|TO"
    REGEX_MUNICIPIO_UF = re.compile(rf"([A-ZÀ-Úa-zà-ú\s]{{3,30}})[-_]({UFS_BRASIL})(?=[^A-Za-z0-9]|$)", re.IGNORECASE)

    @classmethod
    def extrair_id_vivo(cls, assunto: str, corpo: str = "") -> str:
        """Localiza com alta prioridade a Sigla/ID Vivo usada no portal FLY."""
        fmt = cls.extrair_formato_hifen(assunto)
        if fmt:
            return fmt["id_vivo"]
        for regex in cls.REGEX_ID_VIVO:
            match = regex.search(assunto)
            if match:
                return match.group(1).upper().strip("_- ")

        if corpo:
            for regex in cls.REGEX_ID_VIVO:
                match = regex.search(corpo)
                if match:
                    return match.group(1).upper().strip("_- ")

        return ""

    @classmethod
    def _limpar_id_tim(cls, valor: str) -> str:
        limpo = (valor or "").upper().strip("_- ")
        return cls._RE_SUFIXO_CANDIDATO_TIM.sub("", limpo).strip("_- ")

    @classmethod
    def extrair_id_tim(cls, assunto: str, corpo: str = "") -> str:
        """Localiza o código/sigla da TIM (ex: SZ-ECFSK4, NLTSFM02, 4G-CCSMJ6)."""
        fmt = cls.extrair_formato_hifen(assunto)
        if fmt:
            return fmt["id_tim"]
        for regex in cls.REGEX_ID_TIM:
            match = regex.search(assunto)
            if match:
                return cls._limpar_id_tim(match.group(1))

        if corpo:
            for regex in cls.REGEX_ID_TIM:
                match = regex.search(corpo)
                if match:
                    return cls._limpar_id_tim(match.group(1))

        return ""

    @classmethod
    def extrair_id_claro(cls, assunto: str, corpo: str = "") -> str:
        """Localiza o código/sigla da CLARO (ex: RJANG49, MTPVT18, MACDO13, MTROI35)."""
        fmt = cls.extrair_formato_hifen(assunto)
        if fmt:
            return fmt["id_claro"]
        for regex in cls.REGEX_ID_CLARO:
            match = regex.search(assunto)
            if match:
                return match.group(1).upper().strip("_- ")

        if corpo:
            for regex in cls.REGEX_ID_CLARO:
                match = regex.search(corpo)
                if match:
                    return match.group(1).upper().strip("_- ")

        return ""

    @classmethod
    def extrair_id_parceira(cls, assunto: str, id_vivo: str = "", id_tim: str = "", id_claro: str = "") -> str:
        """Localiza o código parceiro (ex: BACLD002, SPNGT001, SPCMP014)."""
        ignorar = {
            "RELATORIO", "RELATÓRIO", "REV00", "REV01", "REV02", "REV03",
            "VIVO", "TIM", "CLARO", "COLLO1", "COLLO2", "GREENFIELD", "ROOFTOP", "SLS",
            "WINITY", "DOCUSIGN", "COMPLETE", "STATUS", "URGENTE", "FISCAIS",
            id_vivo.upper(), id_tim.upper(), id_claro.upper()
        }
        for regex in cls.REGEX_ID_PARCEIRA:
            matches = regex.findall(assunto)
            for m in matches:
                m_upper = m.upper().strip("_- ")
                if m_upper not in ignorar and len(m_upper) >= 6 and re.search(r"\d", m_upper):
                    return m_upper
        return ""

    # -------------------------------------------------------------------------
    # IDs pelo ASSUNTO (fonte principal; a IA só preenche o que ficar vazio)
    # Os especialistas seguem um padrão no assunto, ex.:
    #   RELATÓRIO DE RFI_ID WINITY_MSRTD010_B_BTS_ID TIM_SN-SRRSI9_SANTA RITA DO PARDO - MS_Rev00
    #   RELATÓRIO DE RFI_SPSSC024_COLLO1_ID VIVO_SPOCX_OSASCO-SP - REV01
    # -------------------------------------------------------------------------
    # Código Winity: 4-6 letras + 1-3 dígitos (COLLO pode vir grudado: MGRVR001COLLO1)
    _RE_WINITY_ASSUNTO = re.compile(r"(?<![A-Z0-9\-])([A-Z]{4,6})(\d{1,3})(COL{1,2}O\d*)?(?![A-Z0-9])")
    # Sufixo logo depois do código: _COLLO1 / _COLO2 ou letra do candidato (_B, -B, " _B")
    _RE_SUFIXO_WINITY = re.compile(r"^\s*[_\-]\s*(?:(COL{1,2}O\d*)|([A-Z]))(?![A-Z0-9])")
    _RE_CANDIDATO_TEXTO = re.compile(r"\bCANDIDATO\s+([A-Z])\b")
    # Texto que termina em rótulo de operadora: o código seguinte é o ID da operadora, não o Winity
    _RE_ROTULO_OPERADORA = re.compile(r"(?:ID[\s_\-]*)?(?:VIVO|TIM|CLARO)[\s_\-:]*$")
    _RE_VIVO_ASSUNTO = re.compile(r"(?:ID[\s_\-]*VIVO|_VIVO)[\s_\-:]+([A-Z0-9]{3,6})(?![A-Z0-9])")
    _RE_TIM_ASSUNTO = re.compile(
        r"(?:ID[\s_\-]*TIM|_TIM)[\s_\-:]*([A-Z0-9]{2}\s*-\s*[A-Z0-9]{3,10}|[A-Z]{4,6}_\d{3,4}|[A-Z0-9]{4,10})(?![A-Z0-9]|-(?!CANDIDAT|COL{1,2}O))"
    )
    _RE_CLARO_ASSUNTO = re.compile(r"(?:ID[\s_\-]*CLARO|_CLARO)[\s_\-:]+([A-Z0-9]{4,10})(?![A-Z0-9])")
    _IGNORAR_ID_ASSUNTO = {"BTS", "NDD", "RFI", "REV", "GF", "SLS"}

    @staticmethod
    def _assunto_normalizado(assunto: str) -> str:
        """Maiúsculas e sem acento, para as regras de ID."""
        import unicodedata
        texto = unicodedata.normalize("NFKD", assunto or "")
        return "".join(c for c in texto if not unicodedata.combining(c)).upper()

    @classmethod
    def extrair_formato_hifen(cls, assunto: str) -> Optional[Dict[str, str]]:
        """
        Reconhece o formato padronizado separado por ' - ' (sem underlines):
        RELATORIO DE RFI - {id_winity_base} - ID {operadora} - {id_operadora} [- {candidato}] [- {projeto_assunto}] [- {revisao_curta}]
        """
        s = cls._assunto_normalizado(assunto).strip()
        if " - " not in s:
            return None
        partes = [p.strip() for p in re.split(r"\s+-\s+", s) if p.strip()]
        if len(partes) < 4:
            return None
        if not re.match(r"^(?:RELATORIO DE RFI|RFI)$", partes[0]):
            return None
        m_win = re.match(r"^([A-Z]{4,6})(\d{1,3})$", partes[1])
        m_op = re.match(r"^ID\s+(TIM|VIVO|CLARO)$", partes[2])
        if not m_win or not m_op:
            return None

        letras, digitos = m_win.group(1), m_win.group(2)
        if len(letras) == 5 and len(digitos) < 3:
            digitos = digitos.zfill(3)
        base_winity = letras + digitos
        operadora = m_op.group(1)
        id_operadora = partes[3].strip()
        if not id_operadora:
            return None

        restante = partes[4:]
        revisao = ""
        if restante and re.match(r"^R\d+$", restante[-1]):
            revisao = restante.pop()

        sufixo = ""
        projeto_partes: List[str] = []
        for seg in restante:
            m_cand = re.match(r"^CANDIDATO\s+([A-Z])$", seg)
            m_collo = re.match(r"^(COL{1,2}O\d*)$", seg)
            if m_cand and not sufixo:
                sufixo = f"_{m_cand.group(1)}"
            elif m_collo and not sufixo:
                sufixo = f"_{m_collo.group(1)}"
            else:
                projeto_partes.append(seg)

        id_parceira = f"{base_winity}{sufixo}"
        return {
            "operadora": operadora,
            "id_parceira": id_parceira,
            "id_operadora": id_operadora,
            "id_vivo": id_operadora if operadora == "VIVO" else "",
            "id_tim": id_operadora if operadora == "TIM" else "",
            "id_claro": id_operadora if operadora == "CLARO" else "",
            "projeto_assunto": " - ".join(projeto_partes),
            "revisao": revisao,
        }

    @classmethod
    def extrair_id_winity_assunto(cls, assunto: str) -> str:
        """
        Código Winity no formato do assunto, padronizado:
        MSRTD010_B, RSJXX002_COLLO2, MTCCR001. Código de 5 letras com menos de 3 dígitos
        é completado com zeros (MTNVM05_A -> MTNVM005_A). "CANDIDATO A" no assunto vira _A.
        """
        fmt = cls.extrair_formato_hifen(assunto)
        if fmt:
            return fmt["id_parceira"]
        s = cls._assunto_normalizado(assunto)
        for m in cls._RE_WINITY_ASSUNTO.finditer(s):
            letras, digitos = m.group(1), m.group(2)
            if cls._RE_ROTULO_OPERADORA.search(s[:m.start()]):
                continue  # ex.: ID CLARO_RJANG49 é o ID da operadora
            if letras.startswith("REV") or letras in ("COLLO", "COLO"):
                continue
            if len(letras) == 5 and len(digitos) < 3:
                digitos = digitos.zfill(3)
            codigo = letras + digitos
            if m.group(3):
                return f"{codigo}_{m.group(3)}"
            sufixo = cls._RE_SUFIXO_WINITY.match(s[m.end():])
            if sufixo:
                return f"{codigo}_{sufixo.group(1) or sufixo.group(2)}"
            candidato = cls._RE_CANDIDATO_TEXTO.search(s)
            if candidato:
                return f"{codigo}_{candidato.group(1)}"
            collo_seg = re.search(r"\b(COL{1,2}O\d*)\b", s)
            return f"{codigo}_{collo_seg.group(1)}" if collo_seg else codigo
        return ""

    @classmethod
    def _primeiro_id_operadora(cls, regex: re.Pattern, texto: str, exige_digito: bool = False) -> str:
        for m in regex.finditer(texto):
            valor = re.sub(r"\s*-\s*", "-", m.group(1)).strip("_- ")
            if valor in cls._IGNORAR_ID_ASSUNTO or (exige_digito and not re.search(r"\d", valor)):
                continue
            return valor
        return ""

    @classmethod
    def extrair_ids_assunto(cls, assunto: str) -> Dict[str, str]:
        """IDs lidos só do assunto. Campo vazio = não achou (a IA preenche)."""
        fmt = cls.extrair_formato_hifen(assunto)
        if fmt:
            return {
                "id_parceira": fmt["id_parceira"],
                "id_vivo": fmt["id_vivo"],
                "id_tim": fmt["id_tim"],
                "id_claro": fmt["id_claro"],
            }
        s = cls._assunto_normalizado(assunto)
        return {
            "id_parceira": cls.extrair_id_winity_assunto(assunto),
            "id_vivo": cls._primeiro_id_operadora(cls._RE_VIVO_ASSUNTO, s),
            "id_tim": cls._limpar_id_tim(cls._primeiro_id_operadora(cls._RE_TIM_ASSUNTO, s, exige_digito=True)),
            "id_claro": cls._primeiro_id_operadora(cls._RE_CLARO_ASSUNTO, s, exige_digito=True),
        }

    @classmethod
    def extrair_municipio_uf(cls, assunto: str) -> Tuple[str, str]:
        """Extrai o município e a sigla do estado (UF)."""
        match = cls.REGEX_MUNICIPIO_UF.search(assunto)
        if match:
            municipio = match.group(1).strip().strip("_- ")
            uf = match.group(2).upper().strip()
            return municipio, uf
        return "", ""

    @classmethod
    def classificar_status(cls, corpo: str) -> Tuple[StatusEmail, str]:
        """
        Classifica a intenção e decisão do e-mail:
        - Aprovado / Aceitável com observações
        - Rejeitado / Reprovado
        - Solicitação inicial de aprovação pelo especialista (submissão)
        """
        corpo_lower = corpo.lower()

        # 1. Checar Rejeição
        if "rejeitado" in corpo_lower or "reprovado" in corpo_lower or "não aceitável" in corpo_lower or "nao aceitavel" in corpo_lower:
            motivo = ""
            for linha in corpo.splitlines():
                if any(termo in linha.lower() for termo in ["rejeitado", "reprovado", "necessário revisar", "necessario revisar"]):
                    motivo = linha.strip()
                    break
            if not motivo:
                motivo = "RFI Rejeitado pela operadora."
            return StatusEmail.REJEITADO, motivo

        # 2. Checar Aceitação / Aprovação (com ressalvas ou pura)
        termos_aceitavel_obs = [
            "está aceitável com observações",
            "esta aceitavel com observacoes",
            "aceitável com observações",
            "aceitavel com observacoes",
            "aprovado com ressalva",
            "aprovado com observações",
            "aprovado com observacoes",
        ]
        if any(termo in corpo_lower for termo in termos_aceitavel_obs):
            return StatusEmail.ACEITAVEL_COM_OBSERVACOES, ""

        termos_aprovado = [
            "está aceitável",
            "esta aceitavel",
            "rfi está aceitável",
            "rfi aprovado",
            "rfi aceito",
            "rfi foi aceito",
            "rfi foi aprovado",
            "aprovação do rfi",
            "aprovado o rfi",
            "seguir com o cadastramento da energia",
        ]
        if any(termo in corpo_lower for termo in termos_aprovado):
            if "solicito" not in corpo_lower and "solicitação" not in corpo_lower:
                return StatusEmail.APROVADO, ""

        # 3. Checar Submissão / Envio de relatório do especialista pedindo aprovação
        termos_submissao = [
            "solicito sua aprovação",
            "solicito sua aprovacao",
            "solicito aprovação",
            "solicito aprovacao",
            "solicito avaliação",
            "solicito avaliacao",
            "solicitação de aprovação",
            "solicitacao de aprovacao",
            "segue em anexo o relatório",
            "segue em anexo o relatorio",
            "segue em anexo",
            "relatório de rfi",
            "relatorio de rfi",
            "relatório de",
            "relatorio de",
            "para aprovação",
            "para aprovacao",
            "energia: definitiva",
            "energia definitiva",
        ]
        if any(termo in corpo_lower for termo in termos_submissao):
            return StatusEmail.SUBMISSAO_SOLICITACAO, ""

        return StatusEmail.DESCONHECIDO, ""

    @classmethod
    def eh_template_energia(cls, nome: str) -> bool:
        """Verifica se um anexo é o template oficial de medição/energia da Vivo."""
        nome_lower = nome.lower()
        ext = Path(nome).suffix.lower()
        if ext not in (".xlsx", ".xlsm", ".xls"):
            return False
        if any(ign in nome_lower for ign in ["gabinete", "obra", "civil", "fotografico", "provisoria", "provisória"]):
            return False
        tem_template = "template" in nome_lower
        tem_energia = any(t in nome_lower for t in ["energia", "medidor", "medição", "medicao"])
        return tem_template and tem_energia

    @classmethod
    def classificar_anexos(cls, nomes_anexos: List[str]) -> Tuple[Optional[str], List[str]]:
        """
        Separa os anexos entre:
        - Template de energia oficial (.xlsx)
        - Outros documentos de suporte (.pdf, planilhas adicionais, fotos, etc.)
        """
        template_energia: Optional[str] = None
        outros: List[str] = []

        for nome in nomes_anexos:
            if cls.eh_template_energia(nome) and template_energia is None:
                template_energia = nome
            else:
                outros.append(nome)

        return template_energia, outros

    DOMINIOS_VIVO = ("@telefonica.", "@vivo.")
    DOMINIOS_TIM = ("@timbrasil.", "@tim.")
    DOMINIOS_CLARO = ("@claro.", "@embratel.", "@americamovil.")

    @classmethod
    def extrair_operadora(
        cls,
        assunto: str,
        corpo: str = "",
        destinatarios: Optional[List[str]] = None,
        remetente: str = ""
    ) -> str:
        """
        Identifica com precisão se o e-mail pertence à VIVO, TIM ou CLARO.

        Hierarquia de Decisão (Acordo /grill-me):
        1. Domínio dos destinatários (To/CC) e remetente:
           - VIVO: @telefonica, @vivo
           - TIM: @timbrasil, @tim
           - CLARO: @claro, @embratel, @americamovil
        2. Fallback por tags explícitas no assunto (quando o e-mail for interno entre especialistas @winity):
           - TIM: ID TIM, ID_TIM, [NDD], IDs 4G-*, SN-*, SZ-*, SR-*
           - CLARO: ID CLARO, ID_CLARO, IDs Claro (ex: RJANG49)
           - VIVO: ID VIVO, ID_VIVO, IDs típicos da Vivo (ex: BASAP, MTW20)
        """
        # 1. Checagem por domínios de Destinatários e Remetente
        todos_emails = []
        if remetente:
            todos_emails.append(remetente.lower().strip())
        if destinatarios:
            for d in destinatarios:
                if d:
                    todos_emails.append(d.lower().strip())

        for email in todos_emails:
            if any(dom in email for dom in cls.DOMINIOS_CLARO):
                return "CLARO"
            if any(dom in email for dom in cls.DOMINIOS_TIM):
                return "TIM"
            if any(dom in email for dom in cls.DOMINIOS_VIVO):
                return "VIVO"

        # 2. Fallback: Análise do Assunto e Corpo (tags explícitas)
        fmt = cls.extrair_formato_hifen(assunto)
        if fmt:
            return fmt["operadora"]
        texto = f"{assunto} {corpo}".upper()

        # Tags TIM
        if (
            "ID TIM" in texto
            or "ID_TIM" in texto
            or "ID-TIM" in texto
            or "[NDD]" in texto
            or re.search(r"(?:^|[^A-Z0-9])TIM(?:$|[^A-Z0-9])", texto)
            or re.search(r"\b4G-[A-Z0-9\-]{3,15}\b", texto)
            or re.search(r"\bS[NRTZ]-[A-Z0-9\-]{3,15}\b", texto)
        ):
            return "TIM"

        # Tags CLARO
        if (
            "ID CLARO" in texto
            or "ID_CLARO" in texto
            or "ID-CLARO" in texto
            or re.search(r"(?:^|[^A-Z0-9])CLARO(?:$|[^A-Z0-9])", texto)
        ):
            return "CLARO"

        # Tags VIVO
        if (
            "ID VIVO" in texto
            or "ID_VIVO" in texto
            or "ID-VIVO" in texto
            or re.search(r"(?:^|[^A-Z0-9])VIVO(?:$|[^A-Z0-9])", texto)
            or re.search(r"(?:^|[^A-Z0-9])TELEF[OÔ]NICA(?:$|[^A-Z0-9])", texto)
        ):
            return "VIVO"

        # Checagem de formato de IDs no assunto
        if cls.extrair_id_tim(assunto):
            return "TIM"
        if cls.extrair_id_claro(assunto):
            return "CLARO"
        if cls.extrair_id_vivo(assunto):
            return "VIVO"

        return "VIVO"

    @classmethod
    def extrair_data_aprovacao(cls, corpo: str = "", data_envio: Any = None, **kwargs) -> str:
        """Extrai data no formato DD/MM/AAAA. Prioriza a data de envio do e-mail do especialista."""
        from datetime import datetime
        dt_val = data_envio or kwargs.get("data_recebimento")

        # 1. Prioridade total: data de envio do e-mail de solicitação
        if dt_val:
            if isinstance(dt_val, datetime):
                return dt_val.strftime("%d/%m/%Y")
            m = re.search(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{2,4})", str(dt_val))
            if m:
                d, mes, ano = m.groups()
                if len(ano) == 2:
                    ano = f"20{ano}"
                return f"{d.zfill(2)}/{mes.zfill(2)}/{ano}"
            m2 = re.search(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})", str(dt_val))
            if m2:
                ano, mes, d = m2.groups()
                return f"{d.zfill(2)}/{mes.zfill(2)}/{ano}"

        # 2. Se não houver data_envio, busca no corpo por data explícita
        if corpo:
            m3 = re.search(r"(?:aprovad[oa]|aceit[oe]|data|conclu[íi]do|em)?\s*(\d{1,2})[/.-](\d{1,2})[/.-](\d{2,4})", str(corpo), re.IGNORECASE)
            if m3:
                d, mes, ano = m3.groups()
                if len(ano) == 2:
                    ano = f"20{ano}"
                return f"{d.zfill(2)}/{mes.zfill(2)}/{ano}"

        return datetime.now().strftime("%d/%m/%Y")

    @classmethod
    def categorizar_pendencia(cls, motivo: str) -> Tuple[str, str]:
        """Classifica o tipo de pendência (ENERGIA, ATERRAMENTO, etc.) e extrai título conciso."""
        if not motivo:
            return "GERAL", "Pendência não especificada"
        
        motivo_lower = motivo.lower()
        if any(t in motivo_lower for t in ["energia", "medidor", "concessionária", "concessionaria", "uc", "disjuntor"]):
            return "ENERGIA", "Pendência de Template/Medição de Energia"
        elif any(t in motivo_lower for t in ["aterramento", "spda", "malha"]):
            return "ATERRAMENTO", "Pendência de Aterramento/SPDA"
        elif any(t in motivo_lower for t in ["gabinete", "civil", "base", "obra", "concreto"]):
            return "CIVIL_GABINETE", "Pendência de Obras Civis/Gabinete"
        elif any(t in motivo_lower for t in ["torre", "estrutural", "esteiramento", "antena"]):
            return "ESTRUTURAL_TORRE", "Pendência Estrutural/Torre"
        elif any(t in motivo_lower for t in ["art", "licença", "licenca", "alvará", "alvara", "documento"]):
            return "DOCUMENTAL_LICENCAS", "Pendência Documental/Licenças"
        
        return "OUTRO", motivo[:60]

    @classmethod
    def limpar_corpo_recente(cls, corpo: str) -> str:
        """Remove histórico de mensagens citadas para isolar a resposta recente."""
        if not corpo:
            return ""
        padroes = [
            r"(?i)\n\s*-----Mensagem original----",
            r"(?i)\n\s*-----Original Message-----",
            r"(?i)\n\s*De:\s+.*",
            r"(?i)\n\s*From:\s+.*",
            r"(?i)\n\s*Em\s+.*?(?:escreveu|wrote):",
            r"(?i)\n\s*On\s+.*?wrote:",
            r"(?i)\n_{10,}",
        ]
        texto = corpo
        for p in padroes:
            partes = re.split(p, texto, maxsplit=1)
            if len(partes) > 1:
                texto = partes[0]
        return texto.strip()

    @classmethod
    def parse(
        cls,
        assunto: str,
        corpo: str,
        nomes_anexos: List[str],
        remetente: str = "",
        data_envio: str = "",
        conversation_id: str = "",
        destinatarios: Optional[List[str]] = None,
    ) -> DadosEmailSite:
        """Executa a extração completa e unificada."""
        corpo_limpo = cls.limpar_corpo_recente(corpo)
        operadora = cls.extrair_operadora(assunto, corpo_limpo, destinatarios=destinatarios, remetente=remetente)
        id_vivo = cls.extrair_id_vivo(assunto, corpo_limpo) if operadora == "VIVO" else ""
        id_tim = cls.extrair_id_tim(assunto, corpo_limpo) if operadora == "TIM" else ""
        id_claro = cls.extrair_id_claro(assunto, corpo_limpo) if operadora == "CLARO" else ""
        id_parceira = cls.extrair_id_parceira(assunto, id_vivo=id_vivo, id_tim=id_tim, id_claro=id_claro)
        municipio, uf = cls.extrair_municipio_uf(assunto)
        status, motivo_rejeicao = cls.classificar_status(corpo_limpo or corpo)
        template_energia, outros_anexos = cls.classificar_anexos(nomes_anexos)
        
        # A data_rfi é a data de envio do e-mail do especialista pedindo aprovação
        data_rfi = cls.extrair_data_aprovacao(corpo_limpo, data_envio=data_envio)
        tipo_pend, qual_pend = cls.categorizar_pendencia(motivo_rejeicao)

        return DadosEmailSite(
            id_vivo=id_vivo,
            id_parceira=id_parceira,
            municipio=municipio,
            uf=uf,
            status=status,
            motivo_rejeicao=motivo_rejeicao,
            assunto=assunto,
            remetente=remetente,
            data_envio=data_envio,
            anexo_template_energia=template_energia,
            outros_anexos=outros_anexos,
            operadora=operadora,
            data_aprovacao_rfi=data_rfi,
            tipo_pendencia=tipo_pend,
            qual_pendencia=qual_pend,
            conversation_id=conversation_id,
            id_tim=id_tim,
            id_claro=id_claro,
        )
