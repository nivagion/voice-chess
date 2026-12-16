"""Occupancy-based restoration, independent of move history and real hardware."""
import unittest
from unittest.mock import patch
import chess

from physical_geometry import Point, board_square_center as square, graveyard_center
from physical_hardware import FakeHardwareDriver
from physical_movement import (
    PhysicalMoveCoordinator, PhysicalMoveExecutor, GraveyardManager, GraveyardReservation,
)
from physical_restore import plan_restore, path_clear, route


class FastRestoreTests(unittest.TestCase):
    def simulate(self, pieces, initial):
        operations, temporary = plan_restore(pieces, initial)
        layout = pieces.copy()
        for operation in operations:
            self.assertNotIn(operation.destination, layout)
            self.assertTrue(path_clear(operation.carried_segments, layout, operation.source))
            layout[operation.destination] = layout.pop(operation.source)
        self.assertEqual(layout, initial)
        return operations, temporary

    def test_both_graveyards_and_fixed_pieces(self):
        board = chess.Board()
        initial = {square(chess.square_name(sq)): p for sq, p in board.piece_map().items()}
        pieces = initial.copy()
        pieces[graveyard_center(10, 0)] = pieces.pop(square("a7"))
        pieces[graveyard_center(1, 0)] = pieces.pop(square("h2"))
        operations, temporary = self.simulate(pieces, initial)
        self.assertEqual(len(operations), 2)
        self.assertEqual(operations[0].destination, square("a7"))
        self.assertEqual(operations[1].destination, square("h2"))
        self.assertFalse(temporary)

    def test_black_target_blocked_by_white_and_cycle(self):
        black = chess.Piece(chess.ROOK, chess.BLACK)
        white = chess.Piece(chess.ROOK, chess.WHITE)
        initial = {square("a8"): black, square("a1"): white}
        pieces = {square("a8"): white, square("a1"): black}
        operations, temporary = self.simulate(pieces, initial)
        self.assertEqual(len(operations), 3)
        self.assertEqual(len(temporary), 1)
        self.assertEqual(operations[1].destination, square("a8"))
        self.assertEqual(operations[2].destination, square("a1"))

    def test_same_color_cycle(self):
        initial = {square("a8"): chess.Piece(chess.ROOK, chess.BLACK),
                   square("b8"): chess.Piece(chess.KNIGHT, chess.BLACK)}
        pieces = {square("b8"): initial[square("a8")], square("a8"): initial[square("b8")]}
        operations, temporary = self.simulate(pieces, initial)
        self.assertEqual(len(operations), 3)
        self.assertEqual(len(temporary), 1)

    def test_interchangeable_pawns_and_already_home(self):
        pawn = chess.Piece(chess.PAWN, chess.WHITE)
        initial = {square("a2"): pawn, square("b2"): pawn, square("h2"): pawn}
        pieces = {square("b3"): pawn, square("a3"): pawn, square("h2"): pawn}
        operations, _ = self.simulate(pieces, initial)
        self.assertEqual({(op.source, op.destination) for op in operations},
                         {(square("a3"), square("a2")), (square("b3"), square("b2"))})

    def test_fallback_corridor_and_no_route(self):
        source, target = square("a3"), square("d5")
        from physical_geometry import plan_carried_path
        preferred = plan_carried_path(source, target)
        obstacle = preferred[1].end
        occupied = {source: chess.Piece(chess.ROOK, chess.WHITE), obstacle: chess.Piece(chess.PAWN, chess.BLACK)}
        alternative = route(source, target, occupied)
        self.assertNotEqual(alternative, preferred)
        self.assertTrue(path_clear(alternative, occupied, source))
        blocked = {Point(source.x2+dx, source.y2+dy): chess.Piece(chess.PAWN, chess.BLACK)
                   for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1))}
        blocked[source] = chess.Piece(chess.ROOK, chess.WHITE)
        with self.assertRaisesRegex(ValueError, "Nema provjerenog"):
            route(source, target, blocked)

    def test_history_independence_and_long_game_lift_savings(self):
        # Repeated legal knight excursions produce the same physical layout.
        board = chess.Board()
        hardware = FakeHardwareDriver()
        coordinator = PhysicalMoveCoordinator(PhysicalMoveExecutor(hardware), GraveyardManager(), board)
        class Listener:
            def pause(self): pass
            def resume(self): pass
        moves = ("g1f3", "g8f6", "f3g1", "f6g8") * 8 + ("e2e4", "d7d5", "e4d5")
        with patch("physical_movement.time.sleep"):
            for uci in moves:
                coordinator.perform_move(board, chess.Move.from_uci(uci), Listener())
        old_count = len(coordinator.history)
        plan, _ = self.simulate(coordinator.pieces, coordinator.initial_pieces)
        other = PhysicalMoveCoordinator(PhysicalMoveExecutor(FakeHardwareDriver()), GraveyardManager(), chess.Board())
        other.pieces = coordinator.pieces.copy()
        self.assertEqual(plan_restore(other.pieces, other.initial_pieces)[0], plan)
        before = len(hardware.commands)
        with patch("physical_movement.time.sleep"):
            coordinator.restore(pump=lambda: None, status=lambda text: None)
        new_count = sum(command.name == "magnet_on" for command in hardware.commands[before:])
        self.assertEqual(old_count, 36)
        self.assertEqual(new_count, 2)
        self.assertEqual(coordinator.pieces, coordinator.initial_pieces)

    def test_failure_retains_last_confirmed_positions_and_no_retry(self):
        board = chess.Board()
        hardware = FakeHardwareDriver()
        coordinator = PhysicalMoveCoordinator(PhysicalMoveExecutor(hardware), GraveyardManager(), board)
        coordinator.pieces[square("e4")] = coordinator.pieces.pop(square("e2"))
        before = coordinator.pieces.copy()
        # Approach commands, pickup, then first carried segment fails.
        original_move = hardware.move
        def fail_while_carrying(segment):
            if hardware.magnet_is_on:
                hardware.fail_at_command = len(hardware.commands) + 1
            original_move(segment)
        with patch.object(hardware, "move", side_effect=fail_while_carrying), patch("physical_movement.time.sleep"):
            with self.assertRaisesRegex(RuntimeError, "Pospremanje 1/1"):
                coordinator.restore(pump=lambda: None, status=lambda text: None)
        self.assertEqual(coordinator.pieces, before)
        self.assertIsNotNone(coordinator.uncertain_operation)
        self.assertFalse(coordinator.executor.carriage.position_known)
        count = len(hardware.commands)
        with self.assertRaisesRegex(RuntimeError, "Verify"):
            coordinator.restore(pump=lambda: None, status=lambda text: None)
        self.assertEqual(len(hardware.commands), count)

    def test_captured_promoted_piece_manual_step_at_actual_slot(self):
        board = chess.Board("4k3/P7/8/8/8/8/8/4K3 w - - 0 1")
        hardware = FakeHardwareDriver()
        slots = GraveyardManager()
        coordinator = PhysicalMoveCoordinator(PhysicalMoveExecutor(hardware), slots, board)
        initial_pawn = square("a7")
        slot = graveyard_center(1, 0)
        coordinator.pieces[slot] = chess.Piece(chess.QUEEN, chess.WHITE)
        del coordinator.pieces[initial_pawn]
        coordinator.promoted_points.add(slot)
        slots._reserved.add(slot)
        slots.commit(GraveyardReservation(chess.WHITE, slot), coordinator.pieces[slot])
        confirmations = []
        def confirm(promotion, reverse):
            self.assertEqual(len(hardware.commands), 0)
            confirmations.append((promotion.location, reverse))
        with patch("physical_movement.time.sleep"):
            coordinator.restore(pump=lambda: None, status=lambda text: None, promote=confirm)
        self.assertEqual(confirmations, [(slot, True)])
        self.assertEqual(coordinator.pieces, coordinator.initial_pieces)
        self.assertFalse(slots.pieces())

    def test_view_refreshes_only_after_deposit(self):
        board = chess.Board()
        hardware = FakeHardwareDriver()
        coordinator = PhysicalMoveCoordinator(PhysicalMoveExecutor(hardware), GraveyardManager(), board)
        source, target = square("e4"), square("e2")
        coordinator.pieces[source] = coordinator.pieces.pop(target)
        states = []
        original_move = hardware.move
        def move(segment):
            if hardware.magnet_is_on:
                self.assertIn(source, coordinator.pieces)
                self.assertNotIn(target, coordinator.pieces)
                self.assertIsNotNone(coordinator.active_operation)
            original_move(segment)
        def refresh():
            states.append(coordinator.pieces.copy())
        with patch.object(hardware, "move", side_effect=move), patch("physical_movement.time.sleep"):
            coordinator.restore(pump=lambda: None, status=lambda text: None, refresh=refresh)
        self.assertIn(source, states[0])
        self.assertIn(target, states[-1])
