"""Testes da publicacao: gate.py publish e os dois provedores.

O push vai para um repositorio Git local. O Bitbucket e um servidor HTTP falso,
e o GitHub e o gh trocado por uma funcao: nada sai da maquina.
"""
import base64
import contextlib
import io
import json
import os
import subprocess
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

sys.path[:0] = [str(Path(__file__).resolve().parent),
                str(Path(__file__).resolve().parents[1] / "plugins" / "babaai" / "scripts")]
import gate  # noqa: E402
import publish  # noqa: E402
import test_gate  # noqa: E402

SPEC_TEXT = ("- **R1:** x\n# cobre: R1\nCenário: C1 - lista | vazia\n# cobre: R1\nCenário: C2 - b\n"
             "- **Revisão de segurança:** `dispensada`, só texto\n")
HELPER = "!f() { test \"$1\" = get && printf 'username=dev\\npassword=s3gredo\\n'; }; f"


class FakeBitbucket(BaseHTTPRequestHandler):
    def answer(self):
        size = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(size)) if size else None
        srv = self.server
        srv.calls.append((self.command, self.path, self.headers.get("Authorization"), body))
        code, out = srv.reply(self.command, self.path, body)
        data = json.dumps(out).encode()
        self.send_response(code)
        if code == 302:
            self.send_header("Location", f"http://localhost:{srv.server_port}/sso")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = do_POST = answer

    def log_message(self, *args):
        pass


class PublishTest(unittest.TestCase):
    git, write, commit = test_gate.GateTest.git, test_gate.GateTest.write, test_gate.GateTest.commit
    gate, say, state = test_gate.GateTest.gate, test_gate.GateTest.say, test_gate.GateTest.state
    run_with, approve = test_gate.GateTest.run_with, test_gate.GateTest.approve

    def setUp(self):
        test_gate.GateTest.setUp(self)
        self.write(".gitignore", "rep/\noutcome.txt\n__pycache__/\n")
        self.cfg["sensitive_globs"] = ["**/.env"]
        self.url = "https://github.com/dono/projeto.git"
        self.configure({"provider": "github"})
        self.write(".claude/features/f1.md", "> Fonte: https://wiki.exemplo/1 | versão 3\n" + test_gate.DEMAND.replace("C1 - a", "C1 - lista | vazia"))
        self.write(test_gate.SPEC, SPEC_TEXT)
        self.write(test_gate.NEW_IT, "void C1_lista() {}\nvoid C2_b() {}\n")
        self.commit()
        self.bare = self.root / ".git" / "remoto.git"
        self.git("init", "-q", "--bare", str(self.bare))
        self.git("remote", "add", "origin", str(self.bare))
        self.git("push", "-q", "origin", "main")

    def configure(self, conf):
        self.cfg["publish"] = conf
        self.write(".claude/stack.json", json.dumps(self.cfg))

    def to_hb2(self):
        self.approve()
        self.assertEqual(self.run_with("red", C1="failure", C2="failure")[0], 0)
        self.write("src/main/A.java", "codigo\n")
        self.assertEqual(self.run_with("verify", C1="passed", C2="passed")[0], 0)
        code, out = self.gate("set", "f1", "status=waiting_hard_break_2")
        self.assertEqual(code, 0, out)
        self.git("add", "-A")
        self.git("commit", "-qm", "feat(f1): lista os pedidos")

    def close(self):
        self.write(".claude/project-context.md", "mapa novo\n")
        self.gate("set", "f1", "phase=done", "status=done")
        self.commit()

    def ready(self):
        self.to_hb2()
        self.assertIn("Hard Break 2 de f1 aprovado", self.say("Aprovado")[1])
        self.close()

    def publish(self, gh=None):
        """Roda o publish neste processo, para trocar o endereco do remoto e o gh."""
        real, out = gate.git, io.StringIO()

        def git(*args, **env):
            return self.url if args[:2] == ("remote", "get-url") else real(*args, **env)
        with mock.patch.multiple(gate, ROOT=self.root, FEATURES=self.root / ".claude" / "features", git=git), \
                mock.patch.object(publish.GitHub, "api", gh or self.no_gh), contextlib.redirect_stdout(out):
            code = gate.cmd_publish("f1")
        return code, out.getvalue()

    @staticmethod
    def no_gh(*args):
        raise publish.Unavailable("o gh nao esta instalado nesta maquina")

    def remote_has(self, branch="feat/f1"):
        r = subprocess.run(["git", "--git-dir", str(self.bare), "rev-parse", "-q", "--verify", f"refs/heads/{branch}"],
                           capture_output=True)
        return r.returncode == 0

    def refused(self, text):
        with self.assertRaisesRegex(gate.GateError, text):
            self.publish()
        self.assertFalse(self.remote_has(), "nada pode sair quando ha recusa")

    # ---------- GitHub ----------

    def test_github_abre_o_pr_com_rastreabilidade(self):
        calls = []

        def gh(prov, path, payload=None):
            calls.append((prov.host, prov.owner, prov.repo, path, payload))
            return {"html_url": "https://pr/1"} if payload else []
        self.ready()
        code, out = self.publish(gh)
        self.assertEqual(code, 0)
        self.assertIn("PR ABERTO: https://pr/1", out)
        self.assertTrue(self.remote_has())
        self.assertEqual(calls[0][:3], ("github.com", "dono", "projeto"))
        pr = calls[1][4]
        self.assertEqual((pr["head"], pr["base"], pr["title"]), ("feat/f1", "main", "feat(f1): lista os pedidos"))
        self.assertIn("https://wiki.exemplo/1", pr["body"])
        self.assertIn(f"| C1 - lista \\| vazia | R1 | `{test_gate.NEW_IT}` |", pr["body"])
        self.assertIn("dispensada pela spec", pr["body"])
        self.assertIn("Entrega (Hard Break 2): aprovado no chat", pr["body"])
        self.assertEqual(subprocess.run(["git", "status", "--porcelain"], cwd=self.root, capture_output=True).stdout, b"")

    def test_pr_que_ja_existe_nao_e_duplicado(self):
        def gh(prov, path, payload=None):
            self.assertIsNone(payload)
            return [{"html_url": "https://pr/1"}]
        self.ready()
        self.assertIn("ja existia e recebeu os commits novos: https://pr/1", self.publish(gh)[1])

    def test_sem_gh_entrega_link_e_descricao(self):
        self.ready()
        code, out = self.publish()
        self.assertEqual(code, 0)
        self.assertTrue(self.remote_has())
        self.assertIn("https://github.com/dono/projeto/compare/main...feat/f1?expand=1", out)
        self.assertIn("## Cenários", out)

    # ---------- travas ----------

    def test_sem_hard_break_2_nao_publica(self):
        self.to_hb2()
        self.close()
        self.refused("Hard Break 2 nao foi registrado")

    def test_revisao_obrigatoria_vai_ate_o_pr_e_reprovada_nao_publica(self):
        self.write(test_gate.SPEC, SPEC_TEXT.replace("`dispensada`, só texto", "`obrigatória`"))
        self.commit()
        self.approve()
        self.assertEqual(self.run_with("red", C1="failure", C2="failure")[0], 0)
        self.write("src/main/A.java", "codigo\n")
        self.assertEqual(self.run_with("verify", C1="passed", C2="passed")[0], 0)
        test_gate.GateTest.review(self)
        test_gate.GateTest.report(self)
        code, out = self.gate("set", "f1", "status=waiting_hard_break_2")
        self.assertEqual(code, 0, out)
        self.commit()
        self.say("Aprovado")
        self.close()
        test_gate.GateTest.report(self, "`reprovado`")
        self.commit()
        self.refused("reprovou o codigo")
        test_gate.GateTest.report(self)
        self.commit()
        code, out = self.publish()
        self.assertEqual(code, 0)
        self.assertIn("veredito do relatorio: aprovado", out)

    def test_codigo_alterado_depois_do_hard_break_2_nao_publica(self):
        self.ready()
        self.write("src/main/A.java", "outro\n")
        self.commit()
        self.refused("mudou depois do Hard Break 2")

    def test_configuracao_alterada_depois_do_hard_break_2_nao_publica(self):
        self.ready()
        self.configure({"provider": "github", "base": "outra"})
        self.commit()
        self.refused("mudou depois do Hard Break 2")

    def test_codigo_aprovado_sem_verify_nao_publica(self):
        self.to_hb2()
        self.write("src/main/A.java", "mudou sem verify\n")
        self.say("Aprovado")
        self.close()
        self.refused("verify nao passou neste codigo")

    def test_spec_alterada_nao_publica(self):
        self.ready()
        self.write(test_gate.SPEC, SPEC_TEXT + "mais\n")
        self.commit()
        self.refused("spec mudou")

    def test_mudanca_sem_commit_nao_publica(self):
        self.ready()
        self.write("novo.txt", "x")
        self.refused("sem commit")

    def test_feature_aberta_nao_publica(self):
        self.to_hb2()
        self.say("Aprovado")
        self.commit()
        self.refused("feche a feature")

    def test_so_publica_a_branch_da_feature(self):
        self.ready()
        for branch in ("main", "feat/f2"):
            self.git("switch", "-qC", branch)
            self.refused("so publico a branch feat/f1")
        self.git("switch", "-qc", "claude/thread-1")
        self.publish()
        self.assertTrue(self.remote_has("claude/thread-1"), "na nuvem a branch nao e feat/ID")

    def test_segredo_apagado_continua_no_historico_e_barra(self):
        self.write("src/.env", "x")
        self.commit()
        (self.root / "src/.env").unlink()
        self.commit()
        self.ready()
        self.refused(r"arquivo sensivel nos commits: src/\.env")

    def test_push_nunca_forca(self):
        self.ready()
        self.publish()
        self.git("commit", "-q", "--amend", "-m", "reescrito")
        with self.assertRaisesRegex(gate.GateError, "git push"):
            self.publish()

    def test_nova_entrega_exige_nova_aprovacao(self):
        self.ready()
        self.gate("set", "f1", "phase=build", "status=running")
        self.gate("set", "f1", "status=waiting_hard_break_2")
        self.assertIsNone(self.state()["delivery_approved"])

    def test_aprovacao_pelo_agente_aparece_no_pr(self):
        self.to_hb2()
        self.assertIn("Hard Break 2 registrado por: agente", self.gate("approve", "f1")[1])
        self.close()
        self.assertIn("registrado pelo agente", self.publish()[1])

    def test_approve_nao_rebaixa_o_hard_break_2_da_pessoa(self):
        self.to_hb2()
        self.say("Aprovado")
        self.assertIn("registrado por: pessoa", self.gate("approve", "f1")[1])

    # ---------- configuracao ----------

    def test_sem_configuracao_so_assume_github_no_github(self):
        self.assertIsInstance(publish.provider({}, "git@github.com:dono/projeto.git"), publish.GitHub)
        with self.assertRaisesRegex(publish.ConfigError, "publish.provider"):
            publish.provider({}, "https://git.exemplo/scm/pr/repo.git")

    def test_enderecos_do_bitbucket(self):
        bb = {"provider": "bitbucket-datacenter"}
        for conf, remote, base in (
                (bb, "https://dev@git.exemplo:8443/ctx/scm/PRJ/repo.git", "https://git.exemplo:8443/ctx"),
                ({**bb, "url": "https://git.exemplo/"}, "ssh://git@git.exemplo:7999/PRJ/repo.git", "https://git.exemplo"),
                ({**bb, "url": "https://git.exemplo"}, "git@git.exemplo:PRJ/repo.git", "https://git.exemplo")):
            p = publish.provider(conf, remote)
            self.assertEqual((p.base, p.project, p.repo), (base, "PRJ", "repo"), remote)
        for conf, remote, text in (
                (bb, "ssh://git@git.exemplo:7999/PRJ/repo.git", "publish.url"),
                ({**bb, "url": "http://git.exemplo"}, "git@git.exemplo:PRJ/repo.git", "https"),
                ({"provider": "gitlab"}, "https://git.exemplo/a/b.git", "desconhecido")):
            with self.assertRaisesRegex(publish.ConfigError, text):
                publish.provider(conf, remote)

    # ---------- Bitbucket ----------

    def bitbucket(self, reply, helper=HELPER):
        srv = HTTPServer(("127.0.0.1", 0), FakeBitbucket)
        srv.calls, srv.reply = [], reply
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        self.url = f"http://127.0.0.1:{srv.server_port}/scm/PRJ/repo.git"
        self.configure({"provider": "bitbucket-datacenter"})
        self.commit()
        env = {"GIT_CONFIG_COUNT": "2", "GIT_CONFIG_KEY_0": "credential.helper", "GIT_CONFIG_VALUE_0": "",
               "GIT_CONFIG_KEY_1": "credential.helper", "GIT_CONFIG_VALUE_1": helper}
        patch = mock.patch.dict(os.environ, env)
        patch.start()
        self.addCleanup(patch.stop)
        self.ready()
        return srv

    @staticmethod
    def happy(method, path, body):
        if method == "POST":
            return 201, {"links": {"self": [{"href": "https://bb/pr/7"}]}}
        if "/reviewers?" in path:
            return 200, [{"name": "ana", "active": True}, {"name": "ex", "active": False}]
        if "/pull-requests?" in path:
            return 200, {"values": []}
        return 200, {"id": 42}

    def test_bitbucket_abre_o_pr_com_a_credencial_do_git(self):
        srv = self.bitbucket(self.happy)
        code, out = self.publish()
        self.assertEqual(code, 0)
        self.assertIn("PR ABERTO: https://bb/pr/7", out)
        self.assertNotIn("ATENCAO", out)
        self.assertTrue(self.remote_has())
        method, path, auth, body = srv.calls[-1]
        self.assertEqual((method, path), ("POST", "/rest/api/1.0/projects/PRJ/repos/repo/pull-requests"))
        self.assertEqual(base64.b64decode(auth.split()[1]), b"dev:s3gredo")
        self.assertEqual((body["fromRef"]["id"], body["toRef"]["id"]), ("refs/heads/feat/f1", "refs/heads/main"))
        self.assertEqual(body["reviewers"], [{"user": {"name": "ana"}}])
        self.assertNotIn("s3gredo", out + json.dumps(body))

    def test_bitbucket_revisor_recusado_nao_impede_o_pr(self):
        def reply(method, path, body):
            if method == "POST" and body.get("reviewers"):
                return 409, {"errors": [{"message": "autor nao pode revisar"}]}
            return self.happy(method, path, body)
        self.bitbucket(reply)
        out = self.publish()[1]
        self.assertIn("PR ABERTO", out)
        self.assertIn("inclua os revisores", out)

    def test_bitbucket_pr_existente(self):
        def reply(method, path, body):
            self.assertEqual(method, "GET")
            return 200, {"values": [{"toRef": {"id": "refs/heads/main"}, "links": {"self": [{"href": "https://bb/pr/7"}]}}]}
        self.bitbucket(reply)
        self.assertIn("ja existia e recebeu os commits novos: https://bb/pr/7", self.publish()[1])

    def test_bitbucket_sem_credencial_entrega_o_link(self):
        srv = self.bitbucket(self.happy, helper="!true")
        code, out = self.publish()
        self.assertEqual(code, 0)
        self.assertEqual(srv.calls, [])
        self.assertIn("nao tem credencial HTTPS salva", out)
        self.assertIn("/projects/PRJ/repos/repo/pull-requests?create&sourceBranch=refs%2Fheads%2Ffeat%2Ff1", out)

    def test_bitbucket_credencial_recusada_entrega_o_link(self):
        self.bitbucket(lambda *a: (401, {}))
        out = self.publish()[1]
        self.assertIn("recusada ou vencida", out)
        self.assertIn("ABRA PELO LINK", out)

    def test_bitbucket_nao_segue_redirecionamento_com_a_credencial(self):
        srv = self.bitbucket(lambda *a: (302, {}))
        self.assertIn("ABRA PELO LINK", self.publish()[1])
        self.assertFalse([c for c in srv.calls if c[1] == "/sso"])


if __name__ == "__main__":
    unittest.main()
