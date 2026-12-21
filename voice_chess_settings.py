"""Local launcher preferences and calibration keyboard selection."""

import json
import os
from pathlib import Path
import tempfile
import tkinter as tk
from tkinter import messagebox, ttk

from touch_ui import configure_touch, size_window, scroll_body

SIDES = {"w": "Bijela", "b": "Crna", "r": "Nasumična"}


# Each preset leaves the named move legal and puts its player on move.
TEST_POSITIONS = {
    "Bijeli · kratka rokada": ("4k3/8/8/8/8/8/8/4K2R w K - 0 1", "e1g1", "short castle"),
    "Bijeli · duga rokada": ("4k3/8/8/8/8/8/8/R3K3 w Q - 0 1", "e1c1", "long castle"),
    "Crni · kratka rokada": ("4k2r/8/8/8/8/8/8/4K3 b k - 0 1", "e8g8", "short castle"),
    "Crni · duga rokada": ("r3k3/8/8/8/8/8/8/4K3 b q - 0 1", "e8c8", "long castle"),
    "Bijeli · en passant": ("4k3/8/8/3pP3/8/8/8/4K3 w - d6 0 1", "e5d6", "d six"),
    "Crni · en passant": ("4k3/8/8/8/3Pp3/8/8/4K3 b - d3 0 1", "e4d3", "d three"),
}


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
    size_window(window, height=520)
    if parent.winfo_viewable():
        window.transient(parent)
    prompt = "Spremljena tipkovnica nije dostupna." if saved and not matches else "Odaberi tipkovnicu za kalibraciju."
    ttk.Label(window, text=prompt).pack(padx=16, pady=(16, 8))
    choices = tk.Listbox(window, width=30, font=("Sans", 22), height=min(len(devices), 8), exportselection=False)
    for name, identity, path in devices:
        choices.insert(tk.END, name)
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
    window.update_idletasks()
    if not window.winfo_viewable():
        window.wait_visibility()
    window.grab_set()
    parent.wait_window(window)
    return result


def match_setup(parent, settings, *, custom=False, initial_side=None, initial_level=None):
    import base64
    import subprocess
    import chess
    import viewer
    from match_position import MatchPosition
    from physical_geometry import board_square_center, LEFT_GRAVEYARD_COLUMNS, START_POSITION

    configure_touch(parent)
    window = tk.Toplevel(parent)
    window.title("Kreni iz pozicije" if custom else "Nova partija")
    size_window(window, height=1000)
    if parent.winfo_viewable():
        window.transient(parent)
    controls = ttk.Frame(window, padding=12)
    controls.pack(side="bottom", fill="x")
    body = scroll_body(window)
    remembered = settings.data.get("remember_match", False)
    saved_side = initial_side or (settings.data.get("side") if remembered else None)
    saved_level = initial_level or (settings.data.get("level") if remembered else None)
    side = tk.StringVar(value=SIDES.get(saved_side if isinstance(saved_side, str) else "w", SIDES["w"]))
    level = tk.StringVar(value=str(saved_level if type(saved_level) is int and saved_level in range(1, 11) else 5))
    remember = tk.BooleanVar(value=remembered)
    choices = ttk.Frame(body)
    choices.pack(fill="x")
    choices.columnconfigure(0, weight=1)
    choices.columnconfigure(1, weight=1)
    ttk.Label(choices, text="Igram kao").grid(row=0, column=0, sticky="w")
    ttk.Label(choices, text="Težina").grid(row=0, column=1, sticky="w", padx=(12, 0))
    ttk.Combobox(choices, textvariable=side, values=list(SIDES.values()), width=12, state="readonly").grid(
        row=1, column=0, sticky="ew")
    ttk.Combobox(choices, textvariable=level, values=list(range(1, 11)), width=5, state="readonly").grid(
        row=1, column=1, sticky="ew", padx=(12, 0))
    ttk.Checkbutton(body, text="Zapamti odabir", variable=remember).pack(anchor="w", pady=2)

    preset = tk.StringVar(value="Vlastiti FEN")
    if custom:
        ttk.Label(body, text="Testna pozicija ili vlastiti FEN").pack(anchor="w", pady=(6, 2))
        preset_choice = ttk.Combobox(body, textvariable=preset,
                                    values=[*TEST_POSITIONS, "Vlastiti FEN"], state="readonly")
        preset_choice.pack(fill="x")
    fen_box = ttk.Frame(body)
    fen = tk.Text(fen_box, height=2, wrap="word", font=("Sans", 14))
    fen.insert("1.0", chess.STARTING_FEN)
    fen.pack(fill="x")
    validate_button = ttk.Button(fen_box, text="Prikaži FEN")
    validate_button.pack(fill="x", pady=4)
    if custom:
        fen_box.pack(fill="x", pady=4)
    test_hint = tk.StringVar()
    hint_label = ttk.Label(body, textvariable=test_hint, wraplength=540, foreground="#205a30")
    error = tk.StringVar()
    error_label = ttk.Label(body, textvariable=error, foreground="#a02020", wraplength=540)
    error_label.pack(anchor="w")
    turn = tk.StringVar()
    ttk.Label(body, textvariable=turn, font=("Sans", 19)).pack(anchor="w", pady=8)
    slot_hint = ttk.Label(body, text="Dodirni utor groblja za odabir figure.")
    if custom:
        slot_hint.pack(anchor="w")
    preview = tk.Canvas(body, height=1, highlightthickness=0, borderwidth=0, background="#e6e6e6")
    preview.pack(fill="x")
    preview_image = preview.create_image(0, 0, anchor="nw")
    board_ok = tk.BooleanVar()
    slots_ok = tk.BooleanVar()
    carriage_ok = tk.BooleanVar()
    ttk.Checkbutton(controls, text="Figure odgovaraju slici", variable=board_ok).pack(anchor="w")
    slots_caption = tk.StringVar(value="Groblja su prazna")
    ttk.Checkbutton(controls, textvariable=slots_caption, variable=slots_ok).pack(anchor="w")
    carriage_caption = "Nosač na križiću D/E–4/5, magnet isključen"
    carriage_check = ttk.Checkbutton(controls, text=carriage_caption, variable=carriage_ok)
    carriage_check.pack(anchor="w")
    carriage_width = carriage_check.winfo_reqwidth()
    readiness = tk.StringVar()
    readiness_label = ttk.Label(controls, textvariable=readiness, wraplength=560, foreground="#7b4013")
    readiness_label.pack(anchor="w", pady=(2, 6))

    def resize_controls(event):
        width = max(1, event.width - 24)
        readiness_label.configure(wraplength=width)
        caption = carriage_caption if width >= carriage_width else carriage_caption.replace(", ", ",\n")
        carriage_check.configure(text=caption)

    controls.bind("<Configure>", resize_controls)
    slot_values = {}
    piece_names = {"P": "Pješak", "N": "Skakač", "B": "Lovac", "R": "Top", "Q": "Dama"}
    validated = None
    displayed_setup = None
    result = None

    def position():
        return MatchPosition(fen.get("1.0", "end").strip(), slot_values.copy(), custom).validate()

    def draw_preview(setup):
        width = preview.winfo_width()
        if width <= 1:
            return
        board = setup.board()
        pieces = {board_square_center(chess.square_name(sq)): piece for sq, piece in board.piece_map().items()}
        pieces.update(setup.slots())
        png = viewer.preview_png(board, pieces, start=START_POSITION, width=width)
        preview.image = tk.PhotoImage(data=base64.b64encode(png))
        preview.itemconfigure(preview_image, image=preview.image)
        preview.rendered_width = width
        preview.configure(height=preview.image.height())

    def resize_preview(event):
        if displayed_setup is not None and event.width != getattr(preview, "rendered_width", None):
            draw_preview(displayed_setup)

    preview.bind("<Configure>", resize_preview)
    def resize_labels(event):
        width = max(1, event.width - 32)
        for label in (hint_label, error_label, slot_hint):
            label.configure(wraplength=width)

    body.bind("<Configure>", resize_labels, add="+")

    def update_preview():
        nonlocal validated, displayed_setup
        try:
            setup = position()
            slots_caption.set("Groblja odgovaraju odabiru" if setup.graveyard else "Groblja su prazna")
            displayed_setup = setup
            draw_preview(setup)
            validated = setup.payload()
            turn.set("Na potezu je bijeli." if setup.board().turn else "Na potezu je crni.")
            error.set("")
        except (ValueError, KeyError) as exc:
            validated = displayed_setup = None
            turn.set("")
            error.set(str(exc))
            preview.itemconfigure(preview_image, image="")
        update_start()

    def edit_slot(event):
        if not validated:
            return
        width = preview.winfo_width()
        for (column, rank), (x, y, tile, _) in viewer.graveyard_rects(width, viewer.preview_tile(width)).items():
            if x <= event.x < x + tile and y <= event.y < y + tile:
                break
        else:
            return

        key = f"{column},{rank}"
        title = f"Utor {column}/{rank + 1}"
        editor = tk.Toplevel(window)
        editor.title(title)
        editor.transient(window)
        frame = ttk.Frame(editor, padding=12)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text=title, font=("Sans", 19)).grid(row=0, column=0, columnspan=2, pady=(0, 8))
        previous = slot_values.get(key, "")
        current = piece_names.get(previous.upper(), "Prazno")
        ttk.Label(frame, text=f"Trenutno: {current}").grid(row=1, column=0, columnspan=2, pady=(0, 8))

        def close_editor():
            editor.destroy()
            window.grab_set()

        def choose(symbol):
            if symbol != previous:
                if symbol:
                    slot_values[key] = symbol
                else:
                    slot_values.pop(key, None)
                invalidate()
                update_preview()
            close_editor()

        for index, (symbol, label) in enumerate([("", "Prazno"), *piece_names.items()]):
            if column not in LEFT_GRAVEYARD_COLUMNS:
                symbol = symbol.lower()
            ttk.Button(frame, text=label, command=lambda value=symbol: choose(value)).grid(
                row=2 + index // 2, column=index % 2, sticky="ew", padx=4, pady=4)
        editor.protocol("WM_DELETE_WINDOW", close_editor)
        editor.bind("<Escape>", lambda _event: close_editor())
        editor.update_idletasks()
        editor.grab_set()

    if custom:
        preview.bind("<Button-1>", edit_slot)

    def invalidate(*_args):
        nonlocal validated
        validated = None
        board_ok.set(False)
        slots_ok.set(False)
        update_start()

    def update_start(*_args):
        missing = []
        if not validated:
            missing.append("prikazati valjani FEN")
        if not board_ok.get():
            missing.append("potvrditi figure")
        if not slots_ok.get():
            missing.append("potvrditi groblja")
        if not carriage_ok.get():
            missing.append("potvrditi nosač i magnet")
        readiness.set("Još trebaš " + ", ".join(missing) + "." if missing else "Sve je spremno za početak.")
        start_button.configure(state="normal" if not missing else "disabled")

    def start():
        nonlocal result
        try:
            setup = position()
            if setup.payload() != validated or not all((board_ok.get(), slots_ok.get(), carriage_ok.get())):
                invalidate()
                return
            color = next(code for code, label in SIDES.items() if label == side.get())
            difficulty = int(level.get())
            keep = remember.get()
            settings.update(remember_match=keep, side=color if keep else None,
                            level=difficulty if keep else None)
        except (ValueError, OSError) as exc:
            messagebox.showerror("Postavljanje", str(exc), parent=window)
            return
        result = color, difficulty, setup.payload()
        window.destroy()

    def calibrate():
        path = choose_keyboard(window, settings)
        if not path:
            window.grab_set()
            return
        window.withdraw()
        try:
            process = subprocess.Popen([str(Path(__file__).parent / "start_voice_chess.sh"),
                                        "--calibrate", "--keyboard", path])
            done = tk.BooleanVar(value=False)
            def poll():
                if process.poll() is None:
                    window.after(100, poll)
                else:
                    done.set(True)
            window.after(100, poll)
            window.wait_variable(done)
            if process.returncode:
                messagebox.showerror("Kalibracija", f"Kalibracija je završila s kodom {process.returncode}.", parent=window)
        except OSError as exc:
            messagebox.showerror("Kalibracija", str(exc), parent=window)
        finally:
            window.deiconify()
            if not window.winfo_viewable():
                window.wait_visibility()
            window.grab_set()
            carriage_ok.set(False)

    tools = ttk.Frame(body)
    tools.pack(fill="x", pady=4)
    ttk.Button(tools, text="Kalibracija", command=calibrate).pack(side="left", expand=True, fill="x", padx=(0, 4))
    ttk.Button(tools, text="Pomoć", command=lambda: messagebox.showinfo(
        "Kako postaviti?", "Postavi figure prema prikazu i fizičkim oznakama a–h i 1–8. "
        "Bijeli je uvijek dolje. Kod pokretanja iz pozicije dodirni utor groblja uz ploču "
        "i odaberi figuru ili Prazno. FEN ne određuje sadržaj groblja. "
        "Plavi križić označava očekivani početni položaj nosača. "
        "Potvrdi ploču, groblja i položaj nosača prije pokretanja.", parent=window)).pack(side="left", expand=True, fill="x", padx=(4, 0))
    actions = ttk.Frame(controls)
    actions.pack(fill="x")
    start_button = ttk.Button(actions, text="Pokreni partiju", command=start, state="disabled")
    start_button.pack(side="left", fill="x", expand=True, padx=(0, 4))
    ttk.Button(actions, text="Odustani", command=window.destroy).pack(side="left", padx=(4, 0))
    def select_preset(_event=None):
        invalidate()
        if preset.get() == "Vlastiti FEN":
            fen_box.pack(fill="x", pady=4, before=error_label)
            test_hint.set("")
            hint_label.pack_forget()
            update_preview()
            return
        fen_box.pack_forget()
        position_fen, _, spoken = TEST_POSITIONS[preset.get()]
        fen.delete("1.0", "end")
        fen.insert("1.0", position_fen)
        # Clear the modification flag before publishing the fresh preview.
        fen.edit_modified(False)
        side.set(SIDES["w" if chess.Board(position_fen).turn else "b"])
        description = "poteza en passant" if "en passant" in preset.get() else "rokade"
        test_hint.set(f"Testna pozicija za provjeru {description}\nReci: {spoken}")
        hint_label.pack(anchor="w", pady=2, before=error_label)
        update_preview()

    if custom:
        preset_choice.bind("<<ComboboxSelected>>", select_preset)
    validate_button.configure(command=update_preview)
    for variable in (board_ok, slots_ok, carriage_ok):
        variable.trace_add("write", update_start)
    fen.bind("<<Modified>>", lambda _event: (invalidate(), fen.edit_modified(False)) if fen.edit_modified() else None)
    fen.edit_modified(False)
    if custom:
        preset.set(next(iter(TEST_POSITIONS)))
        select_preset()
    else:
        update_preview()
    window.bind("<Escape>", lambda _event: window.destroy())
    window.update_idletasks()
    if not window.winfo_viewable():
        window.wait_visibility()
    window.grab_set()
    parent.wait_window(window)
    return result
