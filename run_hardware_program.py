"""Supervise a terminal program and reset GPIO after its process has exited."""

import os
from pathlib import Path
import signal
import subprocess
import sys
import time

from physical_hardware import force_gpio_output_low_with_pinctrl


def run_program(program):
    stop_signal = None

    def request_stop(signum, _frame):
        nonlocal stop_signal
        stop_signal = signum

    signals = (signal.SIGHUP, signal.SIGTERM, signal.SIGINT)
    previous = {sig: signal.signal(sig, request_stop) for sig in signals}
    child = None
    result = 1
    try:
        child = subprocess.Popen([sys.executable, "-u", str(program)])
        deadline = None
        while child.poll() is None:
            if stop_signal is not None and deadline is None:
                try:
                    child.terminate()
                except ProcessLookupError:
                    pass
                deadline = time.monotonic() + 5
            if deadline is not None and time.monotonic() >= deadline:
                try:
                    child.kill()
                except ProcessLookupError:
                    pass
            try:
                child.wait(timeout=0.1)
            except subprocess.TimeoutExpired:
                pass
        result = child.returncode
    finally:
        # Do not touch GPIO while a child could still be issuing motor pulses.
        for sig in signals:
            signal.signal(sig, signal.SIG_IGN)
        try:
            if child is not None and child.poll() is None:
                child.kill()
                child.wait()
            fake_chess = Path(program).name == "main.py" and os.getenv("VOICE_CHESS_FAKE_HARDWARE") == "1"
            if not fake_chess:
                try:
                    force_gpio_output_low_with_pinctrl()
                except Exception as exc:
                    print(f"ERROR: GPIO cleanup failed: {exc}", file=sys.stderr)
                    result = 1
        finally:
            for sig, handler in previous.items():
                signal.signal(sig, handler)
    return result if result >= 0 else 128 - result


if __name__ == "__main__":
    raise SystemExit(run_program(sys.argv[1]))
