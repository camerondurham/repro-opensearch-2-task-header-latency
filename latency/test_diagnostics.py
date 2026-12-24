"""Bound the work needed to reject a bad launch or mismatched run count."""
from pathlib import Path
import tempfile
import unittest

from backports import ROOT, read_runs
from local import log_tail


class DiagnosticsTest(unittest.TestCase):
    def test_log_tail(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "console.log"
            path.write_bytes(b"")
            self.assertEqual(log_tail(path), "")
            path.write_bytes(b"\xfffailure")
            self.assertEqual(log_tail(path), "\ufffdfailure")
            # The byte boundary splits a character but the reported suffix is intact.
            text = "界" * 3000 + "failed"
            path.write_text(text, encoding="utf-8")
            self.assertEqual(log_tail(path), text[-2000:])

    def test_extra_records_are_still_rejected(self):
        with self.assertRaisesRegex(RuntimeError, "Unexpected additional runs"):
            read_runs(ROOT / "results/backports", 1)
