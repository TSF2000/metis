"""Verify the two offline launchers without the checkout on sys.path."""
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile


class BundleTests(unittest.TestCase):
    def test_isolated_imports(self):
        builder = Path(__file__).with_name("build_node.py").resolve()
        for mode, entry in [([], "real_node"), (["--arena"], "arena_jobs")]:
            with self.subTest(entry=entry), TemporaryDirectory() as tmp:
                package = Path(tmp)/"node.zip"
                subprocess.run([sys.executable, "-B", builder, *mode, "--output", package], check=True)
                with ZipFile(package) as archive:
                    self.assertIsNone(archive.testzip())
                    for script in ("Start-Windows.cmd", "Start-Mac.command"):
                        self.assertIn((entry+".py").encode(), archive.read("ChessNode/"+script))
                    archive.extractall(tmp)
                script = "import sys; sys.path.insert(0, '.'); import real_node"
                if mode:
                    script += "; import arena_worker, arena_jobs; assert len(arena_jobs.jobs()) == 2"
                subprocess.run([sys.executable, "-B", "-I", "-S", "-c", script],
                               cwd=Path(tmp)/"ChessNode", check=True, timeout=15)
