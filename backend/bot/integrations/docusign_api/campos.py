"""Campos de assinatura/data por âncora (substituem o AutoPlace da tela).

As âncoras são as dos campos personalizados da conta (GET tab_definitions, 16/10/2026).
Os deslocamentos foram medidos na tela de marcação com a NDD da TIM (MSTRS009_A):
- assinatura em tamanho normal (escala 1), centralizada e apoiada na linha, sem cobrir "Pela ...";
- data logo depois dos dois-pontos de "Data da Assinatura ...:" (antes ficava por cima do texto).
Unidade: pixels do DocuSign. X positivo = direita, Y negativo = para cima.
"""

# (tipo da tab, rótulo, âncora, deslocamento X, deslocamento Y, escala)
_ASSINATURA_WINITY = ("signHereTabs", "Assinatura_Yuzo", "Pela Detentora", 50, -24, "1")
_DATA_WINITY = ("dateSignedTabs", "Data de assinatura_Yuzo", "Data da Assinatura Detentora:", 126, 0, None)

# Campos da Winity por operadora: a data da Detentora só existe na NDD da TIM (igual ao motor tela);
# a notificação da VIVO não tem "Data da Assinatura Detentora:" (a API recusa âncora ausente).
# Notificação da VIVO (PDF A4): "Pela VIVO: ______" e "Pela DETENTORA: ______" com a linha na mesma altura
# do rótulo; a assinatura vai centralizada sobre a linha, à direita do rótulo (medido no GOGNX007, 16/10/2026).
_ASSINATURA_WINITY_VIVO = ("signHereTabs", "Assinatura_Yuzo", "Pela Detentora", 215, 4, "0.75")

CAMPOS_WINITY = {
    "TIM": [_ASSINATURA_WINITY, _DATA_WINITY],
    "VIVO": [_ASSINATURA_WINITY_VIVO],
}

CAMPOS_OPERADORA = {
    "TIM": [
        ("signHereTabs", "Assinatura_TIM", "Pela TIM", 50, -24, "1"),
        ("dateSignedTabs", "Data de assinatura_TIM", "Data da Assinatura TIM:", 98, 0, None),
    ],
    # Notificação da VIVO: só assinatura, sem data (igual à tela)
    "VIVO": [
        ("signHereTabs", "Assinatura_VIVO", "Pela Vivo", 175, 5, "0.75"),
    ],
}

# 2º e 3º assinante da operadora (modelos com grupo da regional + pessoa): mesmo layout do robô de tela,
# 2º à direita (+180) e 3º à esquerda (-180) do 1º.
DESLOCAMENTO_EXTRA_X = [0, 180, -180]
MAX_ASSINANTES_OPERADORA = 3
