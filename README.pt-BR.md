# kaggle-mcp-runner

[English](README.md) | Português (Brasil)

[![Validate](https://github.com/91wallace/kaggle-mcp-runner/actions/workflows/validate.yml/badge.svg)](https://github.com/91wallace/kaggle-mcp-runner/actions/workflows/validate.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

## 1. Problema e objetivo

`kaggle-mcp-runner` é um pacote portável no padrão `SKILL.md` (Agent Skills). Ele atua como uma camada de guardrails, política de execução batch e validação local de pre-flight sobre o servidor oficial do Kaggle para Model Context Protocol (MCP) e o fallback da CLI da Kaggle API. O foco são agentes de código como Claude Code, Codex e Antigravity, sem duplicar tutoriais de MCP, schemas de ferramentas ou passos de instalação dentro do prompt da skill.

## 2. Fluxo de execução

```mermaid
flowchart LR
    A[Agente de Código] --> B[Regras em SKILL.md]
    B --> C[scripts/preflight_job.py]
    C -->|Exit 0| D[MCP Oficial do Kaggle / Fallback CLI]
    C -->|Diferente de 0| A
    D --> E["Resumo compacto: report.md ou metrics.json"]
    E --> A
```

## 3. Decisões de projeto e trade-offs

- **Orçamento de contexto vs. disco:** o agente lê resumos compactos (`report.md` ou `metrics.json`) limitados a cerca de 50 a 100 KB, evitando despejar logs extensos ou tabelas grandes no contexto. Downloads de até 5 a 20 MB vão direto para disco; acima de 20 MB ou com tamanho desconhecido exige confirmação explícita do usuário.
- **Pre-flight determinístico vs. regras apenas em prompt:** instruções apenas em texto falham com facilidade sob pressão. `scripts/preflight_job.py` valida metadados, visibilidade, slugs protegidos, sintaxe de `.py` e `.ipynb` (preservando strings multilinhas e expressões entre parênteses ao sanitizar magics), leitura UTF-8, contrato de resumo e higiene básica de segredos com códigos de saída estruturados antes de qualquer envio remoto.
- **Progresso orientado a eventos vs. polling curto:** quando um relay HTTPS/SSE de saída (como `ntfy` ou um endpoint SSE próprio) está configurado, `scripts/watch_progress.py` roda em background sem abrir porta local nem túnel, grava atualizações compactas em `progress.json` e encerra em `completed` (`0`), `failed` (`2`), `timeout` (`3`) ou alertas de anomalia (`4` via `--exit-on alert`) para acordar o agente reativamente. Sem relay, limitar as consultas MCP a 1 a 2 checagens rápidas por turno e a no máximo 1 a 2 correções direcionadas evita travar a sessão e desperdiçar cota de acelerador.
- **Privacidade por padrão:** `is_private: true` é obrigatório salvo uso explícito de `--allow-public`, reduzindo o risco de expor notebooks ou datasets por acidente.
- **Slugs protegidos por variável de ambiente:** `KAGGLE_PROTECTED_SLUGS` desacopla nomes de sessões interativas pessoais do repositório, mantendo a skill genérica e reutilizável.

## 4. Estado atual e limitações

| Escopo | Validado localmente e no CI | Depende de configuração externa do usuário |
|---|---|---|
| Frontmatter, tamanho (abaixo de 100 linhas) e links internos (7 arquivos Markdown) do `SKILL.md` | Sim (checagem local e GitHub Actions `validate.yml` na `main`) | Caminhos de descoberta específicos de cada harness |
| Regras de `scripts/preflight_job.py` e listener `scripts/watch_progress.py` (`--sse-url`, `--exit-on`, `progress.json`, `examples/progress_emitter.py`) | Sim (suíte `unittest` offline, local e CI) | Lista em `KAGGLE_PROTECTED_SLUGS`, URL do relay SSE e `KAGGLE_PROGRESS_TOKEN` |
| Detecção básica de segredos e ausência de falso positivo em `os.environ["KAGGLE_API_TOKEN"]` | Sim (regex local, offline, local e CI) | Scanners dedicados de segredos nos repositórios do usuário |
| Execução batch remota ao vivo e polling | Não (testes do repo são offline) | Registro do servidor MCP oficial, `KAGGLE_API_TOKEN` e cotas da conta Kaggle |
| Fallback de download de artefatos grandes | Não (apenas política) | CLI `kaggle` instalada e autenticada via `KAGGLE_API_TOKEN` |

Estado do repositório: branch `main` e release `v0.1.0` publicadas em `91wallace/kaggle-mcp-runner` com o workflow `Validate` aprovado no GitHub Actions.

## 5. Instalação e configuração humana

Clone o repositório localmente:

```bash
git clone https://github.com/91wallace/kaggle-mcp-runner.git ~/kaggle-mcp-runner
```

Crie um symlink na pasta de skills do seu harness (os caminhos globais podem variar conforme a versão do harness ou sistema operacional):

```bash
# Codex e diretório padrão multi-harness
mkdir -p ~/.agents/skills
ln -sfn ~/kaggle-mcp-runner ~/.agents/skills/kaggle-mcp-runner

# Claude Code
mkdir -p ~/.claude/skills
ln -sfn ~/kaggle-mcp-runner ~/.claude/skills/kaggle-mcp-runner

# Antigravity (verifique antes se a sua versão já lê ~/.agents/skills para evitar duplicação)
mkdir -p ~/.gemini/config/skills
ln -sfn ~/kaggle-mcp-runner ~/.gemini/config/skills/kaggle-mcp-runner
```

Exporte as credenciais e os slugs protegidos no ambiente do shell (nunca grave tokens literais em arquivos do repositório ou configurações MCP):

```bash
export KAGGLE_API_TOKEN="<seu-token-das-configuracoes-do-kaggle>"
export KAGGLE_PROTECTED_SLUGS="sessao-cpu,sessao-gpu"
```

Registre o servidor MCP oficial do Kaggle no seu cliente seguindo a documentação do harness, referenciando `KAGGLE_API_TOKEN` por variável de ambiente ou usando OAuth.

Exemplo de prompt após a instalação:

```text
Prepare o job em ./jobs/exp-04 para execução batch no Kaggle usando kaggle-mcp-runner:
rode <skill_dir>/scripts/preflight_job.py antes, mantenha privado em CPU com internet habilitada e reporte as métricas de metrics.json.
```

## 6. Contrato de saída compacta

Todo script de job deve gerar um arquivo de resumo compacto (`report.md` ou `metrics.json`) para leitura rápida pelo agente sem estourar o contexto:

- [examples/metrics.example.json](examples/metrics.example.json)
- [examples/report.example.md](examples/report.example.md)
- [examples/progress_emitter.py](examples/progress_emitter.py)

Exemplo rápido do validador local e do listener SSE em background (a partir do `<skill_dir>` instalado):

```bash
python3 <skill_dir>/scripts/preflight_job.py /caminho/para/pasta_do_job
python3 <skill_dir>/scripts/preflight_job.py /caminho/para/pasta_do_job --json
python3 <skill_dir>/scripts/preflight_job.py /caminho/para/pasta_do_job --config-only

# Listener HTTPS/SSE opcional em background (sem abrir porta local nem túnel)
export KAGGLE_PROGRESS_SSE_URL="https://ntfy.sh/<topico-aleatorio-alta-entropia>/sse"
python3 <skill_dir>/scripts/watch_progress.py --run-id exp-04 --state-file progress.json --exit-on alert
```

Nunca inclua `KAGGLE_API_TOKEN`, credenciais ou linhas sensíveis de datasets nos payloads de progresso. Use um tópico aleatório de alta entropia ou um relay SSE próprio autenticado via `KAGGLE_PROGRESS_TOKEN` (variável de ambiente ou Kaggle Secrets).

## 7. Validação local e arquivos do projeto

Execute as checagens locais antes de abrir um pull request:

```bash
python3 -m py_compile scripts/preflight_job.py scripts/watch_progress.py examples/progress_emitter.py tests/test_preflight_job.py tests/test_watch_progress.py
python3 -m unittest discover -s tests -v
python3 scripts/preflight_job.py --help
python3 scripts/watch_progress.py --help
```

- [CONTRIBUTING.md](CONTRIBUTING.md)
- [SECURITY.md](SECURITY.md)
- [CHANGELOG.md](CHANGELOG.md)
- [LICENSE](LICENSE)
