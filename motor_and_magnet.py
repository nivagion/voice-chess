"""Tk calibration using the original motor_and_magnet.py key map and timing."""

import argparse
import os
import select
import signal
import threading
import tkinter as tk
from time import monotonic, sleep
from tkinter import messagebox, ttk

from evdev import InputDevice, ecodes

from physical_config import (
    DIR1_PIN, DIR1_START_STATE, DIR2_PIN, DIR2_START_STATE,
    MAGNET_PIN, MAGNET_START_STATE, STEP1_PIN, STEP1_START_STATE,
    STEP2_PIN, STEP2_START_STATE,
)
from physical_hardware import force_gpio_output_low_with_pinctrl
from run_hardware_program import run_entrypoint
from touch_ui import configure_touch, size_window
from voice_chess_settings import Settings, choose_keyboard, has_calibration_keys


STEP_DELAY = 0.0017
dir1 = step1 = dir2 = step2 = magnet = None


def initialize_gpio():
    from gpiozero import OutputDevice

    global dir1, step1, dir2, step2, magnet
    dir1 = OutputDevice(DIR1_PIN, initial_value=DIR1_START_STATE)
    step1 = OutputDevice(STEP1_PIN, initial_value=STEP1_START_STATE)
    dir2 = OutputDevice(DIR2_PIN, initial_value=DIR2_START_STATE)
    step2 = OutputDevice(STEP2_PIN, initial_value=STEP2_START_STATE)
    magnet = OutputDevice(MAGNET_PIN, initial_value=MAGNET_START_STATE)


def quit_cleanly():
    print("Resetting pins to startup state...")
    errors = []
    devices = [magnet, step1, step2, dir1, dir2]
    for device in devices:
        if device is not None:
            try:
                device.off()
            except Exception as exc:
                errors.append(str(exc))
    for device in devices:
        if device is not None:
            try:
                device.close()
            except Exception as exc:
                errors.append(str(exc))
    try:
        force_gpio_output_low_with_pinctrl()
    except Exception as exc:
        errors.append(str(exc))
    if errors:
        raise RuntimeError("GPIO cleanup errors: " + "; ".join(errors))
    print("GPIO pins forced to output-low. Exiting.")


# Original priority and DIR1/DIR2 states, in that order.
DIRECTIONS = {
    ecodes.KEY_UP: (False, True, "Gore"),
    ecodes.KEY_DOWN: (True, False, "Dolje"),
    ecodes.KEY_RIGHT: (False, False, "Desno"),
    ecodes.KEY_LEFT: (True, True, "Lijevo"),
}


def jog(keyboard, stop, state, *, fake):
    held = set()
    last_step_time = 0
    while not stop.is_set():
        if select.select([keyboard], [], [], 0)[0]:
            for event in keyboard.read():
                if event.type != ecodes.EV_KEY:
                    continue
                if event.code in DIRECTIONS:
                    if event.value == 1:
                        held.add(event.code)
                    elif event.value == 0:
                        held.discard(event.code)
                elif event.code == ecodes.KEY_M and event.value == 1:
                    state["magnet"] = not state["magnet"]
                    if not fake:
                        magnet.value = state["magnet"]
                elif event.code == ecodes.KEY_Q and event.value == 1:
                    stop.set()
                    return

        direction = next((DIRECTIONS[key] for key in DIRECTIONS if key in held), None)
        state["direction"] = direction[2] if direction else "Miruje"
        now = monotonic()
        if direction and now - last_step_time >= STEP_DELAY and not stop.is_set():
            last_step_time = now
            if not fake:
                dir1.value, dir2.value = direction[:2]
                step1.on()
                step2.on()
            sleep(STEP_DELAY)
            if not fake:
                step1.off()
                step2.off()
        sleep(0.0002)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--keyboard")
    args = parser.parse_args()
    fake = os.getenv("VOICE_CHESS_FAKE_HARDWARE") == "1"
    root = tk.Tk()
    configure_touch(root)
    size_window(root, height=540)
    root.title("Kalibracija magneta")
    root.withdraw()
    path = args.keyboard or choose_keyboard(root, Settings())
    if not path:
        root.destroy()
        return 5

    keyboard = worker = None
    initialized = False
    stop = threading.Event()
    state = {"magnet": False, "direction": "Miruje", "error": None}

    def run():
        try:
            jog(keyboard, stop, state, fake=fake)
        except Exception as exc:
            state["error"] = exc
        finally:
            stop.set()

    def refresh():
        direction = state["direction"]
        magnet_status = "uključen" if state["magnet"] else "isključen"
        status.set(f"Magnet: {magnet_status}")
        if stop.is_set():
            root.quit()
        else:
            root.after(15, refresh)

    try:
        try:
            keyboard = InputDevice(path)
            if not has_calibration_keys(keyboard):
                raise ValueError("Odabrani uređaj nema potrebne kalibracijske tipke.")
        except (OSError, ValueError) as exc:
            messagebox.showerror("Tipkovnica nije dostupna", str(exc), parent=root)
            return 5

        frame = ttk.Frame(root, padding=18)
        frame.pack(fill="both", expand=True)
        status = tk.StringVar()
        ttk.Label(frame, text=keyboard.name, font=("Sans", 14)).pack(anchor="w")
        if fake:
            ttk.Label(frame, text="Simulacija").pack(anchor="w")
        ttk.Label(frame, justify="left", text=(
            "Strelice — pomakni nosač\n"
            "M — uključi ili isključi magnet"
        ), wraplength=540).pack(anchor="w", pady=18)
        ttk.Label(frame, textvariable=status, font=("Sans", 22)).pack(anchor="w", pady=18)
        ttk.Button(frame, text="Završi kalibraciju", command=stop.set).pack(fill="x", pady=12)
        ttk.Button(frame, text="Kako radi?", command=lambda: messagebox.showinfo(
            "Kako radi?", "Drži strelicu za pomak nosača. M mijenja stanje magneta. "
            "Tipke odabranog uređaja rade i izvan ovog prozora. "
            "Q ili Ctrl+C završava kalibraciju. Prioritet je gore, dolje, desno, lijevo. "
            "Smjerovi su gore RA+A, dolje LA+D, desno LA+A, lijevo RA+D.",
            parent=root)).pack(fill="x", pady=8)
        root.protocol("WM_DELETE_WINDOW", stop.set)
        root.bind("<Control-c>", lambda _event: stop.set())

        if not fake:
            initialized = True
            initialize_gpio()
        worker = threading.Thread(target=run, name="calibration")
        worker.start()
        root.deiconify()
        refresh()
        if not stop.is_set():
            root.mainloop()
    finally:
        stop.set()
        try:
            if worker is not None and worker.ident is not None:
                worker.join()
            if initialized:
                for sig in (signal.SIGHUP, signal.SIGTERM, signal.SIGINT):
                    signal.signal(sig, signal.SIG_IGN)
                quit_cleanly()
        finally:
            if keyboard is not None:
                keyboard.close()
            if state["error"] is not None:
                messagebox.showerror("Kalibracija zaustavljena", str(state["error"]), parent=root)
            root.destroy()

    if state["error"] is not None:
        print(f"Calibration stopped: {state['error']}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(run_entrypoint(__file__, main))
