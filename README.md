# BabaAI Marketplace

Plugin do Claude Code com o AISDLC da Squad BabaAI.

Fluxo ATDD com dois Hard Breaks humanos e segurança em todas as fases.

![Desenho do fluxo da BabaAI em 11 passos](plugins/babaai/docs/fluxo-babaai.png)

O mesmo fluxo, em uma linha:

```
Confluence -> spec-architect -> [HB1] -> quality-gate (Red) -> feature-builder (Green)
           -> gate verify -> security-reviewer* -> [HB2] -> PR -> pipeline DevSecOps -> merge humano
```
\* Só quando a spec marca a revisão como obrigatória.

## Instalar

Pré-requisitos: Claude Code, Git e acesso de leitura a este repositório, com a credencial já salva na máquina. Python 3.9+ no PATH, respondendo a `python --version`.

> **Sem Python, o Claude Code bloqueia edições e comandos em qualquer projeto com o plugin ativo**, porque a trava falha fechada. Vale também para quem só usa a skill de Produto.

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
| `/babaai:pipeline-pilot feature-0001` | Conduz a demanda da spec à entrega, com dois Hard Breaks |

O guia para o time está em [`plugins/babaai/docs/guia-squad-babaai.html`](plugins/babaai/docs/guia-squad-babaai.html).

## Preparar um repositório

O `/babaai:pipeline-pilot` precisa destes passos, feitos uma vez por repositório de código. A skill de Produto não precisa.

1. Copie `stack.json`, `stack-profile.md` e `settings.json` de `plugins/babaai/templates/` para a pasta `.claude/` do repositório. Se já houver `settings.json`, una os dois.
2. Requisitos no Windows:
   - Git for Windows (inclui o Git Bash).
   - Python 3.9+ no PATH. `python --version` precisa responder com a versão. Se abrir a Microsoft Store, desative o alias em Configurações > Aliases de execução do aplicativo.
   - JDK 25 e Maven.
   - Em Mac ou Linux, se só existir `python3`, crie um alias ou ambiente virtual em que `python` responda. O hook chama `python`, e sem ele as edições são bloqueadas.
3. Inclua `.claude/settings.local.json` no `.gitignore`.
4. Declare o `maven-failsafe-plugin` no `pom.xml` e commite tudo.
5. Abra o Claude Code na raiz e aceite a confiança na pasta. Sem isso, o hook não roda.
6. Inicie com `/babaai:pipeline-pilot feature-0001`.

Se o repositório já tinha a cópia antiga da squad em `.claude/`, remova os agentes, as skills, o `scripts/gate.py`, a `CONSTITUTION.md` e o hook do `settings.json`. As duas versões não devem ficar ativas juntas.

## Teste as travas antes do piloto
Peça para o `babaai:feature-builder` alterar um arquivo em `src/test/java/.../acceptance/`. Ele deve ser bloqueado. Se não for, pare: o hook não está ativo.

## Atualizar

No terminal:

```text
claude plugin marketplace update babaai-marketplace
claude plugin update babaai@babaai-marketplace
```

### Da 0.2.0 para a 0.3.x

1. Em cada repositório preparado, acrescente ao `.claude/stack.json` as chaves `test_globs` e `skip_markers`, como no modelo. Em Angular com Playwright: `"test_globs": ["acceptance/**", "src/**/*.spec.ts"]` e `"skip_markers": [".skip(", ".fixme(", "xit(", "xdescribe("]`. Sem `test_globs`, só os testes de aceite antigos ficam protegidos, e o `gate.py` avisa.
2. Demanda em andamento precisa de uma nova aprovação da spec: rode o `/babaai:pipeline-pilot` e responda só `Aprovado` quando ele pedir.

### Para a 0.4.0

Nada muda no `stack.json`. Demanda em andamento com revisão obrigatória precisa passar pelo `security-reviewer` antes do Hard Break 2, porque a revisão antiga não tem registro.

## Evoluir o plugin

| O quê | Onde |
| :--- | :--- |
| Etapas do fluxo | `plugins/babaai/skills/<nome>/SKILL.md` |
| Papéis da squad | `plugins/babaai/agents/<nome>.md` |
| Scripts Python | `plugins/babaai/scripts/` |
| Regras inegociáveis | `plugins/babaai/references/CONSTITUTION.md` |
| Travas (hook) | `plugins/babaai/hooks/hooks.json` |
| Modelos que cada repositório copia | `plugins/babaai/templates/` |
| Guia para o time | `plugins/babaai/docs/guia-squad-babaai.html` |

Só `stack.json` e `stack-profile.md` dependem da stack.

A cada mudança:

1. Aumente o `version` em `plugins/babaai/.claude-plugin/plugin.json`. Sem isso, ninguém recebe a atualização.
2. Valide com `claude plugin validate .` e `claude plugin validate ./plugins/babaai`.
3. Rode os testes das travas: `python -m unittest discover -s tests`.
4. Teste com `claude --plugin-dir ./plugins/babaai`.
5. Abra um PR.

Mudança na BabaAI entra primeiro neste repositório, por PR. Só depois do merge ela vai para os projetos que usam cópia em `.claude/`.

**Mantenha a BabaAI genérica.** Ela é a fábrica: serve a qualquer projeto. Nome, termo e regra de negócio ficam no repositório do projeto. Se uma lição só faz sentido em um projeto, o lugar dela é o `stack-profile.md` ou o `project-context.md` de lá.

### Mudou a skill de Produto?

1. Altere `plugins/babaai/skills/babaai-prd-to-feature/SKILL.md` por PR.
2. Rode `python plugins/babaai/scripts/atualizar-guia.py` no mesmo PR, para o guia mostrar a versão nova.
3. Depois do merge, atualize a cópia que Produto usa no Claude.

## Pipeline corporativa
As travas locais evitam erro e desvio. A garantia é a pipeline de DevSecOps, porque roda fora do alcance dos agentes.

1. Depois do Hard Break 2 e do fechamento, a pessoa faz o push e abre o PR.
2. Roda a pipeline com o repositório, a branch `feat/{id}` e o commit informado.
3. O merge exige nota mínima, nenhum achado bloqueante e revisão humana.

O score é uma média ponderada: olhe os critérios, não só a nota.

### A confirmar com DevSecOps
- [ ] Quais critérios formam os 39,1% do peso não identificados?
- [x] Há SCA, com CVE de dependências.
- [ ] Há busca de segredos?
- [ ] Algum critério reprova sozinho? Qual é a nota mínima?
- [ ] "Passed" significa aprovado ou só executado?
- [ ] A nota de Unit considera o código todo ou só o novo?
- [ ] A pipeline roda em branch de feature, antes do merge?

### No repositório
- `main` protegida, com PR obrigatório e revisão humana.
- `CODEOWNERS` em `.claude/` e em `pom.xml`.

## Limites conhecidos
- O hook limita os agentes da squad. A sessão principal segue as permissões normais do Claude Code.
- A aprovação do Hard Break 1 vem do texto enviado no chat. A trava impede engano e pressa do agente, não alguém decidido a burlar pelo shell da sessão principal. A garantia final continua sendo a `main` protegida.
- Se o hook não rodar na sessão, o agente registra a aprovação com `gate approve`, e o `verify` avisa. Isso evita que o fluxo trave, mas nesse caso a garantia é a sua conferência no Hard Break 2.
- O registro da revisão prova que o `security-reviewer` abriu o diff da feature, não que revisou bem. O relatório dele continua sendo lido no Hard Break 2.
- A trava de testes antigos reprova arquivo apagado e marcador de `skip_markers`. Teste que só perdeu linhas é listado no `verify`, e quem decide é a revisão no Hard Break 2.
- Código executado por um teste pode gravar arquivos. O `gate verify` confere os testes de aceite e os arquivos protegidos, e a pipeline corporativa verifica por fora.
- CVE, SAST e segredos são verificados na pipeline corporativa, não na máquina do dev. Um achado aparece mais tarde, mas sempre antes do merge.

## Evolução prevista
Quando o time estiver confortável com o fluxo, a verificação de CVEs pode ser antecipada para a máquina do dev. O `gate verify` já executa o que estiver em `commands.security`, no `stack.json`, e reprova se o comando terminar com erro.

Atenção: não coloque `cx scan sca-realtime` direto nesse campo. Ele termina com sucesso mesmo quando encontra CVE ou não consegue ler o `pom.xml`. É preciso um script que leia o resultado e aplique o corte de CVSS.

## Segurança deste repositório

Não coloque senhas, tokens ou dados de clientes neste repositório.
