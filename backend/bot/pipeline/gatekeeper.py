"""
Módulo Gatekeeper (Validador de Entrada Pré-FLY).
Inspeciona os arquivos recebidos do e-mail na pasta do site e valida se o template
de energia (.xlsx) está presente.
Regra de Negócio: O único impeditivo para seguir no FLY é o template de energia.
"""
import re
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple

from bot.models import DecisaoEnergia
from bot.rules.excel_parser import processar_template_excel, extrair_dados_template_excel


def extrair_data_e_site_id(nome_pasta: str) -> Tuple[str, Optional[str]]:
    """
    Extrai o Site ID e a Data da RFI a partir do nome da pasta.
    Exemplos suportados:
    - "14_09_26_MTW25" -> site_id="MTW25", data_rfi="14/09/2026"
    - "14_09_2026_MTW25" -> site_id="MTW25", data_rfi="14/09/2026"
    - "14-09-26_MTW25" -> site_id="MTW25", data_rfi="14/09/2026"
    - "MTW25_14_09_26" -> site_id="MTW25", data_rfi="14/09/2026"
    - "MTW25" -> site_id="MTW25", data_rfi=None
    """
    nome = nome_pasta.strip()
    # Remove eventuais caracteres espúrios no início (ex: trema ¨, crase, aspas, pontuação)
    nome = re.sub(r"^[^\w\d]+", "", nome)

    def _extrair_id_operadora(s: str) -> str:
        s = s.strip()
        if "_" in s:
            partes = s.split("_")
            if len(partes) == 2 and len(partes[1]) >= 3:
                return partes[1].strip()
        return s

    # 1. Padrão com data no início: 14_09_26_MTW25 ou 14-09-2026_MTW25 ou 26_09_2026_ BANTN002_BASAP
    m1 = re.match(r"^(\d{1,2})[_\.\-\s](\d{1,2})[_\.\-\s](\d{2,4})[_\.\-\s]+(.+)$", nome)
    if m1:
        dia, mes, ano, site = m1.groups()
        if len(ano) == 2:
            ano = f"20{ano}"
        return _extrair_id_operadora(site), f"{dia.zfill(2)}/{mes.zfill(2)}/{ano}"

    # 2. Padrão com data no final: MTW25_14_09_26 ou MTW25_14_09_2026
    m2 = re.match(r"^(.+)[_\.\-\s]+(\d{1,2})[_\.\-\s](\d{1,2})[_\.\-\s](\d{2,4})$", nome)
    if m2:
        site, dia, mes, ano = m2.groups()
        if len(ano) == 2:
            ano = f"20{ano}"
        return _extrair_id_operadora(site), f"{dia.zfill(2)}/{mes.zfill(2)}/{ano}"

    return _extrair_id_operadora(nome), None


@dataclass
class ResultadoGatekeeper:
    site_id: str
    valido: bool
    motivo_bloqueio: str = ""
    template_path: Optional[Path] = None
    decisao_energia: Optional[DecisaoEnergia] = None
    arquivos_anexos: List[Path] = None
    data_rfi: Optional[str] = None
    id_detentora: Optional[str] = None
    id_operadora: Optional[str] = None


def validar_pasta_site(pasta_site: Path) -> ResultadoGatekeeper:
    """
    Inspeciona a pasta de um site para determinar se pode seguir para o FLY.
    - Extrai Site ID e Data da RFI a partir do nome da pasta (ex: 14_09_26_MTW25).
    - Localiza arquivos Excel (.xlsx).
    - Tenta identificar se algum deles é um template de energia válido.
    - Se encontrar template válido -> VALIDAÇÃO APROVADA.
    - Se não encontrar -> BLOQUEIO IMEDIATO (Pendência).
    """
    site_id, data_rfi_pasta = extrair_data_e_site_id(pasta_site.name)

    id_detentora = None
    id_operadora = None

    # Tenta usar a extração inteligente homologada de metadados
    try:
        from bot.rules.document_naming import extrair_dados_site_para_docusign
        meta_doc = extrair_dados_site_para_docusign(pasta_site)
        if meta_doc.get("id_winity"):
            id_detentora = meta_doc.get("id_winity")
        if meta_doc.get("id_operadora"):
            id_operadora = meta_doc.get("id_operadora")
    except Exception:
        pass

    # Se houver metadados.json salvo na pasta pelo sync de e-mails, aproveita os metadados
    meta_json = pasta_site / "metadados.json"
    if meta_json.exists():
        try:
            import json
            meta = json.loads(meta_json.read_text(encoding="utf-8"))
            if meta.get("data_aprovacao_rfi"):
                data_rfi_pasta = meta.get("data_aprovacao_rfi")
            if not id_detentora or id_detentora == id_operadora:
                id_detentora = meta.get("id_winity") or meta.get("id_detentora") or meta.get("id_parceira") or id_detentora
            if not id_operadora or id_operadora == id_detentora:
                id_operadora = meta.get("id_vivo") or meta.get("id_operadora") or meta.get("id_tim") or id_operadora
        except Exception:
            pass

    # Se id_operadora coincidir com id_detentora (ex: ambos ESTLV001), desfaz o conflito usando o site_id da pasta
    if id_operadora and id_detentora and id_operadora == id_detentora:
        if site_id and site_id != id_detentora:
            id_operadora = site_id

    if id_operadora:
        # Se id_operadora e site_id (da pasta) diferirem apenas por confusão de O vs 0:
        if site_id and id_operadora.upper().replace("O", "0") == site_id.upper().replace("O", "0"):
            if "0" in site_id and "O" in id_operadora:
                id_operadora = site_id
            site_id = id_operadora
        elif site_id and len(site_id) == 5 and (len(id_operadora) != 5 or id_operadora == id_detentora or "_" in id_operadora):
            id_operadora = site_id
        elif site_id and len(site_id) in (4, 5, 6) and (len(id_operadora) >= 7 or id_operadora == id_detentora):
            id_operadora = site_id
        else:
            site_id = id_operadora
    elif site_id and "_" in site_id:
        partes = site_id.split("_")
        if len(partes) == 2 and len(partes[1]) >= 3:
            site_id = partes[1]

    # Coleta todos os arquivos anexos reais da pasta, excluindo arquivos temporários, ocultos, metadados.json e marcadores .txt.
    # Exclui também o RFI gerado pelo próprio FLY (<UFSigla>_RFI_V001.pdf): ele fica na pasta quando o site volta
    # a 01_Entrada (opção N) e não pode ser reenviado ao FLY como anexo na rodada seguinte.
    todos_arquivos = [
        f for f in pasta_site.iterdir()
        if f.is_file()
        and not f.name.startswith("~")
        and not f.name.startswith(".")
        and f.suffix.lower() not in (".json", ".txt")
        and not re.search(r"_RFI_V\d+", f.name, re.IGNORECASE)
    ]

    # Prioriza arquivos que contenham 'energia' ou 'medidor' no nome e descarta explicitamente 'gabinete' ou 'obra'
    arquivos_excel = [f for f in todos_arquivos if f.suffix.lower() in (".xlsx", ".xlsm")]

    # Ordena colocando arquivos com 'energia' ou 'medidor' no topo e 'gabinete'/'obra' no final
    def prioridade_template(p: Path) -> int:
        nl = p.name.lower()
        if "gabinete" in nl or "obra" in nl or "civil" in nl:
            return 2
        if "energia" in nl or "medidor" in nl:
            return 0
        return 1

    arquivos_excel.sort(key=prioridade_template)

    template_encontrado: Optional[Path] = None
    decisao_obtida: Optional[DecisaoEnergia] = None

    for excel_file in arquivos_excel:
        nl = excel_file.name.lower()
        # Se for explicitamente de gabinete ou obra, pula
        if "gabinete" in nl or "obra" in nl:
            continue

        try:
            dados = extrair_dados_template_excel(excel_file)
            # Para ser template de energia válido, deve conter campos essenciais de medição/titularidade
            if dados.titular or dados.numero_uc or dados.numero_medidor or dados.concessionaria:
                template_encontrado = excel_file
                decisao_obtida = processar_template_excel(excel_file)
                if decisao_obtida.site_id and not site_id:
                    site_id = decisao_obtida.site_id
                if data_rfi_pasta:
                    decisao_obtida.data_rfi = data_rfi_pasta
                if site_id:
                    decisao_obtida.site_id = site_id
                break
        except Exception:
            continue

    # Energia de responsabilidade do cliente (liberada no app, bot/pipeline/retomada_vivo.py): vale mais que um template
    from bot.pipeline.retomada_vivo import responsabilidade_cliente
    if responsabilidade_cliente(pasta_site):
        from bot.models import TipoEnergia
        import datetime
        decisao = DecisaoEnergia(tipo=TipoEnergia.NENHUM, site_id=site_id or "",
                                 justificativa="Energia de responsabilidade do cliente: sem template (Tipo de Energia = Nenhum).",
                                 data_rfi=data_rfi_pasta or datetime.datetime.now().strftime("%d/%m/%Y"))
        return ResultadoGatekeeper(
            site_id=site_id, valido=True, motivo_bloqueio="", template_path=None, decisao_energia=decisao,
            arquivos_anexos=todos_arquivos, data_rfi=decisao.data_rfi, id_detentora=id_detentora,
            id_operadora=id_operadora or site_id)

    if not template_encontrado or not decisao_obtida:
        return ResultadoGatekeeper(
            site_id=site_id,
            valido=False,
            motivo_bloqueio="Falta anexo do template de energia (.xlsx) no e-mail (único impeditivo para o FLY)",
            template_path=None,
            decisao_energia=None,
            arquivos_anexos=todos_arquivos,
            data_rfi=data_rfi_pasta,
            id_detentora=id_detentora,
            id_operadora=id_operadora or site_id
        )

    return ResultadoGatekeeper(
        site_id=site_id,
        valido=True,
        motivo_bloqueio="",
        template_path=template_encontrado,
        decisao_energia=decisao_obtida,
        arquivos_anexos=todos_arquivos,
        data_rfi=data_rfi_pasta or decisao_obtida.data_rfi,
        id_detentora=id_detentora,
        id_operadora=id_operadora or site_id
    )
