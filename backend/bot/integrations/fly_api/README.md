# fly_api

## Overview
Vivo FLY portal API integration via Playwright session Keycloak Bearer token capture, implementing the Liberar RFI workflow and Camunda task completion.

## Interface
- `FlyApi(page, usuario='', senha='', timeout_token_s=40)` (`cliente.py`)
- `FlyApiErro(etapa, mensagem, detalhe=None)` (`cliente.py`)
- `executar_fluxo_fly_api(solicitacao: SolicitacaoRFI, headless=True, dir_diagnostico=None, sem_completar=False, interativo=False) -> dict` (`fluxo.py`)
- `montar_corpo_liberacao_rfi(decisao, data_rfi_br) -> dict`, `montar_variaveis_completar(sci, prio) -> dict` (`fluxo.py`)
- `ajustar_data_rfi(data_br, hoje_servidor) -> tuple`, `data_iso_fly(data_br)`, `data_br_de_iso(valor)`, `normalizar_nome_anexo(nome)` (`fluxo.py`)

## Invariants
- RFI date is clamped between `(server_date - 30 days)` and `server_date`.
- `DEFINITIVA` energy requires `concessionaria` (`UC` and `medidor` default to `'ainda não disponivel'`); `PROVISORIA` requires `cedente` (`'WINITY S.A'` default); `NENHUM` leaves `UC`, `medidor`, `concessionaria`, and `cedente` null.
- Stage zone classification checks actual process facts (attached `_RFI_Vnnn` PDF or `liberacaoRfi=True`) before falling back to `taskName`.

## Side Effects
- Launches/connects Playwright Chromium (via `FLY_CDP_URL` or `.fly_profile` with optional `FLY_PROXY`), logs into Keycloak, mutates FLY SCI/anexo/Camunda resources, and writes diagnostic JSON files when `dir_diagnostico` is provided.

## Verification
- Run: `pytest`
