"""Integration checks with fake motors, transcript input and the Pygame UI."""

import os
import unittest
from contextlib import redirect_stdout
from io import StringIO
from unittest.mock import Mock, patch

import chess

import main
import viewer
from physical_geometry import START_POSITION, Segment
from physical_hardware import FakeHardwareDriver
from physical_movement import (
    GraveyardManager, MovementState, PhysicalMoveCoordinator, PhysicalMoveExecutor,
)


class Transcript:
    def __init__(self, *phrases):
        self.phrases = iter(phrases)

    def get_text_nowait(self):
        return next(self.phrases, None)

    def pause(self):
        pass

    def resume(self):
        pass


class FakeBot:
    def __init__(self, *moves):
        self.moves = iter(moves)

    def choose_move(self, board):
        return chess.Move.from_uci(next(self.moves))


class MatchFlowTests(unittest.TestCase):
    def setUp(self):
        environment = patch.dict(os.environ, {"SDL_VIDEODRIVER": "dummy", "PYGAME_HIDE_SUPPORT_PROMPT": "1"})
        environment.start()
        self.addCleanup(environment.stop)
        self.addCleanup(viewer.close)
        output = redirect_stdout(StringIO())
        output.__enter__()
        self.addCleanup(output.__exit__, None, None, None)
        viewer.configure(tile=64)
        self.assertTrue(viewer.init())
        self.hardware = FakeHardwareDriver()
        self.executor = PhysicalMoveExecutor(self.hardware)
        self.slots = GraveyardManager()

    def click(self, label):
        import pygame

        labels = [text for text, _action in viewer._buttons]
        rect, _action = viewer._hitboxes[labels.index(label)]
        pygame.event.post(pygame.event.Event(pygame.MOUSEBUTTONUP, button=1, pos=rect.center))

    def run_flow(self, board, voice, bot=None, *, finish_button=None, during_move=False, expect_restored=True):
        screen = main.MatchScreen(board)
        movement = PhysicalMoveCoordinator(self.executor, self.slots, board)
        real_pump = viewer.pump
        observed = []

        def pump():
            labels = [label for label, _action in viewer._buttons]
            if finish_button and "Potvrdi" in labels:
                self.click("Potvrdi")
            elif finish_button in labels and screen.moving == during_move:
                self.click(finish_button)
            elif "Pospremi figure" in labels:
                self.assertTrue(expect_restored, "Restore offered after a physical error")
                if screen.moving:
                    self.fail("Restore offered during physical movement")
                observed.append(viewer._heading)
                self.click("Pospremi figure")
            elif "Natrag na izbornik" in labels:
                observed.append(viewer._status_message)
                self.click("Natrag na izbornik")
            real_pump()

        calls = 0

        def bounded_pump():
            nonlocal calls
            calls += 1
            if calls > 500:
                raise AssertionError("Match did not finish")
            pump()

        with patch.object(viewer, "pump", side_effect=bounded_pump):
            code = main.play_match(board, chess.WHITE, voice, bot, movement, screen)
        self.assertEqual(code, 0 if expect_restored else 3)
        self.assertEqual(screen.restored, expect_restored)
        if expect_restored:
            self.assertEqual(movement.history, [])
            self.assertEqual(movement.pieces, movement.initial_pieces)
            self.assertEqual(self.executor.carriage.position, START_POSITION)
        return observed

    def test_voice_resignation_through_end_screen(self):
        for phrase in ("resign", "resign game"):
            with self.subTest(phrase=phrase):
                observed = self.run_flow(chess.Board(), Transcript(phrase, "yes"))
                self.assertIn("Crna pobjeđuje (0-1) · Predaja", observed)

    def test_voice_interrupt_through_end_screen(self):
        observed = self.run_flow(chess.Board(), Transcript("exit game", "confirm"))
        self.assertIn("Partija prekinuta", observed)

    def test_resignation_button_while_capture_executes(self):
        board = chess.Board("4k3/8/8/4p3/4R3/8/8/4K3 w - - 0 1")
        observed = self.run_flow(board, Transcript("rook e four to e five"),
                                 finish_button="Resign / Predaj", during_move=True)
        self.assertIn("Crna pobjeđuje (0-1) · Predaja", observed)
        self.assertEqual(board.peek().uci(), "e4e5")
        self.assertEqual(sum(cmd.name == "magnet_on" for cmd in self.hardware.commands), 4)

    def test_button_interrupt_while_waiting_for_voice(self):
        observed = self.run_flow(chess.Board(), Transcript(), finish_button="Završi partiju (prekid)")
        self.assertIn("Partija prekinuta", observed)

    def test_natural_checkmate(self):
        observed = self.run_flow(chess.Board(), Transcript("f two to f three", "g two to g four"),
                                    FakeBot("e7e5", "d8h4"))
        self.assertIn("Poraz (0-1) · Mat", observed)

    def test_natural_draw(self):
        observed = self.run_flow(chess.Board("7k/8/8/8/8/8/8/K7 w - - 0 1"), Transcript())
        self.assertIn("Remi (1/2-1/2) · Nedovoljno figura za mat", observed)

    def test_physical_failure_offers_only_manual_recovery(self):
        self.hardware.fail_at_command = 1
        observed = self.run_flow(chess.Board(), Transcript("e two to e four"), expect_restored=False)
        self.assertIn("Potreban je ručni povrat", observed[-1])

    def test_restores_exact_routes_and_slots(self):
        cases = (
            ("4k3/3p4/8/4p3/4R3/8/8/4K3 w - - 0 1", ("e4e5", "e8f8", "e5d5", "f8g8", "d5d7")),
            ("4k3/8/8/3pP3/8/8/8/4K3 w - d6 0 1", ("e5d6",)),
            ("r3k2r/8/8/8/8/8/8/R3K2R w KQkq - 0 1", ("e1g1", "e8c8")),
            ("r3k2r/8/8/8/8/8/8/R3K2R w KQkq - 0 1", ("e1c1", "e8g8")),
        )
        for fen, moves in cases:
            with self.subTest(moves=moves):
                board = chess.Board(fen)
                hardware = FakeHardwareDriver()
                executor = PhysicalMoveExecutor(hardware)
                slots = GraveyardManager()
                movement = PhysicalMoveCoordinator(executor, slots, board)
                for uci in moves:
                    movement.perform_move(board, chess.Move.from_uci(uci), Transcript())
                history = movement.history.copy()
                recorded_slots = tuple(entry.graveyard_slot.point for entry in history
                                       if entry.graveyard_slot is not None)
                self.assertEqual(len(recorded_slots), len(set(recorded_slots)))
                restored_paths = []
                real_execute = executor.execute_operation

                def record(operation, index):
                    restored_paths.append(operation)
                    real_execute(operation, index)

                with patch.object(executor, "execute_operation", side_effect=record):
                    movement.restore(pump=lambda: None, status=lambda _message: None)
                from physical_restore import path_clear
                layout = movement.initial_pieces.copy()
                # Replay the original completed operations to build final occupancy.
                for entry in history:
                    operation = entry.operation
                    layout[operation.destination] = layout.pop(operation.source)
                for operation in restored_paths:
                    self.assertNotIn(operation.destination, layout)
                    self.assertTrue(path_clear(operation.carried_segments, layout, operation.source))
                    layout[operation.destination] = layout.pop(operation.source)
                self.assertEqual(layout, movement.initial_pieces)
                self.assertEqual(movement.pieces, movement.initial_pieces)
                self.assertEqual(executor.carriage.position, START_POSITION)
                self.assertEqual([slots.occupied_points(color) for color in chess.COLORS], [(), ()])

    def test_mid_move_error_blocks_restore(self):
        board = chess.Board("4k3/8/8/4p3/4R3/8/8/4K3 w - - 0 1")
        movement = PhysicalMoveCoordinator(self.executor, self.slots, board)
        real_move = self.hardware.move
        real_magnet_on = self.hardware.magnet_on
        pickups = 0

        def pick_up():
            nonlocal pickups
            pickups += 1
            real_magnet_on()

        def move(segment):
            if pickups == 2 and self.hardware.magnet_is_on:
                self.hardware.fail_at_command = len(self.hardware.commands) + 1
            real_move(segment)

        with patch.object(self.hardware, "move", side_effect=move), patch.object(
            self.hardware, "magnet_on", side_effect=pick_up,
        ):
            with self.assertRaisesRegex(RuntimeError, "carried segment"):
                movement.perform_move(board, chess.Move.from_uci("e4e5"), Transcript())
        self.assertEqual(len(movement.history), 1)
        self.assertEqual(self.slots.occupied_points(chess.BLACK), (movement.history[0].graveyard_slot.point,))
        self.assertFalse(board.move_stack)
        self.assertFalse(self.executor.carriage.position_known)
        self.assertFalse(self.hardware.magnet_is_on)
        count = len(self.hardware.commands)
        with self.assertRaisesRegex(RuntimeError, "Verify"):
            movement.restore(pump=lambda: None, status=lambda _message: None)
        self.assertEqual(len(self.hardware.commands), count)

    def test_restore_failure_preserves_remaining_operations(self):
        board = chess.Board("4k3/8/8/4p3/4R3/8/8/4K3 w - - 0 1")
        movement = PhysicalMoveCoordinator(self.executor, self.slots, board)
        movement.perform_move(board, chess.Move.from_uci("e4e5"), Transcript())
        real_move = self.hardware.move
        real_off = self.hardware.magnet_off
        deposits = 0

        def deposit():
            nonlocal deposits
            if self.hardware.magnet_is_on:
                deposits += 1
            real_off()

        def move(segment):
            if deposits == 1 and self.hardware.magnet_is_on:
                self.hardware.fail_at_command = len(self.hardware.commands) + 1
            real_move(segment)

        with patch.object(self.hardware, "move", side_effect=move), patch.object(
            self.hardware, "magnet_off", side_effect=deposit,
        ):
            with self.assertRaisesRegex(RuntimeError, "Pospremanje 2/2"):
                movement.restore(pump=lambda: None, status=lambda _message: None)
        self.assertIs(movement.state, MovementState.ERROR)
        self.assertIsNotNone(movement.uncertain_operation)
        self.assertTrue(movement.history)
        self.assertFalse(self.hardware.magnet_is_on)

    def test_conflict_never_reaches_movement_coordinator(self):
        board = chess.Board("4k3/8/8/8/8/8/8/1N2KN2 w - - 0 1")
        screen = main.MatchScreen(board)
        movement = Mock(spec=PhysicalMoveCoordinator)
        move = chess.Move.from_uci("b1d2")
        voice = Mock(spec=Transcript)
        voice.get_text_nowait.side_effect = ["knight d two", "knight b one to d two"]

        def perform(board, resolved, listener, **kwargs):
            self.assertEqual(resolved, move)
            self.assertEqual(screen.status, "Conflict. Say the move more precisely.")
            board.push(resolved)
            screen.ending = "quit"

        movement.perform_move.side_effect = perform
        with patch.object(screen, "finish", return_value=0):
            self.assertEqual(main.play_match(board, chess.WHITE, voice, None, movement, screen), 0)
        movement.perform_move.assert_called_once()
        self.assertEqual(voice.get_text_nowait.call_count, 2)
        self.assertEqual(board.move_stack, [move])

    def test_manual_promotion_is_reversed_before_pawn_motion(self):
        cases = (
            ("4k3/P7/8/8/8/8/8/4K3 w - - 0 1", "pawn a eight", "a8", chess.QUEEN),
            ("4k3/8/8/8/8/8/p7/4K3 b - - 0 1", "pawn a two a one knight", "a1", chess.KNIGHT),
            ("r3k3/1P6/8/8/8/8/8/4K3 w - - 0 1", "pawn b seven takes a eight bishop", "a8", chess.BISHOP),
        )
        for fen, spoken, square, piece in cases:
            with self.subTest(spoken=spoken):
                board = chess.Board(fen)
                color = board.turn
                hardware = FakeHardwareDriver()
                executor = PhysicalMoveExecutor(hardware)
                movement = PhysicalMoveCoordinator(executor, GraveyardManager(), board)
                confirmations = []

                def confirm(promotion, reverse):
                    confirmations.append((chess.square_name(promotion.square), promotion.piece,
                                          reverse, len(hardware.commands)))

                voice = Transcript(spoken)
                with patch.object(voice, "pause", wraps=voice.pause) as pause, patch.object(
                    voice, "resume", wraps=voice.resume,
                ) as resume:
                    move = main.wait_for_voice_move(board, voice)
                    movement.perform_move(board, move, voice, promote=confirm)
                    pause.assert_called_once()
                    resume.assert_called_once()
                self.assertEqual(board.piece_at(chess.parse_square(square)), chess.Piece(piece, color))
                motion_count = len(hardware.commands)
                movement.restore(pump=lambda: None, status=lambda _message: None, promote=confirm)
                self.assertEqual(confirmations, [(square, chess.Piece(piece, color), False, motion_count),
                                                 (square, chess.Piece(piece, color), True, motion_count)])
                self.assertEqual(movement.pieces, movement.initial_pieces)
