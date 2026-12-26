# BabaAI Marketplace

Plugin do Claude Code com o AISDLC da Squad BabaAI.

## Instalar

Pré-requisitos: Claude Code, Git e acesso de leitura a este repositório, com a credencial já salva na máquina.

Dentro do Claude Code:

```text
/plugin marketplace add https://github.com/rvbrandao/babaai-marketplace.git
/plugin install babaai@babaai-marketplace
/reload-plugins
```

Se aparecer `blocked by enterprise policy`, peça ao administrador do Claude para liberar a URL deste repositório.

## Usar

| Comando | O que faz |
| :--- | :--- |
| `/babaai:babaai-prd-to-feature` | Padroniza uma demanda de Produto para o Confluence, no formato da squad |

## Atualizar

No terminal:

```text
claude plugin marketplace update babaai-marketplace
claude plugin update babaai@babaai-marketplace
```

## Evoluir o plugin

| O quê | Onde |
| :--- | :--- |
| Etapas do fluxo | `plugins/babaai/skills/<nome>/SKILL.md` |
| Papéis da squad | `plugins/babaai/agents/<nome>.md` |
| Scripts Python | `plugins/babaai/scripts/` |

A cada mudança:

1. Aumente o `version` em `plugins/babaai/.claude-plugin/plugin.json`. Sem isso, ninguém recebe a atualização.
2. Valide com `claude plugin validate .` e `claude plugin validate ./plugins/babaai`.
3. Teste com `claude --plugin-dir ./plugins/babaai`.
4. Abra um PR.

Não coloque senhas, tokens ou dados de clientes neste repositório.
