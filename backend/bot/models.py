"""
Modelos de dados e enums para a automação do portal FLY e processamento de RFI.
"""
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
import re
import unicodedata
from typing import List, Optional, Tuple


class TipoEnergia(str, Enum):
    DEFINITIVA = "DEFINITIVA"
    PROVISORIA = "PROVISORIA"
    NENHUM = "NENHUM"  # energia de responsabilidade do cliente: sem template; no FLY "Tipo de Energia Instalada" = Nenhum


@dataclass
class DadosTemplateEnergia:
    """Dados completos extraídos do template Excel de energia."""
    sigla_vivo: str = ""
    titular: str = ""
    tipo_declarado: str = ""
    numero_uc: Optional[str] = None
    numero_medidor: Optional[str] = None
    concessionaria: Optional[str] = None
    tipo_fornecimento: Optional[str] = None
    id_detentora: Optional[str] = None
    data_instalacao: Optional[str] = None
    empresa: Optional[str] = None


@dataclass
class DecisaoEnergia:
    """Decisão e campos a serem preenchidos na seção Liberar RFI do FLY."""
    tipo: TipoEnergia
    site_id: str = ""
    numero_uc: Optional[str] = None
    numero_medidor: Optional[str] = None
    concessionaria: Optional[str] = None
    cedente: Optional[str] = None
    justificativa: str = ""
    data_rfi: Optional[str] = None


@dataclass
class SolicitacaoRFI:
    """Dados consolidados para executar a tarefa no portal FLY."""
    site_id: str
    decisao_energia: DecisaoEnergia
    arquivos_anexos: List[Path] = field(default_factory=list)
    pasta_site: Optional[Path] = None
    id_detentora: Optional[str] = None
    id_operadora: Optional[str] = None


# Sequência oficial dos 12 estágios da esteira no portal FLY da Vivo:
# Estágios 1 a 5 (índices 0 a 4): PRE_LIBERAR_RFI (Vivo precisa avançar etapa)
# Estágio 6 (índice 5): LIBERAR_RFI (Etapa alvo do robô para submissão do RFI)
# Estágios 7 a 12 (índices 6 a 11): POS_LIBERAR_RFI (RFI já enviado no FLY)
ESTAGIOS_OFICIAIS_FLY = [
    "VALIDAR SCI",
    "ASSINAR FCU SHARING",
    "ELABORAR PROJETO EXECUTIVO",
    "REVISAR FCU",
    "ASSINAR FCU OBTENÇÃO",
    "LIBERAR RFI",
    "ACEITAR SITE",
    "REVISAR RFI",
    "ELABORAR KIT",
    "VALIDAR KIT",
    "REVISAR / ANEXAR DOSC KIT",
    "VALIDAR CONTRATO",
]


def normalizar_texto_estagio(texto: str) -> str:
    """Normaliza texto para comparação sem acento, caixa alta e caracteres especiais."""
    if not texto:
        return ""
    norm = unicodedata.normalize("NFKD", str(texto))
    norm = "".join(c for c in norm if not unicodedata.combining(c)).upper().strip()
    norm = re.sub(r"[\-_/\\,;:.]+", " ", norm)
    norm = re.sub(r"\s+", " ", norm).strip()
    return norm


def classificar_posicao_estagio_fly(estagio: str) -> Tuple[str, int, str]:
    """
    Classifica a posição de uma tarefa/estágio encontrada no portal FLY em relação ao marco 'LIBERAR RFI':
    - 'PRE_LIBERAR_RFI': Estágios 1 a 5 (anterior a Liberar RFI). A equipe da Vivo precisa avançar a etapa.
    - 'LIBERAR_RFI': Estágio 6 (alvo exato da automação para submissão do RFI).
    - 'POS_LIBERAR_RFI': Estágios 7 a 12 (posterior a Liberar RFI). O RFI já foi enviado no FLY anteriormente!
    - 'DESCONHECIDO': Estágio não mapeado.

    Retorna: (zona, indice_0_a_11, nome_oficial)
    """
    if not estagio:
        return ("DESCONHECIDO", -1, "Desconhecido")

    norm = normalizar_texto_estagio(estagio)

    # Etapas posteriores ao RFI que não estão na lista de 12 e que, pelo nome, cairiam em PRE
    # ("Cadastrar projeto SAP" contém "PROJETO"). Vistas nos processos da Winity em 16/10/2026.
    for termo in ("CADASTRAR PROJETO SAP", "REVISAR CADASTRO PROJETO", "VALIDAR CONTRATO SAP",
                  "VALIDAR CONTRATO DO SAP", "REVISAR CONTRATO DO SAP", "REVISAR CONTRATO SAP",
                  "APROVAR WORKFLOW", "CONCLUIDO"):
        if norm.startswith(termo):
            return ("POS_LIBERAR_RFI", 11, estagio.upper())

    padroes_estagios = [
        (0, "VALIDAR SCI", ["VALIDAR SCI", "SCI", "CADASTRAR SCI"]),
        (1, "ASSINAR FCU SHARING", ["ASSINAR FCU SHARING", "FCU SHARING", "ELABORAR FCU", "ELABORA FCU"]),
        (2, "ELABORAR PROJETO EXECUTIVO", ["PROJETO EXECUTIVO", "ELABORAR PROJETO", "PROJETO"]),
        (3, "REVISAR FCU", ["REVISAR FCU", "REVISA FCU"]),
        (4, "ASSINAR FCU OBTENÇÃO", ["ASSINAR FCU OBTENCAO", "FCU OBTENCAO", "ASSINAR FCU OBTENCA", "OBTENCAO"]),
        (5, "LIBERAR RFI", ["LIBERAR RFI", "LIBERA RFI"]),
        (6, "ACEITAR SITE", ["ACEITAR SITE", "ACEITE SITE"]),
        (7, "REVISAR RFI", ["REVISAR RFI", "REVISA RFI"]),
        (8, "ELABORAR KIT", ["ELABORAR KIT", "ELABORAR ANEXAR KIT", "ELABORA KIT", "ANEXAR KIT"]),
        (9, "VALIDAR KIT", ["VALIDAR KIT", "KIT VALIDAR", "VALIDA KIT"]),
        # o FLY escreve "Revisar/ anexar docs kit"; "DOSC" ficou de um erro de digitação antigo
        (10, "REVISAR / ANEXAR DOSC KIT", ["REVISAR ANEXAR DOCS KIT", "DOCS KIT", "REVISAR ANEXAR DOSC KIT", "REVISAR ANEXAR DOC KIT", "DOSC KIT", "DOC KIT", "REVISAR KIT"]),
        (11, "VALIDAR CONTRATO", ["VALIDAR CONTRATO", "CONTRATO"]),
    ]

    for idx, oficial, termos in padroes_estagios:
        for t in termos:
            t_norm = normalizar_texto_estagio(t)
            if t_norm in norm or norm in t_norm:
                if idx < 5:
                    return ("PRE_LIBERAR_RFI", idx, oficial)
                elif idx == 5:
                    return ("LIBERAR_RFI", idx, oficial)
                else:
                    return ("POS_LIBERAR_RFI", idx, oficial)

    if "LIBERAR" in norm and "RFI" in norm:
        return ("LIBERAR_RFI", 5, "LIBERAR RFI")

    # Contingência para estágios de FCU, SCI ou Projetos que antecedem o RFI
    if "FCU" in norm or "SCI" in norm or "PROJETO" in norm:
        return ("PRE_LIBERAR_RFI", 1, "ELABORAR FCU")

    return ("DESCONHECIDO", -1, estagio)


class EstagioNaoLiberarRFIError(RuntimeError):
    """Exceção levantada quando o site é encontrado no FLY mas não está no estágio 'Liberar RFI'."""
    def __init__(
        self,
        site_id: str,
        estagio_resumido: str = "",
        fluxo: str = "",
        detalhes_tarefas: Optional[List[dict]] = None,
        estagio_encontrado: str = "",
        texto_linha: str = ""
    ):
        self.site_id = site_id
        self.estagio_resumido = estagio_resumido or estagio_encontrado or "Desconhecido"
        self.fluxo = fluxo
        self.detalhes_tarefas = detalhes_tarefas or []
        self.estagio_encontrado = self.estagio_resumido
        self.texto_linha = texto_linha or self.estagio_resumido

        zona, indice, oficial = classificar_posicao_estagio_fly(self.estagio_resumido)
        self.zona = zona
        self.indice_estagio = indice
        self.estagio_oficial = oficial

        fluxo_txt = f" (Fluxo: {self.fluxo})" if self.fluxo else ""
        msg = (
            f"O site '{site_id}' não está no estágio 'Liberar RFI'. "
            f"Estágio atual: '{self.estagio_resumido}' [Zona: {self.zona}]{fluxo_txt}."
        )
        super().__init__(msg)


# Alias para conveniência
EstagioInvalidoError = EstagioNaoLiberarRFIError
