"""Failure boundaries for live measurements, without clocks, threads or nodes."""
from concurrent.futures import Future
import unittest
from unittest.mock import patch

import run


def completed(n):
    return dict(total=n, updated=n, batches=n, timed_out=False, failures=[], version_conflicts=0, retries={})


class FailFastTest(unittest.TestCase):
    def setUp(self):
        for name in ("connection", "tracking", "seed", "time", "txrx", "request", "ThreadPoolExecutor"):
            p = patch.object(run, name)
            p.start()
            self.addCleanup(p.stop)
        run.time.monotonic_ns.return_value = 0
        run.txrx.return_value = (0, 0)
        self.worker = Future()
        run.ThreadPoolExecutor.return_value.__enter__.return_value.submit.return_value = self.worker

    def test_failed_header_control_never_starts_probes_or_timed_task(self):
        run.request.return_value = completed(24)  # Missing stock-on usage headers.
        with self.assertRaisesRegex(RuntimeError, "Header control failed"):
            run.measure((1, 2), "job", True)
        run.request.assert_called_once()
        run.ThreadPoolExecutor.return_value.__enter__.return_value.submit.assert_not_called()

    def test_pre_task_probe_failure_prevents_submission(self):
        self.worker.set_exception(RuntimeError("failed search"))
        run.request.return_value = completed(24)
        with self.assertRaisesRegex(RuntimeError, "failed search"):
            run.measure((1, 2), "job", True, patched=True)
        run.request.assert_called_once()

    def test_probe_failure_stops_polling(self):
        def fail_during_poll(client):
            self.worker.set_exception(RuntimeError("failed search"))
            return (0, 0)

        run.txrx.side_effect = fail_during_poll
        poll = {"completed": False, "task": {"status": {"updated": 10}}}
        run.request.side_effect = [completed(24), {"task": "test"}, poll]
        with self.assertRaisesRegex(RuntimeError, "failed search"):
            run.measure((1, 2), "job", False)
        self.assertEqual(run.request.call_count, 3)

    def test_success_keeps_recovery_and_treatment(self):
        self.worker.set_result(None)
        done = {"completed": True, "task": {"status": {"updated": 2000}},
                "response": dict(completed(2000), took=123)}
        run.request.side_effect = [completed(24), {"task": "test"}, done]
        result = run.measure((1, 2), "job", True, patched=True)
        self.assertTrue(result["patched"])
        self.assertEqual(result["result"], done["response"])
        self.assertEqual([call.args for call in run.time.sleep.call_args_list], [(3,), (3,)])
