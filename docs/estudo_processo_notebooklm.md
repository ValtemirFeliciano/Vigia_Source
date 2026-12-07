# Estudo de Caso: Evolução do Processo de Automação de RFI (Vigia & NDD Forge)

> **Material de Fonte para NotebookLM — Sistemas para Internet**  
> **Autor do Projeto:** Valtemir Junior  
> **Contexto:** Automação ponta a ponta de um processo operacional real de infraestrutura de telecomunicações (esteira de **RFI — Ready For Installation**), construído do zero e utilizado diariamente em produção.

---

## 1. Visão Geral do Processo de Negócio

Em projetos de implantação de infraestrutura de telecomunicações (torres e sites compartilhados entre detentoras de infraestrutura e operadoras), a etapa de **RFI (Ready For Installation)** marca o momento em que um site está apto para receber equipamentos. Para concluir essa etapa, a equipe operacional precisa:

1. Receber e triar e-mails de submissão de especialistas e operadoras.
2. Conferir planilhas de cadastro de energia (`.xlsx`) e projetos de engenharia em PDF (**PPI**).
3. Validar e preencher dados no portal da operadora (ex.: classificação de energia definitiva ou provisória, UC, medidor, concessionária, cedente).
4. Gerar planilhas técnicas padronizadas (**`[NDD]`**) a partir dos PDFs de engenharia.
5. Enviar documentos e notificações de conclusão para assinatura eletrônica, respeitando a ordem oficial de etapas do portal.

Originalmente, todo esse fluxo era feito **manualmente** por pessoas abrindo e-mails, baixando anexos, lendo PDFs extensos, digitando campos em portais web e montando pacotes de assinatura.

---

## 2. Linha do Tempo da Evolução ("Qual Mal Corrigiu")

A arquitetura atual não nasceu pronta de uma só vez; ela evoluiu de forma incremental à medida que gargalos reais apareciam na operação diária.

### Fase 1 — Processo Manual (O Problema Original)
* **Como funcionava:** Triagem manual de caixa de entrada, leitura visual de planilhas Excel e PDFs de engenharia (PPIs), preenchimento clique a clique no portal web da operadora e disparo manual de envelopes de assinatura.
* **Quais males existiam:**
  * Retrabalho e lentidão operacional no processamento de dezenas de sites.
  * Erros humanos de digitação ao transcrever coordenadas, endereços, alturas, bases e equipamentos de PDFs técnicos para planilhas `[NDD]`.
  * Envio de solicitações incompletas (sem planilha de energia) que travavam no meio do fluxo.
  * Risco de enviar documentos para assinatura eletrônica antes da etapa correta no portal da operadora.

### Fase 2 — Criação do **NDD Forge** (App Web Independente em React + TypeScript)
* **O que mudou:** Foi desenvolvido um aplicativo web próprio (**React + TypeScript + Vite + ExcelJS**) usando IA multimodal (**Gemini**, com fallback para **Qwen**) para ler PDFs de engenharia (PPI) e preencher automaticamente os templates Excel `[NDD]`.
* **Evolução interna crítica (07/10/2026) — Modo `LIVRE` vs. Modo `SCHEMA`:**
  * **Mal corrigido 1 (JSON malformado):** A IA respondia texto livre com blocos markdown; passou-se a usar `responseMimeType: "application/json"` nativo.
  * **Mal corrigido 2 (Corte silencioso por `MAX_TOKENS`):** Quando o PDF era grande e atingia o limite de 8.192 tokens, a resposta vinha pela metade e causava erro confuso ou perda silenciosa de equipamentos. Passou a detectar `finishReason: "MAX_TOKENS"` e falhar de forma explícita.
  * **Mal corrigido 3 (Alucinação de campos):** Foi criado o modo **`SCHEMA`** (`responseSchema` + `propertyOrdering`), obrigando a IA a **citar literalmente a linha do PDF (`trecho_citado_*`) antes de extrair o valor**.
  * **Ganho mensurado em benchmark controlado (8 PPIs, 32 extrações):**
    * Precisão de cabeçalho (IDs, endereço, coordenadas, altura, base): subiu de **88,5%** (`LIVRE`) para **95,3%** (`SCHEMA`).
    * Precisão em campos de equipamentos: subiu de **92,4%** para **94,6%**.
    * Erros de quantidade de bases: caíram de **11** para **0**.

### Fase 3 — Transformação do NDD Forge em Componente Headless (CLI Node.js)
* **O que mudou:** Em vez de reescrever as regras de extração e transformação em Python, o núcleo TypeScript do NDD Forge (`extrairDoPdf -> normalizarDados -> gerarNddPreenchido`) foi empacotado em um CLI Node.js único (`ndd-forge-cli.mjs`) consumido pelo backend Python via `subprocess` (`ndd_forge_cliente.py`).
* **Mal corrigido:** Eliminou a duplicação de regras entre o app web usado por humanos e o robô de backend (**Single Source of Truth**). O Python envia argumentos e lê exatamente 1 linha JSON no `stdout`, tratando códigos de saída (`0` ok, `1` argumentos, `2` extração IA, `3` Excel) e indisponibilidade passageira (`503/429/500`).

### Fase 4 — Criação do **Vigia** (Esteira em 4 Pastas + Gatekeeper + SQLite WAL)
* **O que mudou:** Construção do orquestrador central em Python (**FastAPI**) operando uma máquina de estados em disco com **4 diretórios físicos** + **SQLite em modo WAL** + arquivos-marcadores ocultos (`.sem_template_energia.txt`, `.elaborar_kit_conferido.txt`, etc.):
  1. `01_Entrada/`
  2. `02_Pendencias/`
  3. `03_Pronto_para_Envio/`
  4. `04_Concluidos/`
* **Males corrigidos:**
  * **Gatekeeper pré-portal:** Impede que um site siga sem a planilha de energia `.xlsx`, movendo-o automaticamente para `02_Pendencias` e retomando quando o anexo chega.
  * **Higienização de planilhas (`excel_parser.py`):** Em casos reais, campos vazios vinham preenchidos com `"-"`, `"N/A"`, `"a definir"` ou com o próprio rótulo do formulário (ex.: `"CONCESSIONÁRIA/COOPERATIVA"`). O parser passou a normalizar placeholders para `None` e rejeitar rótulos (`ROTULOS_TEMPLATE`).
  * **Idempotência e guardrails de triagem:** Rejeição automática de e-mails de resposta (`Re:`, `Fw:`), validação de lista de especialistas autorizados e controle por `internet_message_id` para nunca duplicar o processamento do mesmo e-mail.
  * **Trava de estágio `ELABORAR KIT` (`espera_elaborar_kit.py`):** Mapeamento dos 12 estágios oficiais do portal; o envio para assinatura eletrônica só é liberado quando o site atinge o estágio `>= 8` (`ELABORAR KIT`). Antes disso, o pacote aguarda automaticamente em `03_Pronto_para_Envio`.
  * **Derivação determinística de UF:** Seleção automática da sigla do estado (`id_operadora[:2]` com fallback para `id_detentora[:2]`) para roteamento de modelos de assinatura e geração de nomes de arquivos.

### Fase 5 — Evolução da Interface Web (Painel Alpine.js + Tailwind) e Qualidade E2E
* **O que mudou:** Substituição de logs isolados em terminal por um painel analítico em tempo real (**HTML + Tailwind CSS + Alpine.js + Chart.js**) com filtros estilo Excel, linha do tempo por site e terminal de logs ao vivo.
* **Bugs de frontend diagnosticados e corrigidos:**
  * **Contadores travados em `0` (`animarNumero`):** Duas animações `requestAnimationFrame` competiam após o retorno assíncrono do `fetch`; corrigido com `cancelAnimationFrame` antes de iniciar nova interpolação.
  * **Tabela "sumindo" ao filtrar:** Um `animation-delay` inline de até `1190ms` deixava linhas com `opacity: 0` durante a filtragem; substituído por transição de `0,18s`.
  * **Percepção de perda de dados na ordenação:** A paginação truncava em 12 itens sem controle de expansão e sem retorno à ordem cronológica; adicionado ciclo de ordenação em 3 cliques (▲ → ▼ → original) e botões *Mostrar mais*.
  * **Blindagem automatizada:** Criação de suíte E2E com Playwright (**302 verificações**) garantindo zero erros de console e resiliência com latência de rede simulada.

### Fase 6 — Infraestrutura de Produção e Versão Pública de Demonstração
* **Infraestrutura atual em produção:** Migração dos serviços para VPS dedicada com Docker, proxy VPN isolado para portais restritos, rotação de logs, Cloudflare Tunnel + Cloudflare Access para autenticação corporativa, totalizando **~11.174 linhas de código puro** no sistema principal.
* **Versão de Demonstração (`Vigia_Workflow_Demo`):** Criação de um repositório público sanitizado no GitHub (sem dados corporativos, VPN ou credenciais) onde as integrações externas são substituídas por adaptadores simulados locais em SQLite WAL, permitindo executar as regras puras e a esteira completa em disco via navegador, botão único na API FastAPI ou script CLI + `pytest`.

---

## 3. Como o Processo Funciona Hoje (Fluxo Ponta a Ponta)

```text
[E-mail / Entrada]
   │
   ▼  (1) Triagem & Guardrails: ignora Re:/Fw:, valida remetente, checa idempotência por ID
[01_Entrada]
   │
   ▼  (2) Gatekeeper + Regras Puras (energy_rules / excel_parser)
   ├── Sem .xlsx válido ──────────────────────────► [02_Pendencias] (.sem_template_energia.txt)
   │                                                      │ (Retomada quando anexo chega)
   ▼  Com .xlsx válido (DEFINITIVA ou PROVISORIA)         ▼
[Portal da Operadora] (ou geração de [NDD] via NDD Forge CLI)
   │
   ▼  (3) Trava de Estágio (espera_elaborar_kit: 12 estágios oficiais)
   ├── Estágio < 8 (antes de ELABORAR KIT) ───────► [03_Pronto_para_Envio] (.aguardando_elaborar_kit...)
   │
   ▼  Estágio >= 8 (ELABORAR KIT ou posterior)
[Assinatura Eletrônica] (emissão de envelope + registro de histórico)
   │
   ▼
[04_Concluidos] + Persistência em SQLite WAL + Atualização no Painel Web
```

---

## 4. Lições de Engenharia e Sistemas para Internet Aplicadas no Projeto

1. **Separação entre Regras Puras e I/O (Arquitetura Hexagonal / Ports & Adapters):** Manter a lógica de decisão (`energy_rules.py`, `excel_parser.py`, `document_naming.py`) livre de rede e banco de dados permitiu testar regras críticas de forma determinística e criar uma versão de demonstração sem reescrever a lógica de negócio.
2. **Estado Explícito e Auditável:** Combinar **diretórios em disco + marcadores ocultos** com **SQLite em modo WAL** torna o estado de cada processo visível tanto para humanos (inspecionando pastas) quanto para a API REST e o dashboard.
3. **Idempotência e Serialização de Concorrência:** Em sistemas web e workers assíncronos que interagem com portais externos ou sistema de arquivos, locks explícitos (`DEMO_LOCK`, locks de portal/assinatura) e chaves idempotentes (`internet_message_id`) evitam duplicidade e condições de corrida.
4. **IA Generativa com Contrato Estruturado (`SCHEMA`):** Em processos corporativos, usar LLMs com texto livre gera falhas silenciosas; exigir JSON nativo, `responseSchema` e citação literal prévia da fonte (`trecho_citado_*`) transforma a IA em um extrator auditável.
5. **Reuso Cross-Runtime (TypeScript CLI + Python Backend):** Empacotar o motor do NDD Forge como CLI Node.js evitou manter duas bases de código divergentes para a mesma regra de negócio.
