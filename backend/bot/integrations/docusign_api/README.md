# docusign_api

## Overview
DocuSign web API client using Playwright browser session cookies, Bearer token, and `x-csrf-token`, plus anchor-based signature/date tab definitions.

## Interface
- `DocuSignApi(page, conta=DOCUSIGN_ACCOUNT_ID, base_escrita_regiao='na4', ao_expirar=None)` (`cliente.py`)
- `DocuSignApiErro(etapa, mensagem)` (`cliente.py`)
- `CAMPOS_WINITY`, `CAMPOS_OPERADORA`, `DESLOCAMENTO_EXTRA_X`, `MAX_ASSINANTES_OPERADORA` (`campos.py`)
- `limpar_assunto(assunto)`, `termos_busca_assunto(assunto)`, `resposta_instavel(status, texto)`, `sessao_recusada(status, texto)` (`trava_perfil.py` / `cliente.py`)

## Invariants
- Read endpoints use `apps.docusign.com/api/send/api/accounts/<conta>/...` with session cookies; write endpoints use `apps.docusign.com/api/esign/na4/restapi/v2.1/accounts/<conta>/...` with Bearer (`__Secure-@1ds_auth_token`) and `x-csrf-token`.
- Anchor tab placement differs by operator: TIM includes `dateSignedTabs` (`Data da Assinatura Detentora:` / `Data da Assinatura TIM:`), whereas VIVO uses `signHereTabs` only.
- Transient `429`/`5xx` or HTTP `400 UNSPECIFIED_ERROR` responses matching `_RE_INSTAVEL` trigger retry waits (`10`, `30`, `60`s).

## Side Effects
- Navigates Playwright page to `apps.docusign.com/send/documents` and performs HTTP read/write calls against DocuSign APIs using `.docusign_profile` session state.

## Verification
- Run: `pytest`
