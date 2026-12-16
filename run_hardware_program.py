"""Supervise a terminal program and reset GPIO after its process has exited."""

import os
from pathlib import Path
import signal
import subprocess
import sys
import time

from physical_hardware import force_gpio_output_low_with_pinctrl


def run_program(program, *arguments, lock_fd=None):
    stop_signal = None

    def request_stop(signum, _frame):
        nonlocal stop_signal
        stop_signal = signum

    signals = (signal.SIGHUP, signal.SIGTERM, signal.SIGINT)
    previous = {sig: signal.signal(sig, request_stop) for sig in signals}
    child = None
    result = 1
    try:
        options = {}
        if lock_fd is not None:
            options = {"pass_fds": (lock_fd,), "env": os.environ | {"VOICE_CHESS_LOCK_FD": str(lock_fd)}}
        child = subprocess.Popen([sys.executable, "-u", str(program), *arguments], **options)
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
            if os.getenv("VOICE_CHESS_FAKE_HARDWARE") != "1":
                try:
                    force_gpio_output_low_with_pinctrl()
                except Exception as exc:
                    print(f"ERROR: GPIO cleanup failed: {exc}", file=sys.stderr)
                    result = 1
        finally:
            for sig, handler in previous.items():
                signal.signal(sig, handler)
    return result if result >= 0 else 128 - result


def run_exclusive(program, *arguments):
    """Keep the per-user board lock until the child and GPIO cleanup finish."""
    if os.name == "nt":
        return run_program(program, *arguments, lock_fd=None)
    import fcntl

    path = Path("/tmp") / f"voice-chess-gpio-{os.getuid()}.lock"
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("Chess or calibration is already using the board.", file=sys.stderr)
            return 4
        # The child inherits the lock if the supervisor unexpectedly dies.
        return run_program(program, *arguments, lock_fd=fd)
    finally:
        os.close(fd)


def run_entrypoint(program, main):
    """Route manually launched hardware programs through the same supervisor."""
    from physical_hardware import install_exit_signal_handlers

    if os.name != "nt":
        try:
            os.fstat(int(os.environ["VOICE_CHESS_LOCK_FD"]))
        except (KeyError, ValueError, OSError):
            return run_exclusive(Path(program).resolve(), *sys.argv[1:])
        install_exit_signal_handlers()
    return main()


if __name__ == "__main__":
    raise SystemExit(run_exclusive(sys.argv[1], *sys.argv[2:]))
