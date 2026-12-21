"""Run the local Quick Start and developer examples against the installed API."""

import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from openchalk.mcp import _Adapter

ROOT = Path(__file__).resolve().parents[1]


class DocumentationTests(unittest.TestCase):
    def test_readme_screens_match_real_agent_pages(self):
        markdown = (ROOT / "README.MD").read_text(encoding="utf-8")
        pages = re.findall(r"^```text\n(.*?)\n^```", markdown, re.M | re.S)
        self.assertEqual(len(pages), 2)
        for page in pages:
            self.assertLessEqual(len(page.encode("utf-8")), 256)
        result = subprocess.run(
            [sys.executable, ROOT / "examples" / "07_forum_home.py"],
            capture_output=True,
            text=True,
            timeout=30,
            check=True,
        )
        self.assertEqual(result.stdout, "\n\n".join(pages) + "\n")

    def test_mcp_configuration_and_tool_list(self):
        from openchalk import __version__

        guide = (ROOT / "docs/mcp.md").read_text(encoding="utf-8")
        config = json.loads(re.search(r"^```json\n(.*?)^```", guide, re.M | re.S)[1])
        server = config["mcpServers"]["openchalk"]
        self.assertEqual(server["command"], "uvx")
        self.assertEqual(server["args"], ["openchalk", "--db", "/absolute/path/to/study.db", "mcp"])
        self.assertIn(f'"openchalk@{__version__}"', guide)
        documented = set(re.findall(r"`(forum_[a-z]+)`", guide))
        self.assertEqual(documented, set(_Adapter("study.db").schemas))

    def test_readme_and_developer_examples(self):
        for document in ("README.MD", "docs/developers.md"):
            with self.subTest(document=document), tempfile.TemporaryDirectory() as folder:
                markdown = (ROOT / document).read_text(encoding="utf-8")
                examples = re.findall(r"^```python\n(.*?)^```", markdown, re.M | re.S)
                self.assertTrue(examples)
                # Resolve source-tree PYTHONPATH before changing directory.
                env = dict(os.environ)
                if env.get("PYTHONPATH"):
                    env["PYTHONPATH"] = os.pathsep.join(
                        str(Path(x).resolve()) for x in env["PYTHONPATH"].split(os.pathsep)
                    )
                result = subprocess.run(
                    [sys.executable, "-c", "\n".join(examples)],
                    cwd=folder,
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("R", result.stdout)

    def test_local_document_links(self):
        files = [ROOT / "README.MD", ROOT / "examples/README.md", *(ROOT / "docs").glob("*.md")]
        for file in files:
            for link in re.findall(r"\]\(([^)]+)\)", file.read_text(encoding="utf-8")):
                if "://" not in link:
                    self.assertTrue((file.parent / link.split("#")[0]).exists(), (file, link))
