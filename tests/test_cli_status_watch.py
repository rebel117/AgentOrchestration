"""Regression tests for CLI status --watch interrupt handling.

Covers issue #1751: status --watch should exit cleanly on KeyboardInterrupt
without dumping a traceback to the terminal.
"""

import subprocess
import sys
import signal
import time

import pytest


class TestStatusWatchInterrupt:
    """Verify graceful shutdown when the watch loop receives SIGINT."""

    def test_watch_mode_exits_cleanly_on_sigint(self):
        """Run ``ao status --watch`` in a subprocess, send SIGINT,
        and assert it exits with code 130 and no traceback on stderr."""
        proc = subprocess.Popen(
            [sys.executable, "-m", "src.cli.main", "status", "--watch", "--interval", "1"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd="/mnt/y/AI/AgentOrchestration",
        )
        # Give the process a moment to enter the watch loop
        time.sleep(1.5)

        proc.send_signal(signal.SIGINT)
        stdout, stderr = proc.communicate(timeout=10)

        assert proc.returncode == 130, (
            f"Expected exit code 130 (SIGINT), got {proc.returncode}. "
            f"stderr: {stderr.decode()}"
        )
        # No Python traceback should be printed
        stderr_text = stderr.decode()
        assert "Traceback" not in stderr_text, (
            f"Unexpected traceback in stderr:\n{stderr_text}"
        )

    def test_non_watch_status_does_not_catch_interrupt(self):
        """Non-watch ``status`` should work normally (no watch loop, no special handling)."""
        result = subprocess.run(
            [sys.executable, "-m", "src.cli.main", "status"],
            capture_output=True,
            text=True,
            cwd="/mnt/y/AI/AgentOrchestration",
        )
        assert result.returncode == 0
        assert "Checking agent status" in result.stdout

    def test_watch_custom_interval(self):
        """Ensure the --interval flag is accepted without errors."""
        proc = subprocess.Popen(
            [sys.executable, "-m", "src.cli.main", "status", "--watch", "--interval", "2"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd="/mnt/y/AI/AgentOrchestration",
        )
        time.sleep(1.0)
        proc.send_signal(signal.SIGINT)
        stdout, stderr = proc.communicate(timeout=10)

        assert proc.returncode == 130
        assert "Traceback" not in stderr.decode()
