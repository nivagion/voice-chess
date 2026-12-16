"""Shutdown regression checks: every device and subprocess is mocked."""

import importlib.util
import os
from pathlib import Path
import signal
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

import physical_hardware as hardware
import run_hardware_program as supervisor
import viewer


class ShutdownTests(unittest.TestCase):
    def test_closing_board_window_exits_the_game(self):
        pygame = MagicMock()
        pygame.QUIT = 256
        pygame.event.get.return_value = [SimpleNamespace(type=pygame.QUIT)]
        with patch.dict("sys.modules", {"pygame": pygame}), patch.object(viewer, "_enabled", True), patch.object(viewer, "_screen", MagicMock()):
            with self.assertRaises(SystemExit):
                viewer.pump()
        pygame.display.quit.assert_called_once()
        pygame.quit.assert_called_once()

    def test_pinctrl_attempts_all_pins_after_failure(self):
        with patch.object(hardware.subprocess, "run", side_effect=[
            subprocess.CalledProcessError(1, "pinctrl"), None, None, None, None,
        ]) as run:
            with self.assertRaises(hardware.HardwareError):
                hardware.force_gpio_output_low_with_pinctrl()
        self.assertEqual([call.args[0][2] for call in run.call_args_list], ["17", "21", "24", "20", "23"])
        for call in run.call_args_list:
            self.assertEqual(call.args[0][3:], ["op", "dl", "pd"])
            self.assertTrue(call.kwargs["check"])

    def test_close_continues_after_device_failure_and_blocks_more_motion(self):
        devices = [MagicMock() for _ in range(5)]
        with patch("gpiozero.OutputDevice", side_effect=devices):
            driver = hardware.GpioHardwareDriver()
        devices[-1].off.side_effect = RuntimeError("magnet off failed")
        with patch.object(hardware, "force_gpio_output_low_with_pinctrl") as reset:
            with self.assertRaises(hardware.HardwareError):
                driver.close()
            reset.assert_called_once()
            driver.close()  # Closing twice is safe.
        for device in devices:
            device.off.assert_called_once()
            device.close.assert_called_once()
        with self.assertRaises(hardware.HardwareError):
            driver.magnet_on()

    def test_partial_initialization_closes_device_even_if_off_fails(self):
        device = MagicMock()
        device.off.side_effect = RuntimeError("off failed")
        with patch("gpiozero.OutputDevice", side_effect=[device, RuntimeError("init failed")]), patch.object(hardware, "force_gpio_output_low_with_pinctrl") as reset:
            with self.assertRaises(RuntimeError):
                hardware.GpioHardwareDriver()
        device.close.assert_called_once()
        reset.assert_called_once()

    def test_signals_trigger_exit_and_ignore_further_signals(self):
        handlers = {}
        with patch.object(hardware.signal, "signal", side_effect=lambda sig, handler: handlers.update({sig: handler})):
            hardware.install_exit_signal_handlers()
            stop = handlers[signal.SIGHUP]
            with self.assertRaises(SystemExit) as exc:
                stop(signal.SIGHUP, None)
            self.assertEqual(exc.exception.code, 128 + signal.SIGHUP)
            self.assertTrue(all(handler == signal.SIG_IGN for handler in handlers.values()))

    def test_supervisor_resets_only_after_child_exits(self):
        child = MagicMock()
        child.poll.side_effect = [None, 0, 0]
        child.returncode = 0
        events = []
        child.wait.side_effect = lambda **kwargs: events.append("wait")
        with patch.object(supervisor.signal, "signal"), patch.object(supervisor.subprocess, "Popen", return_value=child), patch.object(supervisor, "force_gpio_output_low_with_pinctrl", side_effect=lambda: events.append("reset")):
            self.assertEqual(supervisor.run_program("motor_and_magnet.py"), 0)
        self.assertEqual(events, ["wait", "reset"])

    def test_supervisor_resets_after_crash_and_reports_reset_failure(self):
        child = MagicMock()
        child.poll.return_value = -signal.SIGKILL
        child.returncode = -signal.SIGKILL
        with patch.object(supervisor.signal, "signal"), patch.object(supervisor.subprocess, "Popen", return_value=child), patch.object(supervisor, "force_gpio_output_low_with_pinctrl") as reset:
            self.assertEqual(supervisor.run_program("motor_and_magnet.py"), 137)
            reset.assert_called_once()
        with patch.object(supervisor.signal, "signal"), patch.object(supervisor.subprocess, "Popen", return_value=child), patch.object(supervisor, "force_gpio_output_low_with_pinctrl", side_effect=RuntimeError("reset failed")), patch("builtins.print"):
            self.assertEqual(supervisor.run_program("motor_and_magnet.py"), 1)

    def test_supervisor_forwards_terminal_close(self):
        handlers = {}
        child = MagicMock()
        child.poll.side_effect = [None, 0, 0]
        child.returncode = -signal.SIGTERM

        def start(*args, **kwargs):
            handlers[signal.SIGHUP](signal.SIGHUP, None)
            return child

        def register(sig, handler):
            handlers[sig] = handler
            return signal.SIG_DFL

        with patch.object(supervisor.signal, "signal", side_effect=register), patch.object(supervisor.subprocess, "Popen", side_effect=start), patch.object(supervisor, "force_gpio_output_low_with_pinctrl"):
            self.assertEqual(supervisor.run_program("motor_and_magnet.py"), 143)
        child.terminate.assert_called_once()

    def test_fake_chess_does_not_touch_gpio(self):
        child = MagicMock()
        child.poll.return_value = child.returncode = 0
        with patch.dict(os.environ, {"VOICE_CHESS_FAKE_HARDWARE": "1"}), patch.object(supervisor.signal, "signal"), patch.object(supervisor.subprocess, "Popen", return_value=child), patch.object(supervisor, "force_gpio_output_low_with_pinctrl") as reset:
            self.assertEqual(supervisor.run_program("main.py"), 0)
            reset.assert_not_called()

    def test_chess_and_calibration_share_the_supervisor_lock(self):
        if os.name == "nt":
            self.skipTest("Board lock uses Linux flock")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)

            def running_chess(*args, **kwargs):
                self.assertEqual(supervisor.run_exclusive("motor_and_magnet.py"), 4)
                return 0

            with patch.object(supervisor, "Path", return_value=path), patch.object(
                supervisor, "run_program", side_effect=running_chess,
            ):
                self.assertEqual(supervisor.run_exclusive("main.py"), 0)
            with patch.object(supervisor, "Path", return_value=path), patch.object(
                supervisor, "run_program", return_value=0,
            ):
                self.assertEqual(supervisor.run_exclusive("motor_and_magnet.py"), 0)

    def test_supervisor_kills_unresponsive_child_before_reset(self):
        handlers = {}
        child = MagicMock()
        child.poll.side_effect = [None, None, 0, 0]
        child.returncode = -signal.SIGKILL
        child.wait.side_effect = [subprocess.TimeoutExpired("child", 0.1), 0]
        events = []
        child.kill.side_effect = lambda: events.append("kill")

        def start(*args, **kwargs):
            handlers[signal.SIGHUP](signal.SIGHUP, None)
            return child

        def register(sig, handler):
            handlers[sig] = handler
            return signal.SIG_DFL

        with patch.object(supervisor.signal, "signal", side_effect=register), patch.object(supervisor.subprocess, "Popen", side_effect=start), patch.object(supervisor.time, "monotonic", side_effect=[0, 0, 6]), patch.object(supervisor, "force_gpio_output_low_with_pinctrl", side_effect=lambda: events.append("reset")):
            self.assertEqual(supervisor.run_program("motor_and_magnet.py"), 137)
        child.terminate.assert_called_once()
        self.assertEqual(events, ["kill", "reset"])

    def test_calibration_cleanup_attempts_remaining_devices(self):
        path = Path(__file__).resolve().parents[1] / "motor_and_magnet.py"
        spec = importlib.util.spec_from_file_location("magnet_calibration", path)
        module = importlib.util.module_from_spec(spec)
        # Import is now safe: GPIO initialization is guarded by __main__.
        with patch("gpiozero.OutputDevice") as output:
            spec.loader.exec_module(module)
            output.assert_not_called()
        devices = [MagicMock() for _ in range(5)]
        module.magnet, module.step1, module.step2, module.dir1, module.dir2 = devices
        devices[0].off.side_effect = RuntimeError("off failed")
        with patch.object(module.signal, "signal"), patch.object(module, "force_gpio_output_low_with_pinctrl") as reset, patch("builtins.print"):
            with self.assertRaises(RuntimeError):
                module.quit_cleanly()
            reset.assert_called_once()
        for device in devices:
            device.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
