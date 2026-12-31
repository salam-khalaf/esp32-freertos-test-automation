import os
from pathlib import Path
import select
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class RunnerTests(unittest.TestCase):
    def setUp(self):
        results = tempfile.TemporaryDirectory()
        self.addCleanup(results.cleanup)
        self.output = Path(results.name)

    def start_board(self, *flags):
        board = subprocess.Popen(
            [sys.executable, str(ROOT / "host/virtual_board.py"), *flags],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )

        def cleanup():
            board.terminate()
            try:
                board.communicate(timeout=3)
            except subprocess.TimeoutExpired:
                board.kill()
                board.communicate()

        self.addCleanup(cleanup)
        self.assertTrue(select.select([board.stdout], [], [], 3)[0], "no PTY announced")
        path = board.stdout.readline().strip()
        self.assertTrue(path.startswith("/dev/pts/"), path)
        return path

    def run_case(self, port, profile="nominal", timeout="12s"):
        env = os.environ.copy()
        env["XDG_RUNTIME_DIR"] = str(self.output)
        result = subprocess.run(
            ["bash", str(ROOT / "scripts/run_tests.sh"), "--port", port, "--case", profile,
             "--timeout", timeout, "--out", str(self.output)],
            capture_output=True, text=True, timeout=16, env=env,
        )
        logs = list(self.output.glob("*/test.log"))
        self.assertEqual(len(logs), 1, result.stdout + result.stderr)
        return result.returncode, logs[0].read_text()

    def test_nominal(self):
        code, log = self.run_case(self.start_board())
        self.assertEqual(code, 0, log)
        self.assertIn("PASS nominal", log)

    def test_timeout_detection_and_recovery(self):
        code, log = self.run_case(self.start_board(), "dropout")
        self.assertEqual(code, 0, log)
        self.assertIn("no samples during the 0.300 s post-ACK window", log)
        self.assertEqual(log.count("adc_raw="), 12, log)
        self.assertIn("PASS dropout", log)

    def test_missing_port(self):
        code, log = self.run_case("/dev/does-not-exist")
        self.assertEqual(code, 2, log)
        self.assertIn("serial device is required", log)

    def test_runner_deadline(self):
        code, log = self.run_case(self.start_board("--unresponsive"), timeout="0.35s")
        self.assertEqual(code, 124, log)
        self.assertIn("overall test deadline exceeded", log)

    def test_rejects_dropouts_during_normal_stream(self):
        code, log = self.run_case(self.start_board("--skip-sample"))
        self.assertEqual(code, 1, log)
        self.assertIn("sequence gap", log)

    def test_rejects_streaming_during_pause(self):
        code, log = self.run_case(self.start_board("--ignore-pause"), "dropout")
        self.assertEqual(code, 1, log)
        self.assertIn("sample received while acquisition was paused", log)


if __name__ == "__main__":
    unittest.main()
