"""Build a deterministic, allowlisted ZIP without shipping webhooks or the scanner."""
import ast
from pathlib import Path
from zipfile import ZipFile, ZipInfo


def functions(filename, names):
    text = Path(filename).read_text()
    return "\n\n".join(ast.get_source_segment(text, node) for node in ast.parse(text).body
                      if isinstance(node, ast.FunctionDef) and node.name in names)


def build(path="Autobot.zip"):
    root = Path("chatgpt")
    scripts = "skills/autobot/scripts/"
    with ZipFile(path, "w") as archive:
        for name in (".codex-plugin/plugin.json", "skills/autobot/SKILL.md",
                     scripts+"live.py", scripts+"research.py"):
            data = (root/name).read_text()
            if name.endswith("research.py"):
                bundle = Path("local_pickup.py").read_text()
                code = "\n\n".join([
                    "import statistics, re\nfrom datetime import date, datetime, timezone\nfrom urllib.parse import urlparse",
                    functions("bot.py", {"calculate_profit"}),
                    functions("dropship.py", {"calculate_quote"}),
                    bundle[bundle.index("FACEBOOK_LOCAL_FEE_RATE ="):bundle.index("def discord_message")],
                ])
                data = data.replace("# The package builder inserts the project's calculation functions here.", code)
            entry = ZipInfo(name)
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, data)


if __name__ == "__main__":
    build()
