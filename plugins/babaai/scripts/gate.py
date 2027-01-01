#!/usr/bin/env python3
"""Travas deterministicas da Squad BabaAI.

Os agentes nao decidem se passaram: este script decide. Ele nao conhece Java
nem Angular; tudo que e especifico de stack vem de .claude/stack.json, no projeto.
O script fica no plugin e atua no projeto em que a sessao esta aberta.

  gate.py init   ID               cria state.json
  gate.py check  ID               confere o formato da demanda antes da spec
  gate.py set    ID chave=valor   atualiza o estado
  gate.py run    COMANDO [ID]     roda um comando do stack.json
  gate.py approve ID              registra o Hard Break quando o hook nao atuou
  gate.py review ID               registra a revisao de seguranca feita sem agente separado
  gate.py red    ID               confirma o Red e sela os testes de aceite
  gate.py verify ID               confirma o Green, sem adulteracao
  gate.py diff   ID               mostra o diff da feature
  gate.py publish ID              depois do Hard Break 2: push da branch da feature e PR
  gate.py import ID ARQUIVO       grava a demanda baixada do painel e confere o formato
  gate.py panel  ID ARQUIVO [pull | ask TEXTO | pr LINK]
                                  escreve o que gravar no painel. Sem evento, usa a etapa atual
  gate.py hook                    PreToolUse: limita cada agente ao seu papel
  gate.py prompt                  UserPromptSubmit: registra o "Aprovado" dos Hard Breaks
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path

PLUGIN = "babaai"
SCRIPT = Path(__file__).resolve()


def project_root():
    """Raiz do projeto: a pasta mais proxima, subindo, que tem .claude/stack.json."""
    start = Path(os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()).resolve()
    for p in (start, *start.parents):
        if (p / ".claude" / "stack.json").is_file():
            return p
    return start


ROOT = project_root()
FEATURES = ROOT / ".claude" / "features"
MAX_RETRIES = 3
STATUSES = {
    "running", "spec_blocked", "waiting_hard_break_1", "atdd_blocked",
    "code_blocked", "waiting_hard_break_2", "done",
}
WAITING = {"waiting_hard_break_1", "waiting_hard_break_2"}
PHASES = {"design", "atdd", "build", "done"}
SCENARIO = re.compile(r"(?:Cenário|Esquema do Cenário|Scenario):\s*((?:CT|CS|C)\d+)\b")
ANY_SCENARIO = re.compile(r"^\s*(?:Cenário|Esquema do Cenário|Scenario):.*$", re.M)
TITLES = ["1. Objetivo", "2. Escopo", "3. Regras de Negócio", "4. Critérios de Aceite", "5. Pendências", "6. Material de apoio"]
RULE = re.compile(r"\*\*(R\d+):?\*\*")
RULE_LINE = re.compile(r"^\s*(?:[-*•]\s+)?\*\*(R\d+):?\*\*:?(.*)")
TEST_ID = re.compile(r"^(CT|CS|C)(\d+)(?!\d)", re.I)
# Excecoes que so valem escritas na spec, porque a spec e o que a pessoa aprova no Hard Break 1.
RETIRED_TEST = re.compile(r"^\s*[-*]\s*Teste existente retirado:\s*`([^`\n]+)`", re.M)
ALREADY_MET = re.compile(r"^\s*[-*]\s*Já atendido:\s*((?:CT|CS|C)\d+)\b", re.M)

# So a dispensa escrita na spec aprovada libera a entrega sem revisao. Sem a linha, vale obrigatoria.
REVIEW_WAIVED = re.compile(r"Revisão de segurança:?\**:?\s*`?dispensada", re.I)
REVIEWER = "security-reviewer"
VERDICT = re.compile(r"^\W*Veredito\b(.*)$", re.M | re.I)
REVIEWED_CODE = re.compile(r"^\W*Código revisado\W+([0-9a-f]{12})\b", re.M | re.I)


class GateError(Exception):
    pass


# ---------- utilitarios ----------

def stack():
    if not (ROOT / ".claude" / "stack.json").is_file():
        raise GateError(f"projeto sem .claude/stack.json: {ROOT}. Copie os modelos do plugin (veja Preparar um repositorio, no README)")
    return json.loads((ROOT / ".claude" / "stack.json").read_text(encoding="utf-8"))


def check_id(fid):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", fid):
        raise GateError(f"ID invalido: {fid}")
    return fid


def git(*args, **env):
    r = subprocess.run(["git", "-c", "core.quotepath=off", *args], cwd=ROOT, stdin=subprocess.DEVNULL,
                       capture_output=True, text=True, encoding="utf-8", env={**os.environ, **env})
    if r.returncode:
        why = re.sub(r"//[^/@\s]+@", "//***@", r.stderr.strip())  # o remoto pode trazer usuario e senha
        raise GateError(f"git {args[0]}: {why}")
    return r.stdout


def matches(path, globs):
    """Glob com ** (qualquer profundidade) e * (um nivel)."""
    for g in globs:
        rx = re.escape(g).replace(r"\*\*/", "(?:.*/)?").replace(r"\*\*", ".*").replace(r"\*", "[^/]*")
        if re.fullmatch(rx, path, re.I):  # o Windows ignora maiusculas
            return True
    return False


def changed_since(commit):
    tracked = git("diff", "--name-only", "--no-renames", commit).splitlines()
    new = git("ls-files", "--others", "--exclude-standard").splitlines()
    return sorted(set(tracked + new))


def spec_text(fid):
    return (FEATURES / check_id(fid) / "spec.md").read_text(encoding="utf-8")


def spec_hash(fid):
    # read_text normaliza a quebra de linha: CRLF no Windows nao invalida a aprovacao.
    return hashlib.sha256(spec_text(fid).encode("utf-8")).hexdigest()


def require_approval(fid, st):
    """A spec em disco precisa ser a mesma que a pessoa aprovou."""
    if st.get("spec_approved") != spec_hash(fid):
        why = "a spec mudou depois da aprovacao" if st.get("spec_approved") else "a spec ainda nao foi aprovada"
        raise GateError(f"{why}. Rode: set {fid} status=waiting_hard_break_1 e peca para a pessoa responder "
                        f"Aprovado no chat, ou Aprovado {fid}, sem mais nada na mensagem")


def old_tests(fid, st, cfg):
    """Testes que ja existiam antes da feature: (retirados sem constar na spec, alterados).

    Apagar ou desligar reprova. Alterar linhas e rotina quando o comportamento
    evolui, entao so vira aviso para a pessoa conferir no Hard Break 2.
    """
    base, removed, edited = st["base_commit"], [], []
    globs = cfg.get("test_globs")
    if not globs:
        globs = cfg["acceptance_globs"]
        print("AVISO: stack.json sem test_globs; so os testes de aceite antigos estao protegidos")
    allowed = {p.replace("\\", "/") for p in RETIRED_TEST.findall(spec_text(fid))}
    existing = {f for f in git("ls-tree", "-r", "--name-only", base).splitlines() if matches(f, globs)}
    for row in git("diff", "--numstat", "--no-renames", base).splitlines():
        _, minus, path = row.split("\t", 2)
        if path not in existing:
            continue
        if not (ROOT / path).exists():
            problem = "apagado"
        else:
            added = [ln[1:] for ln in git("diff", "-U0", base, "--", path).splitlines()
                     if ln.startswith("+") and not ln.startswith("+++")]
            problem = "desligado" if any(m in ln for ln in added for m in cfg.get("skip_markers", [])) else None
            if minus != "0":
                edited.append(f"{path} (-{minus})")
        if problem and path not in allowed:
            removed.append(f"teste existente {problem}: {path}")
    return removed, edited


def code_hash(st, cfg):
    """Impressao do codigo de producao alterado pela feature: mostra se ele mudou depois da revisao."""
    tests, h = cfg.get("test_globs", []) + cfg["acceptance_globs"], hashlib.sha256()
    for f in changed_since(st["base_commit"]):
        if matches(f, cfg["builder_globs"]) and not matches(f, tests):
            p = ROOT / f
            body = p.read_bytes().replace(b"\r\n", b"\n") if p.is_file() else b"(apagado)"
            h.update(f.encode("utf-8") + b"\0" + body + b"\0")
    return h.hexdigest()


def delivery_hash():
    """Impressao de tudo que sera entregue, versionado ou nao.

    Fica de fora so o que o fechamento atualiza depois do Hard Break 2: as pastas
    das features e o mapa do projeto. Usa um indice temporario; o da pessoa nao muda.
    """
    with tempfile.TemporaryDirectory() as tmp:
        index = Path(tmp) / "index"
        shutil.copyfile(ROOT / git("rev-parse", "--git-path", "index").strip(), index)
        env = {"GIT_INDEX_FILE": str(index)}
        git("add", "-A", "--", ".", **env)
        git("rm", "-r", "-q", "--cached", "--ignore-unmatch", "--", ".claude/features", ".claude/project-context.md", **env)
        return git("write-tree", **env).strip()


def record_review(fid, by):
    st = load(fid)
    st["security_review"] = {"by": by, "code": code_hash(st, stack())}
    save(fid, st)


def report_problem(text, code):
    """Por que o relatorio nao libera a entrega, ou None. So um "aprovado" claro, deste codigo, libera."""
    verdicts = [re.findall(r"\w+", v.lower()) for v in VERDICT.findall(text)]
    if not verdicts or any(v[:1] not in (["aprovado"], ["reprovado"]) for v in verdicts):
        return "o relatorio nao tem a linha '**Veredito:** `aprovado`' ou '**Veredito:** `reprovado`'"
    if any("reprovado" in v for v in verdicts):
        return (f"a revisao de seguranca reprovou o codigo. Corrija os achados, invoque o {REVIEWER} de novo e troque "
                "o relatorio inteiro pelo da ultima rodada")
    if set(REVIEWED_CODE.findall(text)) != {code[:12]}:
        return (f"o relatorio nao e da ultima revisao: falta a linha '**Código revisado:** `{code[:12]}`'. Se ela foi "
                f"interrompida, invoque o {REVIEWER} de novo. Nao escreva a linha por ele")
    return None


def review_notes(fid, st):
    """Avisos para o Hard Break 2. Recusa a entrega se a revisao obrigatoria nao aconteceu ou reprovou."""
    if REVIEW_WAIVED.search(spec_text(fid)):
        return ["revisao de seguranca dispensada pela spec aprovada"]
    done = st.get("security_review")
    if not done:
        raise GateError(f"falta a revisao de seguranca. Invoque o {REVIEWER}. Se esta sessao nao permite agentes, "
                        f"faca a revisao e rode: review {fid}")
    report = FEATURES / fid / "security.md"
    if not report.is_file():
        raise GateError(f"salve o relatorio da revisao em .claude/features/{fid}/security.md")
    problem = report_problem(report.read_text(encoding="utf-8"), done["code"])
    if problem:
        raise GateError(f"{problem} (.claude/features/{fid}/security.md)")
    notes = [f"revisao de seguranca feita por: {done['by']}"]
    if done["by"] != REVIEWER:
        notes.append("ATENCAO: a revisao nao foi feita por um agente separado de quem escreveu o codigo")
    if done["code"] != code_hash(st, stack()):
        notes.append("ATENCAO: o codigo mudou depois da revisao. Confira o que mudou ou revise de novo")
    return notes


def state_path(fid):
    return FEATURES / check_id(fid) / "state.json"


def load(fid):
    p = state_path(fid)
    if not p.exists():
        raise GateError(f"state.json nao existe. Rode: gate.py init {fid}")
    return json.loads(p.read_text(encoding="utf-8"))


def save(fid, st):
    p = state_path(fid)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes((json.dumps(st, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))


def run_command(name, tests=None):
    cmd = stack()["commands"].get(name)
    if not cmd:
        raise GateError(f"comando '{name}' nao configurado no stack.json")
    if "{tests}" in cmd:
        if not tests:
            raise GateError("nenhum teste de aceite encontrado para esta feature")
        if not all(re.fullmatch(r"[\w.-]+", t, re.A) for t in tests):
            raise GateError("nome de teste com caractere nao permitido")
        cmd = cmd.replace("{tests}", ",".join(tests))
    print(f"$ {cmd}", flush=True)
    return subprocess.run(cmd, shell=True, cwd=ROOT).returncode


def results(since, classes):
    """Le JUnit XML gerado nesta execucao: {ID do cenario: passed|skipped|failed|error}.

    failed e uma assercao que nao bateu; error e uma excecao, como falha de setup.
    """
    rank = {"passed": 0, "skipped": 1, "failed": 2, "error": 3}
    out = {}
    for g in stack()["reports"]:
        for f in ROOT.glob(g):
            if f.stat().st_mtime < since - 1:
                continue
            for case in ET.parse(f).getroot().iter("testcase"):
                cls = case.get("classname", "").split(".")[-1]
                m = TEST_ID.match(case.get("name", ""))
                if not m or cls not in classes:
                    continue
                sid = m.group(1).upper() + m.group(2)
                kinds = {c.tag for c in case}
                res = next((r for tag, r in (("error", "error"), ("failure", "failed"), ("skipped", "skipped"))
                            if tag in kinds), "passed")
                if sid not in out or rank[res] > rank[out[sid]]:
                    out[sid] = res
    return out


def demand_problems(text):
    """Problemas de ID que fariam um cenario de Produto sumir sem aviso."""
    out = [f"cenario sem ID (use 'Cenário: C1 - ...'): {s.strip()}"
           for s in ANY_SCENARIO.findall(text) if not re.search(r":\s*C\d+\b", s)]
    ids = SCENARIO.findall(text)
    out += [f"ID de cenario repetido: {i}" for i in sorted({i for i in ids if ids.count(i) > 1})]
    if not ids:
        out.append("nenhum cenario com ID na demanda")
    return out


def product_items(text):
    """{ID: [textos]} das regras e dos cenarios. Comentario, tag e marcacao nao contam como texto."""
    out, rule, scenario = {}, None, None
    blank = False
    for line in text.splitlines():
        bare = line.strip()
        r, s = RULE_LINE.match(line), SCENARIO.search(line)
        if r or s:
            rule, scenario = (r[1], None) if r else (None, s[1])
            out.setdefault(rule or scenario, []).append([r[2] if r else line[:s.start(1)] + line[s.end(1):]])
        elif re.match(r"```|#{1,6}\s+\d+\.\s", bare):
            rule = scenario = None
        elif rule and re.match(r"[#@]", bare):
            rule = None
        elif scenario:
            if re.match(r"[-•]\s", bare):  # lista de markdown: o cenario acabou, mesmo sem a cerca
                scenario = None
            elif bare and not re.match(r"[#@]", bare):
                out[scenario][-1].append(bare)
        elif rule and bare:
            # Subitem e linha quebrada ainda sao da regra; outro item ou paragrafo, nao.
            if re.match(r"\s", line) or not blank and not re.match(r"[-*•]\s", bare):
                out[rule][-1].append(bare)
            else:
                rule = None
        blank = not bare
    # Sinal e numero contam ("< 5" nao e "> 5"); espaco, negrito e crase, nao.
    return {i: [re.sub(r"[\s*`]+", " ", " ".join(t)).strip() for t in texts] for i, texts in out.items()}


def rewritten(demand, spec):
    """O que a spec diz diferente do que Produto escreveu: a pessoa aprovaria um texto achando que e o outro."""
    wrote, out = product_items(demand), []
    for i, texts in product_items(spec).items():
        # CT e CS sao da Engenharia. Uma segunda versao do mesmo ID tambem e mudanca.
        out += [f"{i}\n   Produto: {wrote[i][0]}\n   spec:    {t}" for t in texts if i in wrote and t not in wrote[i]]
    return out


def expected_ids(fid):
    """IDs do spec.md; falha se a spec perdeu ou reescreveu algo que Produto escreveu."""
    demand = (FEATURES / f"{fid}.md").read_text(encoding="utf-8")
    bad = demand_problems(demand)
    if bad:
        raise GateError("demanda fora do formato: " + "; ".join(bad))
    spec = (FEATURES / fid / "spec.md").read_text(encoding="utf-8")
    ids = set(SCENARIO.findall(spec))
    lost = set(SCENARIO.findall(demand)) - ids
    lost |= {r for r in RULE.findall(demand) if not re.search(rf"\b{r}\b", spec)}
    if lost:
        raise GateError(f"spec.md perdeu itens de Produto: {', '.join(sorted(lost))}")
    changed = rewritten(demand, spec)
    if changed:
        raise GateError("spec.md mudou o texto de Produto. Copie o texto original. Se a regra mudou de fato, Produto "
                        "atualiza a demanda primeiro:\n - " + "\n - ".join(changed))
    if not ids:
        raise GateError("spec.md nao tem cenarios com ID (C, CT ou CS)")
    return ids


def fail(fid, st, blocked, problems):
    st["retry_count"] = st.get("retry_count", 0) + 1
    if st["retry_count"] >= MAX_RETRIES:
        st["status"] = blocked
    save(fid, st)
    print(f"\nREPROVADO (tentativa {st['retry_count']}/{MAX_RETRIES}, status: {st['status']})")
    for p in problems:
        print(f" - {p}")
    return 1


# ---------- comandos ----------

def cmd_init(fid):
    if state_path(fid).exists():
        raise GateError("state.json ja existe; retome a partir dele")
    save(fid, {
        "id": check_id(fid), "phase": "design", "status": "running", "retry_count": 0,
        "base_commit": git("rev-parse", "HEAD").strip(), "spec_approved": None, "approved_by": None, "red_commit": None, "protected_commit": None,
        "acceptance_files": [], "proven_ids": [], "dependencies_approved": False, "machinery_updates": [],
        "security_review": None, "verified": None, "delivery_approved": None, "delivery_by": None,
    })
    print(f"criado {state_path(fid).relative_to(ROOT)}")
    return 0


def restore_markdown(text):
    """Repoe a marcacao perdida ao copiar uma pagina ja renderizada do Confluence.

    So devolve titulos, tabela, negrito dos IDs e bloco gherkin. Se alguma
    palavra mudar, desiste e mantem o original.
    """
    out, gherkin, table = [], False, False
    for line in text.replace("\xa0", " ").splitlines():
        bare = re.sub(r"^#+\s*", "", line).strip()
        # A copia as vezes perde ate o numero do titulo ("Pendencias" no lugar de "5. Pendencias").
        title = next((t for t in TITLES if " ".join(bare.split()).lower().rstrip(":") in (t.lower(), t[3:].lower())), None)
        if title:
            if gherkin:
                while out and not out[-1].strip():
                    out.pop()
                out += ["```", ""]
                gherkin = False
            line = f"## {title}"
        elif line.strip().startswith("```"):
            gherkin = False if gherkin == "original" else "original"
        elif not gherkin and re.match(r"#\s*language:", line.strip()):
            out.append("```gherkin")
            gherkin = True
        elif not gherkin:
            cells = re.fullmatch(r"([^|\t]+?)\s*[|\t]\s*([^|\t]+?)", line.strip())
            if cells and (table or cells[1] == "Campo"):
                line = f"| {cells[1]} | {cells[2]} |"
                if not table:
                    out.append(line)
                    line = "| :--- | :--- |"
                    table = True
            elif line.strip():
                table = False
            line = re.sub(r"^\s*(?:[-*•]\s*)?(R\d+):\s+", r"- **\1:** ", line)
            if re.fullmatch(r"(Inclui|Não inclui):", line.strip()):
                line = f"**{line.strip()}**"
        out.append(line)
    if gherkin is True:
        out.append("```")
    new = "\n".join(out) + "\n"
    words = lambda s: re.findall(r"\w+", re.sub(r"```gherkin|^#*\s*[1-6]\.\s", "", s, flags=re.M))
    return new if words(new) == words(text) else text


def format_problems(text):
    heads = [" ".join(h.split()) for h in re.findall(r"^##[ \t]+(.+)$", text, re.M)]
    problems = [f"secao ausente ou renomeada: {t}" for t in TITLES if t not in heads]
    rules = RULE.findall(text)
    if not rules:
        problems.append("nenhuma regra no formato **R1:**")
    covered = set(re.findall(r"\bR\d+\b", " ".join(re.findall(r"#\s*cobre:(.*)", text))))
    problems += [f"regra sem cenario: {r}" for r in rules if r not in covered]
    return problems + demand_problems(text)


def cmd_check(fid):
    path = FEATURES / f"{check_id(fid)}.md"
    original = path.read_text(encoding="utf-8")
    text = restore_markdown(original)
    if text.split() != original.split():
        path.write_bytes(text.encode("utf-8"))
        print("formatacao restaurada (o texto nao mudou)")
    else:
        text = original
    problems = format_problems(text)
    for p in problems:
        print(f" - {p}")
    print("DEMANDA FORA DO FORMATO" if problems else "DEMANDA NO FORMATO")
    blocking = re.findall(r"^.*\[Bloqueante\].*$", text, re.M)
    refining = re.search(r"Status\W+Em Refinamento", text)
    if blocking or refining:
        print(f"EM REFINAMENTO: {len(blocking)} pendencia(s) bloqueante(s). A spec nao pode comecar.")
        for b in blocking:
            print(f" {b.strip()}")
    return 1 if problems or blocking or refining else 0


def cmd_set(fid, pairs):
    st, notes = load(fid), []
    for pair in pairs:
        k, _, v = pair.partition("=")
        if k == "phase" and v == "build" and st["phase"] == "done":
            # Volta da pipeline: o fechamento aprovado (mapa, Constituicao) vira a nova base dos protegidos.
            if git("status", "--porcelain", "--", ".claude", f":(exclude).claude/features/{fid}").strip():
                raise GateError("commite ou descarte as mudancas em .claude/ antes de retomar")
            st["protected_commit"] = git("rev-parse", "HEAD").strip()
        if k == "status" and v == "waiting_hard_break_1":
            expected_ids(fid)  # a pessoa so le a spec que diz o mesmo que a demanda
        if k == "status" and v == "waiting_hard_break_2":
            notes = review_notes(fid, st)
            st.update(delivery_approved=None, delivery_by=None)  # cada entrega pede uma aprovacao nova
        if k == "status" and v in STATUSES or k == "phase" and v in PHASES:
            st[k] = v
        elif k == "dependencies_approved" and v in ("true", "false"):
            st[k] = v == "true"
        elif k == "retry_count" and v == "0":
            st[k] = 0
        elif k == "machinery_updates" and v:
            st[k].append(v)
        else:
            raise GateError(f"valor nao permitido: {pair}")
    save(fid, st)
    print(json.dumps(st, indent=2, ensure_ascii=False))
    for n in notes:
        print(f" - {n}")
    return 0


def record_approval(fid, by):
    """Registra o Hard Break que esta esperando. Devolve qual foi."""
    st = load(fid)
    if st["status"] == "waiting_hard_break_1":
        st.update(spec_approved=spec_hash(fid), approved_by=by)
        which = 1
    elif st["status"] == "waiting_hard_break_2":
        st.update(delivery_approved=delivery_hash(), delivery_by=by)
        which = 2
    else:
        raise GateError("so ha o que aprovar com status waiting_hard_break_1 ou waiting_hard_break_2")
    save(fid, st)
    return which


def cmd_approve(fid):
    """Saida para a sessao em que o hook nao roda. Fica marcado, para a pessoa conferir."""
    st = load(fid)
    # nao rebaixa o que o hook ja registrou
    if st["status"] == "waiting_hard_break_1" and st.get("spec_approved") == spec_hash(fid):
        which, by = 1, st["approved_by"]
    elif st["status"] == "waiting_hard_break_2" and st.get("delivery_approved") == delivery_hash():
        which, by = 2, st["delivery_by"]
    else:
        which, by = record_approval(fid, "agente"), "agente"
    print(f"Hard Break {which} registrado por: {by}")
    return 0


def cmd_review(fid):
    """Saida para a sessao que nao permite agentes. Nao rebaixa a revisao que o hook registrou."""
    st = load(fid)
    done = st.get("security_review") or {}
    if done.get("by") != REVIEWER or done["code"] != code_hash(st, stack()):
        record_review(fid, "mesma sessao")
    done = load(fid)["security_review"]
    print(f"revisao de seguranca registrada por: {done['by']}\nCódigo revisado: {done['code'][:12]}")
    return 0


def cmd_red(fid):
    st, cfg = load(fid), stack()
    if st["status"] == "atdd_blocked":
        raise GateError("bloqueado: precisa de decisao humana (depois: set ID retry_count=0 status=running)")
    require_approval(fid, st)
    ids = expected_ids(fid)
    changed = changed_since(st["base_commit"])
    files = [f for f in changed if matches(f, cfg["acceptance_globs"]) and (ROOT / f).exists()]
    tests = sorted({Path(f).stem for f in files if matches(f, cfg["acceptance_test_globs"])})
    dirty = git("status", "--porcelain", "--", *files).strip() if files else ""
    if dirty:
        raise GateError("commite os testes de aceite antes de confirmar o Red")
    if not tests:
        return fail(fid, st, "atdd_blocked", ["nenhum teste de aceite novo encontrado"])
    removed, _ = old_tests(fid, st, cfg)
    if removed:
        return fail(fid, st, "atdd_blocked", removed)
    if run_command("compile_tests"):
        return fail(fid, st, "atdd_blocked", ["os testes nao compilam: isso nao e um Red valido"])
    start = time.time()
    run_command("acceptance", tests)
    res = results(start, set(tests))
    problems = [f"{i}: sem teste executado" for i in sorted(ids - set(res))]
    problems += [f"{i}: teste ignorado (skip)" for i, r in sorted(res.items()) if r == "skipped"]
    problems += [f"{i}: erro de execucao, nao falha de assercao. Conserte o setup ou confira o status antes do corpo"
                 for i, r in sorted(res.items()) if r == "error"]
    # Ja provado: falhou em um Red anterior desta feature, antes de um Ajustar.
    proven, met = set(st.get("proven_ids", [])), set(ALREADY_MET.findall(spec_text(fid)))
    passing = {i for i, r in res.items() if r == "passed"}
    # CS pode passar no Red: acesso negado por padrao ja barra um endpoint que ainda nao existe.
    problems += [f"{i}: ja passa sem a implementacao, entao nao prova nada. Conserte o teste ou, se o comportamento "
                 f"ja existe, registre '- Já atendido: {i}' na spec e volte ao Hard Break 1"
                 for i in sorted(passing - proven - met) if not i.startswith("CS")]
    if "failed" not in res.values():
        problems.append("nenhum teste falhou: o comportamento ja existe ou o teste nao prova nada")
    if problems:
        return fail(fid, st, "atdd_blocked", problems)
    st.update(red_commit=git("rev-parse", "HEAD").strip(), protected_commit=None, acceptance_files=files,
              proven_ids=sorted(proven | {i for i, r in res.items() if r == "failed"}),
              phase="build", status="running", retry_count=0)
    save(fid, st)
    print("\nRED CONFIRMADO. Confira se cada falha e por comportamento ausente:")
    for i, r in sorted(res.items()):
        note = "falhou (esperado)" if r == "failed" else "ja passa, provado em Red anterior" if i in proven \
            else "ja passa, previsto na spec" if i in met else "JA PASSA: confirme no Hard Break 2 que falharia sem o controle"
        print(f" - {i}: {note}")
    return 0


def cmd_verify(fid):
    st, cfg = load(fid), stack()
    if not st["red_commit"]:
        raise GateError("o Red ainda nao foi confirmado")
    if st["status"] == "code_blocked":
        raise GateError("bloqueado: precisa de decisao humana (depois: set ID retry_count=0 status=running)")
    require_approval(fid, st)
    st["verified"] = None
    tested = delivery_hash()  # antes do build: e isto que os testes vao exercitar
    ids = expected_ids(fid)
    problems, edited = old_tests(fid, st, cfg)
    own = f".claude/features/{fid}/"
    for f in changed_since(st["red_commit"]):
        if matches(f, cfg["acceptance_globs"]):
            problems.append(f"teste de aceite alterado depois do Red: {f}")
    for f in changed_since(st.get("protected_commit") or st["red_commit"]):
        if matches(f, cfg["protected_globs"]) and not f.startswith(own):  # a spec e conferida por require_approval
            problems.append(f"arquivo protegido alterado: {f}")
    deps = [f for f in changed_since(st["base_commit"]) if matches(f, cfg["manifest_globs"])]
    if deps and not st["dependencies_approved"]:
        problems.append(f"manifesto alterado sem aprovacao no Hard Break 1: {', '.join(deps)}")
    if problems:  # nao executa build de um diff adulterado
        return fail(fid, st, "code_blocked", problems)
    start = time.time()
    if run_command("all"):
        problems.append("build ou testes falharam")
    tests = {Path(f).stem for f in st["acceptance_files"] if matches(f, cfg["acceptance_test_globs"])}
    res = results(start, tests)
    problems += [f"{i}: {res.get(i, 'sem teste executado')}" for i in sorted(ids) if res.get(i) != "passed"]
    if cfg["commands"].get("security"):
        if run_command("security"):
            problems.append("verificacao de seguranca local falhou")
        sec = "executada"
    else:
        sec = "verificada na pipeline corporativa, antes do merge"
    if problems:
        return fail(fid, st, "code_blocked", problems)
    st["verified"] = tested
    save(fid, st)
    print("\nGREEN CONFIRMADO")
    print(f" - cenarios aprovados: {', '.join(sorted(ids))}")
    print(" - testes de aceite intactos desde o Red")
    unproven = sorted(ids - set(st.get("proven_ids", [])))
    if unproven:
        print(f" - passaram sem nunca ter falhado: {', '.join(unproven)}")
    retired = RETIRED_TEST.findall(spec_text(fid))
    if retired:
        print(f" - testes existentes retirados com aprovacao: {', '.join(retired)}")
    if edited:
        print(" - testes que ja existiam e perderam linhas (confira no Hard Break 2):")
        for e in edited:
            print(f"   {e}")
    if st.get("approved_by") != "pessoa":
        print(" - ATENCAO: o Hard Break 1 foi registrado pelo agente, porque o hook nao atuou. Confirme que voce aprovou a spec")
    print(f" - manifestos alterados: {', '.join(deps) or 'nenhum'}")
    print(f" - seguranca: {sec}")
    return 0


def cmd_diff(fid):
    st = load(fid)
    print(f"Código revisado: {code_hash(st, stack())[:12]}\n")  # no inicio: a saida longa pode chegar cortada
    print(git("diff", st["base_commit"], "--", ".", ":(exclude).claude"))
    new = [f for f in git("ls-files", "--others", "--exclude-standard").splitlines() if not f.startswith(".claude/")]
    if new:
        print("Arquivos novos ainda nao versionados (leia cada um):\n" + "\n".join(new))
    return 0


# ---------- publicacao ----------

def cell(text):
    return " ".join(text.split()).replace("|", "\\|")


def scenario_rows(fid, st):
    """Linhas da tabela do PR: cenario, o que cobre e o arquivo que o testa."""
    tests = {f: (ROOT / f).read_text(encoding="utf-8", errors="replace")
             for f in st["acceptance_files"] if (ROOT / f).is_file()}
    rows, covers = [], ""
    for line in spec_text(fid).splitlines():
        cover, scenario = re.match(r"\s*#\s*cobre:(.*)", line), SCENARIO.search(line)
        if cover:
            covers = cover[1]
        elif scenario:
            sid = scenario[1]
            where = [f"`{f}`" for f, body in tests.items() if re.search(rf"\b{sid}(?!\d)", body)]
            rows.append(f"| {cell(line[scenario.start(1):])} | {cell(covers) or '-'} | {', '.join(where) or '-'} |")
            covers = ""
    return rows


def pr_text(fid, st, notes, base):
    """Titulo e descricao do PR, montados com o que esta versionado e registrado. O agente nao escreve aqui."""
    subjects = git("log", "--format=%s", f"{st['base_commit']}..HEAD").splitlines()
    title = next((s for s in subjects if s.startswith(f"feat({fid}):")), f"feat({fid})")
    source = re.search(r"^>\s*Fonte:\s*(.+)$", (FEATURES / f"{fid}.md").read_text(encoding="utf-8"), re.M)
    report = FEATURES / fid / "security.md"
    verdict = re.search(r"Veredito:?\**:?\s*`?(\w+)", report.read_text(encoding="utf-8")) if report.is_file() else None
    manifests = [f for f in changed_since(st["base_commit"]) if matches(f, stack()["manifest_globs"])]
    who = {"pessoa": "aprovado no chat", "agente": "**registrado pelo agente, porque o hook nao atuou. Confirme com quem abriu o PR**"}
    security = notes + ([f"veredito do relatorio: {verdict[1]}"] if verdict else [])
    lines = [
        f"**Demanda:** {source[1].strip() if source else fid}",
        f"**Spec:** `.claude/features/{fid}/spec.md`", "",
        "## Cenários", "Todos passaram na máquina do dev, no código deste PR.", "",
        "| Cenário | Cobre | Teste |", "| :--- | :--- | :--- |", *scenario_rows(fid, st), "",
        "## Segurança", *(f"- {n}" for n in security), "",
        "## Dependências", f"- {', '.join(f'`{m}`' for m in manifests) or 'Nenhum manifesto alterado'}", "",
        "## Aprovações",
        f"- Spec (Hard Break 1): {who.get(st.get('approved_by'), 'sem registro')}",
        f"- Entrega (Hard Break 2): {who.get(st.get('delivery_by'), 'sem registro')}", "",
        "## Antes do merge", "- Pipeline corporativa aprovada neste commit: CVE, SAST e segredos só são verificados lá.",
        f"- Revisão de uma pessoa que não abriu o PR. O merge na `{base}` é sempre humano.",
    ]
    return title, "\n".join(lines)


def cmd_publish(fid):
    """Unica saida de codigo da maquina. Tudo que pode recusar vem antes do push."""
    import publish  # so aqui: a falta dele nao pode derrubar o hook
    st, cfg = load(fid), stack()
    conf = cfg.get("publish", {})
    remote, base = conf.get("remote", "origin"), conf.get("base", "main")
    branch = git("rev-parse", "--abbrev-ref", "HEAD").strip()
    # claude/ e a branch das sessoes na nuvem, que nao deixam criar outra.
    if branch == base or branch != f"feat/{fid}" and not branch.startswith("claude/"):
        raise GateError(f"so publico a branch feat/{fid}; a atual e {branch}")
    if st["phase"] != "done" or st["status"] != "done":
        raise GateError("feche a feature antes de publicar: set ID phase=done status=done")
    if git("status", "--porcelain").strip():
        raise GateError("ha mudanca sem commit. Commite ou descarte antes de publicar")
    require_approval(fid, st)
    now = delivery_hash()
    if not st.get("delivery_approved"):
        raise GateError("o Hard Break 2 nao foi registrado. Volte a ele e peca o Aprovado")
    if st["delivery_approved"] != now:
        raise GateError("o codigo mudou depois do Hard Break 2. Rode o verify e peca a aprovacao de novo")
    if st.get("verified") != now:
        raise GateError("o verify nao passou neste codigo. Rode o verify e repita o Hard Break 2")
    notes = review_notes(fid, st)
    # Todo commit que sairia, nao so o resultado final: um segredo apagado continua no historico.
    sent = git("log", "--format=", "--name-only", "--diff-filter=d", "HEAD", "--not", st["base_commit"], f"--remotes={remote}")
    secret = sorted({f for f in sent.splitlines() if matches(f, cfg["sensitive_globs"])})
    if secret:
        raise GateError(f"ha arquivo sensivel nos commits: {', '.join(secret)}. Uma pessoa precisa decidir")
    try:
        prov = publish.provider(conf, git("remote", "get-url", "--push", remote).strip())
    except publish.ConfigError as e:
        raise GateError(str(e))
    title, body = pr_text(fid, st, notes, base)

    git("push", remote, f"HEAD:refs/heads/{branch}", GIT_TERMINAL_PROMPT="0")  # nunca forca
    print(f"PUSH FEITO: {branch}, commit {git('rev-parse', '--short', 'HEAD').strip()}")
    try:
        url, created, notes = publish.open_pr(prov, branch, base, title, body)
    except publish.Unavailable as e:
        print(f"O PR nao foi aberto sozinho: {e}\nABRA PELO LINK: {prov.link(branch, base)}\n"
              f"\nTITULO: {title}\nDESCRICAO:\n{body}")
        return 0
    print(f"PR ABERTO: {url}" if created else f"O PR ja existia e recebeu os commits novos: {url}")
    for n in notes:
        print(f" - ATENCAO: {n}")
    return 0


# ---------- painel de demandas ----------

def cmd_import(fid, source):
    import panel  # so aqui: a falta dele nao pode derrubar o hook
    path = FEATURES / f"{check_id(fid)}.md"
    try:
        new = panel.text(panel.demand(json.loads(Path(source).read_text(encoding="utf-8")), fid))
    except panel.PanelError as e:
        raise GateError(str(e))
    if path.exists() and path.read_text(encoding="utf-8") != new and git("status", "--porcelain", "--", str(path)).strip():
        raise GateError(f"{path.name} tem mudanca sem commit. Commite ou descarte antes de importar")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(new.encode("utf-8"))
    print(f"demanda gravada em {path.relative_to(ROOT).as_posix()}")
    return cmd_check(fid)


def cmd_panel(fid, source, event=None, arg=""):
    import panel
    if event not in (None, panel.PULL, panel.ASK, panel.PR) or event in (panel.ASK, panel.PR) and not arg.strip():
        raise GateError("use: panel ID ARQUIVO [pull | ask TEXTO | pr LINK]")
    source = Path(source)
    try:
        d = panel.demand(json.loads(source.read_text(encoding="utf-8")), check_id(fid))
        out = panel.patch(d, git("config", "user.name").strip(), event, arg.strip(), None if event else load(fid))
    except panel.PanelError as e:
        raise GateError(str(e))
    if out is None:
        print("PAINEL EM DIA: nada a gravar")
        return 0
    target = source.with_name(f"{fid}.patch.json")
    target.write_bytes(json.dumps(out, ensure_ascii=False).encode("utf-8"))
    print(f"GRAVE NO PAINEL: {target.resolve().as_posix()}")
    return 0


# ---------- hook ----------

def is_gate_call(command, verb):
    """So aceita este script, com o verbo do papel e argumentos simples."""
    m = re.fullmatch(rf'python3? (?:"([^"$`\\\r\n]+)"|([\w./:~-]+)) {verb}(?: [A-Za-z0-9_-]+){{1,2}}', command.strip())
    if not m:
        return False
    path = Path(m[1] or m[2])
    return path.is_absolute() and path.resolve() == SCRIPT


def cmd_hook():
    data = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    # Agente de plugin chega com prefixo (babaai:feature-builder). Sem o prefixo, nao e da squad.
    prefix, _, name = (data.get("agent_type") or "").partition(":")
    role, tool = name if prefix == PLUGIN else None, data["tool_name"]
    if not role and not (ROOT / ".claude" / "stack.json").is_file():
        return 0  # projeto que nao usa a BabaAI
    args, cfg = data.get("tool_input", {}), stack()
    allow = {
        "context-manager": [".claude/project-context.md"],
        "spec-architect": [".claude/features/*/spec.md"],
        "quality-gate": cfg["acceptance_globs"],
        "feature-builder": cfg["builder_globs"],
        "security-reviewer": [],
    }
    runs = {"quality-gate": "run", "feature-builder": "run", "security-reviewer": "diff"}

    if tool in ("Bash", "PowerShell"):
        if role not in allow:
            return 0
        # Sem shell livre: um redirecionamento contornaria a trava de edicao.
        verb = runs.get(role)
        if verb and is_gate_call(args.get("command", ""), verb):
            if role == REVIEWER:
                # Ler o diff e o primeiro passo da revisao. So o hook sabe que quem leu foi o agente separado.
                record_review(args["command"].split()[-1].strip("\"'"), REVIEWER)
            # Substitui a permissao do settings.json: o caminho do plugin muda a cada versao.
            print(json.dumps({"hookSpecificOutput": {
                "hookEventName": "PreToolUse", "permissionDecision": "allow",
                "permissionDecisionReason": "comando do gate.py permitido para este agente"}}))
            return 0
        raise GateError(f'{role} so pode usar: python "{SCRIPT.as_posix()}" {verb} ...' if verb else f"{role} nao usa shell")

    raw = args.get("file_path") or args.get("notebook_path")
    if not raw:
        raise GateError("edicao sem caminho de arquivo")
    p = Path(raw)
    p = (p if p.is_absolute() else Path(data.get("cwd", ROOT)) / p).resolve()
    inside = p.is_relative_to(ROOT)
    rel = p.relative_to(ROOT).as_posix() if inside else str(p)
    if inside and matches(rel, cfg["sensitive_globs"]):
        raise GateError(f"arquivo sensivel: {rel}")
    if inside and matches(rel, [".claude/features/*/state.json"]):
        raise GateError("state.json so muda pelo gate.py")
    if role not in allow:
        return 0
    if not inside or not matches(rel, allow[role]):
        raise GateError(f"{role} nao pode editar {rel}")
    if role == "feature-builder" and matches(rel, cfg["acceptance_globs"] + cfg["protected_globs"]):
        raise GateError(f"feature-builder nao pode editar {rel}: conserte o codigo, nao o teste")
    return 0


def waiting_approval():
    """{ID: raiz do projeto} do que espera um Hard Break. Uma sessao pode ter varios repositorios lado a lado."""
    out = {}
    for root in (ROOT, *(p for p in sorted(ROOT.iterdir()) if p.is_dir())):
        if (root / ".claude" / "stack.json").is_file():
            for f in root.glob(".claude/features/*/state.json"):
                if json.loads(f.read_text(encoding="utf-8")).get("status") in WAITING:
                    out[f.parent.name] = root
    return out


def cmd_prompt():
    """Registra a aprovacao do Hard Break a partir da mensagem da pessoa, sem passar pelo agente."""
    global ROOT, FEATURES
    data = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    words = re.findall(r"[\w-]+", data.get("prompt") or "")
    if not words or words[0].lower() != "aprovado":
        return 0
    waiting = waiting_approval()
    named = [w for w in words[1:] if w.lower() != "e"]
    if not waiting or any(w not in waiting for w in named):
        return 0  # "Aprovado, mas..." nao e aprovacao
    if not named and len(waiting) > 1:
        print(f"gate.py: nada foi aprovado. Ha mais de uma demanda esperando ({', '.join(sorted(waiting))}). "
              "Peca para a pessoa responder Aprovado com o ID, por exemplo: Aprovado " + min(waiting))
        return 0
    for fid in named or waiting:
        ROOT = waiting[fid]
        FEATURES = ROOT / ".claude" / "features"
        print(f"gate.py: Hard Break {record_approval(fid, 'pessoa')} de {fid} aprovado e registrado.")
    return 0


def share_stage(fid):
    """Conta ao time a etapa atual, se o projeto pediu. Nunca trava o fluxo nem envia codigo."""
    try:
        cfg = stack()
        if cfg.get("board", {}).get("share") is not True or not state_path(fid).is_file():
            return
        import board  # so aqui: a falta dele nao pode derrubar o hook
        demand = FEATURES / f"{fid}.md"
        board.share(ROOT, cfg.get("publish", {}).get("remote", "origin"), fid, load(fid),
                    demand.read_text(encoding="utf-8") if demand.is_file() else "")
    except Exception as e:
        print(f"AVISO: a etapa nao foi compartilhada na visao dos entregaveis: {e}")


def main(argv):
    for s in (sys.stdout, sys.stderr):  # console do Windows nao e UTF-8 por padrao
        s.reconfigure(encoding="utf-8", errors="replace")
    if not argv:
        print(__doc__)
        return 1
    cmd, rest = argv[0], argv[1:]
    if cmd == "hook":
        try:
            return cmd_hook()
        except Exception as e:  # na duvida, bloqueia
            print(f"Bloqueado: {e}", file=sys.stderr)
            return 2
    if cmd == "prompt":
        try:
            return cmd_prompt()
        except Exception as e:  # nao impede a conversa: sem o registro, o red nao roda
            print(f"gate.py: aprovacao nao registrada: {e}")
            return 0
    try:
        stack()  # falha cedo se o projeto nao foi preparado
        if cmd == "run" and rest:
            tests = None
            if len(rest) > 1:
                cfg = stack()
                tests = sorted({Path(f).stem for f in changed_since(load(rest[1])["base_commit"])
                                if matches(f, cfg["acceptance_test_globs"])})
            return run_command(rest[0], tests)
        if cmd == "set" and len(rest) > 1:
            code = cmd_set(rest[0], rest[1:])
            share_stage(rest[0])
            return code
        if cmd == "import" and len(rest) == 2:
            return cmd_import(*rest)
        if cmd == "panel" and 2 <= len(rest) <= 4:
            return cmd_panel(*rest)
        simple = {"init": cmd_init, "check": cmd_check, "approve": cmd_approve, "review": cmd_review, "red": cmd_red, "verify": cmd_verify, "diff": cmd_diff,
                  "publish": cmd_publish}
        if cmd in simple and len(rest) == 1:
            code = simple[cmd](rest[0])
            if cmd in ("init", "red", "verify"):
                share_stage(rest[0])
            return code
        print(__doc__)
        return 1
    except (GateError, OSError, KeyError, TypeError, AttributeError, ValueError, ET.ParseError) as e:
        print(f"ERRO: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
