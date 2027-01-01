# BabaAI Marketplace

Plugin do Claude Code com o AISDLC da Squad BabaAI.

Fluxo ATDD com dois Hard Breaks humanos e segurança em todas as fases.

![Desenho do fluxo da BabaAI em 11 passos](plugins/babaai/docs/fluxo-babaai.png)

O mesmo fluxo, em uma linha:

```
Confluence -> spec-architect -> [HB1] -> quality-gate (Red) -> feature-builder (Green)
           -> gate verify -> security-reviewer* -> [HB2] -> gate publish (push e PR) -> pipeline DevSecOps -> merge humano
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
| `/babaai:entregaveis` | Gera a visão dos entregáveis a partir do Git |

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

## PR automático

Depois do Aprovado no Hard Break 2, o `gate.py publish` faz o push da `feat/{id}` e abre o PR com o login do dev. O provedor é escolhido por repositório, em `publish`, no `.claude/stack.json`:

```json
"publish": {"provider": "github", "remote": "origin", "base": "main"}
```

```json
"publish": {"provider": "bitbucket-datacenter", "remote": "origin", "base": "main", "url": "https://bitbucket.suaempresa.com"}
```

| Chave | Padrão | Para que serve |
| :--- | :--- | :--- |
| `provider` | `github` | `github` ou `bitbucket-datacenter`. Se o remoto não for o github.com, é obrigatório informar |
| `remote` | `origin` | Remoto do Git que recebe o push |
| `base` | `main` | Branch de destino do PR |
| `url` | vem do remoto HTTPS | Endereço do Bitbucket. Obrigatório quando o remoto é SSH |

**Acesso do dev, uma vez por máquina.** Nenhuma credencial fica no repositório nem no plugin.

- **GitHub:** `gh` instalado e `gh auth login`.
- **Bitbucket com clone HTTPS:** nada a fazer, em geral. O script usa a credencial que o Git já guarda. Se for token, ele precisa de escrita no repositório.
- **Bitbucket com clone SSH:** crie um token HTTP pessoal e rode `git ls-remote https://bitbucket.suaempresa.com/scm/PROJETO/repo.git` no terminal, com o token no lugar da senha. O Git guarda.

Sem esse acesso, o push é feito e a BabaAI mostra o link e a descrição pronta: ninguém fica travado.

**O `publish` recusa, antes do push:** Hard Break 2 sem registro, código diferente do aprovado ou do que passou no `verify`, spec alterada, mudança sem commit, arquivo sensível em qualquer commit e branch que não seja `feat/{id}` (ou `claude/...`, nas sessões na nuvem). Ele nunca força o push.

## IntelliJ e Bitbucket Server

O dev faz tudo no IntelliJ, conversando com o Claude Code. O navegador só é necessário para a revisão no Bitbucket.

1. Instale o Claude Code na máquina e o plugin **Claude Code [Beta]** no IntelliJ. Ele abre o Claude Code dentro da IDE e mostra as mudanças no comparador do IntelliJ.
2. Instale o plugin `babaai`, como em [Instalar](#instalar).
3. No `.claude/stack.json`, use `bitbucket-datacenter`, como em [PR automático](#pr-automático).

**Use o Claude Code, não o chat da JetBrains.** O Claude Agent do AI Assistant é outro produto. A documentação dele não diz se carrega plugins e hooks, e sem o hook as travas não existem. No GitHub Copilot, o agente Claude aprova todas as ações sozinho. Só adote um deles depois de passar em [Teste as travas](#teste-as-travas-antes-do-piloto).

## Painel de demandas

Com o painel, o dev puxa a demanda e atualiza a etapa sem sair da IDE. Informe o endereço no `.claude/stack.json`:

```json
"panel": {"url": "https://claude.ai/artifact/..."}
```

- `/babaai:pipeline-pilot` sem ID lista as demandas prontas.
- `/babaai:pipeline-pilot feature-0001` puxa a demanda, grava em `.claude/features/` e segue o fluxo.
- A etapa, a dúvida para Produto e o link do PR vão para o painel ao longo do caminho.

Cada dev precisa entrar no Claude Code com a conta do claude.ai (`/login`) e ter acesso de Colaborador ao painel. Com chave de API, Bedrock ou Vertex, o painel não é acessível pela IDE: copie a demanda na tela dele e cole no chat. Sem `panel.url`, nada muda.

Quem puxa aparece no painel com o `user.name` do Git.

## Visão dos entregáveis

Um kanban que ninguém preenche: o script lê o Git e gera uma página HTML, com uma linha por feature. Serve para quem quer acompanhar sem abrir card de poucas horas no Jira.

```text
python plugins/babaai/scripts/board.py CAMINHO/repo-a CAMINHO/repo-b --saida entregaveis.html
```

Dentro do Claude Code, use `/babaai:entregaveis`. Sem caminho, vale o repositório atual.

| Coluna | O que entra | De onde vem |
| :--- | :--- | :--- |
| A fazer | Demandas escritas que ninguém puxou e o que os documentos de backlog dizem que falta | Branch base |
| Spec | Montando a spec, esperando o Hard Break 1 | `state.json` |
| Construção | Red, Green e revisão de segurança | `state.json` |
| Aguardando aprovação | Hard Break 2, falta publicar, PR em revisão | `state.json` e PR aberto |
| Mergeado | Features na branch base nos últimos 30 dias (`--dias` muda) | Branch base |

**O remoto só recebe a feature depois do Hard Break 2.** Antes disso, a etapa está na máquina do dev, e a visão não tem como ver Spec nem Construção. Para o time inteiro aparecer, ligue no `.claude/stack.json`:

```json
"board": {"share": true}
```

Com isso, a cada mudança de etapa o `gate.py` grava um JSON pequeno na branch `babaai/estado`, com o login do dev: ID, título, link da demanda, responsáveis, etapa, bloqueio, tentativas e datas. Código, spec e texto da demanda nunca vão. A branch tem histórico próprio e não deve ser mergeada. Se o push falhar, o fluxo avisa e segue.

**O que falta fazer** vem de documentos do próprio repositório. Informe os caminhos em `board`, no `stack.json`, ou com `--a-fazer CAMINHO`:

```json
"board": {"backlog": ["docs/gaps.md"]}
```

O script lê as tabelas com estes cabeçalhos e ignora o resto do documento:

| Primeira coluna | Outra coluna obrigatória | Vira |
| :--- | :--- | :--- |
| `Gap` | `Peso`, que começa com `Bloqueia` ou `Importante` | Lacuna, agrupada pelo peso |
| `Não existe` | | Funcionalidade que não existe |
| `Decisão` | `Com quem` | Decisão sem resposta |

Um item sai da visão quando alguém o tira do documento. O script não confere se ele já foi resolvido no código.

- `--local` inclui o que só existe nesta máquina.
- O link do PR usa o mesmo acesso do [PR automático](#pr-automático). Sem ele, a visão sai sem o link e avisa.
- Feature abandonada continua na visão até alguém apagar o `{id}.json` dela na branch `babaai/estado`.
- O [Painel de demandas](#painel-de-demandas) continua sendo o lugar de definir e liberar a demanda. Esta visão só lê.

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

### Para a 0.5.0

1. No GitHub, nada muda no `stack.json`. No Bitbucket, acrescente `publish`, como em [PR automático](#pr-automático).
2. Mantenha o bloqueio de `git push` no `settings.json`: ele vale para o agente, não para o `gate.py`. Acrescente o de `git credential`, como no modelo.
3. Demanda em andamento precisa de um novo `verify` e de um novo Hard Break 2 para ser publicada.
4. Quem usa cópia em `.claude/` precisa copiar também o `scripts/publish.py`.

### Para a 0.6.0

Nada é obrigatório. Para usar o painel, acrescente `panel` ao `stack.json`, como em [Painel de demandas](#painel-de-demandas). Quem usa cópia em `.claude/` precisa copiar também o `scripts/panel.py`.

### Para a 0.7.0

Nada é obrigatório. Para o time ver Spec e Construção, acrescente `board` ao `stack.json`, como em [Visão dos entregáveis](#visão-dos-entregáveis). Quem usa cópia em `.claude/` precisa copiar também o `scripts/board.py` e o `templates/entregaveis.html`, em pastas irmãs.

### Para a 0.8.0

Nada muda no `stack.json`. O `gate.py` passa a comparar o texto de cada `R` e `C` da spec com a demanda, antes do Hard Break 1, no Red e no `verify`. Demanda em andamento com texto diferente será recusada: copie o texto original para a spec e peça uma nova aprovação. Quem usa cópia em `.claude/` precisa copiar também o `gate.py`, o `spec-architect.md` e o `pipeline-pilot`.

### Para a 0.8.1

Nada muda no `stack.json`. O `gate.py` passa a ler o relatório de segurança: só segue para o Hard Break 2 e para a publicação com veredito `aprovado` e com o código da última revisão. Demanda em andamento com revisão obrigatória precisa passar de novo pelo `security-reviewer`, porque o relatório antigo não tem esse código. Quem usa cópia em `.claude/` precisa copiar também o `gate.py`, o `security-reviewer.md` e o `pipeline-pilot`.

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
3. Rode os [evals](#evals) antes do merge e diga no PR o resultado.
4. Depois do merge, atualize a cópia que Produto usa no Claude.

### Evals

Os testes de `tests/` conferem os scripts. Os evals conferem as instruções: rodam a skill de Produto ou o `spec-architect` de verdade e avaliam a resposta com regras fixas, sem outro modelo como juiz. Rode sempre que mudar o texto de um dos dois. Cada caso é uma chamada ao Claude Code, com o login e o consumo de quem roda.

```text
python evals/avaliar.py produto
python evals/avaliar.py produto --caso simples --vezes 3
python evals/avaliar.py produto --projeto CAMINHO/do/projeto --demanda feature-0001
python evals/avaliar.py spec --projeto CAMINHO/do/projeto --demanda feature-0001
```

- **Casos fictícios**, em `evals/casos/`: demanda simples, média, ambígua, com lacuna crítica e épico. Cada pasta tem a `entrada.md` e o `esperado.json`.
- **Demandas reais** ficam no repositório do projeto e são lidas de lá, com `--projeto` e `--demanda`. **Nunca as copie para cá:** este repositório é público.
- `produto` com demanda real apaga os critérios de aceite e pede para a skill refazê-los. Confere formato, IDs e número que não estava na entrada.
- `spec` com demanda real volta uma cópia temporária do projeto ao commit em que a feature começou e gera a spec outra vez. Exige o clone completo.
- As respostas ficam em uma pasta temporária, mostrada no fim. O projeto original não muda.
- Modelo varia de uma execução para outra. Antes de concluir que houve regressão, rode a versão antiga e a nova com `--vezes 3`.

**No GitHub Actions**, sem instalar nada na máquina, só com os casos fictícios:

1. Uma vez: rode `claude setup-token` em um terminal com o Claude Code e salve o resultado em Settings > Secrets and variables > Actions, com o nome `CLAUDE_CODE_OAUTH_TOKEN`. O token vale um ano e usa o plano de quem o gerou.
2. Em um PR, acrescente a etiqueta `evals`. Para repetir, tire e ponha de novo. Na `main`, use Actions > Evals > Run workflow.
3. O resultado aparece no resumo da execução, e as respostas ficam no anexo `respostas`.

O log e os anexos deste repositório são públicos. Por isso o workflow não aceita demanda real.

## Pipeline corporativa
As travas locais evitam erro e desvio. A garantia é a pipeline de DevSecOps, porque roda fora do alcance dos agentes.

1. Depois do Hard Break 2 e do fechamento, o `gate.py publish` faz o push e abre o PR.
2. A pessoa roda a pipeline com o repositório, a branch `feat/{id}` e o commit informado.
3. O merge exige nota mínima, nenhum achado bloqueante e revisão de uma pessoa que não abriu o PR.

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
- A aprovação dos Hard Breaks vem do texto enviado no chat. A trava impede engano e pressa do agente, não alguém decidido a burlar pelo shell da sessão principal. A garantia final continua sendo a `main` protegida.
- Se o hook não rodar na sessão, o agente registra a aprovação com `gate approve`, e isso aparece no `verify` e na descrição do PR. Isso evita que o fluxo trave, mas nesse caso a garantia é a sua conferência no Hard Break 2 e a revisão do PR.
- O `publish` usa o login do dev. Por isso o autor do PR é ele, e outra pessoa precisa aprovar.
- A API do Bitbucket não aplica os revisores padrão. O script tenta incluí-los e avisa quando não consegue.
- O registro da revisão prova que o `security-reviewer` abriu o diff da feature, não que revisou bem. O `gate.py` exige veredito `aprovado` no relatório da última revisão, mas quem salva o arquivo é o Pipeline-Pilot. O relatório continua sendo lido no Hard Break 2.
- A trava de testes antigos reprova arquivo apagado e marcador de `skip_markers`. Teste que só perdeu linhas é listado no `verify`, e quem decide é a revisão no Hard Break 2.
- Código executado por um teste pode gravar arquivos. O `gate verify` confere os testes de aceite e os arquivos protegidos, e a pipeline corporativa verifica por fora.
- CVE, SAST e segredos são verificados na pipeline corporativa, não na máquina do dev. Um achado aparece mais tarde, mas sempre antes do merge.

## Evolução prevista
Quando o time estiver confortável com o fluxo, a verificação de CVEs pode ser antecipada para a máquina do dev. O `gate verify` já executa o que estiver em `commands.security`, no `stack.json`, e reprova se o comando terminar com erro.

Atenção: não coloque `cx scan sca-realtime` direto nesse campo. Ele termina com sucesso mesmo quando encontra CVE ou não consegue ler o `pom.xml`. É preciso um script que leia o resultado e aplique o corte de CVSS.

## Segurança deste repositório

Não coloque senhas, tokens ou dados de clientes neste repositório.
