# pipeline

## Overview
Core Vigia processing pipeline: email parsing, gatekeeper validation, SQLite persistence, queue/concurrency management, Vivo template resumption, Elaborar Kit gating, NDD retry scheduling, and batch orchestration.

## Interface
- `EmailRFIParser`, `DadosEmailSite`, `StatusEmail` (`email_parser.py`)
- `validar_pasta_site(pasta_site: Path) -> ResultadoGatekeeper`, `extrair_data_e_site_id(nome_pasta)` (`gatekeeper.py`)
- `init_db()`, `obter_email_processado()`, `registrar_email()`, `atualizar_site_esteira()` (`db_vigia.py`)
- `decidir(processo)`, `classificar_posicao_estagio_fly()`, `_padronizar_collo()`, `conferir_pasta(api, pasta)`, `MARCADOR`, `LIBERADO`, `MARCADOR_SEM_RFI` (`espera_elaborar_kit.py`)
- `pastas_com_template(dir_pendencias)`, `marcar_espera()`, `marcar_responsabilidade_cliente()` (`retomada_vivo.py`)
- `executar_lote_worker(...)`, `GanchosWorker` (`lote_worker.py`); `preparar_ndd_tim(...)` (`lote_servidor.py`)
- `template_pelo_conteudo(...)`, `ETAPAS_TIM_PEDENCIAS`, `MOTIVO_*` / `ACAO_*` constants (`regras_vigia.py`)
- `FILA_ROOT`, `DIR_ENTRADA`, `DIR_PENDENCIAS`, `DIR_PRONTO`, `DIR_CONCLUIDOS`, `FLY_LOCK`, `trava_execucao_pasta_fly`, `trava_processamento_email`, `registrar_log`, `TriagemRequest`, `TriagemResponse`, `ExecutarLoteRequest`, `formatar_data_rfi_br`, `resolver_email_caixa`, `agendar_retry_ndd_forge`, `executar_retry_ndd_pasta`, `listar_pastas_retry_ndd_pendentes` (`vigia_worker_core.py`)

## Invariants
- Four-stage filesystem queue under `VIGIA_FILA_ROOT`: `01_Entrada` -> `02_Pendencias` -> `03_Pronto_para_Envio` -> `04_Concluidos`.
- For VIVO, missing energy template (`.xlsx`) is the sole Gatekeeper blocker unless marked `.energia_responsabilidade_cliente.txt`.
- When `DOCUSIGN_SO_EM_ELABORAR_KIT` is active, VIVO DocuSign dispatch is blocked by `MARCADOR` until FLY stage reaches index `>= 8` (`ELABORAR KIT`) or process completion.
- SQLite uses WAL mode at `VIGIA_DB_PATH` (`/data/db/historico_vigia.db`); config/metadata writes use atomic temp-file + `os.replace`.

## Side Effects
- Creates/moves site directories and dot-marker files across queue folders, reads/writes SQLite database, appends to `LOG_BUFFER` and `vigia.log`, and triggers background FLY/DocuSign/NDD workers.

## Verification
- Run: `pytest`
