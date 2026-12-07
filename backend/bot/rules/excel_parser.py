"""
Leitor e analisador de templates de energia em formato Excel (.xlsx).
"""
import openpyxl
from pathlib import Path
from typing import Optional
from bot.models import DadosTemplateEnergia, DecisaoEnergia
from bot.rules.energy_rules import normalizar_texto, decidir_tipo_energia


# Textos que são rótulos (ou opções de outro campo) do template de energia e nunca podem
# ser devolvidos como valor de titular, UC, medidor, concessionária ou tipo de ligação.
# Ex.: BASLV010/BAMPE (16/10/2026) foi ao FLY com concessionária = "CONCESSIONÁRIA/COOPERATIVA",
# que no template v4 é a opção do campo "Tipo Fornecimento de Energia".
ROTULOS_TEMPLATE = {
    "concessionaria cooperativa", "concessionaria", "cooperativa", "concessionaria cooperativa terceiros",
    "fornecedor de energia", "fornecedor energia", "tipo fornecimento de energia", "tipo fornecimento",
    "titularidade uc", "titularidade", "titular", "titular uc", "cnpj cpf titular uc",
    "numero do medidor", "numero medidor", "medidor", "n do medidor", "n medidor",
    "unidade consumidora", "uc", "numero da uc", "numero uc",
    "tipo de ligacao", "tipo ligacao", "ligacao", "tipo do medidor", "tipo de energia", "terceiros",
}


def _chave_comparacao(texto: str) -> str:
    return " ".join(normalizar_texto(texto).split())


def eh_rotulo(valor, rotulo_linha: str = "") -> bool:
    """True quando o 'valor' lido é, na verdade, um rótulo do template (não um dado preenchido)."""
    if valor is None:
        return False
    bruto = str(valor).strip()
    if not bruto:
        return False
    if bruto.endswith(":"):
        return True
    norm = _chave_comparacao(bruto)
    if not norm:
        return False
    return norm in ROTULOS_TEMPLATE or (bool(rotulo_linha) and norm == _chave_comparacao(rotulo_linha))


def extrair_dados_template_excel(caminho_excel: Path) -> DadosTemplateEnergia:
    """
    Lê a planilha Excel (.xlsx) de Cadastro de Medidor de Energia e extrai os campos-chave.
    Suporta o layout oficial Vivo/Winity com rótulos na Coluna B e valores na Coluna C.
    """
    wb = openpyxl.load_workbook(caminho_excel, data_only=True)

    # Seleciona a aba correta (prioriza 'template medidor')
    ws = None
    for nome_aba in ["template medidor", "Template Medidor", "MEDIDOR", "Template"]:
        if nome_aba in wb.sheetnames:
            ws = wb[nome_aba]
            break
    if ws is None:
        for s in wb.sheetnames:
            if "medidor" in s.lower() or "energia" in s.lower():
                ws = wb[s]
                break
    if ws is None:
        ws = wb.active

    dados_brutos = {}

    # Varre as linhas procurando rótulos e seus respectivos valores
    for row in ws.iter_rows(values_only=True):
        if not row:
            continue

        # Estratégia 1: Layout oficial Vivo (Coluna B = Rótulo, Coluna C = Valor)
        if len(row) >= 3 and row[1] is not None and str(row[1]).strip() != "":
            rotulo_b = normalizar_texto(str(row[1]))
            valor_c = str(row[2]).strip() if row[2] is not None else ""
            if rotulo_b and rotulo_b not in dados_brutos:
                dados_brutos[rotulo_b] = valor_c

        # Estratégia 2: Layout genérico (Coluna A = Rótulo, Coluna B = Valor)
        if len(row) >= 2 and row[0] is not None and str(row[0]).strip() != "":
            rotulo_a = normalizar_texto(str(row[0]))
            valor_b = str(row[1]).strip() if row[1] is not None else ""
            if rotulo_a and not rotulo_a.isdigit() and rotulo_a not in dados_brutos:
                dados_brutos[rotulo_a] = valor_b

    wb.close()

    import datetime

    # Mapeamento inteligente de chaves normalizadas
    def buscar_campo(*palavras_chave, excluir=(), rejeitar_rotulo=False) -> Optional[str]:
        # Com rejeitar_rotulo, um valor que é rótulo não conta: segue para a próxima linha candidata.
        for chave, val in dados_brutos.items():
            if any(exc in chave for exc in excluir):
                continue
            if all(p in chave for p in palavras_chave):
                if rejeitar_rotulo and eh_rotulo(val, chave):
                    continue
                return val
        return None

    def extrair_prioritario(buscas: list) -> str:
        for item in buscas:
            if isinstance(item, tuple) and len(item) == 2 and isinstance(item[0], (tuple, list)) and isinstance(item[1], (tuple, list)):
                palavras, excl = item
            elif isinstance(item, (tuple, list)):
                palavras = item
                excl = ()
            else:
                palavras = (item,)
                excl = ()
            res = buscar_campo(*palavras, excluir=excl, rejeitar_rotulo=True)
            if res is not None:
                return res
        return ""

    def formatar_data(val) -> Optional[str]:
        if not val:
            return None
        if isinstance(val, (datetime.datetime, datetime.date)):
            return val.strftime("%d/%m/%Y")
        val_str = str(val).strip()
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y/%m/%d"):
            try:
                dt = datetime.datetime.strptime(val_str[:19].strip(), fmt)
                return dt.strftime("%d/%m/%Y")
            except Exception:
                pass
        return val_str if val_str else None

    sigla_vivo = extrair_prioritario([("sigla", "vivo"), ("site",)])
    titular = extrair_prioritario([("titularidade",), ("titular",)])
    tipo_declarado = extrair_prioritario([("tipo", "ligacao"), ("tipo", "liga"), ("ligacao",), ("tipo", "energia")])
    numero_uc = extrair_prioritario([
        (("unidade", "consumidora"), ()),
        (("uc",), ("titular", "cnpj", "cpf", "titularidade"))
    ])
    numero_medidor = extrair_prioritario([
        (("numero", "medidor"), ()),
        (("medidor",), ("endereco", "capacidade", "tensao", "tipo", "situacao"))
    ])
    concessionaria = extrair_prioritario([("fornecedor", "energia"), ("concessionaria",)])
    tipo_fornecimento = buscar_campo("tipo", "fornecimento")
    id_detentora = buscar_campo("id", "detentora")
    data_instalacao = formatar_data(buscar_campo("data", "instalacao") or buscar_campo("data", "rfi") or buscar_campo("data"))
    empresa = buscar_campo("empresa")

    from bot.rules.energy_rules import normalizar_valor_campo

    return DadosTemplateEnergia(
        sigla_vivo=sigla_vivo,
        titular=titular,
        tipo_declarado=tipo_declarado,
        numero_uc=normalizar_valor_campo(numero_uc),
        numero_medidor=normalizar_valor_campo(numero_medidor),
        concessionaria=normalizar_valor_campo(concessionaria),
        tipo_fornecimento=tipo_fornecimento or None,
        id_detentora=id_detentora or None,
        data_instalacao=data_instalacao,
        empresa=empresa or None
    )


def processar_template_excel(caminho_excel: Path) -> DecisaoEnergia:
    """Extrai os dados da planilha e retorna a decisão de negócio pronta para preenchimento no FLY."""
    dados = extrair_dados_template_excel(caminho_excel)
    return decidir_tipo_energia(dados)
