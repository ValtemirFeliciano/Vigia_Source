"""
Módulo de regras de negócio para classificação de energia e validação de campos.
"""
import unicodedata
import re
from typing import Optional
from bot.models import DadosTemplateEnergia, DecisaoEnergia, TipoEnergia


def normalizar_texto(texto: str) -> str:
    """Remove acentos, caracteres especiais e converte para minúsculas."""
    if not texto:
        return ""
    texto_sem_acento = unicodedata.normalize('NFKD', str(texto)).encode('ASCII', 'ignore').decode('utf-8')
    return re.sub(r'[^a-zA-Z0-9\s]', ' ', texto_sem_acento).strip().lower()


def eh_titular_telefonica(titular: str) -> bool:
    """Verifica se a titularidade pertence à Telefônica / Vivo."""
    norm = normalizar_texto(titular)
    termos_telefonica = ["telefonica", "vivo", "tlesp", "telefonica brasil"]
    return any(termo in norm for termo in termos_telefonica)


def eh_tipo_definitivo(tipo_declarado: str) -> bool:
    """Verifica se o tipo no template é definitivo."""
    norm = normalizar_texto(tipo_declarado)
    return "definitiv" in norm


VALORES_CONSIDERADOS_VAZIOS = {
    "-", "--", "---", "n/a", "na", "n.a.", "nd", "n.d.", "none", "null", ".",
    "sem", "não tem", "nao tem", "a definir", "não disponível", "nao disponivel",
    "ainda não disponível", "ainda nao disponivel", "ainda não disponivel"
}


def normalizar_valor_campo(val: Optional[str]) -> Optional[str]:
    """Retorna None se o campo for vazio ou contiver placeholders comuns como '-', 'N/A', etc."""
    if not val:
        return None
    s = str(val).strip()
    if s.lower() in VALORES_CONSIDERADOS_VAZIOS or re.fullmatch(r"[-–—_.\s]+", s):
        return None
    return s


def decidir_tipo_energia(dados: DadosTemplateEnergia) -> DecisaoEnergia:
    """
    Aplica a regra de negócio do FLY:
    - Se estiver como definitiva no nome da Telefônica -> DEFINITIVA (preenche UC, Medidor, Concessionária).
    - Se estiver no nome da Telefônica mas como provisória -> PROVISÓRIA.
    - Se estiver no nome de qualquer outra empresa -> PROVISÓRIA (preenche Cedente).
    """
    titular = (dados.titular or "").strip()
    tipo_declarado = (dados.tipo_declarado or "").strip()
    numero_uc = normalizar_valor_campo(dados.numero_uc)
    numero_medidor = normalizar_valor_campo(dados.numero_medidor)
    concessionaria = normalizar_valor_campo(dados.concessionaria)
    site_id = (dados.sigla_vivo or dados.id_detentora or "").strip()

    eh_telef = eh_titular_telefonica(titular)
    definitivo = eh_tipo_definitivo(tipo_declarado)

    import datetime

    data_rfi = dados.data_instalacao or datetime.datetime.now().strftime("%d/%m/%Y")
    cedente = titular or dados.empresa or "WINITY S.A"

    if eh_telef and definitivo:
        numero_uc_final = numero_uc or "Ainda não disponível"
        numero_medidor_final = numero_medidor or "Ainda não disponível"
        justificativa = (
            f"Energia Definitiva em nome da Telefônica ('{titular}'). "
            f"UC: {numero_uc_final}, Medidor: {numero_medidor_final}, Concessionária: {concessionaria}."
        )
        return DecisaoEnergia(
            tipo=TipoEnergia.DEFINITIVA,
            site_id=site_id,
            numero_uc=numero_uc_final,
            numero_medidor=numero_medidor_final,
            concessionaria=concessionaria,
            cedente=None,
            justificativa=justificativa,
            data_rfi=data_rfi
        )
    elif eh_telef and not definitivo:
        justificativa = f"Titular Telefônica ('{titular}'), porém energia Provisória no template."
        return DecisaoEnergia(
            tipo=TipoEnergia.PROVISORIA,
            site_id=site_id,
            numero_uc=None,
            numero_medidor=numero_medidor,
            concessionaria=concessionaria,
            cedente=cedente,
            justificativa=justificativa,
            data_rfi=data_rfi
        )
    else:
        justificativa = f"Titularidade em nome de terceiros ('{titular}'). Classificado como Provisória via Cedente."
        return DecisaoEnergia(
            tipo=TipoEnergia.PROVISORIA,
            site_id=site_id,
            numero_uc=None,
            numero_medidor=numero_medidor,
            concessionaria=concessionaria,
            cedente=cedente,
            justificativa=justificativa,
            data_rfi=data_rfi
        )
