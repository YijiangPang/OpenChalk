"""Build a single-file OpenChalk CLI and MCP server with only the standard library."""

import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def build(target: Path) -> None:
    package = ROOT / "src" / "openchalk"
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as app:
        app.writestr("__main__.py", "from openchalk.cli import main\nraise SystemExit(main())\n")
        app.write(ROOT / "LICENSE", "LICENSE")
        for module in sorted(package.glob("*.py")):
            app.write(module, f"openchalk/{module.name}")


if __name__ == "__main__":
    output = Path.cwd() / "openchalk.pyz"
    build(output)
    print(output)
