"""Check the offline CI self-test from outside the checkout."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

DEMO = Path(__file__).resolve().parents[1] / "examples/text/ci/demo.py"


class ExportDemo(unittest.TestCase):
    def test_demo_is_synthetic_and_accepts_no_inputs(self):
        with tempfile.TemporaryDirectory(prefix="ci demo ") as tmp:
            for args, code in (([], 0), (["PRIVATE"], 2)):
                proc = subprocess.run([sys.executable, "-IB", DEMO, *args], cwd=tmp,
                                      env=dict(os.environ, TMPDIR=tmp, QC_TASKS="PRIVATE",
                                               QC_MIN_PASSED="0", QC_CANDIDATE_SHA256="PRIVATE"),
                                      capture_output=True, text=True, timeout=60)
                self.assertEqual(proc.returncode, code, proc.stderr)
                self.assertNotIn("PRIVATE", proc.stdout + proc.stderr)
                self.assertFalse(list(Path(tmp).iterdir()))
                if code:
                    self.assertFalse(proc.stdout)
                else:
                    self.assertFalse(proc.stderr)
                    for label in ("BLOCK", "PASS", "INVALID", "Self-test passed", "check.py"):
                        self.assertIn(label, proc.stdout)
