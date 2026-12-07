# Especificação Técnica da API - Vigia Senjo

A API do Vigia Senjo é construída em **FastAPI** (`backend/app/main.py`) e roda no servidor sob a porta `:8005` (mapeada para `:8000` internamente no container `worker-fly`).

---

## 1. Monitoramento e Saúde

### `GET /health`
Verifica a conexão com o portal FLY passando pelo túnel proxy da VPN Vivo (`vpn-vivo:8888`).
- **Resposta 200 (ONLINE)**:
  ```json
  {
    "status": "ONLINE",
    "status_code": 200,
    "latency_ms": 216,
    "portal": "https://fly.vivo.com.br"
  }
  ```
- **Resposta 200 (DEGRADED)**: Quando o portal retorna HTTP diferente de 200 (ex: 503).
- **Resposta (OFFLINE)**: Erro de conexão, túnel VPN indisponível ou timeout (> 8s).

---

## 2. Estado e Controle do Vigia

### `GET /vigia/status`
Retorna se o vigia está ativo ou em pausa.
- **Resposta**: `{"ativo": true, "sucesso": true}`

### `POST /vigia/status`
Liga ou desliga o processamento em segundo plano do vigia.
- **Corpo**: `{"ligar": true}` (ou `false`)

### `GET /vigia/config`
Retorna as configurações ativas do vigia (perfil, modo DocuSign, NDD, caixa, tempos).
- **Resposta**:
  ```json
  {
    "perfil": "vivo_tim_ndd",
    "caixa": "oficial",
    "docu": "direto",
    "ndd": "autonomo",
    "elaborar_kit": true,
    "intervalo_min": 2,
    "horas_retroativas": 36
  }
  ```

### `POST /vigia/config`
Atualiza as configurações persistidas do vigia.

### `POST /vigia/varredura-manual`
Dispara imediatamente uma rodada de varredura manual de filas (aciona n8n e verifica novas submissões).

---

## 3. Dados do Dashboard e Histórico

### `GET /vigia/dashboard-dados`
Retorna as pastas agrupadas por cada etapa das filas (`01_Entrada`, `02_Pendencias`, `03_Pronto_para_Envio`, `04_Concluidos`) com lista de arquivos e tamanhos.

### `GET /vigia/historico-tabela`
Retorna a lista completa de sites no histórico da esteira, normalizados com operadora, IDs Winity e Cliente, situação, etapa e último detalhe.

### `GET /vigia/logs`
Retorna as últimas linhas de log registradas pelo worker.
- **Parâmetros**: `desde_id` (opcional, para streaming/polling incremental), `limit` (default: 150).

---

## 4. Gestão de Pastas e Ações Operacionais

### `GET /vigia/linha-tempo/{pasta_nome}`
Retorna a linha do tempo e marcos do ciclo de vida da pasta do site.

### `GET /vigia/arquivos/{pasta_nome}`
Lista todos os arquivos físicos e marcadores de bloqueio contidos na pasta.

### `POST /vigia/anexar-arquivo`
Permite upload de arquivos `.xlsx` (template) ou `.pdf` (PPI/RFI) via Base64 para a pasta do site.
- Se o arquivo anexado sanar a pendência (ex: template em pasta da fila `02_Pendencias`), move automaticamente a pasta de volta para `01_Entrada` com status `SANADO` e aciona o FLY.

### `POST /vigia/excluir-arquivo`
Exclui um arquivo físico ou marcador (`.txt`) da pasta. Útil para destravar bloqueios manuais após validação do operador.

### `POST /vigia/executar-docusign`
Dispara a execução isolada do DocuSign para uma pasta específica:
- **Corpo**:
  ```json
  {
    "pasta_nome": "30_10_2026_MTRSR003_B_MTW27",
    "operadora": "VIVO",
    "motor": "api",
    "headless": true,
    "modo": "direto"
  }
  ```
- **Proteção**: Rejeita `pasta_nome` vazio para evitar disparos massivos acidentais.

### `POST /vigia/energia-responsabilidade-cliente` (alias: `/vigia/energia-cliente`)
Marca a pasta da operadora Vivo na fila `02_Pendencias` como **Energia de Responsabilidade do Cliente**:
- **Corpo**:
  ```json
  {
    "pasta_nome": "30_10_2026_SP0EN_B_SPW01",
    "operadora": "VIVO",
    "justificativa": "Energia sob responsabilidade do cliente informada pelo operador"
  }
  ```
- **Fluxo Operacional**:
  1. Valida se a pasta existe na fila `02_Pendencias`.
  2. Valida se a operadora é `VIVO` (rejeita TIM com 400).
  3. Valida se a pendência era de template de energia (`.sem_template_energia.txt` ou `.aguardando_template.txt`).
  4. Adiciona o marcador `.energia_responsabilidade_cliente.txt` na pasta.
  5. Remove marcadores de bloqueio de template (`.sem_template_energia.txt`, `.aguardando_template.txt`).
  6. Reavalia pelo Gatekeeper (`TipoEnergia.NENHUM`, com campos UC, medidor e concessionária nulos).
  7. Move a pasta de `02_Pendencias` para `01_Entrada`.
  8. Atualiza o banco de dados e timeline com o evento `ENERGIA_CLIENTE_INFORMADA`.
  9. Dispara o worker do FLY em segundo plano (`_disparar_fly_background`) para processamento imediato.


---

## 5. Módulos Sob Demanda

### `POST /vigia/executar-lote`
Executa o processamento em lote para uma lista de sites sob demanda (`buscar`, `pastas`, `fly`, `docusign`).

### `GET /fly/consultar-estagio/{site_id}`
Consulta em tempo real o estágio atual do processo no Camunda/FLY da Vivo, informando a régua de 14 etapas e ação recomendada.
