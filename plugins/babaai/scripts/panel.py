"""Ponte com o Painel de demandas. Nao acessa a rede: le o JSON que o Claude Code
baixou do painel e escreve a mudanca exata que ele deve gravar de volta."""
import re
import time

PULL, ASK, PR = "pull", "ask", "pr"
STAGES = {"waiting_hard_break_1": "hb1", "waiting_hard_break_2": "hb2"}
PHASE_STAGES = {"design": "spec", "atdd": "red", "build": "green", "done": "hb2"}
STAGE_NAMES = {"spec": "Montar a spec", "hb1": "Aprovar a spec", "red": "Testes que falham", "green": "Código", "hb2": "Aprovar a entrega"}


class PanelError(Exception):
    pass


def find(node):
    """O documento da demanda, esteja ele puro ou dentro do envelope da ferramenta."""
    if isinstance(node, dict):
        if isinstance(node.get("md"), str) and isinstance(node.get("estado"), str):
            return node
        node = list(node.values())
    if isinstance(node, list):
        return next((d for d in map(find, node) if d), None)
    return None


def demand(node, fid):
    d = find(node)
    if not d:
        raise PanelError("o arquivo nao tem uma demanda do painel")
    row = re.search(r"^\|\s*ID\s*\|\s*([^|]+?)\s*\|", d["md"], re.M)
    if not row or row[1] != fid:
        raise PanelError(f"a demanda do arquivo e {row[1] if row else 'sem ID'}, nao {fid}")
    if d["estado"] not in ("pronta", "dev", "revisao"):
        raise PanelError(f"{fid} ainda nao foi liberada por Produto (estado no painel: {d['estado']})")
    return d


def text(d):
    link = d.get("link")
    source = link if isinstance(link, str) and re.fullmatch(r"https://\S+", link) else "Painel de demandas BabaAI"
    return f"> Fonte: {source} | versão {d.get('v', 1)}\n\n{d['md'].strip()}\n"


def patch(d, who, event, arg, st):
    """Campos que mudam no painel. Sem evento, a etapa vem do state.json."""
    now = int(time.time() * 1000)
    if event == PULL:
        if d["estado"] != "pronta":
            raise PanelError(f"ja foi puxada por {d.get('devNome') or 'outra pessoa'}")
        out = {"estado": "dev", "dev": None, "devNome": who, "etapa": "spec",
               "retomada": bool(d.get("vPuxada")), "vPuxada": d.get("v", 1)}
        note = f"Puxou a versão {d.get('v', 1)}"
    elif d["estado"] == "pronta":
        raise PanelError("puxe a demanda antes de atualizar o painel")
    elif event == ASK:
        out = {"estado": "refinar", "duvida": {"t": now, "porNome": who, "txt": arg, "v": d.get("v", 1)}}
        note = "Devolveu com uma dúvida"
    elif event == PR:
        if not re.fullmatch(r"https?://\S+", arg):
            raise PanelError("informe o link do PR")
        out, note = {"estado": "revisao", "pr": arg}, "Abriu o PR"
    else:
        stage = STAGES.get(st["status"]) or PHASE_STAGES[st["phase"]]
        if d["estado"] == "dev" and d.get("etapa") == stage:
            return None
        out, note = {"estado": "dev", "etapa": stage}, "Etapa: " + STAGE_NAMES[stage]
    history = d.get("hist") if isinstance(d.get("hist"), list) else []
    return {**out, "em": now, "hist": [*history, {"t": now, "porNome": who, "o": note}][-60:]}
