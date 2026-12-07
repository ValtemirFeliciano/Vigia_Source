# NDD Forge — Extrator Multimodal e Gerador de Planilhas `[NDD]`

O **NDD Forge** nasceu como uma aplicação web independente (**React + TypeScript + Vite + ExcelJS**) criada para automatizar a leitura de projetos de engenharia em PDF (PPIs) usando IA multimodal (**Gemini / Qwen**) e gerar planilhas `[NDD]` padronizadas sem erros de digitação.

Com o crescimento da esteira do **Vigia**, o NDD Forge evoluiu para se tornar também um **componente headless** dentro do projeto maior: o mesmo núcleo TypeScript (`extrairDoPdf -> normalizarDados -> gerarNddPreenchido`) é empacotado em um CLI Node.js (`ndd-forge-cli.mjs`) e consumido pelo backend Python via [`python_client/ndd_forge_cliente.py`](./python_client/ndd_forge_cliente.py).

---

## Como o Componente Funciona

1. **Mesmo Código Web e Headless:** A regra de extração, os transformadores (`src/lib/transformers.ts`) e o preenchimento da planilha (`src/lib/excel.ts`) rodam exatamente com a mesma lógica tanto no navegador quanto no CLI chamado pelo Python.
2. **Modo `schema` com Citação Literal:** Para evitar alucinações, o modo `schema` (`src/lib/mapping.ts`) exige que o modelo de IA cite literalmente o trecho do PDF antes de preencher cada campo estruturado.
3. **Contrato CLI (`src/cli/ndd-forge-cli.ts`):**
   - **Entrada:** `--pdf <arquivo.pdf> --saida <pasta> --tipo bts|collo --modo schema|livre [--data-rfi dd/mm/aaaa]` (chaves via `GEMINI_API_KEY` / `QWEN_API_KEY` no ambiente, nunca por argumento de linha de comando).
   - **Saída:** `stderr` recebe o log legível do pipeline; `stdout` emite **1 linha JSON** com `{ ok, arquivo, avisos, dados, modelo }`.
   - **Códigos de saída:** `0` sucesso | `1` argumentos inválidos | `2` falha de extração (IA) | `3` falha na geração do Excel.
4. **Resiliência no Cliente Python (`python_client/ndd_forge_cliente.py`):** Trata timeouts, códigos transitórios (`503`, `429`, `500`) via propriedade `ia_indisponivel` e devolve `ResultadoNdd` sem lançar exceções não tratadas.

---

## Estrutura desta Pasta

```text
ndd_forge/
├── README.md                              # Este documento
├── package.json                           # Dependências (React, TypeScript, ExcelJS, JSZip, Vite)
├── python_client/
│   └── ndd_forge_cliente.py               # Wrapper Python que invoca o CLI Node.js e lê o JSON
└── src/
    ├── App.tsx                            # Interface web React (configuração, upload, processamento em massa)
    ├── cli/
    │   └── ndd-forge-cli.ts               # Entrypoint headless usado pelo Vigia
    ├── components/                        # Painéis de extração, console de debug e lote
    ├── lib/
    │   ├── gemini.ts / qwen.ts            # Clientes de extração multimodal com fallback
    │   ├── mapping.ts                     # Prompt final e responseSchema
    │   ├── transformers.ts                # Normalização e regras de transformação de campos
    │   └── excel.ts                       # Preenchimento do template ExcelJS
    └── types.ts                           # Contratos TypeScript
```
