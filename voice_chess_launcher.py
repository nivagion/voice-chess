"""Desktop menu. Hardware scripts run only after an option is clicked."""

from pathlib import Path
import shlex
import subprocess
import tkinter as tk
from tkinter import messagebox


PROJECT_DIR = Path(__file__).resolve().parent


class Launcher:
    def __init__(self, root):
        self.root = root
        self.process = None
        root.title("Voice Chess")
        root.geometry("460x330")
        root.resizable(False, False)
        root.protocol("WM_DELETE_WINDOW", self.close)

        tk.Label(root, text="What would you like to do?", font=("Sans", 18)).pack(pady=(25, 16))
        tk.Button(root, text="Play Chess", font=("Sans", 16),
                  command=lambda: self.start("--chess", "Voice Chess")).pack(fill="x", padx=35, pady=6)
        tk.Button(root, text="Magnet Calibration and Testing", font=("Sans", 16),
                  command=lambda: self.start("--calibrate", "Magnet Calibration and Testing")).pack(fill="x", padx=35, pady=6)
        tk.Button(root, text="Close", font=("Sans", 14), command=self.close).pack(fill="x", padx=35, pady=6)
        tk.Label(root, text="Exit the program to return to this menu.", font=("Sans", 11)).pack(pady=12)

    def start(self, option, title):
        if self.process is not None:
            return
        command = shlex.join([str(PROJECT_DIR / "start_voice_chess.sh"), option])
        try:
            # A separate terminal process lets us wait until its script exits.
            self.process = subprocess.Popen(
                ["lxterminal", "--no-remote", f"--title={title}", "--command", command],
                cwd=PROJECT_DIR,
            )
        except OSError as exc:
            messagebox.showerror("Could not start program", str(exc), parent=self.root)
            return
        self.root.withdraw()
        self.root.after(250, self.check_finished)

    def check_finished(self):
        if self.process.poll() is None:
            self.root.after(250, self.check_finished)
            return
        self.process = None
        self.root.deiconify()
        self.root.lift()

    def close(self):
        if self.process is None:
            self.root.destroy()


def main():
    root = tk.Tk()
    Launcher(root)
    root.mainloop()


if __name__ == "__main__":
    main()
