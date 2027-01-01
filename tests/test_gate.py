"""Testes das travas do gate.py. Rode na raiz: python -m unittest discover -s tests

Cada teste cria um repositorio Git temporario. Um script falso faz o papel do
Maven: le outcome.txt e escreve o relatorio JUnit.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

GATE = Path(__file__).resolve().parents[1] / "plugins" / "babaai" / "scripts" / "gate.py"
UNIT = "src/test/java/a/OldTest.java"
OLD_IT = "src/test/java/a/acceptance/OldIT.java"
NEW_IT = "src/test/java/a/acceptance/F1IT.java"
SPEC = ".claude/features/f1/spec.md"
DEMAND = "- **R1:** x\nCenário: C1 - a\nCenário: C2 - b\n"
RUNNER = """import pathlib
x = '<testsuite>'
for line in pathlib.Path('outcome.txt').read_text().split('\\n'):
    if line:
        i, k = line.split()
        x += f'<testcase classname="a.F1IT" name="{i}_t">' + ('' if k == 'passed' else f'<{k}/>') + '</testcase>'
pathlib.Path('rep').mkdir(exist_ok=True)
pathlib.Path('rep/TEST-x.xml').write_text(x + '</testsuite>')
"""


class GateTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = {**os.environ, "CLAUDE_PROJECT_DIR": tmp.name, "PYTHONUTF8": "1"}
        py = f'"{sys.executable}"'
        self.cfg = {
            "commands": {"compile_tests": f"{py} --version", "acceptance": f"{py} fake.py {{tests}}",
                         "all": f"{py} fake.py", "security": ""},
            "reports": ["rep/TEST-*.xml"],
            "acceptance_globs": ["src/test/java/**/acceptance/**"],
            "acceptance_test_globs": ["src/test/java/**/acceptance/**/*IT.java"],
            "test_globs": ["src/test/**"], "skip_markers": ["@Disabled"],
            "builder_globs": ["src/**"], "manifest_globs": ["**/pom.xml"],
            "protected_globs": [".claude/**"], "sensitive_globs": [],
        }
        self.git("init", "-q", "-b", "main")
        for k, v in (("user.email", "t@t"), ("user.name", "t"), ("commit.gpgsign", "false"), ("core.autocrlf", "false")):
            self.git("config", k, v)
        self.write(".gitignore", "rep/\noutcome.txt\n")
        self.write("fake.py", RUNNER)
        self.write(".claude/stack.json", json.dumps(self.cfg))
        self.write(UNIT, "um\ndois\n")
        self.write(OLD_IT, "um\ndois\n")
        self.commit()
        self.git("switch", "-qc", "feat/f1")
        self.gate("init", "f1")
        self.write(".claude/features/f1.md", DEMAND)
        self.write(SPEC, DEMAND)
        self.write(NEW_IT, "teste\n")
        self.commit()

    # ---------- apoio ----------

    def git(self, *args):
        subprocess.run(["git", *args], cwd=self.root, check=True, capture_output=True)

    def write(self, rel, text):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(text.encode("utf-8"))

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-qm", "x")

    def gate(self, *args, stdin=None):
        r = subprocess.run([sys.executable, str(GATE), *args], cwd=self.root, env=self.env, encoding="utf-8",
                           input=json.dumps(stdin) if stdin is not None else None, capture_output=True)
        return r.returncode, r.stdout + r.stderr

    def state(self):
        return json.loads((self.root / ".claude/features/f1/state.json").read_text(encoding="utf-8"))

    def say(self, text):
        return self.gate("prompt", stdin={"hook_event_name": "UserPromptSubmit", "prompt": text})

    def approve(self):
        self.gate("set", "f1", "status=waiting_hard_break_1")
        self.say("Aprovado")
        self.gate("set", "f1", "phase=atdd", "status=running")

    def run_with(self, verb, **outcome):
        self.write("outcome.txt", "\n".join(f"{k} {v}" for k, v in outcome.items()))
        return self.gate(verb, "f1")

    def red_ok(self):
        self.approve()
        code, out = self.run_with("red", C1="failure", C2="failure")
        self.assertEqual(code, 0, out)

    def assertRefused(self, result, text):
        self.assertNotEqual(result[0], 0, result[1])
        self.assertIn(text, result[1])

    # ---------- fluxo feliz ----------

    def test_fluxo_completo(self):
        self.red_ok()
        code, out = self.run_with("verify", C1="passed", C2="passed")
        self.assertEqual(code, 0, out)
        self.assertNotIn("sem nunca ter falhado", out)

    # ---------- Hard Break 1 ----------

    def test_red_recusa_spec_sem_aprovacao(self):
        self.gate("set", "f1", "phase=atdd", "status=running")
        self.assertRefused(self.run_with("red", C1="failure", C2="failure"), "ainda nao foi aprovada")
        self.assertEqual(self.state()["retry_count"], 0)

    def test_red_e_verify_recusam_spec_alterada_depois_da_aprovacao(self):
        self.approve()
        self.write(SPEC, DEMAND + "mudou\n")
        self.assertRefused(self.run_with("red", C1="failure", C2="failure"), "mudou depois da aprovacao")
        self.write(SPEC, DEMAND)
        self.red_ok()
        self.write(SPEC, DEMAND + "mudou\n")
        self.assertRefused(self.run_with("verify", C1="passed", C2="passed"), "mudou depois da aprovacao")

    def test_spec_que_reescreve_produto_nao_chega_a_pessoa(self):
        demand = ("- **R1:** Só o administrador exclui.\n  - vale para loja com < 5 pessoas\n- **R2:** y\n"
                  "# cobre: R1\nCenário: C1 - a\n  Então nega\n\nCenário: C2 - b\n")
        self.write(".claude/features/f1.md", demand)
        for old, new, item in (("Só o administrador", "Qualquer pessoa", "R1"), ("< 5", "> 5", "R1"),
                               ("Então nega", "Então permite", "C1"), ("C2 - b", "C2 - c", "C2"),
                               ("- **R2:** y\n", "- **R2:** y\n- **R1:** outra versão\n", "R1")):
            self.write(SPEC, demand.replace(old, new))
            result = self.gate("set", "f1", "status=waiting_hard_break_1")
            self.assertRefused(result, "mudou o texto de Produto")
            self.assertIn(f" - {item}\n", result[1])
            self.assertEqual(self.state()["status"], "running")
        self.write(SPEC, demand.replace("< 5", "<  **5**").replace("# cobre: R1\n", "")
                   + "  # cobre: R1\nCenário: CT1 - da Engenharia\n  Então z\n- Já atendido: C2 (motivo)\n")
        code, out = self.gate("set", "f1", "status=waiting_hard_break_1")
        self.assertEqual(code, 0, out)

    def test_red_recusa_demanda_alterada_depois_da_aprovacao(self):
        self.approve()
        self.write(".claude/features/f1.md", DEMAND.replace("**R1:** x", "**R1:** outra"))
        self.assertRefused(self.run_with("red", C1="failure", C2="failure"), "mudou o texto de Produto")

    def test_quebra_de_linha_do_windows_nao_invalida_a_aprovacao(self):
        self.approve()
        self.write(SPEC, DEMAND.replace("\n", "\r\n"))
        code, out = self.run_with("red", C1="failure", C2="failure")
        self.assertEqual(code, 0, out)

    def test_so_aprovado_sozinho_registra(self):
        self.gate("set", "f1", "status=waiting_hard_break_1")
        for text in ("Não está aprovado", "Aprovado, mas mude o R1", "Ajustar: x", "diga Aprovado"):
            self.say(text)
            self.assertIsNone(self.state()["spec_approved"], text)
        code, out = self.say(" aprovado.\n")
        self.assertEqual(code, 0)
        self.assertIn("registrado", out)
        self.assertIsNotNone(self.state()["spec_approved"])

    def test_aprovado_fora_do_hard_break_1_nao_registra(self):
        self.say("Aprovado")
        self.assertIsNone(self.state()["spec_approved"])
        self.gate("set", "f1", "status=waiting_hard_break_1")
        self.git("switch", "-qc", "claude/project-thread-x1")
        self.say("Aprovado")
        self.assertIsNotNone(self.state()["spec_approved"], "a branch nao pode importar: na nuvem ela nao e feat/ID")

    def test_varias_specs_esperando_exigem_o_id(self):
        self.gate("init", "f2")
        self.write(".claude/features/f2.md", DEMAND)
        self.write(".claude/features/f2/spec.md", DEMAND)
        for f in ("f1", "f2"):
            self.gate("set", f, "status=waiting_hard_break_1")
        self.assertIn("mais de uma demanda", self.say("Aprovado")[1])
        self.assertIsNone(self.state()["spec_approved"])
        self.say("Aprovado f9")
        self.assertIsNone(self.state()["spec_approved"])
        self.assertIn("f2 aprovado", self.say("Aprovado f2")[1])
        self.assertIsNone(self.state()["spec_approved"])
        self.assertIn("f1 aprovado", self.say("Aprovado f1 e f2")[1])

    def test_sessao_com_repositorios_lado_a_lado(self):
        self.gate("set", "f1", "status=waiting_hard_break_1")
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as pai:
            self.root = self.root.rename(Path(pai) / "projeto")
            self.env["CLAUDE_PROJECT_DIR"] = pai
            self.assertIn("f1 aprovado", self.say("Aprovado")[1])
            self.assertIsNotNone(self.state()["spec_approved"])

    def test_set_nao_aprova_a_spec(self):
        self.assertRefused(self.gate("set", "f1", "spec_approved=abc"), "valor nao permitido")

    def test_hook_impede_editar_o_estado(self):
        path = str(self.root / ".claude/features/f1/state.json")
        code, out = self.gate("hook", stdin={"tool_name": "Edit", "tool_input": {"file_path": path}})
        self.assertEqual(code, 2, out)

    def test_prompt_nunca_impede_a_conversa(self):
        self.write(".claude/features/f1/state.json", "{quebrado")
        self.assertEqual(self.say("Aprovado")[0], 0)
        (self.root / ".claude/stack.json").unlink()
        self.assertEqual(self.say("Aprovado"), (0, ""))

    def test_approve_sem_hook_destrava_mas_avisa_no_verify(self):
        self.assertRefused(self.gate("approve", "f1"), "so ha o que aprovar")
        self.gate("set", "f1", "status=waiting_hard_break_1")
        self.gate("approve", "f1")
        self.assertEqual(self.run_with("red", C1="failure", C2="failure")[0], 0)
        self.assertIn("registrado pelo agente", self.run_with("verify", C1="passed", C2="passed")[1])

    def test_approve_nao_rebaixa_a_aprovacao_da_pessoa(self):
        self.gate("set", "f1", "status=waiting_hard_break_1")
        self.say("Aprovado")
        self.gate("approve", "f1")
        self.assertEqual(self.state()["approved_by"], "pessoa")

    # ---------- revisao de seguranca ----------

    def review(self, agent="babaai:security-reviewer", fid="f1"):
        return self.gate("hook", stdin={"agent_type": agent, "tool_name": "Bash", "tool_input": {
            "command": f'python "{GATE.as_posix()}" diff {fid}'}})

    def deliver(self):
        return self.gate("set", "f1", "status=waiting_hard_break_2")

    def report(self, verdict="`aprovado`"):
        """Relatorio da ultima revisao. Sem revisao ainda, o codigo fica vazio."""
        code = (self.state()["security_review"] or {"code": ""})["code"][:12]
        self.write(".claude/features/f1/security.md", f"**Veredito:** {verdict}\n\n**Código revisado:** `{code}`\n")

    def test_entrega_recusada_sem_revisao(self):
        self.report()
        self.assertRefused(self.deliver(), "falta a revisao de seguranca")
        self.assertEqual(self.state()["status"], "running")

    def test_revisao_do_agente_separado_libera(self):
        self.assertEqual(self.review()[0], 0)
        self.assertRefused(self.deliver(), "security.md")
        self.report()
        code, out = self.deliver()
        self.assertEqual(code, 0, out)
        self.assertIn("feita por: security-reviewer", out)
        self.assertNotIn("ATENCAO", out)

    def test_revisao_reprovada_barra_a_entrega(self):
        self.review()
        for verdict, why in (("`reprovado`", "reprovou o codigo"), ("reprovado, 1 achado alto", "reprovou o codigo"),
                             ("`aprovado` ou `reprovado`", "reprovou o codigo"), ("não aprovado", "nao tem a linha"),
                             ("", "nao tem a linha")):
            self.report(verdict)
            self.assertRefused(self.deliver(), why)
            self.assertEqual(self.state()["status"], "running")
        self.report()
        code, out = self.deliver()
        self.assertEqual(code, 0, out)

    def test_relatorio_de_rodada_anterior_nao_libera(self):
        self.write("src/main/A.java", "um\n")
        self.review()
        self.report()
        self.write("src/main/A.java", "dois\n")
        self.review()  # leu o diff e caiu antes de entregar o relatorio
        self.assertRefused(self.deliver(), "nao e da ultima revisao")
        self.report()
        code, out = self.deliver()
        self.assertEqual(code, 0, out)

    def test_diff_mostra_o_codigo_que_o_relatorio_cita(self):
        self.write("src/main/A.java", "um\n")
        self.review()
        line = f"Código revisado: {self.state()['security_review']['code'][:12]}\n"
        self.assertTrue(self.gate("diff", "f1")[1].startswith(line))
        self.assertIn(line, self.gate("review", "f1")[1])

    def test_outro_agente_nao_registra_revisao(self):
        self.review(agent="babaai:feature-builder")
        self.review(agent="security-reviewer")
        self.gate("diff", "f1")
        self.assertIsNone(self.state()["security_review"])

    def test_revisao_na_mesma_sessao_destrava_mas_avisa(self):
        self.gate("review", "f1")
        self.report()
        code, out = self.deliver()
        self.assertEqual(code, 0, out)
        self.assertIn("ATENCAO: a revisao nao foi feita por um agente separado", out)

    def test_review_nao_rebaixa_a_do_agente(self):
        self.review()
        self.gate("review", "f1")
        self.assertEqual(self.state()["security_review"]["by"], "security-reviewer")

    def test_codigo_alterado_depois_da_revisao_avisa(self):
        self.write("src/main/A.java", "um\n")
        self.review()
        self.report()
        self.write(NEW_IT, "teste\nmais\n")
        self.assertNotIn("ATENCAO", self.deliver()[1])
        self.write("src/main/A.java", "um\r\n")
        self.assertNotIn("ATENCAO", self.deliver()[1])
        self.write("src/main/A.java", "dois\n")
        self.assertIn("o codigo mudou depois da revisao", self.deliver()[1])

    def test_dispensa_so_vale_escrita_na_spec(self):
        self.write(SPEC, DEMAND + "- **Revisão de segurança:** `obrigatória`, por endpoint. Não pode ser dispensada\n")
        self.assertRefused(self.deliver(), "falta a revisao")
        self.write(SPEC, DEMAND + "- **Revisão de segurança:** `dispensada`, só texto\n")
        code, out = self.deliver()
        self.assertEqual(code, 0, out)
        self.assertIn("dispensada pela spec", out)

    def test_revisor_com_id_inexistente_e_bloqueado(self):
        self.assertEqual(self.review(fid="f9")[0], 2)

    # ---------- Red ----------

    def test_red_recusa_cenario_que_ja_passa(self):
        self.approve()
        self.assertRefused(self.run_with("red", C1="failure", C2="passed"), "C2: ja passa")

    def test_red_recusa_erro_de_execucao(self):
        self.approve()
        self.assertRefused(self.run_with("red", C1="failure", C2="error"), "C2: erro de execucao")

    def test_red_aceita_ja_atendido_na_spec(self):
        self.write(SPEC, DEMAND + "- Já atendido: C2 (existe desde a f0)\n")
        self.approve()
        self.assertEqual(self.run_with("red", C1="failure", C2="passed")[0], 0)
        self.assertIn("sem nunca ter falhado: C2", self.run_with("verify", C1="passed", C2="passed")[1])

    def test_cs_pode_passar_no_red_mas_aparece_no_verify(self):
        self.write(SPEC, DEMAND + "Cenário: CS1 - negado\n")
        self.approve()
        self.assertEqual(self.run_with("red", C1="failure", C2="failure", CS1="passed")[0], 0)
        self.assertIn("sem nunca ter falhado: CS1", self.run_with("verify", C1="passed", C2="passed", CS1="passed")[1])

    def test_novo_red_depois_de_ajuste_aceita_o_que_ja_foi_provado(self):
        self.red_ok()
        self.write(SPEC, DEMAND + "Cenário: CT1 - novo\n")
        self.write(NEW_IT, "teste\noutro\n")
        self.commit()
        self.approve()
        code, out = self.run_with("red", C1="passed", C2="passed", CT1="failure")
        self.assertEqual(code, 0, out)

    # ---------- testes que ja existiam ----------

    def test_verify_recusa_teste_antigo_apagado(self):
        self.red_ok()
        (self.root / UNIT).unlink()
        self.assertRefused(self.run_with("verify", C1="passed", C2="passed"), "teste existente apagado")

    def test_verify_lista_teste_antigo_que_perdeu_linhas(self):
        self.red_ok()
        self.write(UNIT, "um\n")
        self.commit()
        code, out = self.run_with("verify", C1="passed", C2="passed")
        self.assertEqual(code, 0, out)
        self.assertIn(f"{UNIT} (-1)", out)

    def test_verify_recusa_teste_antigo_desligado(self):
        self.red_ok()
        self.write(UNIT, "um\n@Disabled\ndois\n")
        self.assertRefused(self.run_with("verify", C1="passed", C2="passed"), "desligado")

    def test_verify_aceita_caso_novo_em_teste_antigo(self):
        self.red_ok()
        self.write(UNIT, "um\ndois\ntres\n")
        code, out = self.run_with("verify", C1="passed", C2="passed")
        self.assertEqual(code, 0, out)

    def test_red_recusa_aceite_de_outra_feature_apagado(self):
        (self.root / OLD_IT).unlink()
        self.commit()
        self.approve()
        self.assertRefused(self.run_with("red", C1="failure", C2="failure"), OLD_IT)

    def test_retirada_prevista_na_spec_e_aceita_sem_novo_red(self):
        self.red_ok()
        (self.root / UNIT).unlink()
        self.write(SPEC, DEMAND + f"- Teste existente retirado: `{UNIT}` (regra mudou)\n")
        self.approve()
        code, out = self.run_with("verify", C1="passed", C2="passed")
        self.assertEqual(code, 0, out)
        self.assertIn(UNIT, out)

    def test_stack_antigo_sem_test_globs_avisa(self):
        del self.cfg["test_globs"]
        self.write(".claude/stack.json", json.dumps(self.cfg))
        self.commit()
        self.approve()
        self.assertIn("AVISO", self.run_with("red", C1="failure", C2="failure")[1])


if __name__ == "__main__":
    unittest.main()
