"""Local launcher preferences and calibration keyboard selection."""

import json
import os
from pathlib import Path
import tempfile
import tkinter as tk
from tkinter import messagebox, ttk

SIDES = {"w": "Bijela", "b": "Crna", "r": "Nasumična"}


class Settings:
    def __init__(self, path=None):
        config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
        self.path = path or config / "voice-chess" / "settings.json"
        try:
            self.data = json.loads(self.path.read_text())
            if not isinstance(self.data, dict):
                self.data = {}
        except (OSError, ValueError):
            self.data = {}

    def update(self, **changes):
        data = self.data | changes
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", dir=self.path.parent, delete=False) as file:
            temp = Path(file.name)
            try:
                json.dump(data, file, indent=2)
                file.flush()
                temp.replace(self.path)
            finally:
                temp.unlink(missing_ok=True)
        self.data = data


def has_calibration_keys(device):
    from evdev import ecodes

    required = {ecodes.KEY_UP, ecodes.KEY_DOWN, ecodes.KEY_LEFT, ecodes.KEY_RIGHT,
                ecodes.KEY_M, ecodes.KEY_Q}
    return required.issubset(device.capabilities().get(ecodes.EV_KEY, ()))


def keyboards():
    """Return (name, identity, open path) for readable full keyboards."""
    from evdev import InputDevice, list_devices

    aliases = {}
    for folder in ("by-id", "by-path"):
        for link in sorted(Path("/dev/input", folder).glob("*-event-kbd")):
            aliases.setdefault(str(link.resolve()), str(link))

    result = []
    for path in sorted(list_devices()):
        try:
            device = InputDevice(path)
            try:
                name = device.name
                if ("system control" not in name.lower()
                        and "consumer control" not in name.lower()
                        and has_calibration_keys(device)):
                    identity = aliases.get(path)
                    result.append((name, identity, identity or path))
            finally:
                device.close()
        except OSError:
            continue
    return result


def choose_keyboard(parent, settings, *, change=False):
    devices = keyboards()
    saved = settings.data.get("keyboard")
    matches = [device for device in devices if saved and device[1] == saved]
    if not change and len(matches) == 1:
        return matches[0][2]
    if not devices:
        messagebox.showwarning("Tipkovnica", "Spoji tipkovnicu sa strelicama, M i Q te provjeri dozvole za /dev/input.",
                               parent=parent)
        return None

    window = tk.Toplevel(parent)
    window.title("Odaberi tipkovnicu")
    if parent.winfo_viewable():
        window.transient(parent)
    window.grab_set()
    prompt = "Spremljena tipkovnica nije dostupna." if saved and not matches else "Odaberi tipkovnicu za kalibraciju."
    ttk.Label(window, text=prompt).pack(padx=16, pady=(16, 8))
    choices = tk.Listbox(window, width=76, height=min(len(devices), 8), exportselection=False)
    for name, identity, path in devices:
        choices.insert(tk.END, f"{name}   ·   {Path(identity or path).name}")
    choices.pack(fill="both", expand=True, padx=16)
    choices.selection_set(devices.index(matches[0]) if matches else 0)
    result = None

    def select(_event=None):
        nonlocal result
        selection = choices.curselection()
        if not selection:
            return
        name, identity, path = devices[selection[0]]
        try:
            settings.update(keyboard=identity, keyboard_name=name if identity else None)
        except OSError as exc:
            messagebox.showerror("Postavke", str(exc), parent=window)
            return
        if not identity:
            messagebox.showinfo("Tipkovnica", "Taj uređaj nema stabilnu putanju. Odabir vrijedi za ovu kalibraciju.",
                                parent=window)
        result = path
        window.destroy()

    buttons = ttk.Frame(window)
    buttons.pack(pady=12)
    ttk.Button(buttons, text="Odaberi", command=select).pack(side="left", padx=4)
    ttk.Button(buttons, text="Odustani", command=window.destroy).pack(side="left", padx=4)
    choices.bind("<Double-Button-1>", select)
    window.bind("<Return>", select)
    window.bind("<Escape>", lambda _event: window.destroy())
    choices.focus_set()
    parent.wait_window(window)
    return result


def match_setup(parent, settings):
    from bot_engine import difficulty_to_elo

    window = tk.Toplevel(parent)
    window.title("Nova partija")
    if parent.winfo_viewable():
        window.transient(parent)
    window.grab_set()
    frame = ttk.Frame(window, padding=18)
    frame.pack(fill="both", expand=True)
    remembered = settings.data.get("remember_match", False)
    saved_side = settings.data.get("side") if remembered else None
    saved_level = settings.data.get("level") if remembered else None
    side = tk.StringVar(value=SIDES.get(saved_side if isinstance(saved_side, str) else "w", SIDES["w"]))
    level = tk.StringVar(value=str(saved_level if type(saved_level) is int and saved_level in range(1, 11) else 5))
    remember = tk.BooleanVar(value=remembered)
    elo = tk.StringVar()

    def update_elo(*_args):
        elo.set(f"≈ {difficulty_to_elo(int(level.get()))} Elo")

    level.trace_add("write", update_elo)
    update_elo()
    ttk.Label(frame, text="Boja").grid(row=0, column=0, sticky="w")
    ttk.Combobox(frame, textvariable=side, values=list(SIDES.values()), state="readonly").grid(row=0, column=1, sticky="w")
    ttk.Label(frame, text="Težina (1–10)").grid(row=1, column=0, sticky="w", pady=8)
    ttk.Combobox(frame, textvariable=level, values=list(range(1, 11)), width=4, state="readonly").grid(row=1, column=1, sticky="w")
    ttk.Label(frame, textvariable=elo).grid(row=1, column=2, sticky="w")
    ttk.Checkbutton(frame, text="Zapamti boju i težinu", variable=remember).grid(row=2, column=0, columnspan=3, sticky="w")
    ttk.Label(frame, text="Postavi figure na početna polja, isprazni utore i\npostavi nosač na sjecište d4/e4/d5/e5.",
              justify="left").grid(row=3, column=0, columnspan=3, pady=14, sticky="w")
    result = None

    def start():
        nonlocal result
        color = next(code for code, label in SIDES.items() if label == side.get())
        difficulty = int(level.get())
        keep = remember.get()
        try:
            settings.update(remember_match=keep, side=color if keep else None,
                            level=difficulty if keep else None)
        except OSError as exc:
            messagebox.showerror("Postavke", str(exc), parent=window)
            return
        result = color, difficulty
        window.destroy()

    ttk.Button(frame, text="Pokreni partiju", command=start).grid(row=4, column=0, sticky="w")
    ttk.Button(frame, text="Odustani", command=window.destroy).grid(row=4, column=1, sticky="w")
    window.bind("<Escape>", lambda _event: window.destroy())
    parent.wait_window(window)
    return result
