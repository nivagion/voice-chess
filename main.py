#!/usr/bin/env python3
import argparse
import os
import time
import random
import chess

from contextlib import ExitStack

import viewer
from always_on_voice import AlwaysOnVoiceListener
from voice_moves import CANCEL_WORDS, CONFIRM_WORDS, resolve_spoken_moves, spoken_control

from bot_engine import StockfishBot, StockfishBotConfig, find_stockfish_path, difficulty_to_elo
from physical_hardware import FakeHardwareDriver, GpioHardwareDriver
from run_hardware_program import run_entrypoint
from physical_movement import (
    PhysicalMoveCoordinator,
    PhysicalMoveExecutor,
)


def print_board(board: chess.Board):
    print("\n  a b c d e f g h")
    rows = str(board).split("\n")
    for i, row in enumerate(rows):
        print(f"{8 - i} {row} {8 - i}")
    print("  a b c d e f g h\n")


class MatchScreen:
    """Shared end-of-match confirmation for buttons and recognized speech."""

    PLAY_BUTTONS = (("Resign / Predaj", "resign"), ("Završi partiju (prekid)", "quit"))
    MOVE_HINT = 'Reci potez, npr. “pawn e two to e four”, ili “help”.'

    HELP_TEXT = (
        'Speak squares in English (a–h, one–eight). Examples: “pawn e four”, '
        '“pawn e four takes f five”, “knight g one to f three”, “short castle”, '
        '“pawn a eight knight”. On conflict, give the source square. '
        'Promotion defaults to queen. Say “resign” to resign.'
    )

    def __init__(self, board):
        self.board = board
        self.pending = None
        self.deadline = None
        self.ending = None
        self.moving = False
        self.status = self.MOVE_HINT
        self.restored = False
        self.speech = ""
        self.speech_final_until = 0
        self.last_final_speech = ""

    def update_speech(self, voice=None, *, final=None, paused=False):
        if final is not None:
            message = f"Prepoznato: {final}"
            self.last_final_speech = message
            self.speech_final_until = time.monotonic() + 3
        else:
            snapshot = voice.get_speech_nowait() if voice and hasattr(voice, "get_speech_nowait") else None
            if snapshot is None and not paused:
                return
            partial, listener_paused = snapshot or ("", True)
            if paused or listener_paused:
                message = "Mikrofon pauziran"
                if self.last_final_speech and time.monotonic() < self.speech_final_until:
                    message += f" · {self.last_final_speech}"
            elif partial:
                message = f"Čujem: {partial}"
            elif time.monotonic() < self.speech_final_until:
                return
            else:
                message = "Slušam…"
        if message != self.speech:
            self.speech = message
            self.render()


    def request(self, action, *, spoken=False):
        self.pending = action
        self.deadline = time.monotonic() + 7 if spoken else None
        print("Resign game?" if action == "resign" else "Quit game?")
        self.render()

    def confirm(self):
        self.ending = self.pending
        self.pending = None
        self.render()

    def cancel(self):
        self.pending = None
        print("Okay, continuing.")
        self.render()

    def handle_confirmation(self, text):
        answer = text.strip().lower()
        if answer in CONFIRM_WORDS:
            self.confirm()
        elif answer in CANCEL_WORDS:
            self.cancel()

    def pump(self):
        viewer.pump()
        if self.pending and self.deadline is not None and time.monotonic() >= self.deadline:
            self.cancel()

    def set_status(self, message):
        print(f"[Physical] {message}")
        self.status = message
        self.render()

    def render(self):
        heading = ""
        status = self.status
        if self.ending:
            buttons = ()
            if self.moving:
                heading = "Čekam dovršetak fizičke operacije."
        elif self.pending:
            heading = "Predati partiju?" if self.pending == "resign" else "Prekinuti partiju?"
            if not self.moving:
                status = 'Odaberi potvrdu ili reci “yes” / “confirm”. Za odustajanje reci “no”.'
            buttons = (("Potvrdi", self.confirm), ("Nastavi partiju", self.cancel))
        else:
            buttons = tuple((label, lambda action=action: self.request(action))
                            for label, action in self.PLAY_BUTTONS)
        self.draw(heading, status, buttons)

    def draw(self, heading, status, buttons=(), *, board=None):
        viewer.set_speech(self.speech)
        viewer.set_controls(heading, buttons)
        viewer.set_status(status)
        viewer.render(board if board is not None else self.board)

    def manual_promotion(self, promotion, reverse):
        point = chess.square_name(promotion.square)
        if promotion.location is not None:
            location = promotion.location
            if 4 <= location.x2 <= 18:
                point = chess.square_name(chess.square(location.x2 // 2 - 2, location.y2 // 2))
            else:
                point = f"utoru groblja {location.display()}"
        color = "bijelu" if promotion.piece.color else "crnu"
        piece = {chess.QUEEN: "damu", chess.ROOK: "topa",
                 chess.BISHOP: "lovca", chess.KNIGHT: "skakača"}[promotion.piece.piece_type]
        if reverse:
            instruction = f"Na {point} vrati pješaka iste boje umjesto promovirane figure."
        else:
            instruction = f"Na {point} zamijeni pješaka. Postavi {color} figuru ({piece}). Sačuvaj pješaka za pospremanje."
        confirmed = False

        def confirm():
            nonlocal confirmed
            confirmed = True

        self.draw("Ručna zamjena figure", instruction, (("Zamjena je gotova", confirm),))
        while not confirmed:
            viewer.pump()
            time.sleep(0.01)

    def finish(self, result, movement, failure):
        self.update_speech(paused=True)
        print(result)
        action = None

        def choose(value):
            def select():
                nonlocal action
                action = value
            return select

        def draw(status, buttons=()):
            viewer.set_physical(movement.pieces, movement.active_operation, movement.uncertain_operation)
            self.draw(result, status, buttons)

        while True:
            if failure is not None:
                close = ("Natrag na izbornik", choose("leave"))
                # Log the full hardware error and show its location on the board window.
                draw(f"Greška {failure}. Provjeri raspored, utore i nosač. Potreban je ručni povrat.", (close,))
            elif self.restored:
                draw("Potvrđeni početni raspored ploče i groblja je vraćen. Nosač je na početku.",
                     (("Natrag na izbornik", choose("leave")),))
            else:
                draw("Pospremanje vraća potvrđeni početni raspored ove partije, uključujući groblja. Povratak bez pospremanja ostavlja trenutni raspored.",
                     (("Pospremi figure", choose("restore")), ("Natrag bez pospremanja", choose("leave"))))
            while action is None:
                viewer.pump()
                time.sleep(0.01)
            if action == "leave":
                return 0 if self.restored else 3
            action = None
            try:
                movement.restore(pump=viewer.pump, status=draw, promote=self.manual_promotion,
                                 refresh=lambda: draw(viewer._status_message))
            except Exception as exc:
                print(f"[Physical] Restore failed: {exc}")
                failure = str(exc)
            else:
                self.restored = True


def wait_for_voice_move(board, voice, screen=None):
    screen = screen if screen is not None else MatchScreen(board)
    while not screen.ending:
        screen.pump()
        if screen.ending:
            break
        screen.update_speech(voice)
        text = voice.get_text_nowait()
        if not text:
            time.sleep(0.01)
            continue

        screen.update_speech(final=text)
        print(f"You said: {text}")
        if screen.pending:
            screen.handle_confirmation(text)
            continue
        control = spoken_control(text)
        if control in ("quit", "resign"):
            screen.request(control, spoken=True)
        elif control == "help":
            screen.set_status(MatchScreen.HELP_TEXT)
        else:
            matches = resolve_spoken_moves(board, text)
            if len(matches) == 1:
                return matches[0]
            if matches:
                screen.set_status("Conflict. Say the move more precisely.")
            else:
                screen.set_status("No matching legal move. Try again.")
    return None


def result_text(board, human_color, ending):
    if ending == "resign":
        winner = "Crna" if human_color == chess.WHITE else "Bijela"
        score = "0-1" if human_color == chess.WHITE else "1-0"
        return f"{winner} pobjeđuje ({score}) · Predaja"
    if ending == "quit":
        return "Partija prekinuta"
    outcome = board.outcome()
    if outcome is None:
        return "Partija zaustavljena zbog greške"
    reasons = {
        chess.Termination.CHECKMATE: "Mat",
        chess.Termination.STALEMATE: "Pat",
        chess.Termination.INSUFFICIENT_MATERIAL: "Nedovoljno figura za mat",
        chess.Termination.SEVENTYFIVE_MOVES: "Pravilo 75 poteza",
        chess.Termination.FIVEFOLD_REPETITION: "Peterostruko ponavljanje",
    }
    result = "Remi" if outcome.winner is None else "Pobjeda" if outcome.winner == human_color else "Poraz"
    return f"{result} ({outcome.result()}) · {reasons[outcome.termination]}"


def play_match(board, human_color, voice, bot, movement, screen):
    failure = None
    while not board.is_game_over() and not screen.ending:
        screen.pump()
        if screen.ending:
            break
        human_turn = board.turn == human_color
        if human_turn:
            screen.set_status(screen.MOVE_HINT)
            move = wait_for_voice_move(board, voice, screen)
            if move is None:
                break
        else:
            voice.pause()
            screen.update_speech(paused=True)
            screen.set_status("Računalo bira potez.")
            try:
                move = bot.choose_move(board) if bot else random.choice(list(board.legal_moves))
            except Exception as exc:
                print(f"Stockfish failed ({exc}); using random legal moves.")
                bot = None
                move = random.choice(list(board.legal_moves))
            screen.pump()
            if screen.pending:
                voice.resume()
            while screen.pending:
                screen.pump()
                screen.update_speech(voice)
                text = voice.get_text_nowait()
                if text and screen.pending:
                    screen.update_speech(final=text)
                    screen.handle_confirmation(text)
                time.sleep(0.01)
            if screen.ending:
                break

        san = board.san(move)
        screen.update_speech(paused=True)
        screen.moving = True
        try:
            movement.perform_move(board, move, voice, pump=screen.pump,
                                  status=screen.set_status, promote=screen.manual_promotion)
        except Exception as exc:
            print(f"[Physical] Move {move.uci()} failed: {exc}")
            failure = f"pri potezu {move.uci()}. {exc}"
            break
        finally:
            screen.moving = False

        print(f"{'You' if human_turn else 'Bot'} played {move.uci()} ({san})")
        print_board(board)

    voice.pause()
    return screen.finish(result_text(board, human_color, screen.ending), movement, failure)


def main():
    parser = argparse.ArgumentParser(description="Voice Chess")
    parser.add_argument("--side", choices=("w", "b", "r"))
    parser.add_argument("--difficulty", type=int, choices=range(1, 11))
    parser.add_argument("--setup", help="Confirmed physical setup JSON from the launcher")
    args = parser.parse_args()
    from match_position import MatchPosition

    if args.setup is None or args.side is None or args.difficulty is None:
        parser.error("Use the launcher to confirm the physical setup before starting")
    side, difficulty = args.side, args.difficulty
    setup = MatchPosition.from_payload(args.setup)
    human_color = (random.choice(("w", "b")) if side == "r" else side) == "w"
    board, graveyard = setup.initialize()
    screen = MatchScreen(board)
    with ExitStack() as cleanup:
        bot = None
        engine_path = find_stockfish_path()
        if engine_path:
            try:
                bot = StockfishBot(engine_path, StockfishBotConfig(level=difficulty, threads=1, hash_mb=64))
                cleanup.callback(bot.close)
                print(f"Stockfish difficulty {difficulty}/10 (~{difficulty_to_elo(difficulty)} Elo)")
            except Exception as exc:
                print(f"Could not start Stockfish ({exc}); using random legal moves.")
        else:
            print("Stockfish unavailable; using random legal moves.")

        viewer.configure(figures_dir="figures", tile=80)
        cleanup.callback(viewer.close)
        if not viewer.init():
            raise RuntimeError("The chessboard window could not open")
        screen.draw("Voice Chess", "Pokretanje prepoznavanja govora.")

        voice = AlwaysOnVoiceListener("models/vosk-model-small-en-us-0.15", sample_rate=48000, verbose=True)
        cleanup.callback(voice.stop)
        voice.start()

        if os.getenv("VOICE_CHESS_FAKE_HARDWARE") == "1":
            hardware = FakeHardwareDriver()
            print("Fake physical hardware enabled.")
        else:
            hardware = GpioHardwareDriver()
        movement = PhysicalMoveCoordinator(PhysicalMoveExecutor(hardware), graveyard, board)
        cleanup.callback(movement.wait_for_hardware)
        cleanup.callback(hardware.close)
        print(f"You are {'White' if human_color else 'Black'}.")
        try:
            return play_match(board, human_color, voice, bot, movement, screen)
        except SystemExit as exc:
            if exc.code != 0:
                raise
            return 0 if screen.restored else 3


def launch():
    # Setup must precede the GPIO lock so its calibration shortcut can run.
    import sys
    if not any(argument.split("=")[0] == "--setup" for argument in sys.argv[1:]):
        import tkinter as tk
        from voice_chess_settings import Settings, match_setup
        parser = argparse.ArgumentParser(description="Voice Chess")
        parser.add_argument("--side", choices=("w", "b", "r"))
        parser.add_argument("--difficulty", type=int, choices=range(1, 11))
        options = parser.parse_args()
        root = tk.Tk()
        try:
            root.withdraw()
            result = match_setup(root, Settings(), initial_side=options.side, initial_level=options.difficulty)
        finally:
            root.destroy()
        if result is None:
            return 5
        side, level, setup = result
        sys.argv = [sys.argv[0], "--side", side, "--difficulty", str(level), "--setup", setup]
    return run_entrypoint(__file__, main)


if __name__ == "__main__":
    raise SystemExit(launch())
