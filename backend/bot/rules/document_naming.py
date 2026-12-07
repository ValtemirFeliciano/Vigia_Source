"""
Regras de padronização de nomenclatura de documentos e assuntos de envelope para o DocuSign.
Suporta operadoras VIVO, TIM e modelos híbridos com base em metadados extraídos de pastas e planilhas.
"""
import re
from pathlib import Path
from typing import Optional, Dict
import openpyxl



# COLLO/COLO como palavra (PRLND003COLLO, MGRVR001_COLLO1, CECRX002COLLO_A), nunca dentro de outra palavra
# ("COLOCAÇÃO", "COLOMBO"): V6, 06/11/2026. Mesmo critério de bot/pipeline/retomada_tim.tipo_ndd.
RE_COLLO_DELIMITADO = r"(?<![A-Za-z])COLL?O\d*(?![A-Za-z])"

def normalizar_espacos(texto: str) -> str:
    """Remove múltiplos espaços e limpa pontuações nas extremidades."""
    if not texto:
        return ""
    return re.sub(r"\s+", " ", str(texto)).strip()


def extrair_municipio_de_endereco(endereco: str) -> str:
    """
    Extrai o nome do município a partir da string de endereço do medidor.
    Exemplo 1: 'BR-163 KM 554+860, ZONA RURAL, CEP 78.480-000, ROSÁRIO DO OESTE/MT' -> 'Rosário do Oeste'
    Exemplo 2: 'Rua Itaigara, LOT07, QD V, Santa Terezinha,  Santo Antônio de Jesus - BA' -> 'Santo Antônio de Jesus'
    """
    if not endereco:
        return ""
    
    # 1. Padrão: '- CIDADE / UF'
    m = re.search(r"-\s*([A-Za-zÀ-ÿ\s]+?)\s*[/]\s*[A-Z]{2}\b", endereco)
    if m:
        cidade = m.group(1).strip()
        if cidade and not cidade.upper().startswith("CEP"):
            return cidade.title()

    # 2. Padrão: ', CIDADE - UF' ou ', CIDADE / UF'
    m2 = re.search(r",\s*([A-Za-zÀ-ÿ\s]+?)\s*[-/]\s*[A-Z]{2}\b", endereco)
    if m2:
        cidade = m2.group(1).strip()
        if cidade and not cidade.upper().startswith("CEP"):
            return cidade.title()

    # 3. Padrão direto 'CIDADE - UF' no final da string
    m3 = re.search(r"(?:,\s*|\s+)([A-Za-zÀ-ÿ\s]{3,35})\s*-\s*[A-Z]{2}\s*$", endereco.strip())
    if m3:
        cidade = m3.group(1).strip()
        if cidade and not cidade.upper().startswith("CEP"):
            return cidade.title()

    # Fallback dividindo por vírgula
    partes = endereco.split(",")
    for parte in reversed(partes):
        limpo = parte.strip()
        if "/" in limpo:
            cidade_uf = limpo.split("/")[0].strip()
            if "-" in cidade_uf:
                cidade_uf = cidade_uf.split("-")[-1].strip()
            if cidade_uf and not cidade_uf.upper().startswith("CEP"):
                return cidade_uf.title()
        elif "-" in limpo and not limpo.startswith("CEP"):
            sub_partes = limpo.split("-")
            if len(sub_partes) == 2 and len(sub_partes[1].strip()) == 2:
                candidato = sub_partes[0].strip()
                if len(candidato) > 2 and not candidato.upper().startswith("CEP"):
                    return candidato.title()
            sub = sub_partes[-1].strip()
            if len(sub) > 2 and not sub.upper().startswith("CEP"):
                return sub.title()
    return ""


def extrair_dados_rfi_pdf(caminho_pdf: Path) -> Dict[str, str]:
    """
    Lê a primeira página do PDF oficial gerado pelo portal FLY da Vivo (*_RFI_V*.pdf)
    e extrai os campos estruturados oficiais:
    - id_operadora (ID Cliente, ex: BAMPE)
    - id_winity (ID Detentora, ex: BASLV010)
    - municipio (Cidade, ex: SALVADOR - mantido em MAIÚSCULAS)
    - uf (Estado, ex: BA)
    - data_rfi (Data RFI, ex: 31/07/2026)
    - sci_fcu (SCI/FCU, ex: FCU0103227)
    """
    res = {
        "id_operadora": "",
        "id_winity": "",
        "municipio": "",
        "uf": "",
        "data_rfi": "",
        "sci_fcu": ""
    }
    if not caminho_pdf or not caminho_pdf.exists():
        return res

    try:
        import pdfplumber
        with pdfplumber.open(caminho_pdf) as pdf:
            if not pdf.pages:
                return res
            texto = pdf.pages[0].extract_text() or ""
    except Exception:
        return res

    # 1. ID Cliente (ID da Operadora Vivo, ex: BAMPE)
    m_id_cliente = re.search(r"ID\s*Cliente:\s*([A-Za-z0-9_-]+)", texto, re.IGNORECASE)
    if m_id_cliente:
        res["id_operadora"] = m_id_cliente.group(1).strip().upper()

    # 2. ID Detentora (ID Winity, ex: BASLV010)
    m_id_det = re.search(r"ID\s*Detentora:\s*([A-Za-z0-9_-]+)", texto, re.IGNORECASE)
    if m_id_det:
        res["id_winity"] = m_id_det.group(1).strip().upper()

    # 3. Cidade e Estado / UF (ex: Cidade: SALVADOR Estado: BA)
    m_cidade = re.search(r"Cidade:\s*([A-Za-zÀ-ÿ0-9\s_-]+?)(?:\s+Estado:|\n|$)", texto, re.IGNORECASE)
    if m_cidade:
        res["municipio"] = m_cidade.group(1).strip().upper()

    m_estado = re.search(r"Estado:\s*([A-Za-z]{2})\b", texto, re.IGNORECASE)
    if m_estado:
        res["uf"] = m_estado.group(1).strip().upper()

    # 4. Data RFI (ex: Data RFI: 31/07/2026)
    m_data = re.search(r"Data\s*RFI:\s*(\d{2}/\d{2}/\d{4})", texto, re.IGNORECASE)
    if m_data:
        res["data_rfi"] = m_data.group(1).strip()

    # 5. SCI/FCU (ex: SCI/FCU: FCU0103227)
    m_sci = re.search(r"SCI/FCU:\s*([A-Za-z0-9_-]+)", texto, re.IGNORECASE)
    if m_sci:
        res["sci_fcu"] = m_sci.group(1).strip().upper()

    return res


def extrair_dados_site_para_docusign(pasta_site: Path) -> Dict[str, str]:
    """
    Inspeciona a pasta do site em busca de planilha Excel de medidor ou arquivos para extrair:
    - operadora (VIVO, TIM, CLARO)
    - uf
    - id_operadora
    - id_winity
    - municipio
    """
    dados = {
        "operadora": "VIVO",
        "uf": "",
        "id_operadora": "",
        "id_winity": "",
        "municipio": "",
        "eh_collo": False
    }

    # 1. Se houver metadados.json salvo na pasta, carrega os dados diretamente
    meta_json = pasta_site / "metadados.json"
    if meta_json.exists():
        try:
            import json
            meta = json.loads(meta_json.read_text(encoding="utf-8"))
            for k in ["operadora", "uf", "id_operadora", "id_winity", "municipio"]:
                if meta.get(k):
                    dados[k] = meta[k]
            if meta.get("id_vivo") and not dados["id_operadora"]:
                dados["id_operadora"] = meta["id_vivo"]
            if meta.get("id_tim") and not dados["id_operadora"]:
                dados["id_operadora"] = meta["id_tim"]
            if meta.get("eh_collo"):
                dados["eh_collo"] = True
            elif any(
                re.search(RE_COLLO_DELIMITADO, str(meta.get(campo, "")), re.IGNORECASE)
                for campo in ["id_winity", "id_detentora", "observacoes", "tipo_ressalva"]
            ):
                dados["eh_collo"] = True
        except Exception:
            pass

    # Detecta se é site COLLO pelo nome da pasta ou arquivos contidos
    if not dados.get("eh_collo"):
        if re.search(RE_COLLO_DELIMITADO, pasta_site.name, re.IGNORECASE):
            dados["eh_collo"] = True
        else:
            for f in pasta_site.iterdir():
                if f.is_file() and re.search(RE_COLLO_DELIMITADO, f.name, re.IGNORECASE):
                    dados["eh_collo"] = True
                    break

    # Flag indicando se há evidência comprovada de que é site VIVO
    tem_evidencia_vivo = False
    if dados["operadora"] == "VIVO" and (dados["id_operadora"] or meta_json.exists()):
        tem_evidencia_vivo = True

    # Se existir PDF gerado pelo portal FLY da Vivo (*_RFI_V*.pdf) ou Notificação de Conclusão de Obra
    arquivos_fly = [
        f for f in pasta_site.iterdir() 
        if f.is_file() and (
            re.search(r"RFI_V\d+", f.name, re.IGNORECASE)
            or "NOTIFICAÇÃO DE CONCLUSÃO DE OBRA" in f.name.upper()
            or "NOTIFICACAO DE CONCLUSAO DE OBRA" in f.name.upper()
        )
    ]
    if arquivos_fly:
        dados["operadora"] = "VIVO"
        tem_evidencia_vivo = True
        # Ordena para priorizar a revisão mais recente
        arquivos_fly.sort(key=lambda x: x.name, reverse=True)
        pdf_rfi = arquivos_fly[0]

        # Extrai metadados oficiais com prioridade máxima diretamente do RFI oficial do FLY
        dados_rfi = extrair_dados_rfi_pdf(pdf_rfi)
        if dados_rfi.get("id_operadora"):
            dados["id_operadora"] = dados_rfi["id_operadora"]
        
        winity_anterior = dados.get("id_winity", "")
        if dados_rfi.get("id_winity"):
            id_win_rfi = dados_rfi["id_winity"]
            # Preserva candidato se existia antes e o FLY omitiu
            m_cand_ant = re.search(r"[_\-\s]+([A-Z])$", winity_anterior, re.IGNORECASE)
            m_cand_rfi = re.search(r"[_\-\s]+([A-Z])$", id_win_rfi, re.IGNORECASE)
            if m_cand_ant and not m_cand_rfi:
                id_win_rfi = f"{id_win_rfi}_{m_cand_ant.group(1).upper()}"
            dados["id_winity"] = id_win_rfi

        if dados_rfi.get("municipio"):
            dados["municipio"] = dados_rfi["municipio"]
        if dados_rfi.get("uf"):
            dados["uf"] = dados_rfi["uf"]

        if not dados["id_operadora"]:
            m_fly_site = re.match(r"^([A-Z0-9]+)_RFI_V", pdf_rfi.name, re.IGNORECASE)
            if m_fly_site:
                dados["id_operadora"] = m_fly_site.group(1).upper()

    # Se a pasta tiver indicativo claro de NDD da TIM
    if "[NDD]" in pasta_site.name.upper():
        dados["operadora"] = "TIM"

    # Se houver arquivo iniciando com [NDD] dentro da pasta e não for VIVO
    arquivos_com_ndd = [
        f for f in pasta_site.iterdir()
        if f.is_file() and not f.name.startswith("~") and not f.name.startswith(".")
        and f.name.upper().startswith("[NDD]")
    ]
    if arquivos_com_ndd and not tem_evidencia_vivo:
        dados["operadora"] = "TIM"

    # 0. Tratamento específico para pastas no formato: [NDD] WINITY_{ID_TIM}_{ID_WINITY}_A_{MUNICIPIO}_{ID_TIM}
    if pasta_site.name.upper().startswith("[NDD]"):
        partes_nome = pasta_site.name.split("_")
        if len(partes_nome) >= 4:
            dados["operadora"] = "TIM"
            dados["id_operadora"] = partes_nome[1].strip()
            dados["id_winity"] = partes_nome[2].strip()
            if len(partes_nome) >= 6:
                dados["municipio"] = partes_nome[4].strip()
            
            id_w = dados["id_winity"].upper()
            ufs_validas = [
                "AC", "AL", "AP", "AM", "BA", "CE", "DF", "ES", "GO", "MA",
                "MT", "MS", "MG", "PA", "PB", "PR", "PE", "PI", "RJ", "RN",
                "RS", "RO", "RR", "SC", "SP", "SE", "TO"
            ]
            if len(id_w) >= 2 and id_w[:2] in ufs_validas:
                dados["uf"] = id_w[:2]

    # 1. Tenta extrair do Excel de medição de energia se houver
    arquivos_excel = list(pasta_site.glob("*.xlsx")) + list(pasta_site.glob("*.xls"))
    excel_medidor = None
    for ex in arquivos_excel:
        if "template" in ex.name.lower() or "medidor" in ex.name.lower() or "energia" in ex.name.lower():
            excel_medidor = ex
            break
    if not excel_medidor and arquivos_excel:
        if "[ndd]" not in arquivos_excel[0].name.lower():
            excel_medidor = arquivos_excel[0]

    id_pmts_vivo = ""
    id_sigla_vivo = ""
    if excel_medidor and excel_medidor.exists():
        try:
            wb = openpyxl.load_workbook(excel_medidor, data_only=True)
            ws = wb.active
            for r in range(1, 35):
                rotulo = str(ws.cell(r, 2).value or "").strip().lower()
                valor = str(ws.cell(r, 3).value or "").strip()

                if rotulo == "uf" and valor and not dados.get("uf"):
                    dados["uf"] = valor.upper()
                elif ("idpmts" in rotulo or "id pmts" in rotulo or rotulo == "idpmts") and valor:
                    v_pmts = valor.strip().upper()
                    if len(v_pmts) in (4, 5, 6) and not v_pmts.startswith("PMTS"):
                        id_pmts_vivo = v_pmts
                elif "sigla vivo" in rotulo and valor:
                    id_sigla_vivo = valor.strip().upper()
                    dados["operadora"] = "VIVO"
                    tem_evidencia_vivo = True
                elif "titularidade uc" in rotulo and valor:
                    if "TELEFONICA" in valor.upper() or "VIVO" in valor.upper():
                        dados["operadora"] = "VIVO"
                        tem_evidencia_vivo = True
                    elif "TIM" in valor.upper():
                        dados["operadora"] = "TIM"
                elif "id detentora" in rotulo and valor and not dados.get("id_winity"):
                    dados["id_winity"] = re.sub(r"\s*\(.*?\)", "", valor).strip().upper()
                elif ("endereço do medidor" in rotulo or "endereco do medidor" in rotulo) and not dados.get("municipio"):
                    mun = extrair_municipio_de_endereco(valor)
                    if mun:
                        dados["municipio"] = mun
            wb.close()
        except Exception:
            pass

    # Reconciliação dos dados extraídos do Excel:
    # Se a sigla vivo for parte do ID detentora (ex: TLV001 dentro de ESTLV001 ou MNS015_A com AMMNS015),
    # o template foi preenchido erroneamente com parte do código Winity.
    winity_atual = dados.get("id_winity", "")
    uf_atual = dados.get("uf", "")
    if id_sigla_vivo:
        sigla_sem_sufixo = re.sub(r"[_\-][A-Z0-9]+$", "", id_sigla_vivo).strip()
        eh_winity_disfarcado = False
        if winity_atual:
            eh_winity_disfarcado = (
                id_sigla_vivo in winity_atual
                or sigla_sem_sufixo in winity_atual
                or (uf_atual + id_sigla_vivo) == winity_atual
                or (uf_atual + sigla_sem_sufixo) == winity_atual
                or (winity_atual.startswith(uf_atual) and sigla_sem_sufixo == winity_atual[len(uf_atual):])
            )

        if eh_winity_disfarcado:
            if id_pmts_vivo and id_pmts_vivo != winity_atual and len(id_pmts_vivo) == 5:
                dados["id_operadora"] = id_pmts_vivo
            elif not dados.get("id_operadora"):
                dados["id_operadora"] = ""
        else:
            if not dados.get("id_operadora") or len(dados.get("id_operadora", "")) != 5:
                dados["id_operadora"] = id_sigla_vivo
    elif id_pmts_vivo and not dados.get("id_operadora"):
        dados["id_operadora"] = id_pmts_vivo

    # Se id_operadora não tiver a UF prefixada (ex: veio só 'W25' e UF é 'MT'), concatena (somente VIVO e se não for colisão com Winity)
    if dados["operadora"] == "VIVO" and uf_atual and dados.get("id_operadora"):
        op_temp = dados["id_operadora"].upper()
        if not op_temp.startswith(uf_atual) and len(op_temp) == 3:
            candidato_uf = f"{uf_atual}{op_temp}"
            if candidato_uf != winity_atual:
                dados["id_operadora"] = candidato_uf

    # Regra de Ouro da Vivo: O ID Vivo tem SEMPRE 5 caracteres.
    # Se id_operadora for inválido (len != 5, ou colisão com detentora, ou tem sufixo _A), busca nos relatórios PDF e no IDPMTS
    precisa_reconciliar_vivo = (
        dados["operadora"] == "VIVO"
        and (
            not dados.get("id_operadora")
            or len(dados["id_operadora"]) != 5
            or dados["id_operadora"] == winity_atual
            or "_" in dados["id_operadora"]
        )
    )

    if precisa_reconciliar_vivo and id_pmts_vivo and len(id_pmts_vivo) == 5 and id_pmts_vivo != winity_atual:
        dados["id_operadora"] = id_pmts_vivo
        precisa_reconciliar_vivo = False

    # 2. Se faltar dados ou se id_operadora precisar de reconciliação, tenta extrair de nomes de arquivos PDF existentes (ex: RELATÓRIO DE RFI...)
    for pdf in pasta_site.glob("*.pdf"):
        nome = pdf.stem
        match_winity = re.search(r"ID\s*WINITY[_\s]+([A-Z0-9_]+?)(?:_BTS|_ID|$)", nome, re.IGNORECASE)
        if match_winity and not dados["id_winity"]:
            dados["id_winity"] = match_winity.group(1).strip()

        match_vivo = re.search(r"ID\s*VIVO[_\s]+([A-Z0-9]{4,6})", nome, re.IGNORECASE)
        if match_vivo:
            val_pdf_vivo = match_vivo.group(1).strip().upper()
            if not dados.get("id_operadora") or precisa_reconciliar_vivo:
                dados["id_operadora"] = val_pdf_vivo
                dados["operadora"] = "VIVO"
                tem_evidencia_vivo = True
                if len(val_pdf_vivo) == 5:
                    precisa_reconciliar_vivo = False

        # Só define TIM por nome de PDF se NÃO tiver evidência comprovada de VIVO
        if not tem_evidencia_vivo:
            match_tim = re.search(r"ID\s*TIM[_\s]+([A-Z0-9_-]+)", nome, re.IGNORECASE)
            if match_tim:
                dados["operadora"] = "TIM"
                if not dados.get("id_operadora") or dados["id_operadora"] == dados.get("id_winity"):
                    dados["id_operadora"] = match_tim.group(1).strip()
            elif "TIM" in nome.upper() and "[NDD]" in nome.upper():
                dados["operadora"] = "TIM"

        match_mun = re.search(r"(?:ID\s*VIVO|ID\s*TIM|BTS)[^_]+_[A-Z0-9_-]+_([^_]+?)(?:-\s*[A-Z]{2}|_Rev|$)", nome, re.IGNORECASE)
        if match_mun and not dados["municipio"]:
            dados["municipio"] = match_mun.group(1).strip().title()

    # 3. Fallback do nome da pasta (ex: 30_09_2026_ESTLV001_ESVVJ ou 30_09_2026_AMMNS015_AMMR4)
    if not dados.get("id_operadora") or precisa_reconciliar_vivo or dados["id_operadora"] == dados.get("id_winity"):
        partes = [p.strip().upper() for p in pasta_site.name.split("_") if p.strip()]
        candidato_op = None
        # Para Vivo, prioriza estritamente token com len == 5
        if dados.get("operadora") == "VIVO":
            for p in reversed(partes):
                if len(p) == 5 and any(c.isdigit() for c in p) and any(c.isalpha() for c in p) and p != dados.get("id_winity"):
                    candidato_op = p
                    break
        if not candidato_op:
            for p in reversed(partes):
                if len(p) in (4, 5, 6) and any(c.isdigit() for c in p) and any(c.isalpha() for c in p) and p != dados.get("id_winity"):
                    candidato_op = p
                    break
        if candidato_op:
            dados["id_operadora"] = candidato_op
        elif not dados.get("id_operadora"):
            for p in reversed(partes):
                if len(p) >= 4 and any(c.isdigit() for c in p) and any(c.isalpha() for c in p):
                    dados["id_operadora"] = p
                    break

    # 4. Reconciliação inteligente de O vs 0 (ex: SPOJE vs SP0JE):
    # Se o ID da operadora foi extraído de digitação manual (como no Excel) e difere
    # do nome da pasta ou dos relatórios PDF apenas pela confusão entre a letra 'O' e o dígito '0',
    # prioriza a grafia oficial dos arquivos/pasta (que contém o dígito '0').
    candidatos_arquivos = []
    for parte in pasta_site.name.split("_"):
        p_str = parte.strip().upper()
        if len(p_str) in (4, 5, 6) and any(c.isalpha() for c in p_str) and any(c.isdigit() for c in p_str):
            candidatos_arquivos.append(p_str)
    for pdf in pasta_site.glob("*.pdf"):
        m_op = re.search(r"ID[_\s]*(?:VIVO|TIM)[_\s]*([A-Z0-9]+)", pdf.name, re.IGNORECASE)
        if m_op:
            candidatos_arquivos.append(m_op.group(1).upper().strip())

    if dados.get("id_operadora"):
        op_atual = dados["id_operadora"].upper()
        op_norm = op_atual.replace("O", "0")
        for cand in candidatos_arquivos:
            if cand.replace("O", "0") == op_norm:
                if cand != op_atual:
                    print(f"[Document Naming] [O/0] Reconciliado ID Operadora de '{op_atual}' para '{cand}' (correcao de O/0 baseada em arquivo/pasta).")
                    dados["id_operadora"] = cand
                    break

    if not dados["uf"] and dados["id_operadora"] and len(dados["id_operadora"]) >= 2:
        if not dados["id_operadora"].upper().startswith("SN"):
            dados["uf"] = dados["id_operadora"][:2].upper()
        elif dados["id_winity"] and len(dados["id_winity"]) >= 2:
            dados["uf"] = dados["id_winity"][:2].upper()

    # 5. Se for site COLLO, formata id_winity no padrão estrito da regra:
    # {base}COLLO ou {base}COLLO_{candidato} (ex: PRLND003COLLO ou CECRX002COLLO_A)
    if dados.get("eh_collo") or re.search(r"COL{1,2}O", dados.get("id_winity", ""), re.IGNORECASE):
        dados["eh_collo"] = True
        dados["id_winity"] = formatar_id_winity_collo(dados["id_winity"], eh_collo=True)

    return dados


def eh_arquivo_valido_assinatura(p: Path) -> bool:
    """Verifica se o arquivo é elegível para ser enviado para assinatura no DocuSign."""
    nome = p.name.upper()
    bloqueados = ["ART", "GABINETE", "OBRA", "FOTO", "EVIDENCIA", "EVIDÊNCIA", "TEMPLATE", "MEDIDOR"]
    for termo in bloqueados:
        if termo in ("ART", "GABINETE"):
            # Só como palavra própria, inclusive colada a números/sinais ("ART123.pdf", "ARTS", "GABINETES"),
            # nunca dentro de outra palavra: "LAGARTO", "MARTINS", "ARTUR" são nomes de cidade
            # (falso bloqueio da NDD do SELGR002 - Lagarto/SE, 20/10/2026)
            if re.search(rf"(?<![A-Z]){termo}S?(?![A-Z])", nome):
                return False
            continue
        if re.search(rf"\b{termo}\b", nome) or f"_{termo}" in nome or f"{termo}_" in nome or f" {termo}" in nome or f"{termo} " in nome:
            return False
    return True


def localizar_documento_docusign(pasta_site: Path, operadora: str = "VIVO") -> Optional[Path]:
    """
    Localiza o documento oficial correto para assinatura no DocuSign.
    Regras estritas por operadora:
    - TIM: O documento DEVE começar com '[NDD]' (*.xlsx, *.pdf, *.xls). Não há fallback.
    - VIVO:
      0. PDF com nome oficial NOTIFICAÇÃO DE CONCLUSÃO DE OBRA (*.pdf)
      1. PDF oficial gerado pelo portal FLY da Vivo: *_RFI_V*.pdf (ex: BASAP_RFI_V001.pdf)
      2. Notificação de conclusão de obra / carta de compartilhamento (.pdf)
      3. Relatório de RFI oficial (ex: Relatório RFI BANTN002... .pdf, excluindo Gabinete e ART)
      4. Qualquer outro PDF de RFI válido (nunca ART ou Gabinete)
      5. Fallback estrito: qualquer PDF ou XLSX que seja VÁLIDO (rejeita categoricamente ART e Gabinete)
    """
    todos_arquivos = [f for f in pasta_site.iterdir() if f.is_file() and not f.name.startswith("~") and not f.name.startswith(".")]

    op = (operadora or "").strip().upper()
    if not op:
        if "[NDD]" in pasta_site.name.upper() or any(f.name.upper().startswith("[NDD]") for f in todos_arquivos):
            op = "TIM"
        else:
            op = "VIVO"

    # Se for TIM, é OBRIGATÓRIO que o arquivo comece com [NDD]
    if op == "TIM":
        arquivos_ndd = [
            f for f in todos_arquivos 
            if f.suffix.lower() in [".xlsx", ".pdf", ".xls"] 
            and f.name.upper().startswith("[NDD]") 
            and eh_arquivo_valido_assinatura(f)
        ]
        if arquivos_ndd:
            # Prioriza Excel (.xlsx, .xls) sobre PDF
            arquivos_ndd.sort(key=lambda x: (0 if x.suffix.lower() in [".xlsx", ".xls"] else 1, x.name))
            return arquivos_ndd[0]
        return None

    # Se for VIVO (ou padrão):
    # 0. Prioridade Absoluta: PDF com o nome oficial Notificação de Conclusão de Obra
    arquivos_notif_oficial = [
        f for f in todos_arquivos 
        if f.suffix.lower() == ".pdf" 
        and ("NOTIFICAÇÃO DE CONCLUSÃO DE OBRA" in f.name.upper() or "NOTIFICACAO DE CONCLUSAO DE OBRA" in f.name.upper())
        # sem eh_arquivo_valido_assinatura: o bloqueio "OBRA" barrava o próprio nome oficial (D3, 06/11/2026)
    ]
    if arquivos_notif_oficial:
        arquivos_notif_oficial.sort(key=lambda x: x.name, reverse=True)
        return arquivos_notif_oficial[0]

    # 1. Prioridade Máxima: PDF oficial gerado pelo FLY da Vivo (*_RFI_V*.pdf)
    arquivos_fly = [f for f in todos_arquivos if f.suffix.lower() == ".pdf" and re.search(r"RFI_V\d+", f.name, re.IGNORECASE)]
    if arquivos_fly:
        arquivos_fly.sort(key=lambda x: x.name, reverse=True)
        return arquivos_fly[0]

    # 2. Notificação ou Carta oficial
    for f in todos_arquivos:
        if f.suffix.lower() == ".pdf":
            nl = f.name.upper()
            if "NOTIFICAÇÃO" in nl or "NOTIFICACAO" in nl or "CARTA_COMPARTILHAMENTO" in nl or "CARTA DE COMPARTILHAMENTO" in nl:
                return f

    # 3. Relatório de RFI oficial (ex: Relatório RFI BANTN002... .pdf)
    candidatos_relatorio = [
        f for f in todos_arquivos 
        if f.suffix.lower() == ".pdf" 
        and ("RELATÓRIO" in f.name.upper() or "RELATORIO" in f.name.upper())
        and "RFI" in f.name.upper()
        and eh_arquivo_valido_assinatura(f)
    ]
    if candidatos_relatorio:
        return candidatos_relatorio[0]

    # 4. Qualquer outro PDF de RFI válido
    candidatos_rfi = [
        f for f in todos_arquivos 
        if f.suffix.lower() == ".pdf" 
        and "RFI" in f.name.upper() 
        and eh_arquivo_valido_assinatura(f)
    ]
    if candidatos_rfi:
        return candidatos_rfi[0]

    # 5. Fallback estrito: qualquer PDF ou XLSX que seja VÁLIDO (rejeita categoricamente ART e Gabinete)
    candidatos_gerais = [f for f in todos_arquivos if f.suffix.lower() in [".pdf", ".xlsx"] and eh_arquivo_valido_assinatura(f)]
    if candidatos_gerais:
        return candidatos_gerais[0]

    return None


def formatar_id_winity_collo(id_winity: str, eh_collo: bool = False) -> str:
    """
    Formata o ID Winity para sites COLLO conforme regra de negócio:
    - Sem candidato: {ID_BASE}COLLO (ex: PRLND003 -> PRLND003COLLO)
    - Com candidato: {ID_BASE}COLLO_{CANDIDATO} (ex: CECRX002_A -> CECRX002COLLO_A)
    - Variações existentes (ex: PRLND003_COLLO, PRLND003_COLLO1, PRLND003_COLLO2, CECRX002_COLLO_A):
      são normalizadas para {ID_BASE}COLLO ou {ID_BASE}COLLO_{CANDIDATO}.
    """
    s = (id_winity or "").strip()
    if not s:
        return s
    tem_collo = bool(re.search(r"COL{1,2}O", s, re.IGNORECASE)) or eh_collo
    if not tem_collo:
        return s

    # 1. Remove qualquer variação de COLLO/COLO com ou sem números e delimitadores
    s_sem_collo = re.sub(r"[_\-\s]*COL{1,2}O\d*[_\-\s]*", "_", s, flags=re.IGNORECASE).strip("_- ")

    # 2. Extrai candidato se houver (ex: CECRX002_A -> base: CECRX002, cand: A)
    m_cand = re.search(r"[_\-\s]+([A-Z])$", s_sem_collo, re.IGNORECASE)
    if m_cand:
        candidato = m_cand.group(1).upper()
        base = s_sem_collo[:m_cand.start()].rstrip("_- ").upper()
        return f"{base}COLLO_{candidato}"
    else:
        base = s_sem_collo.rstrip("_- ").upper()
        return f"{base}COLLO"


def gerar_nome_documento_docusign(
    operadora: str,
    id_operadora: str,
    id_winity: str,
    municipio: str,
    eh_collo: bool = False
) -> str:
    """
    Gera o nome oficial / Assunto do Envelope DocuSign.
    Regras:
    - VIVO: NOTIFICAÇÃO DE CONCLUSÃO DE OBRA_{ID_operadora}_{ID_winity}_{municipio}
      - Se for COLLO: ID Winity deve ser formatado com COLLO colado (ex: PRLND003COLLO ou CECRX002COLLO_A)
        Ex: NOTIFICAÇÃO DE CONCLUSÃO DE OBRA_PRLRP_PRLND003COLLO_Londrina
        Ex: NOTIFICAÇÃO DE CONCLUSÃO DE OBRA_SP5GR_CECRX002COLLO_A_110
    - TIM:  [NDD]_{ID_operadora}_{ID_winity}_{municipio}
    """
    op = (operadora or "VIVO").strip().upper()
    id_op = normalizar_espacos(id_operadora)
    mun = normalizar_espacos(municipio)

    tem_collo = eh_collo or bool(re.search(r"COL{1,2}O", id_winity or "", re.IGNORECASE))
    if tem_collo:
        id_win = formatar_id_winity_collo(id_winity, eh_collo=True)
    else:
        id_win = normalizar_espacos(id_winity)

    if op == "TIM":
        return f"[NDD]_{id_op}_{id_win}_{mun}"
    
    # Padrão VIVO (Default)
    return f"NOTIFICAÇÃO DE CONCLUSÃO DE OBRA_{id_op}_{id_win}_{mun}"

