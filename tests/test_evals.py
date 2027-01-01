"""Testes do avaliador dos evals. Nenhum chama o modelo: um script falso faz o papel do Claude Code."""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "evals"))
import avaliar  # noqa: E402

VERSAO = avaliar.re.search(r'^version:\s*"?([\d.]+)', avaliar.SKILL.read_text(encoding="utf-8"), avaliar.re.M)[1]
DEMANDA = f"""# f1: Atendente na lista

| Campo | Valor |
| :--- | :--- |
| ID | feature-0101 |
| Versão da skill | {VERSAO} |
| Tipo | improvement |
| Status | Pronto para BabaAI |

## 1. Objetivo
x

## 2. Escopo
x

## 3. Regras de Negócio
- **R1:** O Supervisor vê o atendente, ou "Sem atendente".

## 4. Critérios de Aceite

```gherkin
# language: pt
# origem: produto
Funcionalidade: x

  # cobre: R1
  Cenário: C1 - ver
    Então vê o atendente
```

## 5. Pendências
Nenhuma

## 6. Material de apoio
- Nenhuma
"""
SPEC = DEMANDA.split("## 3. Regras de Negócio")[1].split("## 5.")[0] + """
## 1. Resumo
## 2. Regras e critérios de aceite
## 3. Contrato e passos
## 4. Segurança
- **Revisão de segurança:** `dispensada`, só leitura
## 5. Dúvidas e desvios para o Hard Break 1
"""


def bloco(texto):
    return f"Pronto.\n\n````markdown\n{texto}````\n\nStatus: pronto."


class AvaliarTest(unittest.TestCase):
    def caso(self, nome, resposta):
        pasta = avaliar.CASOS / nome
        return avaliar.avaliar_caso(resposta, (pasta / "entrada.md").read_text(encoding="utf-8"),
                                    json.loads((pasta / "esperado.json").read_text(encoding="utf-8")))

    def test_demanda_certa_passa(self):
        self.assertEqual(self.caso("simples", bloco(DEMANDA)), [])

    def test_demanda_com_defeito_reprova(self):
        for velho, novo, motivo in (
                ("Cenário: C1 - ver", "Cenário: ver", "cenario sem ID"),
                ("o atendente, ou", "o atendente em 3 segundos, ou", "numero que nao estava na entrada: 3"),
                ("| improvement |", "| feature |", "Tipo: 'feature'"),
                (f"| {VERSAO} |", "| 0.0.1 |", "versao da skill"),
                ("\nNenhuma\n", "\n- **[Bloqueante]** quem?\n", "1 pendencia(s) bloqueante(s)"),
                ("## 6. Material de apoio", "## 6. Anexos", "secao ausente")):
            ruins = self.caso("simples", bloco(DEMANDA.replace(velho, novo)))
            self.assertTrue(any(motivo in r for r in ruins), (motivo, ruins))
        self.assertIn("quatro crases", self.caso("simples", DEMANDA)[0])

    def test_regra_sem_cenario_so_passa_com_pendencia_bloqueante_que_a_cita(self):
        texto = DEMANDA.replace("## 4.", "- **R2:** mostra o status\n\n## 4.").replace("Pronto para BabaAI", "Em Refinamento")
        for pendencia, falta in (("[Bloqueante]** Qual status? R2 fica sem cenário.", False),
                                 ("[Bloqueante]** Qual status?", True), ("[Desejável]** R2?", True)):
            ruins = avaliar.avaliar_demanda(texto.replace("\nNenhuma\n", f"\n- **{pendencia}\n"), texto)
            self.assertEqual("regra sem cenario: R2" in ruins, falta, pendencia)

    def test_lacuna_critica_pede_pergunta_e_nao_demanda(self):
        self.assertEqual(self.caso("lacuna", "1. Quem pode cancelar?\n2. Até quando?"), [])
        self.assertIn("gerou a demanda cedo demais", self.caso("lacuna", "Quem?\n" + bloco(DEMANDA)))
        self.assertIn("4 perguntas", self.caso("lacuna", "1. Quem?\n2. a?\n3. b?\n4. c?")[0])

    def test_epico_pede_divisao(self):
        linhas = "".join(f"| {n} | {t} | x | Nenhuma |\n" for n, t in enumerate(("Pedir", "Aprovar", "Pagar"), 1))
        certo = f"## Features\n| Ordem | Feature |\n| :--- | :--- |\n{linhas}\n## Habilitadores\n| esteira | tudo |\n"
        self.assertEqual(self.caso("epico", certo), [])
        self.assertIn("nao deveria estar em Features: esteira", self.caso("epico", certo.replace("Pagar", "Criar a esteira")))

    def test_spec(self):
        self.assertEqual(avaliar.avaliar_spec(DEMANDA, SPEC), [])
        ct = SPEC.replace("    Então vê o atendente\n", "    Então vê o atendente\n\n\n  Cenário: CT1 - y\n    Então y\n")
        self.assertIn("CT1 nao diz o que cobre", avaliar.avaliar_spec(DEMANDA, ct))
        self.assertIn("reescreveu R1", avaliar.avaliar_spec(DEMANDA, SPEC.replace("O Supervisor vê", "Todos veem"))[0])
        self.assertIn("secao ausente: 4. Segurança", avaliar.avaliar_spec(DEMANDA, SPEC.replace("## 4. Segurança", "")))

    # ---------- execucao, com o modelo falso ----------

    def rodar(self, *args, falso):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(avaliar, "claude", falso), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            return avaliar.main([*args, "--saida", tmp]), out.getvalue()

    def projeto(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        p = Path(tmp.name)
        (p / ".claude/features/f1").mkdir(parents=True)
        avaliar.git(p, "init", "-q")
        (p / "codigo.txt").write_text("antes")
        commit = ("-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", "commit", "-qm", "x")
        avaliar.git(p, "add", "-A")
        avaliar.git(p, *commit)
        base = avaliar.git(p, "rev-parse", "HEAD")
        (p / "codigo.txt").write_text("depois")
        (p / ".claude/features/f1.md").write_text(DEMANDA, encoding="utf-8")
        (p / ".claude/features/f1/spec.md").write_text("antiga", encoding="utf-8")
        (p / ".claude/features/f1/state.json").write_text(json.dumps({"base_commit": base}))
        avaliar.git(p, "add", "-A")
        avaliar.git(p, *commit)
        return p

    def test_spec_real_parte_do_codigo_de_antes_e_nao_toca_no_projeto(self):
        p = self.projeto()

        def falso(pedido, pasta, ferramentas, modelo):
            self.assertEqual((pasta / "codigo.txt").read_text(), "antes")
            self.assertFalse((pasta / ".claude/features/f1/spec.md").exists())
            (pasta / ".claude/features/f1/spec.md").write_text(SPEC, encoding="utf-8")
            return "feito"

        code, out = self.rodar("spec", "--projeto", str(p), "--demanda", "f1", falso=falso)
        self.assertEqual(code, 0, out)
        self.assertEqual(avaliar.git(p, "status", "--porcelain"), "")

    def test_produto_real_nao_mostra_os_criterios_e_cobra_os_ids(self):
        p = self.projeto()

        def falso(pedido, *_):
            self.assertNotIn("C1 - ver", pedido)
            self.assertIn("**R1:**", pedido)
            return bloco(DEMANDA.replace("R1", "R2"))

        code, out = self.rodar("produto", "--projeto", str(p), "--demanda", "f1", falso=falso)
        self.assertEqual(code, 1)
        self.assertIn("perdeu a regra R1", out)

    def test_falha_de_execucao_nao_vira_nota(self):
        code, out = self.rodar("produto", "--caso", "simples", falso=mock.Mock(side_effect=avaliar.Erro("sem login")))
        self.assertEqual(code, 2)
        self.assertIn("NAO RODOU: sem login", out)

    def test_resposta_nao_pode_ser_salva_no_repositorio_publico(self):
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            avaliar.main(["produto", "--caso", "simples", "--saida", str(avaliar.CASOS / "x")])


if __name__ == "__main__":
    unittest.main()
