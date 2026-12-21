"""Give PyPI readers access to the same guide as readers of the repository."""

import re
from pathlib import Path

from setuptools import setup

root = Path(__file__).parent
readme = (root / "README.MD").read_text(encoding="utf-8")
guide = (root / "docs" / "agents.md").read_text(encoding="utf-8")

# PyPI renders the description without a repository to resolve relative links.
guide = re.sub(r"\[([^\]]+)\]\(([\w-]+\.md)\)", r"\1 (`docs/\2`)", guide)
setup(
    long_description=(
        readme.replace("](docs/agents.md)", "](#agent-guide)")
        + "\n## Agent guide\n\n<details>\n<summary>Read the guide for agents</summary>\n\n"
        + guide.removeprefix("# Agent guide\n").replace("\n## ", "\n### ")
        + "\n</details>\n"
    ),
    long_description_content_type="text/markdown",
)
