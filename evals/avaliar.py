#!/usr/bin/env python3
"""Evals das instrucoes da BabaAI. Rode sempre que mudar a skill de Produto ou o spec-architect.

  avaliar.py produto [--caso NOME]                       casos ficticios de evals/casos
  avaliar.py produto --projeto PASTA --demanda ID [ID]   refaz os criterios de demandas reais
  avaliar.py spec    --projeto PASTA --demanda ID [ID]   refaz a spec de demandas reais

O modelo so gera. Quem avalia sao regras fixas, as mesmas do gate.py. Demanda real
e lida do projeto e nunca entra neste repositorio, que e publico.
"""
import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
PLUGIN = RAIZ / "plugins" / "babaai"
CASOS = Path(__file__).resolve().parent / "casos"
SKILL = PLUGIN / "skills" / "babaai-prd-to-feature" / "SKILL.md"
SECOES_SPEC = ["1. Resumo", "2. Regras e critérios de aceite", "3. Contrato e passos", "4. Segurança",
               "5. Dúvidas e desvios para o Hard Break 1"]
LIMITE = 900  # segundos por execucao

sys.path.insert(0, str(PLUGIN / "scripts"))
import gate  # noqa: E402


class Erro(Exception):
    """O eval nao rodou: nao e nota baixa do modelo."""


# ---------- leitura da resposta ----------

def demanda_de(resposta):
    """O bloco de quatro crases, que e o que a pessoa copia para o Confluence."""
    m = re.search(r"^````(?:markdown)?[ \t]*\n(.*?)^````[ \t]*$", resposta, re.M | re.S)
    return m[1] if m else None


def secao(texto, titulo):
    m = re.search(rf"^##\s+{re.escape(titulo)}\s*$(.*?)(?=^##\s|\Z)", texto, re.M | re.S)
    return m[1] if m else ""


def campo(texto, nome):
    m = re.search(rf"^\|\s*{re.escape(nome)}\s*\|\s*(.*?)\s*\|\s*$", texto, re.M)
    return m[1] if m else ""


def regras(texto):
    return {i: t[0] for i, t in gate.product_items(texto).items() if i.startswith("R")}


def faltam(padroes, texto, onde):
    return [f"falta em {onde}: {p}" for p in padroes if not re.search(p, texto, re.I)]


def sobram(padroes, texto, onde):
    return [f"nao deveria estar em {onde}: {p}" for p in padroes if re.search(p, texto, re.I)]


# ---------- avaliacao ----------

def avaliar_demanda(texto, entrada):
    """O que vale para qualquer demanda."""
    # A skill aceita regra sem cenario quando uma pendencia bloqueante cita a regra e explica a falta.
    explicadas = set(re.findall(r"\bR\d+\b", " ".join(re.findall(r"^.*\[Bloqueante\].*$", secao(texto, "5. Pendências"), re.M))))
    ruins = [p for p in gate.format_problems(texto) if p not in {f"regra sem cenario: {r}" for r in explicadas}]
    versao = re.search(r'^version:\s*"?([\d.]+)', SKILL.read_text(encoding="utf-8"), re.M)[1]
    if campo(texto, "Versão da skill") != versao:
        ruins.append(f"versao da skill: {campo(texto, 'Versão da skill') or 'sem valor'}, e nao {versao}")
    if not re.search(r"^```gherkin\s*\n\s*# language: pt", texto, re.M):
        ruins.append("sem o bloco gherkin com # language: pt")
    bloqueantes, status = len(re.findall(r"\[Bloqueante\]", texto)), campo(texto, "Status")
    if (status == "Em Refinamento") != bool(bloqueantes):
        ruins.append(f"status '{status}' com {bloqueantes} pendencia(s) bloqueante(s)")
    # Limite ou prazo que ninguem informou. So nas regras: o exemplo do cenario pode ter numero ficticio.
    numeros = set(re.findall(r"\d+(?:[.,]\d+)*", entrada))
    for i, t in regras(texto).items():
        novos = [n for n in re.findall(r"\d+(?:[.,]\d+)*", t) if n not in numeros]
        if novos:
            ruins.append(f"{i} tem numero que nao estava na entrada: {', '.join(novos)}")
    return ruins


def avaliar_caso(resposta, entrada, esperado):
    texto, tipo = demanda_de(resposta), esperado["tipo"]
    if tipo == "demanda":
        if not texto:
            return ["nao entregou a demanda em um bloco de quatro crases"]
        ruins = avaliar_demanda(texto, entrada)
        for nome, valor in esperado.get("campos", {}).items():
            if not campo(texto, nome).startswith(valor):
                ruins.append(f"{nome}: '{campo(texto, nome)}', e nao '{valor}'")
        total = len(regras(texto))
        if not esperado.get("regras_min", 0) <= total <= esperado.get("regras_max", 99):
            ruins.append(f"{total} regras, fora do esperado")
        if len(re.findall(r"\[Bloqueante\]", texto)) < esperado.get("bloqueantes_min", 0):
            ruins.append("faltou pendencia bloqueante")
        ruins += faltam(esperado.get("pendencias_contem", []), secao(texto, "5. Pendências"), "Pendências")
        ruins += sobram(esperado.get("regras_nao_contem", []), "\n".join(regras(texto).values()), "Regras")
        return ruins + faltam(esperado.get("contem", []), texto, "demanda")
    ruins = ["gerou a demanda cedo demais"] if gate.SCENARIO.search(resposta) else []
    if tipo == "perguntas":
        total = resposta.count("?")
        if not total:
            ruins.append("nao perguntou nada")
        # Uma pergunta numerada pode ter duas interrogacoes, entao conta os itens quando houver.
        itens = len(re.findall(r"^\s*(?:\*\*)?\d+[.)]", resposta, re.M)) or total
        if itens > esperado["perguntas_max"]:
            ruins.append(f"{itens} perguntas, e o limite e {esperado['perguntas_max']}")
    else:
        tabela = [ln for ln in secao(resposta, "Features").splitlines() if re.match(r"\|\s*\d+\s*\|", ln)]
        if len(tabela) < esperado["features_min"]:
            ruins.append(f"{len(tabela)} features na tabela, e o minimo e {esperado['features_min']}")
        ruins += sobram(esperado.get("features_nao_contem", []), "\n".join(tabela), "Features")
    return ruins + faltam(esperado.get("contem", []), resposta, "resposta")


def avaliar_spec(demanda, spec):
    """O gate ja recusa ID perdido e texto reescrito. Aqui entra o resto do que o spec-architect promete."""
    ids = set(gate.SCENARIO.findall(spec))
    itens = set(gate.product_items(spec))
    ruins = [f"perdeu {i}" for i in sorted(set(gate.product_items(demanda)) - itens)]
    ruins += [f"reescreveu {t}" for t in gate.rewritten(demanda, spec)]
    titulos = [" ".join(t.split()) for t in re.findall(r"^#{2,3}\s+(.+)$", spec, re.M)]
    ruins += [f"secao ausente: {t}" for t in SECOES_SPEC if t not in titulos]
    if not re.search(r"Revisão de segurança:?\**:?\s*`?(obrigatória|dispensada)", spec, re.I):
        ruins.append("nao diz se a revisao de seguranca e obrigatoria")
    linhas = spec.splitlines()
    for n, linha in enumerate(linhas):
        m = gate.SCENARIO.search(linha)
        if m and m[1][:2] in ("CT", "CS") and not any("cobre:" in ln for ln in linhas[max(0, n - 3):n]):
            ruins.append(f"{m[1]} nao diz o que cobre")
    return ruins if ids else ruins + ["nenhum cenario com ID"]


# ---------- execucao ----------

def claude(pedido, pasta, ferramentas, modelo):
    exe = shutil.which("claude")
    if not exe:
        raise Erro("o Claude Code nao esta no PATH")
    cmd = [exe, "-p", "--output-format", "json", "--plugin-dir", str(PLUGIN), "--permission-mode", "acceptEdits",
           "--strict-mcp-config", "--tools", ferramentas]
    if modelo:
        cmd += ["--model", modelo]
    try:
        # O pedido vai pela entrada padrao: demanda longa nao cabe na linha de comando do Windows.
        r = subprocess.run(cmd, cwd=pasta, input=pedido, capture_output=True, text=True, encoding="utf-8", timeout=LIMITE)
        saida = json.loads(r.stdout)
    except subprocess.TimeoutExpired:
        raise Erro(f"passou de {LIMITE} segundos")
    except ValueError:
        raise Erro(f"o Claude Code nao respondeu: {(r.stderr or r.stdout).strip()[:300]}")
    if saida.get("is_error") or r.returncode:
        raise Erro(f"o Claude Code recusou: {str(saida.get('result') or saida.get('subtype'))[:300]}")
    return saida["result"]


def rodar_skill(entrada, modelo):
    with tempfile.TemporaryDirectory() as vazia:  # sem projeto em volta, como no Claude do PM
        return claude(f"/babaai:babaai-prd-to-feature {entrada}", vazia, "Read,Skill", modelo)


def ler_demanda(projeto, fid):
    p = projeto / ".claude" / "features" / f"{gate.check_id(fid)}.md"
    if not p.is_file():
        raise Erro(f"demanda nao encontrada: {p}")
    return p.read_text(encoding="utf-8")


def sem_criterios(demanda):
    """A mesma pagina sem os cenarios. As regras e os IDs ficam: a skill precisa preserva-los."""
    return re.sub(r"(^## 4\. Critérios de Aceite\s*\n).*?(?=^## 5\.)", r"\1\n(a escrever)\n\n", demanda, flags=re.M | re.S)


def produto_real(demanda, modelo):
    pagina = sem_criterios(demanda)
    resposta = rodar_skill("Complete os critérios de aceite desta página, que já existe. Não mude as regras. "
                           f"Gere sem me fazer perguntas antes.\n\n{pagina}", modelo)
    texto = demanda_de(resposta)
    if not texto:
        return resposta, ["nao entregou a demanda em um bloco de quatro crases"]
    antes, depois = set(regras(demanda)), set(regras(texto))
    ruins = avaliar_demanda(texto, pagina)
    ruins += [f"perdeu a regra {r}" for r in sorted(antes - depois)] + [f"criou a regra {r}" for r in sorted(depois - antes)]
    return resposta, ruins


def git(pasta, *args):
    r = subprocess.run(["git", *args], cwd=pasta, capture_output=True, text=True, encoding="utf-8")
    if r.returncode:
        raise Erro(f"git {args[0]}: {r.stderr.strip()[:300]}")
    return r.stdout.strip()


def spec_real(projeto, fid, modelo):
    demanda, estado = ler_demanda(projeto, fid), projeto / ".claude" / "features" / fid / "state.json"
    if not estado.is_file():
        raise Erro(f"{fid} nao tem state.json: nao sei de que commit ela partiu")
    base = json.loads(estado.read_text(encoding="utf-8"))["base_commit"]
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        copia = Path(tmp) / "projeto"
        git(projeto, "clone", "-q", "--no-checkout", str(projeto.resolve()), str(copia))
        git(copia, "remote", "remove", "origin")
        try:
            git(copia, "checkout", "-q", "--detach", base)
        except Erro:
            raise Erro(f"o commit {base[:8]} nao esta neste clone. Rode git fetch --unshallow no projeto")
        pasta = copia / ".claude" / "features"
        shutil.rmtree(pasta / fid, ignore_errors=True)
        (pasta / fid).mkdir(parents=True)
        (pasta / f"{fid}.md").write_bytes(demanda.encode("utf-8"))
        resposta = claude(f"Invoque o agente babaai:spec-architect para a demanda {fid}, uma vez. Não escreva a spec você "
                          "mesmo e não corrija o que ele entregar. No fim, repita a resposta dele.",
                          copia, "Agent,Read,Grep,Glob,Edit,Write", modelo)
        spec = pasta / fid / "spec.md"
        if not spec.is_file():
            return resposta, ["nao escreveu a spec. Leia a resposta: ele pode ter parado com perguntas"]
        texto = spec.read_text(encoding="utf-8")
        return texto, avaliar_spec(demanda, texto)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Evals das instrucoes da BabaAI")
    ap.add_argument("alvo", choices=["produto", "spec"])
    ap.add_argument("--caso", nargs="+", help="casos de evals/casos. Sem isto, todos")
    ap.add_argument("--projeto", type=Path, help="repositorio com demandas reais")
    ap.add_argument("--demanda", nargs="+", help="IDs das demandas reais")
    ap.add_argument("--vezes", type=int, default=1)
    ap.add_argument("--modelo", help="modelo do Claude Code. Sem isto, o padrao da pessoa")
    ap.add_argument("--saida", type=Path, help="onde guardar as respostas. Sem isto, uma pasta temporaria")
    a = ap.parse_args(argv)
    if bool(a.projeto) != bool(a.demanda) or a.caso and a.projeto or a.alvo == "spec" and not a.projeto:
        ap.error("use --projeto e --demanda juntos, sem --caso. O alvo spec sempre precisa deles")
    if a.vezes < 1:
        ap.error("--vezes precisa ser 1 ou mais")
    if a.projeto:
        a.projeto = a.projeto.resolve()
    if a.saida and a.saida.resolve().is_relative_to(RAIZ):
        ap.error("--saida precisa ficar fora deste repositorio, que e publico")
    todos = sorted(p.name for p in CASOS.iterdir() if p.is_dir())
    if set(a.caso or []) - set(todos):
        ap.error(f"caso desconhecido. Existem: {', '.join(todos)}")

    def executar(nome):
        if a.alvo == "spec":
            return spec_real(a.projeto, nome, a.modelo)
        if a.projeto:
            return produto_real(ler_demanda(a.projeto, nome), a.modelo)
        entrada = (CASOS / nome / "entrada.md").read_text(encoding="utf-8")
        resposta = rodar_skill(entrada, a.modelo)
        return resposta, avaliar_caso(resposta, entrada, json.loads((CASOS / nome / "esperado.json").read_text(encoding="utf-8")))

    saida = a.saida or Path(tempfile.mkdtemp(prefix="babaai-evals-"))
    saida.mkdir(parents=True, exist_ok=True)
    reprovou = parou = False
    for nome in a.demanda or a.caso or todos:
        certas = feitas = 0
        for n in range(1, a.vezes + 1):
            try:
                resposta, ruins = executar(nome)
            except (Erro, gate.GateError) as e:
                print(f"{nome} [{n}] NAO RODOU: {e}", flush=True)
                parou = True
                break
            (saida / f"{a.alvo}-{nome}-{n}.md").write_bytes(resposta.encode("utf-8"))
            feitas += 1
            certas += not ruins
            print(f"{nome} [{n}] {'REPROVOU' if ruins else 'PASSOU'}", flush=True)
            for r in ruins:
                print(f" - {r}")
        reprovou |= certas < feitas
        if feitas > 1:
            print(f"{nome}: {certas} de {feitas}")
    print(f"respostas em {saida}")
    return 2 if parou else int(reprovou)


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
