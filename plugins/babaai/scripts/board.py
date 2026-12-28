#!/usr/bin/env python3
"""Visao dos entregaveis, montada so com o que esta no Git. Uma linha por feature; ninguem move card.

  board.py [REPO ...] [--saida ARQUIVO.html] [--local] [--dias 30] [--a-fazer DOC.md ...]

REPO e a pasta de um clone preparado para a BabaAI. Sem REPO, vale a pasta atual.
--local inclui o que ainda so existe nesta maquina. --dias limita os mergeados exibidos.
--a-fazer soma documentos do repositorio aos de "board": {"backlog": [...]}, no stack.json.

Le quatro lugares do remoto: a branch base (mergeado), as branches de feature (publicado),
os documentos de backlog e as demandas sem estado na base (a fazer), e a branch de status (o que ainda esta na maquina de cada dev). A branch de status so
existe se o stack.json tiver "board": {"share": true}: o gate.py grava nela a etapa,
nunca codigo, spec ou texto da demanda.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import panel
import publish

STATUS_BRANCH = "babaai/estado"
FOLDER = ".claude/features"
ID = r"[A-Za-z0-9][A-Za-z0-9_-]*"
TIMEOUT = 30
BLOCKS = {"spec_blocked": "Dúvida para Produto", "atdd_blocked": "Travada nos testes: precisa de decisão",
          "code_blocked": "Travada no código: precisa de decisão"}
STAGES = {**panel.STAGE_NAMES, "seg": "Revisão de segurança", "feita": "Fechada, falta publicar",
          "pr": "PR em revisão", "merge": "Mergeado", "fazer": "A fazer"}
# Titulo de PR no commit de merge: GitHub, Bitbucket e squash.
MERGE = re.compile(r"Merge pull request #(\d+)|Pull request #(\d+): (.+)|(.+) \(#(\d+)\)")
COLUMNS = [("A fazer", ("fazer",)), ("Spec", ("spec", "hb1")), ("Construção", ("red", "green", "seg")),
           ("Aguardando aprovação", ("hb2", "feita", "pr")), ("Mergeado", ("merge",))]


class BoardError(Exception):
    pass


def git(root, *args, stdin=None):
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"}
    try:
        r = subprocess.run(["git", "-c", "core.quotepath=off", *args], cwd=root, input=stdin or "", env=env,
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        raise BoardError(f"git {args[0]} nao respondeu em {TIMEOUT} segundos")
    if r.returncode:
        # o remoto pode trazer usuario e senha
        why = re.sub(r"//[^/@\s]+@", "//***@", r.stderr.strip())
        raise BoardError(f"git {args[0]}: {(why or 'sem detalhe').splitlines()[-1]}")
    return r.stdout


def parse(text):
    try:
        out = json.loads(text)
    except ValueError:
        return None
    return out if isinstance(out, dict) else None


# ---------- o que cada feature mostra ----------

def stage(st):
    """Etapa a partir do state.json. As do painel de demandas valem aqui tambem."""
    if st.get("status") in panel.STAGES:
        return panel.STAGES[st["status"]]
    if st.get("phase") == "done":
        return "feita"
    # Com entrega ja aprovada, build e volta da pipeline: o verify antigo nao vale mais.
    if st.get("phase") == "build" and st.get("verified") and not st.get("delivery_approved"):
        return "seg"
    return panel.PHASE_STAGES.get(st.get("phase"), "spec")


def describe(fid, st, demand):
    """Campos vindos do estado e da demanda. Nada de codigo nem de spec."""
    title = re.search(r"^#\s+(.+)$", demand, re.M)
    source = re.search(r"^>\s*Fonte:\s*(https?://\S+)", demand, re.M)
    owner = re.search(r"^\|\s*Responsável \(Produto\)\s*\|\s*([^|\n]+?)\s*\|", demand, re.M)
    name = re.sub(rf"^{re.escape(fid)}\s*[:-]\s*", "", title[1].strip(), flags=re.I) if title else ""
    return {"id": fid, "titulo": name or fid, "fonte": source[1] if source else None,
            "produto": owner[1] if owner and owner[1].lower() != "a definir" else None,
            "etapa": stage(st), "bloqueio": BLOCKS.get(st.get("status")), "tentativas": st.get("retry_count") or 0}


# ---------- compartilhar a etapa ----------

def share(root, remote, fid, st, demand):
    """Grava a etapa na branch de status do remoto. Devolve False se nada mudou.

    A branch tem historico proprio, sem ligacao com o codigo. O push nunca e forcado:
    se outro dev gravou antes, o remoto recusa e a mudanca e refeita sobre a dele.
    """
    ref, name = f"refs/heads/{STATUS_BRANCH}", f"{fid}.json"
    new = {**describe(fid, st, demand), "dev": git(root, "config", "user.name").strip()}
    for attempt in range(3):
        found = git(root, "ls-remote", remote, ref).split()
        tip, rows, old = found[0] if found else None, [], {}
        if tip:
            git(root, "fetch", "-q", "--no-tags", remote, ref)
            rows = git(root, "ls-tree", tip).splitlines()
            if any(r.endswith(f"\t{name}") for r in rows):
                old = parse(git(root, "show", f"{tip}:{name}")) or {}
        if all(old.get(k) == v for k, v in new.items()):
            return False
        now = int(time.time())
        moved = any(old.get(k) != new[k] for k in ("etapa", "bloqueio"))
        body = {**new, "em": now if moved else old.get("em", now), "inicio": old.get("inicio", now)}
        blob = git(root, "hash-object", "-w", "--stdin", stdin=json.dumps(body, ensure_ascii=False, indent=2) + "\n").strip()
        rows = [r for r in rows if not r.endswith(f"\t{name}")] + [f"100644 blob {blob}\t{name}"]
        tree = git(root, "mktree", stdin="\n".join(rows) + "\n").strip()
        commit = git(root, "commit-tree", tree, *(["-p", tip] if tip else []),
                     "-m", f"{fid}: {STAGES[new['etapa']]} [skip ci]").strip()
        try:
            git(root, "push", "-q", remote, f"{commit}:{ref}")
            return True
        except BoardError:
            if attempt == 2:
                raise


# ---------- o que falta ----------

def plain(cell):
    return re.sub(r"\*\*|`", "", re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", cell)).replace("\\|", "|").strip()


def tables(text):
    """(titulo da secao, cabecalho, linhas) de cada tabela do Markdown."""
    out, section, head, rows = [], "", None, []
    for line in [*text.splitlines(), ""]:
        if line.lstrip().startswith("|"):
            cells = [plain(c) for c in re.split(r"(?<!\\)\|", line.strip().strip("|"))]
            if head is None:
                head = cells
            elif not all(re.fullmatch(r":?-+:?", c) for c in cells):
                rows.append(cells)
            continue
        if head:
            out.append((section, head, [x for x in rows if len(x) == len(head)]))
        head, rows = None, []
        title = re.match(r"#+\s+(.+)", line)
        section = plain(title[1]) if title else section
    return out


def backlog(text):
    """Linhas das tabelas que dizem o que falta. O tipo vem do cabecalho; o texto e o do documento."""
    out = []
    for section, head, rows in tables(text):
        for cells in rows:
            row = dict(zip(head, cells))
            if head[0] == "Gap" and "Peso" in row:
                kind = "bloqueia" if row["Peso"].startswith("Bloqueia") else "importante" if row["Peso"] == "Importante" else "outro"
                # "Bloqueia" e "Importante" ja sao o grupo na pagina: so a ressalva do peso vira texto.
                note = "" if row["Peso"] in ("Bloqueia", "Importante") else row["Peso"].rstrip(".") + ". "
                out.append({"tipo": kind, "nota": note + (cells[1] if head[1] != "Peso" else ""), "area": section})
            elif head[0] == "Não existe":
                out.append({"tipo": "produto", "nota": cells[1] if len(cells) > 1 else "", "area": section})
            elif head[0] == "Decisão" and "Com quem" in row:
                out.append({"tipo": "decisao", "nota": f"Com quem: {row['Com quem']}", "area": section})
            else:
                break
            out[-1]["titulo"] = cells[0]
    return out


# ---------- ler o Git ----------

def show(root, ref, path):
    try:
        return git(root, "show", f"{ref}:{path}")
    except BoardError:
        return ""


def stamp(root, ref, path, *opts):
    """(epoch, autor) dos commits que mexeram no arquivo, do mais novo ao mais antigo."""
    rows = git(root, "log", "--format=%ct%x09%an", *opts, ref, "--", path).splitlines()
    return [(int(t), who) for t, _, who in (r.partition("\t") for r in rows)]


def deliveries(root, ref):
    """Commits diretos da base, do mais novo ao mais antigo: data, PR, titulo e arquivos."""
    out = []
    log = git(root, "log", "--first-parent", "-m", "--name-only", "--format=%x01%ct%x02%s%x02%b%x02", ref)
    for entry in log.split("\x01")[1:]:
        when, subject, body, files = entry.split("\x02")
        m = MERGE.match(subject)
        number = next((g for g in (m[1], m[2], m[5]) if g), None) if m else None
        first = next((ln.strip() for ln in body.splitlines() if ln.strip()), "")
        # O corpo do Bitbucket antigo lista commits ("* commit ..."): nao e titulo.
        title = (m[3] or m[4] or (first if not first.startswith("* ") else "") or subject) if m else subject
        out.append({"em": int(when), "numero": number, "titulo": title, "arquivos": set(files.split("\n"))})
    return out


def delivery_of(fid, merges):
    """A entrega da feature: a que tem o ID no titulo ou, sem ela, a ultima que mexeu no estado."""
    named = re.compile(rf"(?<![\w-]){re.escape(fid)}(?![\w-])", re.I)
    touched = [d for d in merges if any(f.startswith((f"{FOLDER}/{fid}/", f"{FOLDER}/{fid}.md")) for f in d["arquivos"])]
    state = [d for d in touched if f"{FOLDER}/{fid}/state.json" in d["arquivos"]]
    return next((d for d in touched if named.search(d["titulo"])), state[0])


def features_in(root, ref):
    """{id: blob do state.json} de uma referencia. So o blob: abrir cada arquivo de cada branch seria lento."""
    out = {}
    for row in git(root, "ls-tree", "-r", ref, "--", FOLDER + "/").splitlines():
        meta, _, path = row.partition("\t")
        m = re.fullmatch(rf"{re.escape(FOLDER)}/({ID})/state\.json", path)
        if m:
            out[m[1]] = meta.split()[2]
    return out


def from_ref(root, ref, fid, st, **extra):
    path = f"{FOLDER}/{fid}/state.json"
    log = stamp(root, ref, path)
    return {**describe(fid, st, show(root, ref, f"{FOLDER}/{fid}.md")),
            "em": log[0][0], "dev": log[0][1], "inicio": log[-1][0], **extra}


def candidates(root, space, base, local):
    """Todas as versoes de cada feature fora da base, na ordem em que valem no empate."""
    out, seen = {}, set()

    def add(fid, item):
        out.setdefault(fid, []).append(item)

    def scan(prefix, where):
        for ref in git(root, "for-each-ref", "--format=%(refname)", *prefix).splitlines():
            for fid, blob in features_in(root, ref).items():
                if base.get(fid) == blob or (fid, blob) in seen:
                    continue  # herdada da base ou ja vista em outra branch
                seen.add((fid, blob))
                st = parse(git(root, "cat-file", "blob", blob))
                if not st:
                    continue
                item = from_ref(root, ref, fid, st, onde=where)
                if where == "remoto" and item["etapa"] == "feita":
                    item.update(etapa="pr", branch=ref[len(space) + 1:])
                add(fid, item)

    scan([f"{space}/feat/", f"{space}/claude/"], "remoto")
    status = f"{space}/{STATUS_BRANCH}"
    if git(root, "for-each-ref", status):
        for name in git(root, "ls-tree", "--name-only", status).splitlines():
            m, d = re.fullmatch(rf"({ID})\.json", name), parse(show(root, status, name))
            if m and d and d.get("etapa") in STAGES and isinstance(d.get("em"), int):
                keep = ("titulo", "fonte", "produto", "etapa", "bloqueio", "tentativas", "dev", "em", "inicio")
                add(m[1], {"id": m[1], **{k: d.get(k) for k in keep}, "onde": "status"})
    if local:
        scan(["refs/heads/feat/", "refs/heads/claude/"], "local")
        for p in sorted((root / FOLDER).glob("*/state.json")):  # ainda sem commit
            fid, st = p.parent.name, parse(p.read_text(encoding="utf-8"))
            blob = git(root, "hash-object", "--", str(p)).strip()  # com os filtros de fim de linha do Git
            if re.fullmatch(ID, fid) and st and base.get(fid) != blob and (fid, blob) not in seen:
                demand = root / FOLDER / f"{fid}.md"
                who = git(root, "log", "-1", "--format=%an").strip()
                item = {**describe(fid, st, demand.read_text(encoding="utf-8") if demand.is_file() else ""),
                        "em": int(p.stat().st_mtime), "inicio": None, "dev": who, "onde": "local"}
                # Mudou no mesmo segundo do ultimo commit local: o arquivo em disco e o mais novo.
                here = out.setdefault(fid, [])
                here.insert(next((n for n, c in enumerate(here) if c["onde"] == "local"), len(here)), item)
    return out


def read_repo(root, local=False, days=30, docs=()):
    """({nome, avisos, outros}, features) de um clone. Do que ja entrou na base, so os ultimos dias."""
    root = Path(root).resolve()
    if not (root / ".claude" / "stack.json").is_file():
        raise BoardError(f"{root} nao tem .claude/stack.json")
    cfg = parse((root / ".claude" / "stack.json").read_text(encoding="utf-8")) or {}
    conf = cfg.get("publish", {})
    remote, base = conf.get("remote", "origin"), conf.get("base", "main")
    url = git(root, "remote", "get-url", remote).strip()
    name = publish.split_remote(url)[2].split("/")[-1] or root.name
    repo, space = {"nome": name, "avisos": [], "outros": []}, f"refs/babaai/{remote}"
    try:
        # Espaco proprio: nao mexe nas branches remotas que o dev ve no git branch -r.
        git(root, "fetch", "-q", "--prune", "--no-tags", remote, f"+refs/heads/{base}:{space}/{base}",
            *(f"+refs/heads/{p}/*:{space}/{p}/*" for p in ("feat", "claude", "babaai")))
    except BoardError as e:
        repo["avisos"].append(f"Sem acesso ao remoto agora: a visão pode estar desatualizada ({e})")
    main = f"{space}/{base}"
    if not git(root, "for-each-ref", main):
        raise BoardError(f"{name}: nao consegui ler a branch {base}. {' '.join(repo['avisos'])}")
    try:
        prov = publish.provider(conf, url)
    except publish.ConfigError as e:
        prov = None
        repo["avisos"].append(f"Sem links nem consulta de PR: {e}")
    pr_link = lambda n: prov.pr_url(n) if prov and n else None

    on_base, merges, limit = features_in(root, main), deliveries(root, main), time.time() - days * 86400
    others, items, used = candidates(root, space, on_base, local), [], set()
    for fid, blob in on_base.items():
        done = delivery_of(fid, merges)
        used.add(done["numero"])
        if done["em"] < limit and fid not in others:
            continue
        st = parse(git(root, "cat-file", "blob", blob)) or {}
        status = next((c for c in others.get(fid, []) if c["onde"] == "status"), {})
        if stage(st) == "feita":
            others.pop(fid, None)
            item = from_ref(root, main, fid, st, onde="remoto", etapa="merge", bloqueio=None)
            authors = stamp(root, main, f"{FOLDER}/{fid}/state.json", "--no-merges")
            start = status.get("inicio") if isinstance(status.get("inicio"), int) else item["inicio"]
            # Em squash, o primeiro commit e o proprio merge: sem inicio conhecido, nao ha prazo a mostrar.
            item.update(em=done["em"], dev=authors[0][1] if authors else item["dev"], pr=pr_link(done["numero"]),
                        inicio=start if start < done["em"] else None)
            if item["em"] >= limit:
                items.append(item)
        elif fid not in others:
            item = from_ref(root, main, fid, st, onde="remoto")
            items.append({**item, "em": done["em"], "pr": pr_link(done["numero"]),
                          "bloqueio": f"O código já está na {base}, mas o fluxo parou em: {STAGES[item['etapa']]}"})
    items += [max(found, key=lambda c: c["em"]) for found in others.values()]  # no empate, vale o primeiro

    # Entrega sem feature: fundacao, correcao direta, atualizacao de ferramenta.
    ids = re.compile("|".join(rf"(?<![\w-]){re.escape(i)}(?![\w-])" for i in on_base) or r"(?!)", re.I)
    repo["outros"] = [{"titulo": d["titulo"], "em": d["em"], "pr": pr_link(d["numero"])} for d in merges
                      if d["numero"] and d["numero"] not in used and d["em"] >= limit and not ids.search(d["titulo"])]

    known = {i["id"] for i in items} | set(on_base)
    for path in git(root, "ls-tree", "--name-only", main, "--", FOLDER + "/").splitlines():
        m = re.fullmatch(rf"{re.escape(FOLDER)}/({ID})\.md", path)
        if m and m[1] not in known:  # demanda escrita, que ninguem puxou
            when, who = stamp(root, main, path)[0]
            items.append({**describe(m[1], {}, show(root, main, path)), "etapa": "fazer", "tipo": "demanda", "em": when, "dev": None})
    for path in dict.fromkeys([*cfg.get("board", {}).get("backlog", []), *docs]):
        text = show(root, main, path)
        if not text:
            if path not in docs:  # --a-fazer vale para todos os repositorios, e so um costuma ter o documento
                repo["avisos"].append(f"Documento de backlog não encontrado na {base}: {path}")
            continue
        when = stamp(root, main, path)[0][0]
        items += [{**i, "id": None, "etapa": "fazer", "em": when, "dev": None, "bloqueio": None,
                   "fonte": prov.file_url(base, path) if prov else None} for i in backlog(text)]

    pending = [i for i in items if i["etapa"] == "pr"]
    try:
        for i in pending if prov else ():
            i["pr"] = prov.find(i["branch"], base)
            if not i["pr"]:
                i["bloqueio"] = "Publicada, mas sem PR aberto"
    except (publish.Unavailable, LookupError, TypeError, ValueError) as e:
        repo["avisos"].append(f"Não deu para consultar os PRs: {e}")
    for i in items:
        i["repo"] = name
        i.pop("branch", None)
    return repo, items


# ---------- pagina ----------

def render(data):
    # "<" escapado: nenhum titulo de demanda consegue fechar o script.
    blob = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    page = (Path(__file__).resolve().parents[1] / "templates" / "entregaveis.html").read_text(encoding="utf-8")
    return page.replace("/*DADOS*/null", blob)


def summary(items):
    for title, stages in COLUMNS:
        if stages == ("fazer",):
            print(f"\n{title}: {sum(i['etapa'] == 'fazer' for i in items)}")
            continue  # a pagina agrupa; no terminal seria uma parede de texto
        here = sorted((i for i in items if i["etapa"] in stages), key=lambda i: i["em"])
        print(f"\n{title}: {len(here)}")
        for i in here:
            print(f" - {i['id']} | {i['titulo']} | {i['bloqueio'] or STAGES[i['etapa']]} | {i['dev']}")


def main(argv):
    for s in (sys.stdout, sys.stderr):
        s.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("repos", nargs="*", default=["."])
    p.add_argument("--saida", default=str(Path.home() / "babaai-entregaveis.html"))
    p.add_argument("--local", action="store_true")
    p.add_argument("--dias", type=int, default=30)
    p.add_argument("--a-fazer", action="append", default=[], metavar="DOC.md", dest="docs")
    p.add_argument("--exemplo", action="store_true", help=argparse.SUPPRESS)
    a = p.parse_args(argv)
    repos, items, failed = [], [], 0
    for path in a.repos:
        try:
            repo, found = read_repo(path, a.local, a.dias, a.docs)
        except (BoardError, OSError) as e:
            failed += 1
            repo, found = {"nome": Path(path).resolve().name, "avisos": [f"Não foi lido: {e}"], "outros": []}, []
        repos.append(repo)
        items += found
        for w in repo["avisos"]:
            print(f"AVISO {repo['nome']}: {w}", file=sys.stderr)
    if failed == len(a.repos):
        return 1
    out = Path(a.saida)
    out.write_bytes(render({"gerado": int(time.time()), "dias": a.dias, "exemplo": a.exemplo,
                            "repos": repos, "itens": items}).encode("utf-8"))
    summary(items)
    print(f"\nVISAO GERADA: {out.resolve()}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
