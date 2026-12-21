"""The offline launcher should run with the standard library alone."""

import json
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class ZipappTests(unittest.TestCase):
    def test_offline_cli_and_mcp(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))

        def run(*args, stdin="", status=0):
            result = subprocess.run(
                [sys.executable, "-I", "-S", *args],
                cwd=directory,
                capture_output=True,
                input=stdin,
                text=True,
                timeout=20,
            )
            self.assertEqual(result.returncode, status, result.stderr)
            return result.stdout

        run(ROOT / "scripts" / "build_zipapp.py")
        archive = directory / "openchalk.pyz"
        with zipfile.ZipFile(archive) as app:
            self.assertEqual(app.read("LICENSE"), (ROOT / "LICENSE").read_bytes())
            self.assertNotIn("tests", str(app.namelist()))
        self.assertIn("T1", run(archive, "--agent", "Ada", "start", "Why?"))
        run(archive, "start", "Replace the existing forum?", status=1)
        self.assertIn("R2", run(archive, "--agent", "Bo", "reply", "T1", "New evidence"))
        self.assertIn("New evidence", run(archive, "--agent", "Ada", "open", "T1"))
        ping = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
        reply = json.loads(run(archive, "mcp", stdin=json.dumps(ping) + "\n"))
        self.assertEqual(reply, {"jsonrpc": "2.0", "id": 1, "result": {}})
