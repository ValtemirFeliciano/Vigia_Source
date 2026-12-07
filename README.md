# 🌐 Vigia Senjo Blueprint

## System Overview
Projeto autônomo e desacoplado do **Vigia Senjo**, responsável pelo monitoramento contínuo da esteira de RFI (Vivo e TIM), execução automatizada de tarefas no portal FLY, integração com o Sytex para PPIs, emissão de envelopes no DocuSign e disponibilização de dashboard analítico em tempo real.

## Subdirectories & System Boundaries
- `backend`: [./backend/README.md](./backend/README.md) - Servidor FastAPI (`backend/app`), modelos/configurações (`backend/bot`), regras puras (`backend/bot/rules`), integrações externas (`backend/bot/integrations`) e pipeline de filas/automação (`backend/bot/pipeline`).
- `deploy`: [./deploy/README.md](./deploy/README.md) - Scripts de deploy remoto via SSH/SFTP e helper Paramiko para publicação do worker, lote e frontend.
- `frontend`: [./frontend/README.md](./frontend/README.md) - Código-fonte da interface web (`frontend/fonte`), gerador estático com mock offline e suíte E2E.

## Global Invariants
- A esteira opera em quatro diretórios de fila sob `VIGIA_FILA_ROOT` (`01_Entrada` -> `02_Pendencias` -> `03_Pronto_para_Envio` -> `04_Concluidos`), usando arquivos-marcadores ocultos (`.sem_*`, `.aguardando_*`, `.elaborar_kit_conferido.txt`, `.docusign_*`, `.ndd_forge_retry.json`) e SQLite em modo WAL (`VIGIA_DB_PATH`).
- A triagem automática (`/vigia/triagem`) aceita apenas submissões iniciais de remetentes em `ESPECIALISTAS_RFI` (sem prefixos de resposta `_RE_RESPOSTA`), aplica idempotência por `internet_message_id` e respeita a janela `horas_retroativas`.
- Sessões Playwright do FLY são serializadas via `FLY_LOCK` e roteadas pelo proxy `FLY_PROXY` (`http://vpn-vivo:8888`); subprocessos do DocuSign são serializados via `_DOCUSIGN_LOCK`.
- Para TIM, a UF de seleção de modelo no DocuSign é sempre derivada de `id_winity[:2]`, e o NDD Forge usa fuso `America/Sao_Paulo` para `D6` (emissão) e `D7` (data do e-mail de submissão).

## Global Side Effects
- Mutações em disco em `VIGIA_FILA_ROOT`, `VIGIA_DIR_DB` (`/data/db/historico_vigia.db`, `vigia_config.json`, `fly_credenciais.json`) e `LOG_BUFFER`/`vigia.log`.
- Chamadas de rede externas para Microsoft Graph, portal Vivo FLY (via `vpn-vivo`), DocuSign, Sytex CLI e API Gemini.

## System Verification
- Run: `pytest`

---

## 📁 Estrutura do Repositório

```
Vigia_Senjo/
├── README.md                          # Este documento (visão geral e guia de setup)
├── .env.example                       # Modelo de variáveis de ambiente
├── docker/
│   └── docker-compose.yml             # Orquestração dos containers (worker-fly e vpn-vivo)
├── backend/                           # Aplicação FastAPI e Regras de Negócio
│   ├── app/
│   │   └── main.py                    # Servidor FastAPI com rotas REST e monitor de background
│   ├── bot/                           # Pipeline do Vigia, integrações (FLY, DocuSign, Sytex) e regras
│   ├── static/
│   │   └── index.html                 # Painel oficial de produção (HTML/Tailwind/Alpine.js)
│   └── requirements.txt               # Dependências Python do backend
├── frontend/                          # Código-fonte da Interface Web
│   ├── fonte/
│   │   ├── modelo.html                # Template reativo Alpine.js com 5 temas e filtros Excel
│   │   ├── mock.js                    # Mock completo da API com latência para testes offline
│   │   └── gerar.py                   # Script de compilação dos protótipos
│   ├── dist/
│   │   └── painel_vigia_v2.html       # Protótipo gerado com mock embutido
│   └── testes/
│       └── e2e_painel.py              # Suíte Playwright com 302 verificações automatizadas
├── deploy/                            # Scripts de Deploy Remoto e SSH
│   ├── deploy_novo_visual_senjo.py    # Publica o static/index.html no Senjo via SFTP
│   ├── deploy_worker.py               # Atualiza código do worker e reinicia container
│   ├── deploy_lote_senjo.py           # Deploy completo de componentes de lote
│   └── ssh_client.py                  # Cliente SSH seguro para comandos remotos
├── docs/                              # Documentações Técnicas
│   └── especificacao_tecnica_api.md   # Catálogo completo de endpoints e contratos JSON
├── .agents/skills/                    # Skills especializadas para agentes IA
│   ├── vigia-senjo/                   # Manual e guia arquitetural do projeto
│   ├── docusign-automation/           # Regras de autoplace e modelos DocuSign
│   ├── fly-automation/                # Mapeamento do portal FLY e Camunda
│   ├── email-outlook-automation/      # Triagem de e-mails e anexos
│   ├── modulo2-email-automation/      # Processamento de pareceres com IA
│   └── claude-code-pair/              # Protocolo de orquestração com Claude CLI
└── historico_conversas/               # Histórico e Contexto da Evolução
    ├── resumo_sessao_vigia_senjo.md   # Registro detalhado de decisões e correções de bugs
    ├── transcript.jsonl               # Log compacto das interações com IA
    └── transcript_full.jsonl          # Log integral das interações
```

---

## 🚀 Como Executar Localmente (Desenvolvimento)

### 1. Testando o Painel Frontend Offline (com Mock)
Não é necessário banco de dados nem VPN:
- Basta abrir o arquivo `frontend/dist/painel_vigia_v2.html` diretamente em qualquer navegador moderno.
- Para alterar o layout, edite `frontend/fonte/modelo.html` e execute:
  ```bash
  python frontend/fonte/gerar.py
  ```

### 2. Rodando os Testes E2E Automatizados (Playwright)
```bash
python frontend/testes/e2e_painel.py frontend/dist/painel_vigia_v2.html
```
A suíte executa 302 verificações abrangendo:
- Filtros rápidos por operadora e situação
- Filtros estilo Excel em todas as colunas (pesquisa, desmarcar, ordenação)
- Resiliência assíncrona do contador animado (`animarNumero`)
- Upload de arquivos Base64 e destravamento de marcadores
- Terminal com auto-scroll e cópia de logs

### 3. Rodando o Backend FastAPI
```bash
pip install -r backend/requirements.txt
uvicorn backend.app.main:app --host 0.0.0.0 --port 8005 --reload
```
Acesse `http://localhost:8005/`.

---

## 🚢 Publicação no Servidor Senjo (`127.0.0.1`)

O servidor de produção roda sob Docker Compose no diretório `/home/val/vigia_stack/`:
- **worker-fly**: exposto na porta `:8005`
- **vpn-vivo**: exposto internamente na porta `:8888`

Para atualizar o frontend em produção:
```bash
python deploy/deploy_novo_visual_senjo.py
```
O script cria backup automático (`index.html.bak_...`), envia o novo arquivo via SFTP e valida a resposta HTTP `200 OK`.
