# bot

## Overview
Domain models, dynamic FLY credential management, global configuration/selectors, and subpackages (`integrations`, `pipeline`, `rules`).

## Interface
- `TipoEnergia`, `DadosTemplateEnergia`, `DecisaoEnergia`, `SolicitacaoRFI`, `EstagioNaoLiberarRFIError`, `ESTAGIOS_OFICIAIS_FLY`, `classificar_posicao_estagio_fly`, `normalizar_texto_estagio` (`models.py`)
- `obter_credenciais_fly()`, `obter_info_credenciais_fly()`, `salvar_credenciais_fly(usuario, senha=None)` (`credenciais_fly.py`)
- `Selectors`, `FLY_LIVE_URL`, `FLY_MOTOR`, `DOCUSIGN_SO_EM_ELABORAR_KIT`, `FLY_CONFERIR_KIT_MIN`, `GEMINI_API_KEY`, `GEMINI_MODEL`, dynamic `FLY_USER`/`FLY_PASS` (`config.py`)
- Subdirectories: [./integrations/README.md](./integrations/README.md), [./pipeline/README.md](./pipeline/README.md), [./rules/README.md](./rules/README.md)

## Invariants
- FLY credential precedence: `/data/db/fly_credenciais.json` (`VIGIA_FLY_CREDS_PATH`) first, falling back to `FLY_USER` / `FLY_PASS` environment variables; `obter_info_credenciais_fly` never exposes plaintext password.
- `ESTAGIOS_OFICIAIS_FLY` defines 12 ordered stages split into `PRE_LIBERAR_RFI` (`0..4`), `LIBERAR_RFI` (`5`), and `POS_LIBERAR_RFI` (`6..11`).

## Side Effects
- Loads `.env` via `dotenv`; `salvar_credenciais_fly` writes JSON atomically with `chmod 0600` on POSIX.

## Verification
- Run: `pytest`
