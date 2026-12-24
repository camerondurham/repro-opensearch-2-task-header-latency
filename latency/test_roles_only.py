"""Exercise the placement-only CLI without Java or network access."""
import csv
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import backports


class RolesOnlyTest(unittest.TestCase):
    def test_live_and_offline_do_not_need_timed_runs(self):
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / "output"
            with (backports.ROOT / "results/backports/roles.csv").open() as f:
                rows = list(csv.DictReader(f))
            with (patch("sys.argv", ["backports.py", "--roles-only", "--out", str(out),
                                     "--archive", "local.tar.gz"]),
                  patch.object(backports, "verify"), patch.object(backports, "unpack"),
                  patch.object(backports, "builds"), patch.object(backports, "roles", return_value=rows),
                  patch.object(backports, "record") as record):
                backports.main()
                record.assert_not_called()
            self.assertEqual([p.name for p in out.iterdir()], ["roles.csv"])
            with patch("sys.argv", ["backports.py", "--roles-only", "--verify", str(out)]):
                backports.main()
                rows[0]["headers"] = "0"
                (out / "roles.csv").write_text(backports.to_csv(rows))
                with self.assertRaisesRegex(RuntimeError, "Unexpected header count"):
                    backports.main()

    def test_rejects_timed_options_before_setup(self):
        for extra in (["--rounds", "1"], ["--roles"], ["--branch-builds", "a", "b", "c"]):
            with (self.subTest(extra=extra), patch("sys.argv", ["backports.py", "--roles-only", *extra]),
                  patch("sys.stderr"), self.assertRaises(SystemExit) as error):
                backports.main()
            self.assertEqual(error.exception.code, 2)
