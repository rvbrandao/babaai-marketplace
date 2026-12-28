"""Testes da ponte com o painel de demandas. Rode na raiz: python -m unittest discover -s tests"""
import json
import unittest

import test_gate

MD = """# f2: Avisar cancelamento

| Campo | Valor |
| :--- | :--- |
| ID | f2 |
| Status | Pronto para BabaAI |

## 1. Objetivo
x

## 2. Escopo
x

## 3. Regras de Negócio
- **R1:** Um "aviso" por pedido.

## 4. Critérios de Aceite

```gherkin
# language: pt
  # cobre: R1
  Cenário: C1 - aviso
```

## 5. Pendências
Nenhuma

## 6. Material de apoio
Nenhuma
"""


class PanelTest(unittest.TestCase):
    # So o apoio: herdar a classe rodaria os testes dela de novo.
    setUp, git, write, commit, gate = (getattr(test_gate.GateTest, n) for n in ("setUp", "git", "write", "commit", "gate"))

    def doc(self, fid="f2", **fields):
        d = {"titulo": "x", "estado": "pronta", "md": MD.replace("f2", fid), "v": 3, "hist": [{"o": "a"}], **fields}
        self.write("rep/d.json", json.dumps({"id": fid, "version": 7, "data": d}))

    def patch(self, *args, fid="f2"):
        code, out = self.gate("panel", fid, "rep/d.json", *args)
        self.assertEqual(code, 0, out)
        return json.loads((self.root / f"rep/{fid}.patch.json").read_text(encoding="utf-8"))

    def refused(self, text, *args):
        code, out = self.gate(*args)
        self.assertEqual(code, 1, out)
        self.assertIn(text, out)

    def test_importa_no_formato_do_check(self):
        self.doc()
        code, out = self.gate("import", "f2", "rep/d.json")
        self.assertEqual(code, 0, out)
        saved = (self.root / ".claude/features/f2.md").read_text(encoding="utf-8")
        self.assertEqual(saved, "> Fonte: Painel de demandas BabaAI | versão 3\n\n" + MD)

    def test_import_recusa_demanda_errada_ou_nao_liberada(self):
        self.doc()
        self.refused("nao f3", "import", "f3", "rep/d.json")
        self.doc(estado="refinar")
        self.refused("nao foi liberada", "import", "f2", "rep/d.json")
        self.assertFalse((self.root / ".claude/features/f2.md").exists())

    def test_import_nao_apaga_edicao_sem_commit(self):
        self.write(".claude/features/f2.md", "minha edicao\n")
        self.doc()
        self.refused("sem commit", "import", "f2", "rep/d.json")

    def test_puxar_registra_quem_e_preserva_o_historico(self):
        self.doc()
        p = self.patch("pull")
        self.assertEqual((p["estado"], p["devNome"], p["etapa"], p["vPuxada"], p["retomada"]), ("dev", "t", "spec", 3, False))
        self.assertEqual(len(p["hist"]), 2)

    def test_puxar_recusa_demanda_de_outro_dev(self):
        self.doc(estado="dev", devNome="Ana")
        self.refused("ja foi puxada por Ana", "panel", "f2", "rep/d.json", "pull")

    def test_etapa_vem_do_state(self):
        self.doc(fid="f1", estado="dev", etapa="spec")
        self.assertIn("EM DIA", self.gate("panel", "f1", "rep/d.json")[1])
        self.gate("set", "f1", "status=waiting_hard_break_1")
        self.assertEqual(self.patch(fid="f1")["etapa"], "hb1")
        self.gate("set", "f1", "phase=build", "status=running")
        self.doc(fid="f1", estado="revisao", etapa="hb2")
        p = self.patch(fid="f1")
        self.assertEqual((p["estado"], p["etapa"]), ("dev", "green"))

    def test_duvida_e_pr(self):
        self.doc(estado="dev", etapa="spec")
        p = self.patch("ask", "Qual aparelho vale?")
        self.assertEqual((p["estado"], p["duvida"]["txt"], p["duvida"]["v"]), ("refinar", "Qual aparelho vale?", 3))
        self.assertEqual(self.patch("pr", "https://bitbucket.example.com/pr/1")["estado"], "revisao")
        self.refused("link do PR", "panel", "f2", "rep/d.json", "pr", "abc")
        self.refused("use: panel", "panel", "f2", "rep/d.json", "ask")


if __name__ == "__main__":
    unittest.main()
