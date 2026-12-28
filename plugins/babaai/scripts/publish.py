"""Abre o PR da feature no provedor configurado em "publish", no stack.json.

Quem confere aprovacao e testes e o gate.py: este modulo so conversa com o provedor.
O acesso e sempre o que a pessoa ja tem na maquina. Nenhum segredo e lido do
repositorio, impresso ou passado na linha de comando.
"""
import base64
import json
import os
import re
import subprocess
import urllib.error
import urllib.request
from urllib.parse import quote, urlencode, urlsplit

GITHUB, BITBUCKET = "github", "bitbucket-datacenter"
LOCAL = ("localhost", "127.0.0.1")
TIMEOUT = 30


class ConfigError(Exception):
    """Configuracao errada: descoberta antes do push."""


class Unavailable(Exception):
    """O PR nao pode ser aberto sozinho: a pessoa usa o link."""


def split_remote(remote):
    """(esquema, host, caminho) de https://, ssh:// ou git@host:caminho."""
    scp = re.fullmatch(r"(?:[^@/]+@)?([^/:]{2,}):(?!//)(.+)", remote)  # 2+: "C:\\repo" nao e host
    if scp:
        scheme, host, path = "ssh", scp[1], scp[2]
    else:
        u = urlsplit(remote)
        scheme, host, path = u.scheme, u.hostname or "", u.path
        if u.port and scheme != "ssh":
            host += f":{u.port}"
    return scheme, host, re.sub(r"\.git$", "", path.strip("/"))


def provider(cfg, remote):
    """Escolhe e valida o provedor. Nao acessa a rede."""
    scheme, host, path = split_remote(remote)
    name = cfg.get("provider", GITHUB)
    if name not in (GITHUB, BITBUCKET):
        raise ConfigError(f"publish.provider desconhecido: {name}. Use {GITHUB} ou {BITBUCKET}")
    parts = path.split("/")
    if not host or len(parts) < 2:
        raise ConfigError("o endereco do remoto nao tem projeto e repositorio")
    if name == GITHUB:
        if "provider" not in cfg and host != "github.com":
            raise ConfigError(f"o remoto fica em {host}. Diga qual e o provedor em publish.provider, no stack.json")
        return GitHub(host, *parts[-2:])
    base = (cfg.get("url") or "").rstrip("/")
    if not base:
        if scheme not in ("http", "https") or "/scm/" not in f"/{path}":
            raise ConfigError("com remoto SSH, informe publish.url no stack.json, como https://bitbucket.suaempresa.com")
        base = f"{scheme}://{host}/{path}".split("/scm/")[0]
    u = urlsplit(base)
    if u.scheme != "https" and u.hostname not in LOCAL:
        raise ConfigError("publish.url precisa ser https: a credencial nao pode trafegar aberta")
    return Bitbucket(base, *parts[-2:])


class GitHub:
    """Usa o gh, com o login que a pessoa ja fez nele."""

    def __init__(self, host, owner, repo):
        self.host, self.owner, self.repo = host, owner, repo

    def link(self, branch, base):
        return f"https://{self.host}/{self.owner}/{self.repo}/compare/{quote(base)}...{quote(branch)}?expand=1"

    def pr_url(self, number):
        return f"https://{self.host}/{self.owner}/{self.repo}/pull/{number}"

    def file_url(self, branch, path):
        return f"https://{self.host}/{self.owner}/{self.repo}/blob/{quote(branch)}/{quote(path)}"

    def api(self, path, payload=None):
        cmd = ["gh", "api", "--hostname", self.host, f"repos/{self.owner}/{self.repo}/{path}"]
        if payload is not None:
            cmd += ["--method", "POST", "--input", "-"]
        try:
            r = subprocess.run(cmd, input=json.dumps(payload) if payload is not None else "", capture_output=True,
                               text=True, encoding="utf-8", timeout=TIMEOUT, env={**os.environ, "GH_PROMPT_DISABLED": "1"})
        except FileNotFoundError:
            raise Unavailable("o gh nao esta instalado nesta maquina")
        except subprocess.TimeoutExpired:
            raise Unavailable("o gh nao respondeu")
        if r.returncode:
            raise Unavailable(f"o gh recusou: {(r.stderr.strip() or 'sem detalhe').splitlines()[0]}")
        return json.loads(r.stdout)

    def find(self, branch, base):
        found = self.api("pulls?" + urlencode({"head": f"{self.owner}:{branch}", "base": base, "state": "open"}))
        return found[0]["html_url"] if found else None

    def create(self, branch, base, title, body):
        return self.api("pulls", {"title": title, "body": body, "head": branch, "base": base})["html_url"], []


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None  # a credencial nunca segue para outro endereco


class Bitbucket:
    """Data Center. Usa a credencial HTTPS que o Git da pessoa ja guarda para este endereco."""

    def __init__(self, base, project, repo):
        self.base, self.project, self.repo = base, project, repo
        self.auth = None

    def path(self):
        return f"projects/{quote(self.project)}/repos/{quote(self.repo)}"

    def link(self, branch, base):
        return f"{self.base}/{self.path()}/pull-requests?create&" + urlencode(
            {"sourceBranch": f"refs/heads/{branch}", "targetBranch": f"refs/heads/{base}"})

    def pr_url(self, number):
        return f"{self.base}/{self.path()}/pull-requests/{number}"

    def file_url(self, branch, path):
        return f"{self.base}/{self.path()}/browse/{quote(path)}?" + urlencode({"at": f"refs/heads/{branch}"})

    def credential(self):
        u = urlsplit(self.base)
        # Sem janela e sem pergunta: se nao houver credencial salva, a pessoa usa o link.
        env = {k: v for k, v in os.environ.items() if k not in ("GIT_ASKPASS", "SSH_ASKPASS")}
        env.update(GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never")
        try:
            r = subprocess.run(["git", "-c", "core.askPass=", "credential", "fill"], env=env, capture_output=True,
                               input=f"protocol={u.scheme}\nhost={u.netloc}\n\n", text=True, encoding="utf-8", timeout=TIMEOUT)
        except subprocess.TimeoutExpired:
            raise Unavailable("o Git nao respondeu ao pedido de credencial")
        got = dict(ln.split("=", 1) for ln in r.stdout.splitlines() if "=" in ln)
        if r.returncode or not got.get("password"):
            raise Unavailable(f"o Git nao tem credencial HTTPS salva para {u.netloc}")
        return base64.b64encode(f"{got.get('username', '')}:{got['password']}".encode("utf-8")).decode("ascii")

    def api(self, path, payload=None):
        self.auth = self.auth or self.credential()
        req = urllib.request.Request(f"{self.base}/rest/{path}",
                                     data=None if payload is None else json.dumps(payload).encode("utf-8"),
                                     headers={"Authorization": f"Basic {self.auth}", "Accept": "application/json",
                                              "Content-Type": "application/json"})
        try:
            with urllib.request.build_opener(NoRedirect).open(req, timeout=TIMEOUT) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            why = {401: "credencial recusada ou vencida", 403: "a credencial nao tem permissao neste repositorio"}
            raise Unavailable(f"o Bitbucket respondeu {e.code}: {why.get(e.code) or self.detail(e)}")
        except (OSError, ValueError) as e:  # rede, certificado ou resposta que nao e JSON
            raise Unavailable(f"o Bitbucket nao respondeu como esperado: {getattr(e, 'reason', None) or type(e).__name__}")

    @staticmethod
    def detail(error):
        try:
            return json.loads(error.read().decode("utf-8"))["errors"][0]["message"]
        except (OSError, ValueError, LookupError, TypeError):
            return "sem detalhe"

    def find(self, branch, base):
        found = self.api(f"api/1.0/{self.path()}/pull-requests?" + urlencode(
            {"at": f"refs/heads/{branch}", "direction": "OUTGOING", "state": "OPEN"}))
        return next((p["links"]["self"][0]["href"] for p in found["values"]
                     if p["toRef"]["id"] == f"refs/heads/{base}"), None)

    def reviewers(self, branch, base):
        """A API nao aplica os revisores padrao do repositorio, como a tela faz. Busca e devolve os nomes."""
        rid = self.api(f"api/1.0/{self.path()}")["id"]
        users = self.api(f"default-reviewers/1.0/{self.path()}/reviewers?" + urlencode(
            {"sourceRepoId": rid, "targetRepoId": rid,
             "sourceRefId": f"refs/heads/{branch}", "targetRefId": f"refs/heads/{base}"}))
        return [{"user": {"name": u["name"]}} for u in users if u.get("active", True)]

    def create(self, branch, base, title, body):
        notes, reviewers = [], []
        try:
            reviewers = self.reviewers(branch, base)
        except (Unavailable, LookupError, TypeError):
            notes.append("nao foi possivel ler os revisores padrao: inclua os revisores no PR")
        repo = {"slug": self.repo, "project": {"key": self.project}}
        pr = {"title": title, "description": body,
              "fromRef": {"id": f"refs/heads/{branch}", "repository": repo},
              "toRef": {"id": f"refs/heads/{base}", "repository": repo}}
        try:
            made = self.api(f"api/1.0/{self.path()}/pull-requests", {**pr, "reviewers": reviewers})
        except Unavailable:
            if not reviewers:
                raise
            # Um revisor invalido (o proprio autor, por exemplo) derruba a criacao inteira.
            made = self.api(f"api/1.0/{self.path()}/pull-requests", pr)
            notes.append("o Bitbucket recusou os revisores padrao: inclua os revisores no PR")
        return made["links"]["self"][0]["href"], notes


def open_pr(prov, branch, base, title, body):
    """(endereco, criado agora?, avisos)."""
    try:
        url = prov.find(branch, base)
        if url:
            return url, False, []
        url, notes = prov.create(branch, base, title, body)
        return url, True, notes
    except (LookupError, TypeError, ValueError) as e:
        raise Unavailable(f"resposta inesperada do provedor ({type(e).__name__})")
