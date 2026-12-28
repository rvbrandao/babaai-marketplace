"""Testes da visao dos entregaveis. O remoto e um repositorio Git local, e o provedor de PR e trocado."""
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import test_gate

sys.path.insert(0, str(test_gate.GATE.parent))
import board  # noqa: E402
import publish  # noqa: E402

DEMAND = ("> Fonte: https://wiki/x | versão 1\n\n# f1: Avisar </script> cliente\n\n| Campo | Valor |\n| :--- | :--- |\n"
          "| Responsável (Produto) | Ana |\n\n" + test_gate.DEMAND)


class BoardTest(unittest.TestCase):
    git, write, commit = test_gate.GateTest.git, test_gate.GateTest.write, test_gate.GateTest.commit
    gate, say, state = test_gate.GateTest.gate, test_gate.GateTest.say, test_gate.GateTest.state
    run_with, approve = test_gate.GateTest.run_with, test_gate.GateTest.approve

    def setUp(self):
        test_gate.GateTest.setUp(self)
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.remote = Path(tmp.name) / "loja.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.remote)], check=True)
        self.git("remote", "add", "origin", str(self.remote))
        self.git("push", "-q", "origin", "main")
        self.write(".claude/features/f1.md", DEMAND)
        self.commit()

    def sharing(self, on=True):
        self.cfg["board"] = {"share": on}
        self.write(".claude/stack.json", json.dumps(self.cfg))
        self.commit()

    def set_state(self, **values):
        self.write(".claude/features/f1/state.json", json.dumps({**self.state(), **values}))
        self.commit()

    def read(self, pr=None, **opts):
        prov = mock.Mock()
        prov.find.side_effect = pr if isinstance(pr, Exception) else None
        prov.find.return_value = pr
        with mock.patch.object(board.publish, "provider", return_value=prov):
            repo, items = board.read_repo(self.root, **opts)
        return repo["avisos"], {i["id"]: i for i in items}

    def remote_out(self, *args):
        return subprocess.run(["git", "-C", str(self.remote), *args], check=True, capture_output=True, encoding="utf-8").stdout

    # ---------- etapas ----------

    def test_etapa_de_cada_estado(self):
        for want, st in {
            "spec": {"phase": "design", "status": "running"},
            "hb1": {"phase": "design", "status": "waiting_hard_break_1"},
            "red": {"phase": "atdd", "status": "running"},
            "green": {"phase": "build", "status": "running", "verified": None},
            "seg": {"phase": "build", "status": "running", "verified": "x"},
            "hb2": {"phase": "build", "status": "waiting_hard_break_2", "verified": "x"},
            "feita": {"phase": "done", "status": "done"},
        }.items():
            self.assertEqual(board.stage(st), want)
        back = {"phase": "build", "status": "running", "verified": "x", "delivery_approved": "y"}
        self.assertEqual(board.stage(back), "green")  # voltou da pipeline
        shown = [s for _, stages in board.COLUMNS for s in stages]
        self.assertEqual(sorted(shown), sorted(board.STAGES))

    # ---------- compartilhar ----------

    def test_sem_a_chave_nada_sai_da_maquina(self):
        self.gate("set", "f1", "status=waiting_hard_break_1")
        self.assertEqual(self.remote_out("for-each-ref", "--format=%(refname)").split(), ["refs/heads/main"])
        self.assertEqual(self.read()[1], {})
        self.assertEqual(self.read(local=True)[1]["f1"]["etapa"], "hb1")

    def test_compartilha_so_a_etapa_e_so_quando_muda(self):
        self.sharing()
        code, out = self.gate("set", "f1", "status=waiting_hard_break_1")
        self.assertEqual(code, 0, out)
        self.assertNotIn("AVISO", out)
        self.assertEqual(self.remote_out("ls-tree", "-r", "--name-only", "babaai/estado").split(), ["f1.json"])
        body = json.loads(self.remote_out("show", "babaai/estado:f1.json"))
        self.assertEqual(set(body), {"id", "titulo", "fonte", "produto", "etapa", "bloqueio", "tentativas", "dev", "em", "inicio"})
        self.gate("set", "f1", "status=waiting_hard_break_1")
        self.assertEqual(self.remote_out("rev-list", "--count", "babaai/estado").strip(), "1")
        item = self.read()[1]["f1"]
        self.assertEqual((item["etapa"], item["dev"], item["produto"], item["fonte"]), ("hb1", "t", "Ana", "https://wiki/x"))

    def test_dois_devs_nao_se_apagam(self):
        real, raced = board.git, []

        def race(root, *args, **kw):
            if args[0] == "push" and not raced:  # outro dev grava entre a leitura e o push
                raced.append(1)
                board.share(root, "origin", "f2", {"phase": "atdd"}, "")
            return real(root, *args, **kw)
        with mock.patch.object(board, "git", race):
            self.assertTrue(board.share(self.root, "origin", "f1", {"phase": "design"}, ""))
        found = self.read()[1]
        self.assertEqual({k: v["etapa"] for k, v in found.items()}, {"f1": "spec", "f2": "red"})

    def test_falha_ao_compartilhar_nao_trava(self):
        self.sharing()
        self.git("remote", "set-url", "origin", str(self.remote) + "-sumiu")
        code, out = self.gate("set", "f1", "status=waiting_hard_break_1")
        self.assertEqual(code, 0, out)
        self.assertIn("AVISO: a etapa nao foi compartilhada", out)

    # ---------- publicado e mergeado ----------

    def test_do_pr_ao_merge(self):
        self.sharing()
        self.gate("set", "f1", "phase=done", "status=done")
        self.assertEqual(self.read()[1]["f1"]["etapa"], "feita")
        self.commit()
        self.git("push", "-q", "origin", "feat/f1")
        warnings, found = self.read(pr="https://bb/pr/7")
        self.assertEqual((found["f1"]["etapa"], found["f1"]["pr"], warnings), ("pr", "https://bb/pr/7", []))
        self.assertIn("sem PR", self.read(pr=None)[1]["f1"]["bloqueio"])
        warnings, found = self.read(pr=publish.Unavailable("sem credencial"))
        self.assertEqual(found["f1"]["etapa"], "pr")
        self.assertIn("sem credencial", warnings[0])

        self.git("switch", "-q", "main")
        self.git("merge", "-q", "--no-ff", "-m", "merge", "feat/f1")
        self.git("push", "-q", "origin", "main")
        found = self.read()[1]
        self.assertEqual((len(found), found["f1"]["etapa"]), (1, "merge"))

    def test_volta_da_pipeline_vence_a_branch_publicada(self):
        self.sharing()
        self.set_state(phase="done", status="done")
        self.git("push", "-q", "origin", "feat/f1")
        with mock.patch.object(board.time, "time", return_value=board.time.time() + 60):
            board.share(self.root, "origin", "f1", {"phase": "build", "status": "running"}, DEMAND)
        self.assertEqual(self.read()[1]["f1"]["etapa"], "green")

    def test_leitura_nao_mexe_nas_branches_nem_na_arvore(self):
        before = subprocess.run(["git", "for-each-ref", "refs/heads", "refs/remotes"], cwd=self.root, capture_output=True).stdout
        self.read()
        after = subprocess.run(["git", "for-each-ref", "refs/heads", "refs/remotes"], cwd=self.root, capture_output=True).stdout
        self.assertEqual(before, after)
        self.assertEqual(subprocess.run(["git", "status", "--porcelain"], cwd=self.root, capture_output=True).stdout, b"")

    # ---------- pagina ----------

    def test_titulo_nao_fecha_o_script_e_a_pagina_traz_os_dados(self):
        items = list(self.read(local=True)[1].values())
        page = board.render({"gerado": 0, "dias": 30, "exemplo": False, "repos": [], "itens": items})
        self.assertEqual(page.count("</script>"), 1)
        data = json.loads(re.search(r"^const D=(.*);$", page, re.M)[1])
        self.assertEqual(data["itens"][0]["titulo"], "Avisar </script> cliente")

    def test_pasta_sem_babaai_e_recusada(self):
        with tempfile.TemporaryDirectory() as other:
            self.assertEqual(board.main([other, "--saida", str(self.root / "x.html")]), 1)
            self.assertFalse((self.root / "x.html").exists())


if __name__ == "__main__":
    unittest.main()
