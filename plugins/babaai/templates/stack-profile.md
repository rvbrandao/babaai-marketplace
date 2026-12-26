# Perfil da Stack: Java 25 + Spring Boot 4

> Único documento da squad que fala de tecnologia. Os comandos ficam em `stack.json`.
> Para trocar de stack, troque estes dois arquivos. Os agentes não mudam.

## Base
- Java 25 (LTS), Spring Boot 4.2.x (patch mais recente homologado), Maven. Não use 4.0: o suporte aberto termina em 31/12/2026.
- Versões de dependências vêm do BOM do Spring Boot. Não fixe versão que o BOM já gerencia.
- `maven-failsafe-plugin` declarado no `pom.xml`, com os goals `integration-test` e `verify`.

## Estrutura
- Pacotes por funcionalidade, não por camada técnica global.
- Controller sem regra de negócio. DTOs como `record`. Entidade nunca sai na API.
- Erros no formato Problem Details (`ProblemDetail`).

## Testes
| Tipo | Local | Nome | Dono |
| :--- | :--- | :--- | :--- |
| Aceite | `src/test/java/**/acceptance/` | `*IT.java` | `quality-gate` |
| Unitário | `src/test/java/`, fora de `acceptance` | `*Test.java` | `feature-builder` |

- **O ID do cenário abre o nome do método:** `C1_consultaComSucesso()`, `CS2_negaDadoDeOutroCliente()`. O `gate.py` lê esse nome no relatório.
- **Teste de aceite é caixa-preta por HTTP.** Suba a aplicação em porta aleatória e compare status e JSON. Não importe classe de produção que ainda não existe: em Java isso quebra a compilação, e erro de compilação não é um Red válido.
- Banco e mensageria reais com Testcontainers. Não use H2 no lugar do banco de produção.

## Segurança
- Spring Security com negação por padrão: todo endpoint novo declara quem pode acessar.
- Verifique a posse do recurso no serviço, não só o perfil no endpoint.
- Bean Validation em toda entrada, com limite de tamanho.
- SQL só com parâmetros. Nunca concatene entrada do usuário.
- Não registre em log CPF, CNPJ, token, senha nem corpo completo de requisição.
- Actuator: exponha só `health` por padrão.
- Não desserialize tipos escolhidos pela entrada.

## Pipeline corporativa (DevSecOps)
Roda por repositório, branch e commit, e gera um score ponderado. Pesos vistos em uma execução de 24/11/2026, que mostrava 60,9% do peso total. Confirme os demais com DevSecOps.

| Critério | Peso | O que a squad faz |
| :--- | ---: | :--- |
| Static Scan (Checkmarx) | 32,6% | Segue a seção Segurança e os controles da spec |
| Unit (SonarQube) | 26,1% | Testa toda lógica nova, com asserção sobre o resultado |
| ITIL Gearr, ITIL Problem, Handover | 2,2% | Nada: é processo, responsabilidade de pessoas |
| Conftest (EKS) | não exibido | Reporta se a feature exigir mudança de configuração |
| Não identificados | 39,1% | A confirmar |

## Frontend
A definir (Angular ou React). Use um repositório próprio, com `stack.json` e `stack-profile.md` próprios.
