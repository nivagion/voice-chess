"""Tkinter launcher for chess, calibration and local settings."""

from pathlib import Path
import subprocess
import tkinter as tk
from tkinter import messagebox, ttk

from touch_ui import configure_touch, size_window
from voice_chess_settings import Settings, choose_keyboard, match_setup


PROJECT_DIR = Path(__file__).resolve().parent


class Launcher:
    def __init__(self, root):
        configure_touch(root)
        size_window(root, height=520)
        self.root = root
        self.settings = Settings()
        self.process = None
        self.mode = None
        root.title("Voice Chess")
        root.resizable(True, True)
        root.protocol("WM_DELETE_WINDOW", self.close)

        frame = ttk.Frame(root, padding=26)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="Voice Chess", font=("Sans", 22)).pack(anchor="w", pady=(0, 12))
        for label, action in (
            ("Nova partija", self.play),
            ("Kreni iz pozicije", lambda: self.play(custom=True)),
            ("Kalibracija magneta", self.calibrate),
            ("Settings / Postavke", self.show_settings),
            ("Zatvori", self.close),
        ):
            ttk.Button(frame, text=label, command=action, width=24).pack(fill="x", pady=4)
        self.status = tk.StringVar()
        ttk.Label(frame, textvariable=self.status, wraplength=540).pack(anchor="w", pady=(10, 0))

    def play(self, *, custom=False):
        options = match_setup(self.root, self.settings, custom=custom)
        if options:
            side, level, setup = options
            self.start("--chess", "--side", side, "--difficulty", str(level), "--setup", setup)

    def calibrate(self):
        path = choose_keyboard(self.root, self.settings)
        if path:
            self.start("--calibrate", "--keyboard", path)

    def show_settings(self):
        window = tk.Toplevel(self.root)
        window.title("Settings / Postavke")
        size_window(window, height=440)
        window.transient(self.root)
        window.grab_set()
        frame = ttk.Frame(window, padding=16)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="Preferred keyboard").pack(anchor="w")
        current = tk.StringVar()
        ttk.Label(frame, textvariable=current, wraplength=540).pack(anchor="w", pady=8)

        def refresh():
            current.set(self.settings.data.get("keyboard_name") or "Nema spremljene tipkovnice")
            window.grab_set()

        def change():
            choose_keyboard(window, self.settings, change=True)
            refresh()

        def forget():
            try:
                self.settings.update(keyboard=None, keyboard_name=None)
            except OSError as exc:
                messagebox.showerror("Postavke", str(exc), parent=window)
            refresh()

        refresh()
        for label, action in (("Change", change), ("Forget", forget), ("Zatvori", window.destroy)):
            ttk.Button(frame, text=label, command=action).pack(fill="x", pady=6)

    def start(self, option, *arguments):
        if self.process is not None:
            return
        try:
            self.process = subprocess.Popen(
                [str(PROJECT_DIR / "start_voice_chess.sh"), option, *arguments], cwd=PROJECT_DIR,
            )
        except OSError as exc:
            messagebox.showerror("Pokretanje nije uspjelo", str(exc), parent=self.root)
            return
        self.mode = option
        self.root.withdraw()
        self.root.after(150, self.check_finished)

    def check_finished(self):
        code = self.process.poll()
        if code is None:
            self.root.after(150, self.check_finished)
            return
        self.process = None
        self.root.deiconify()
        self.root.lift()
        if code == 0:
            self.status.set("Figure su vraćene." if self.mode == "--chess" else "Kalibracija je zatvorena.")
        elif code == 3:
            self.status.set("Ploča i nosač ostavljeni su u trenutnom položaju. Prije partije ih ručno vrati na početak.")
        elif code == 4:
            self.status.set("Druga partija ili kalibracija još koristi ploču.")
        elif code == 5:
            self.status.set("")
        else:
            self.status.set(f"Program je završio s kodom {code}. Provjeri log i stvarni položaj ploče i nosača.")

    def close(self):
        if self.process is None:
            self.root.destroy()


def main():
    root = tk.Tk()
    Launcher(root)
    root.mainloop()


if __name__ == "__main__":
    main()
