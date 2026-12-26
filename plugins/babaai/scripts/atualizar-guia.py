"""Copia a skill de Produto para dentro do guia. Rode sempre que mudar o SKILL.md:

    python plugins/babaai/scripts/atualizar-guia.py
"""
import html
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GUIA = ROOT / "docs" / "guia-squad-babaai.html"
SKILL = ROOT / "skills" / "babaai-prd-to-feature" / "SKILL.md"
INICIO, FIM = "<!-- skill:inicio -->", "<!-- skill:fim -->"

guia = GUIA.read_text(encoding="utf-8")
antes, resto = guia.split(INICIO)
_, depois = resto.split(FIM)
texto = html.escape(SKILL.read_text(encoding="utf-8").strip(), quote=False)
novo = f'{antes}{INICIO}<pre class="skill"><code id="skill-md">{texto}</code></pre>{FIM}{depois}'
GUIA.write_bytes(novo.encode("utf-8"))
print("guia atualizado" if novo != guia else "guia ja estava em dia")
