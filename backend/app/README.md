# app

## Overview
FastAPI application exposing Vigia HTTP APIs, Web UI serving, background queue monitoring daemon, and serialized Playwright/DocuSign orchestration.

## Interface
- FastAPI `app` (`lifespan` initializes SQLite DB and starts `MonitorFilasVigia` daemon thread) (`main.py`)
- `GET /`, `GET /health`, `GET /vigia/logs`, `POST /vigia/varredura-manual` (`main.py`)
- `GET /fly/consultar-estagio/{site_id}`, `POST /vigia/triagem`, `GET/POST /vigia/config` (`main.py`)
- `GET/POST /vigia/fly-credenciais`, `POST /vigia/testar-login-fly` (`main.py`)
- `POST /vigia/emails-novos`, `GET/POST /vigia/status`, `GET /vigia/linha-tempo/{pasta_nome}`, `POST /vigia/executar-lote` (`main.py`)
- `sessao_fly_docker(headless=True)`, `pasta_apta_docusign(pasta, cfg)`, `garantir_rfi(api, proc_id, pasta, site_id)`, `ESPECIALISTAS_RFI` (`main.py`)

## Invariants
- Triage (`/vigia/triagem`) enforces idempotency by `internet_message_id`, rejects reply/forward prefixes (`_RE_RESPOSTA`), restricts to `ESPECIALISTAS_RFI` senders, enforces `horas_retroativas` window, and discards `CLARO`/`DESCONHECIDA`.
- All Playwright FLY sessions are serialized via `FLY_LOCK` and routed through `FLY_PROXY` (default `http://vpn-vivo:8888`); DocuSign subprocesses are serialized via `_DOCUSIGN_LOCK`.

## Side Effects
- Runs continuous 25s background loop (`MonitorFilasVigia`) for Vivo template resumption, queue state logging, NDD retries, DocuSign auto-dispatch, and periodic Elaborar Kit checks (every 15 min); spawns background threads and subprocesses.

## Verification
- Run: `pytest`
