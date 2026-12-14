"""Exercise the foreground launcher with a real local child, without model calls."""
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest

LAUNCH = """
from pathlib import Path
import sys
from scripts import release_package as release

directory = Path(sys.argv[1])
release.selected = lambda config: directory
release.preflight = lambda directory, config: {'files': {}}
release.check_core_schemas = lambda manifest, config: None
raise SystemExit(release.run("modeld", {"bun": sys.executable, "modeld_config": directory / "unused"}))
"""


class ReleaseStopTests(unittest.TestCase):
    def launch(self, child):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        entry = root / 'services/modeld/dist/main.js'
        entry.parent.mkdir(parents=True)
        # The test interpreter stands in for Bun, running the local fixture as Python.
        entry.write_text(child, encoding='utf-8')
        launcher = subprocess.Popen([sys.executable, '-B', '-c', LAUNCH, str(root)],
                                    cwd=Path(__file__).resolve().parents[1])
        self.addCleanup(launcher.wait, timeout=5)
        self.addCleanup(launcher.kill)
        return launcher, root

    def test_natural_child_exit_is_propagated(self):
        launcher, _ = self.launch('raise SystemExit(7)')
        self.assertEqual(launcher.wait(timeout=15), 7)

    @unittest.skipIf(os.name == 'nt', 'POSIX process group and SIGTERM')
    def test_signal_while_waiting_reaps_child_and_returns_signal_status(self):
        launcher, root = self.launch("""
import os, time
from pathlib import Path
Path('ready').write_text(str(os.getpid()))
time.sleep(30)
""")
        ready = root / 'ready'
        deadline = time.monotonic() + 15
        while not ready.exists() or not ready.stat().st_size:
            self.assertIsNone(launcher.poll())
            self.assertLess(time.monotonic(), deadline)
            time.sleep(.02)
        pid = int(ready.read_text())
        launcher.send_signal(signal.SIGTERM)
        self.assertEqual(launcher.wait(timeout=8), 143)
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)
