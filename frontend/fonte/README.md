# frontend/fonte

## Overview
Source templates, offline API mock, and static build generator for the Vigia Winity web dashboard (`modelo.html`, `mock.js`, and `gerar.py`). `gerar.py` injects `mock.js` into `modelo.html` at the `/*__MOCK__*/` placeholder to produce standalone offline builds, and strips `/*__MOCK__*/` to produce the production `backend/static/index.html` served by the FastAPI worker.

## Interface
- `gerar.py` (module-level build script):
  - Reads `modelo.html` and `mock.js` from `Path(__file__).parent`.
  - Writes mock-injected HTML to `frontend/fonte/painel_vigia_v2.html`, `frontend/painel_senjo_v2.html`, and `frontend/dist/painel_vigia_v2.html`.
  - Writes clean production HTML (without mock) to `backend/static/index.html` and, if its parent directory exists, mirrors it to `c:\Users\ValtemirJunior\.gemini\antigravity\scratch\fly_automation\scratch\index.html`.
- `modelo.html`:
  - `animarNumero(el, alvo, sufixo)`: Animates numeric KPI counters via `requestAnimationFrame`, canceling any prior `_raf` on `el` and tracking `el.dataset.v` / `el.dataset.vazio` so delayed API responses do not get overwritten by stale animations.
  - `painel()`: Alpine.js `x-data` component controller (`x-init="iniciar()"`) managing tabs (`visao`, `lote`, `config`, `fly`, `terminal`), polling intervals, Chart.js doughnut/bar charts, Excel-style column filtering, site drawer (`arquivos`, `linhaTempo`), batch execution, FLY stage queries, and FLY credential management.
  - `MARCADORES` (inside `painel()`): Catalog mapping queue marker filenames (`.sem_*`, `.aguardando_*`, `.elaborar_kit_conferido.txt`, `.docusign_*`, etc.) to `bloqueio`, `pendencia`, `liberacao`, or `info`.
- `mock.js`:
  - `window.fetch(url, opts)`: Intercepts `/vigia/*` and `/health` requests with simulated network latency (`window.__MOCK_ATRASO_MS` or random 60–180 ms), Pydantic-style `422` validation (`exigir`), and mutable in-memory queue/folder state (`pastas`, `historico`, `config`, `mockFlyCreds`, `filaLogs`).
  - `window.__mockStats`: Per-endpoint call counter keyed by HTTP method and normalized path.
  - `window.__mockPayloads`: Array recording `POST` request URLs and JSON bodies (redacting `conteudo_base64` length).

## Invariants
- `modelo.html` must retain the exact `/*__MOCK__*/` placeholder inside its `<script>` block so `gerar.py` can inject `mock.js` for offline builds or strip it for production.
- `dispararDocusign()` in `modelo.html` must never `POST` `/vigia/executar-docusign` without a non-empty `pasta_nome` (an empty `pasta_nome` on the backend triggers `TODOS_APTOS`, which `mock.js` explicitly rejects with HTTP `400`).
- `salvarConfig()` in `modelo.html` must strip read-only fields (`ids_processados`, `data_corte_iso`) and normalize `perfil` (`vivo_tim_ndd`, `vivo_tim`, `vivo`, `tim`) and `docu` (`direto`, `sem_enviar`, `interativo`) before posting to `/vigia/config`.
- `animarNumero()` must cancel any active `el._raf` before starting a new animation frame loop and skip animation loops on initial `0 -> 0` renders.
- `buscarLogs()` must deduplicate log entries using `logsVistos` because `/vigia/logs` returns the full recent buffer when `desde_id` falls out of the server's ring buffer.
- `mock.js` must enforce the same required fields, HTTP status codes (`400`, `404`, `409`, `422`), and marker rules as the FastAPI backend so offline E2E runs catch contract regressions.

## Side Effects
- Running `python frontend/fonte/gerar.py` writes/overwrites HTML files on disk across `frontend/fonte/`, `frontend/`, `frontend/dist/`, `backend/static/index.html`, and (when present) the scratch deploy directory.
- `modelo.html` reads and writes `localStorage` (`vigia_tema`), mutates `document.documentElement.dataset.acento`, registers `setInterval` timers (health 60 s, data 30 s, logs 3 s, seconds counter 1 s), and issues `GET`/`POST` `fetch` calls to `/health`, `/fly/consultar-estagio/{site}`, and `/vigia/*` endpoints.
- `mock.js` overrides `window.fetch` globally and attaches `window.__mockStats` and `window.__mockPayloads` when injected.

## Verification
- Run: `pytest`
