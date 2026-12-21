"""Confirmed FEN and physical occupancy, using no microphone or GPIO."""
import os
from pathlib import Path
import tempfile
import threading
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import chess
import viewer

from match_position import MatchPosition
from physical_geometry import graveyard_center
from physical_hardware import FakeHardwareDriver
from physical_movement import PhysicalMoveCoordinator, PhysicalMoveExecutor
from voice_chess_settings import Settings, match_setup, TEST_POSITIONS


class Listener:
    def pause(self): pass
    def resume(self): pass


class PositionTests(unittest.TestCase):
    def test_standard_and_invalid_fen(self):
        position = MatchPosition(chess.STARTING_FEN, {})
        board, graveyard = position.initialize()
        self.assertEqual(board.fen(), chess.Board().fen())
        self.assertFalse(graveyard.pieces())
        for fen in ("bad fen", "8/8/8/8/8/8/8/8 w - - 0 1"):
            with self.assertRaises(ValueError):
                MatchPosition(fen, {}).validate()

    def test_full_fen_roundtrip_black_turn_castling_and_ep(self):
        board = chess.Board()
        board.push_uci("e2e4")
        position = MatchPosition(board.fen(en_passant="fen"), {}, True)
        result = MatchPosition.from_payload(position.payload()).board()
        self.assertEqual(result.turn, chess.BLACK)
        self.assertEqual(result.castling_rights, board.castling_rights)
        self.assertEqual(result.ep_square, chess.E3)

    def test_capture_skips_occupied_slot_and_restore_keeps_initial_graveyard(self):
        position = MatchPosition("4k3/8/8/4p3/4R3/8/8/4K3 w - - 0 1", {"10,0": "n"}, True)
        board, graveyard = position.initialize()
        hardware = FakeHardwareDriver()
        coordinator = PhysicalMoveCoordinator(PhysicalMoveExecutor(hardware), graveyard, board)
        initial = coordinator.pieces.copy()
        with patch("physical_movement.time.sleep"):
            coordinator.perform_move(board, chess.Move.from_uci("e4e5"), Listener())
            self.assertEqual(len(graveyard.pieces()), 2)
            self.assertEqual(graveyard.pieces()[graveyard_center(10, 0)], chess.Piece(chess.KNIGHT, chess.BLACK))
            coordinator.restore(pump=lambda: None, status=lambda _message: None)
        self.assertEqual(coordinator.pieces, initial)
        self.assertEqual(graveyard.pieces(), position.slots())

    def test_all_six_presets_offer_the_named_legal_move(self):
        from voice_moves import resolve_spoken_moves
        self.assertEqual(len(TEST_POSITIONS), 6)
        for label, (fen, uci, spoken) in TEST_POSITIONS.items():
            with self.subTest(preset=label):
                board = MatchPosition(fen, {}, True).board()
                move = chess.Move.from_uci(uci)
                self.assertIn(move, board.legal_moves)
                self.assertEqual(resolve_spoken_moves(board, spoken), [move])
                if "en passant" in label:
                    self.assertTrue(board.is_en_passant(move))
                else:
                    self.assertTrue(board.is_castling(move))
                self.assertEqual(board.turn, label.startswith("Bijeli"))

    def test_invalid_graveyard(self):
        for slots in ({"10,0": "P"}, {"1,8": "p"}, {"10,0": "k"}):
            with self.assertRaises(ValueError):
                MatchPosition(chess.STARTING_FEN, slots).validate()


@unittest.skipUnless(os.environ.get("DISPLAY"), "Tk layout checks require a display")
class SetupUITests(unittest.TestCase):
    def test_confirmation_gate_and_touch_layout(self):
        import tkinter as tk
        from tkinter import ttk

        for custom, width, height in ((False, 720, 1280), (True, 1280, 720)):
            with self.subTest(custom=custom), tempfile.TemporaryDirectory() as directory:
                root = tk.Tk()
                root.withdraw()
                failure = []

                def descendants(parent):
                    for child in parent.winfo_children():
                        yield child
                        yield from descendants(child)

                def automate():
                    try:
                        window = next(w for w in root.winfo_children() if isinstance(w, tk.Toplevel))
                        window.update_idletasks()
                        widgets = list(descendants(window))
                        start = next(w for w in widgets if isinstance(w, ttk.Button) and w.cget("text") == "Pokreni partiju")
                        self.assertTrue(start.instate(["disabled"]))
                        feedback = [root.getvar(w.cget("textvariable")) for w in widgets
                                    if isinstance(w, ttk.Label) and w.cget("textvariable")]
                        self.assertTrue(any("potvrditi figure" in text for text in feedback))
                        start.invoke()
                        self.assertTrue(window.winfo_exists())
                        if custom:
                            presets = next(w for w in widgets if isinstance(w, ttk.Combobox)
                                           and "Crni · kratka rokada" in w.cget("values"))
                            presets.set("Crni · kratka rokada")
                            presets.event_generate("<<ComboboxSelected>>")
                            window.update()
                            player_choice = next(w for w in widgets if isinstance(w, ttk.Combobox)
                                                 and "Nasumična" in w.cget("values"))
                            self.assertEqual(player_choice.get(), "Crna")
                            hint = next(w for w in widgets if isinstance(w, ttk.Label)
                                        and w.cget("textvariable") and "Testna pozicija za provjeru rokade" in root.getvar(w.cget("textvariable")))
                            self.assertIn("Reci: short castle", root.getvar(hint.cget("textvariable")))
                            self.assertTrue(hint.winfo_ismapped())
                            presets.set("Vlastiti FEN")
                            presets.event_generate("<<ComboboxSelected>>")
                            window.update()
                            self.assertFalse(hint.winfo_ismapped())
                            self.assertEqual(root.getvar(hint.cget("textvariable")), "")
                            fen = next(w for w in widgets if isinstance(w, tk.Text))
                            fen.delete("1.0", "end")
                            fen.insert("1.0", "invalid FEN")
                            window.update()
                            validate = next(w for w in widgets if isinstance(w, ttk.Button) and w.cget("text") == "Prikaži FEN")
                            validate.invoke()
                            self.assertTrue(start.instate(["disabled"]))
                            board = chess.Board()
                            board.push_uci("e2e4")
                            fen.delete("1.0", "end")
                            fen.insert("1.0", board.fen(en_passant="fen"))
                            window.update()
                            validate.invoke()
                            self.assertFalse(any(isinstance(w, ttk.Notebook) for w in widgets))
                            preview = next(w for w in widgets if isinstance(w, tk.Canvas) and hasattr(w, "image"))
                            window.geometry("440x630")
                            window.update()

                            def edit_slot(column, rank, label):
                                image_width = preview.image.width()
                                self.assertEqual(image_width, preview.winfo_width())
                                x, y, tile, _ = viewer.graveyard_rects(image_width, viewer.preview_tile(image_width))[column, rank]
                                self.assertGreaterEqual(x, 0)
                                self.assertLessEqual(x + tile, image_width)
                                self.assertLessEqual(y + tile, preview.image.height())
                                preview.event_generate("<Button-1>", x=x + tile // 2, y=y + tile // 2)
                                window.update()
                                editor = next(w for w in window.winfo_children() if isinstance(w, tk.Toplevel))
                                self.assertEqual(editor.title(), f"Utor {column}/{rank + 1}")
                                button = next(w for w in descendants(editor) if isinstance(w, ttk.Button)
                                              and w.cget("text") == label)
                                old_image = preview.image
                                button.invoke()
                                window.update()
                                self.assertIsNot(old_image, preview.image)
                                self.assertNotEqual(
                                    [old_image.get(a, b) for a in range(x, x + tile) for b in range(y, y + tile)],
                                    [preview.image.get(a, b) for a in range(x, x + tile) for b in range(y, y + tile)],
                                )

                            edit_slot(0, 7, "Dama")
                            edit_slot(1, 1, "Top")
                            edit_slot(1, 1, "Prazno")
                            edit_slot(11, 0, "Skakač")
                            edit_slot(10, 7, "Lovac")
                        self.assertFalse(any(isinstance(w, ttk.Radiobutton) for w in widgets))
                        checks = [w for w in widgets if isinstance(w, ttk.Checkbutton)
                                  and w.cget("text") != "Zapamti odabir"]
                        self.assertEqual(len(checks), 3)
                        for check in checks:
                            check.invoke()
                        self.assertFalse(start.instate(["disabled"]))
                        if custom:
                            edit_slot(11, 0, "Top")
                            self.assertTrue(start.instate(["disabled"]))
                            edit_slot(11, 0, "Skakač")
                            for check in checks:
                                if not root.getvar(check.cget("variable")):
                                    check.invoke()
                            self.assertFalse(start.instate(["disabled"]))
                        calibrate = next(w for w in widgets if isinstance(w, ttk.Button) and w.cget("text") == "Kalibracija")
                        with patch("voice_chess_settings.choose_keyboard", return_value="/dev/input/mock"), patch(
                            "subprocess.Popen", return_value=SimpleNamespace(poll=lambda: 0, returncode=0),
                        ):
                            calibrate.invoke()
                        self.assertTrue(start.instate(["disabled"]))
                        carriage = next(w for w in checks if "Nosač" in w.cget("text"))
                        carriage.invoke()
                        self.assertFalse(start.instate(["disabled"]))
                        self.assertLessEqual(window.winfo_width(), width)
                        self.assertLessEqual(window.winfo_height(), height - 80)
                        self.assertGreaterEqual(start.winfo_height(), 48)
                        self.assertLessEqual(start.winfo_rooty() + start.winfo_height(),
                                             window.winfo_rooty() + window.winfo_height())
                        start.invoke()
                    except BaseException as exc:
                        failure.append(exc)
                        for window in root.winfo_children():
                            if isinstance(window, tk.Toplevel):
                                window.destroy()

                root.after(350, automate)
                try:
                    with patch("tkinter.Misc.winfo_screenwidth", return_value=width), patch(
                        "tkinter.Misc.winfo_screenheight", return_value=height,
                    ), patch.dict(os.environ, {"SDL_VIDEODRIVER": "dummy"}):
                        result = match_setup(root, Settings(Path(directory) / "settings.json"), custom=custom)
                    if failure:
                        raise failure[0]
                    self.assertIsNotNone(result)
                    setup = MatchPosition.from_payload(result[2])
                    self.assertEqual(setup.board().turn, chess.BLACK if custom else chess.WHITE)
                    self.assertEqual(setup.graveyard, {"0,7": "Q", "11,0": "n", "10,7": "b"} if custom else {})
                finally:
                    root.destroy()


    def test_calibration_m_updates_visible_status(self):
        import tkinter as tk
        from evdev import ecodes
        import motor_and_magnet as calibration
        reader, writer = os.pipe()
        timers = []
        values = []
        class Keyboard:
            name = "Fake Keyboard"
            def fileno(self):
                return reader
            def capabilities(self):
                return {ecodes.EV_KEY: [ecodes.KEY_UP, ecodes.KEY_DOWN, ecodes.KEY_LEFT,
                                       ecodes.KEY_RIGHT, ecodes.KEY_M, ecodes.KEY_Q]}
            def read(self):
                for value in os.read(reader, 8):
                    yield SimpleNamespace(type=ecodes.EV_KEY, code=ecodes.KEY_M if value == 1 else ecodes.KEY_Q, value=1)
            def close(self):
                pass
        real_set = tk.StringVar.set
        def record(variable, text):
            values.append(text)
            return real_set(variable, text)
        try:
            for delay, value in ((0.15, 1), (0.4, 2)):
                timer = threading.Timer(delay, lambda v=value: os.write(writer, bytes([v])))
                timers.append(timer)
                timer.start()
            with patch.dict(os.environ, {"VOICE_CHESS_FAKE_HARDWARE": "1"}), patch.object(
                sys, "argv", ["motor_and_magnet.py", "--keyboard", "/dev/input/mock"],
            ), patch.object(calibration, "InputDevice", return_value=Keyboard()), patch.object(
                calibration, "initialize_gpio", side_effect=AssertionError("GPIO touched"),
            ), patch.object(tk.StringVar, "set", record):
                self.assertEqual(calibration.main(), 0)
            self.assertIn("Magnet: isključen", values)
            self.assertIn("Magnet: uključen", values)
        finally:
            for timer in timers:
                timer.join()
            os.close(reader)
            os.close(writer)

    def test_launcher_passes_confirmed_fen_and_large_buttons(self):
        import tkinter as tk
        from tkinter import ttk
        from voice_chess_launcher import Launcher
        root = tk.Tk()
        try:
            with patch("tkinter.Misc.winfo_screenwidth", return_value=720), patch(
                "tkinter.Misc.winfo_screenheight", return_value=1280,
            ):
                launcher = Launcher(root)
                root.update_idletasks()
                position = MatchPosition("4k3/8/8/8/8/8/8/4K3 b - - 0 1", {"10,0": "r"}, True)
                with patch("voice_chess_launcher.match_setup", return_value=("b", 3, position.payload())), patch.object(
                    launcher, "start",
                ) as start:
                    launcher.play(custom=True)
                self.assertEqual(MatchPosition.from_payload(start.call_args.args[-1]).payload(), position.payload())
                for widget in root.winfo_children()[0].winfo_children():
                    if isinstance(widget, ttk.Button):
                        self.assertGreaterEqual(widget.winfo_height(), 48)
                        self.assertLessEqual(widget.winfo_rooty()+widget.winfo_height(),
                                             root.winfo_rooty()+root.winfo_height())
        finally:
            root.destroy()
