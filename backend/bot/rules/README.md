# rules

## Overview
Pure business rules for Excel energy template parsing, energy type classification (`DEFINITIVA`/`PROVISORIA`/`NENHUM`), and DocuSign document/envelope naming.

## Interface
- `decidir_tipo_energia(dados: DadosTemplateEnergia) -> DecisaoEnergia`, `eh_titular_telefonica`, `eh_tipo_definitivo`, `normalizar_valor_campo`, `normalizar_texto` (`energy_rules.py`)
- `extrair_dados_template_excel(caminho_excel: Path) -> DadosTemplateEnergia`, `processar_template_excel`, `eh_rotulo`, `ROTULOS_TEMPLATE` (`excel_parser.py`)
- `extrair_dados_site_para_docusign(pasta)`, `extrair_dados_rfi_pdf(caminho_pdf)`, `gerar_nome_documento_docusign(...)`, `extrair_municipio_de_endereco`, `RE_COLLO_DELIMITADO` (`document_naming.py`)

## Invariants
- `DEFINITIVA` applies only when titular is Telefônica/Vivo AND template type is definitive; otherwise classified as `PROVISORIA` with `cedente`.
- Placeholder strings (`'-'`, `'N/A'`, `'não disponível'`, etc.) and template labels in `ROTULOS_TEMPLATE` are rejected as field values.
- `RE_COLLO_DELIMITADO` matches standalone `COLLO`/`COLO` tokens without false-matching words like `'COLOCAÇÃO'` or `'COLOMBO'`.

## Side Effects
- Reads local `.xlsx` workbooks via `openpyxl` and `*_RFI_V*.pdf` files via `pdfplumber`.

## Verification
- Run: `pytest`
