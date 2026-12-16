import unittest
from unittest.mock import patch

import chess

from physical_config import HORIZONTAL_STEPS_PER_SQUARE, MAGNET_PICKUP_SETTLE_TIME, VERTICAL_STEPS_PER_SQUARE
from physical_geometry import (
    MAX_X2,
    MAX_Y2,
    MIN_X2,
    MIN_Y2,
    START_POSITION,
    Point,
    Segment,
    board_square_center,
    graveyard_center,
    plan_carried_path,
    point_within_bounds,
    segment_motor_steps,
)
from physical_hardware import FakeHardwareDriver, HardwareCommand
from physical_movement import (
    CarriageState,
    GraveyardManager,
    PhysicalMoveCoordinator,
    PhysicalMoveExecutor,
    UnsupportedPhysicalMove,
    plan_physical_move,
)


class FakeListener:
    def __init__(self) -> None:
        self.paused = False
        self.pause_count = 0
        self.resume_count = 0

    def pause(self) -> None:
        self.paused = True
        self.pause_count += 1

    def resume(self) -> None:
        self.paused = False
        self.resume_count += 1


class ListeningAwareHardware(FakeHardwareDriver):
    def __init__(self, listener: FakeListener) -> None:
        super().__init__()
        self.listener = listener
        self.all_commands_while_paused = True

    def _check(self) -> None:
        self.all_commands_while_paused &= self.listener.paused

    def move(self, segment: Segment) -> None:
        self._check()
        super().move(segment)

    def magnet_on(self) -> None:
        self._check()
        super().magnet_on()

    def magnet_off(self) -> None:
        self._check()
        super().magnet_off()


def capture_board(captured_color: chess.Color) -> tuple[chess.Board, chess.Move]:
    board = chess.Board(None)
    board.set_piece_at(chess.E1, chess.Piece(chess.KING, chess.WHITE))
    board.set_piece_at(chess.E8, chess.Piece(chess.KING, chess.BLACK))
    if captured_color == chess.BLACK:
        board.set_piece_at(chess.A1, chess.Piece(chess.ROOK, chess.WHITE))
        board.set_piece_at(chess.A8, chess.Piece(chess.ROOK, chess.BLACK))
        board.turn = chess.WHITE
        return board, chess.Move.from_uci("a1a8")
    board.set_piece_at(chess.H8, chess.Piece(chess.ROOK, chess.BLACK))
    board.set_piece_at(chess.H1, chess.Piece(chess.ROOK, chess.WHITE))
    board.turn = chess.BLACK
    return board, chess.Move.from_uci("h8h1")


class GeometryTests(unittest.TestCase):
    def test_initial_carriage_coordinate(self):
        self.assertEqual(START_POSITION, Point(11, 7))

    def test_board_corner_mapping(self):
        self.assertEqual(board_square_center("a1"), Point(4, 0))
        self.assertEqual(board_square_center("h1"), Point(18, 0))
        self.assertEqual(board_square_center("a8"), Point(4, 14))
        self.assertEqual(board_square_center("h8"), Point(18, 14))

    def test_all_graveyard_boundaries(self):
        self.assertEqual(graveyard_center(0, 0), Point(0, 0))
        self.assertEqual(graveyard_center(1, 7), Point(2, 14))
        self.assertEqual(graveyard_center(10, 0), Point(20, 0))
        self.assertEqual(graveyard_center(11, 7), Point(22, 14))
        self.assertEqual((MIN_X2, MAX_X2, MIN_Y2, MAX_Y2), (-1, 23, -1, 15))

    def test_full_square_step_conversion(self):
        self.assertEqual(segment_motor_steps(Segment(Point(4, 0), Point(6, 0))), HORIZONTAL_STEPS_PER_SQUARE)
        self.assertEqual(segment_motor_steps(Segment(Point(4, 0), Point(4, 2))), VERTICAL_STEPS_PER_SQUARE)

    def test_paths_are_axis_aligned_and_bounded(self):
        centers = [Point(column * 2, rank * 2) for column in range(12) for rank in range(8)]
        for source in centers:
            for destination in centers:
                if source == destination:
                    continue
                for segment in plan_carried_path(source, destination):
                    self.assertIn(segment.axis, ("horizontal", "vertical"))
                    self.assertTrue(point_within_bounds(segment.start))
                    self.assertTrue(point_within_bounds(segment.end))

    def test_rank_edges_enter_inward(self):
        low = plan_carried_path(board_square_center("a1"), board_square_center("h8"))[0]
        high = plan_carried_path(board_square_center("h8"), board_square_center("a1"))[0]
        self.assertEqual(low.end.y2, 1)
        self.assertEqual(high.end.y2, 13)

    def test_physical_column_edges_do_not_move_outward(self):
        left = plan_carried_path(graveyard_center(0, 3), board_square_center("a4"))[0]
        right = plan_carried_path(graveyard_center(11, 3), board_square_center("h4"))[0]
        self.assertGreaterEqual(left.end.x2, left.start.x2)
        self.assertLessEqual(right.end.x2, right.start.x2)


class PlanningAndExecutionTests(unittest.TestCase):
    def test_normal_move_has_one_piece_operation(self):
        board = chess.Board()
        plan = plan_physical_move(board, chess.Move.from_uci("e2e4"), GraveyardManager())
        self.assertEqual(len(plan.operations), 1)
        self.assertEqual(plan.operations[0].carried_segments, (
            Segment(board_square_center("e2"), board_square_center("e4")),
        ))

    def test_straight_piece_moves_go_through_square_centers(self):
        cases = (
            ("4k3/8/8/8/8/8/8/R3K3 w - - 0 1", "a1a4"),
            ("4k3/8/8/8/8/8/4Q3/4K3 w - - 0 1", "e2e4"),
            ("4k3/8/8/8/8/8/8/4K3 w - - 0 1", "e1e2"),
        )
        for fen, uci in cases:
            with self.subTest(uci=uci):
                move = chess.Move.from_uci(uci)
                plan = plan_physical_move(chess.Board(fen), move, GraveyardManager())
                self.assertEqual(plan.operations[0].carried_segments, (
                    Segment(board_square_center(uci[:2]), board_square_center(uci[2:4])),
                ))

    def test_diagonal_and_knight_moves_stay_on_lanes(self):
        cases = (
            ("4k3/8/8/8/8/8/8/2B1K3 w - - 0 1", "c1f4"),
            (chess.STARTING_FEN, "g1f3"),
        )
        for fen, uci in cases:
            with self.subTest(uci=uci):
                move = chess.Move.from_uci(uci)
                plan = plan_physical_move(chess.Board(fen), move, GraveyardManager())
                source = board_square_center(uci[:2])
                destination = board_square_center(uci[2:4])
                self.assertEqual(plan.operations[0].carried_segments, plan_carried_path(source, destination))

    def test_capture_removes_target_first(self):
        board, move = capture_board(chess.BLACK)
        plan = plan_physical_move(board, move, GraveyardManager())
        self.assertEqual(len(plan.operations), 2)
        self.assertEqual(plan.operations[0].description, "remove captured piece")
        self.assertEqual(plan.operations[0].source, board_square_center("a8"))
        self.assertEqual(plan.operations[1].description, "move attacking piece")
        self.assertEqual(plan.operations[0].carried_segments, plan_carried_path(
            plan.operations[0].source, plan.operations[0].destination,
        ))
        self.assertEqual(plan.operations[1].carried_segments, (
            Segment(board_square_center("a1"), board_square_center("a8")),
        ))

    def test_diagonal_capture_stays_on_lanes(self):
        board = chess.Board("4k3/8/8/8/5p2/8/8/2B1K3 w - - 0 1")
        plan = plan_physical_move(board, chess.Move.from_uci("c1f4"), GraveyardManager())
        self.assertEqual(plan.operations[1].carried_segments, plan_carried_path(
            board_square_center("c1"), board_square_center("f4"),
        ))

    def test_en_passant_moves_attacker_before_captured_pawn(self):
        cases = (
            ("4k3/8/8/3pP3/8/8/8/4K3 w - d6 0 1", "e5d6", "d5", chess.BLACK, 1),
            ("4k3/8/8/8/3Pp3/8/8/4K3 b - d3 0 1", "e4d3", "d4", chess.WHITE, -1),
        )
        for fen, uci, captured_square, captured_color, forward in cases:
            with self.subTest(uci=uci):
                board = chess.Board(fen)
                graveyard = GraveyardManager()
                plan = plan_physical_move(board, chess.Move.from_uci(uci), graveyard)
                attacker, captured = plan.operations
                destination = board_square_center(uci[2:4])

                self.assertEqual(attacker.description, "move en passant pawn")
                self.assertEqual((attacker.source, attacker.destination), (
                    board_square_center(uci[:2]), destination,
                ))
                self.assertEqual(attacker.carried_segments[-1].start,
                                 Point(destination.x2, destination.y2 + forward))
                self.assertEqual(captured.description, "remove en passant pawn")
                self.assertEqual(captured.source, board_square_center(captured_square))
                self.assertEqual(captured.destination, plan.graveyard_reservation.point)
                self.assertEqual(captured.carried_segments[0].end.y2, captured.source.y2 - forward)
                self.assertEqual(captured.carried_segments, plan_carried_path(
                    captured.source, captured.destination, departure_y2=captured.source.y2 - forward,
                ))
                self.assertEqual(plan.captured_piece, chess.Piece(chess.PAWN, captured_color))
                for segment in attacker.carried_segments:
                    self.assertIn(segment.axis, ("horizontal", "vertical"))
                    self.assertTrue(point_within_bounds(segment.start))
                    self.assertTrue(point_within_bounds(segment.end))

    def test_en_passant_execution_commits_pawn_and_graveyard(self):
        cases = (
            ("4k3/8/8/3pP3/8/8/8/4K3 w - d6 0 1", "e5d6", chess.D5, chess.D6, chess.WHITE, chess.BLACK),
            ("4k3/8/8/8/3Pp3/8/8/4K3 b - d3 0 1", "e4d3", chess.D4, chess.D3, chess.BLACK, chess.WHITE),
        )
        for fen, uci, captured_square, destination, attacker_color, captured_color in cases:
            with self.subTest(uci=uci):
                board = chess.Board(fen)
                graveyard = GraveyardManager()
                hardware = FakeHardwareDriver()
                coordinator = PhysicalMoveCoordinator(PhysicalMoveExecutor(hardware), graveyard)
                plan = coordinator.perform_move(board, chess.Move.from_uci(uci), FakeListener())
                self.assertEqual(board.piece_at(destination), chess.Piece(chess.PAWN, attacker_color))
                self.assertIsNone(board.piece_at(captured_square))
                self.assertEqual(graveyard.occupied_points(captured_color), (plan.graveyard_reservation.point,))
                self.assertEqual(sum(command.name == "magnet_on" for command in hardware.commands), 2)

    def test_failed_en_passant_removal_keeps_board_uncommitted(self):
        class FailSecondPickup(FakeHardwareDriver):
            def __init__(self):
                super().__init__()
                self.pickups = 0

            def magnet_on(self):
                self.pickups += 1
                if self.pickups == 2:
                    raise RuntimeError("Second pickup failed")
                super().magnet_on()

        board = chess.Board("4k3/8/8/3pP3/8/8/8/4K3 w - d6 0 1")
        original_fen = board.fen()
        graveyard = GraveyardManager()
        hardware = FailSecondPickup()
        listener = FakeListener()
        coordinator = PhysicalMoveCoordinator(PhysicalMoveExecutor(hardware), graveyard)
        with self.assertRaises(RuntimeError):
            coordinator.perform_move(board, chess.Move.from_uci("e5d6"), listener)
        self.assertEqual(board.fen(), original_fen)
        self.assertTrue(listener.paused)
        self.assertEqual(graveyard.occupied_points(chess.BLACK), ())
        self.assertEqual(graveyard.reserve(chess.BLACK).point, graveyard_center(10, 0))
        self.assertIn(HardwareCommand("magnet_off"), hardware.commands)

    def test_captured_colors_use_correct_graveyards(self):
        for color, expected_x2 in ((chess.WHITE, 2), (chess.BLACK, 20)):
            board, move = capture_board(color)
            plan = plan_physical_move(board, move, GraveyardManager())
            self.assertEqual(plan.graveyard_reservation.point.x2, expected_x2)

    def test_occupied_graveyard_slot_is_not_reused(self):
        manager = GraveyardManager()
        first = manager.reserve(chess.WHITE)
        manager.commit(first, chess.Piece(chess.PAWN, chess.WHITE))
        second = manager.reserve(chess.WHITE)
        self.assertNotEqual(first.point, second.point)

    def test_listening_is_paused_for_all_hardware_commands(self):
        listener = FakeListener()
        hardware = ListeningAwareHardware(listener)
        board = chess.Board()
        coordinator = PhysicalMoveCoordinator(PhysicalMoveExecutor(hardware), GraveyardManager())
        coordinator.perform_move(board, chess.Move.from_uci("e2e4"), listener)
        self.assertTrue(hardware.all_commands_while_paused)
        self.assertEqual(listener.pause_count, 1)
        self.assertEqual(listener.resume_count, 1)
        self.assertFalse(listener.paused)

    def test_failure_does_not_push_and_forces_magnet_off(self):
        listener = FakeListener()
        hardware = FakeHardwareDriver(fail_at_command=1)
        board = chess.Board()
        original_fen = board.fen()
        coordinator = PhysicalMoveCoordinator(PhysicalMoveExecutor(hardware), GraveyardManager())
        with self.assertRaises(Exception):
            coordinator.perform_move(board, chess.Move.from_uci("e2e4"), listener)
        self.assertEqual(board.fen(), original_fen)
        self.assertTrue(listener.paused)
        self.assertEqual(listener.resume_count, 0)
        self.assertIn(HardwareCommand("magnet_off"), hardware.commands)

    def test_carriage_ends_at_piece_destination(self):
        board = chess.Board()
        executor = PhysicalMoveExecutor(FakeHardwareDriver(), CarriageState())
        coordinator = PhysicalMoveCoordinator(executor, GraveyardManager())
        coordinator.perform_move(board, chess.Move.from_uci("e2e4"), FakeListener())
        self.assertEqual(executor.carriage.position, board_square_center("e4"))

    def test_magnet_waits_before_each_piece_is_carried(self):
        board, move = capture_board(chess.BLACK)
        graveyard = GraveyardManager()
        plan = plan_physical_move(board, move, graveyard)
        hardware = FakeHardwareDriver()
        delays = []

        def record_delay(seconds):
            delays.append(seconds)
            self.assertEqual(hardware.commands[-1], HardwareCommand("magnet_on"))

        with patch("physical_movement.time.sleep", side_effect=record_delay):
            PhysicalMoveExecutor(hardware).execute(plan, graveyard)

        self.assertEqual(delays, [MAGNET_PICKUP_SETTLE_TIME] * 2)

    def test_castling_uses_separate_upper_and_lower_lanes(self):
        board_fen = "r3k2r/8/8/8/8/8/8/R3K2R"
        cases = (
            ("w", "e1g1", "h1", "f1", Point(15, 1)),
            ("w", "e1c1", "a1", "d1", Point(9, 1)),
            ("b", "e8g8", "h8", "f8", Point(15, 15)),
            ("b", "e8c8", "a8", "d8", Point(9, 15)),
        )
        for turn, uci, rook_from, rook_to, king_park in cases:
            with self.subTest(uci=uci):
                board = chess.Board(f"{board_fen} {turn} KQkq - 0 1")
                move = chess.Move.from_uci(uci)
                plan = plan_physical_move(board, move, GraveyardManager())
                park, rook, finish = plan.operations
                king_from = board_square_center(uci[:2])
                king_to = board_square_center(uci[2:4])
                lower_y2 = king_from.y2 - 1

                self.assertEqual((park.description, rook.description, finish.description), (
                    "park castling king", "move castling rook", "finish castling king",
                ))
                self.assertEqual((park.source, park.destination), (king_from, king_park))
                self.assertEqual((rook.source, rook.destination), (
                    board_square_center(rook_from), board_square_center(rook_to),
                ))
                self.assertEqual((finish.source, finish.destination), (king_park, king_to))
                self.assertEqual(park.carried_segments, (
                    Segment(king_from, Point(king_from.x2, king_park.y2)),
                    Segment(Point(king_from.x2, king_park.y2), king_park),
                ))
                self.assertEqual(rook.carried_segments, (
                    Segment(rook.source, Point(rook.source.x2, lower_y2)),
                    Segment(Point(rook.source.x2, lower_y2), Point(rook.destination.x2, lower_y2)),
                    Segment(Point(rook.destination.x2, lower_y2), rook.destination),
                ))
                self.assertEqual(finish.carried_segments, (
                    Segment(king_park, Point(king_to.x2, king_park.y2)),
                    Segment(Point(king_to.x2, king_park.y2), king_to),
                ))
                for operation in plan.operations:
                    for segment in operation.carried_segments:
                        self.assertIn(segment.axis, ("horizontal", "vertical"))
                        self.assertTrue(point_within_bounds(segment.start))
                        self.assertTrue(point_within_bounds(segment.end))

    def test_castling_executes_three_pickups_and_commits_both_pieces(self):
        cases = (
            ("w", "e1g1", chess.G1, chess.F1, chess.WHITE),
            ("w", "e1c1", chess.C1, chess.D1, chess.WHITE),
            ("b", "e8g8", chess.G8, chess.F8, chess.BLACK),
            ("b", "e8c8", chess.C8, chess.D8, chess.BLACK),
        )
        for turn, uci, king_square, rook_square, color in cases:
            with self.subTest(uci=uci):
                board = chess.Board(f"r3k2r/8/8/8/8/8/8/R3K2R {turn} KQkq - 0 1")
                hardware = FakeHardwareDriver()
                coordinator = PhysicalMoveCoordinator(PhysicalMoveExecutor(hardware), GraveyardManager())
                coordinator.perform_move(board, chess.Move.from_uci(uci), FakeListener())
                self.assertEqual(board.piece_at(king_square), chess.Piece(chess.KING, color))
                self.assertEqual(board.piece_at(rook_square), chess.Piece(chess.ROOK, color))
                self.assertEqual(sum(command.name == "magnet_on" for command in hardware.commands), 3)

    def test_interrupted_castling_does_not_commit_chess_move(self):
        board = chess.Board("r3k2r/8/8/8/8/8/8/R3K2R w KQkq - 0 1")
        original_fen = board.fen()
        hardware = FakeHardwareDriver(fail_at_command=11)  # During the rook leg.
        listener = FakeListener()
        coordinator = PhysicalMoveCoordinator(PhysicalMoveExecutor(hardware), GraveyardManager())
        with self.assertRaises(Exception):
            coordinator.perform_move(board, chess.Move.from_uci("e1g1"), listener)
        self.assertEqual(board.fen(), original_fen)
        self.assertTrue(listener.paused)
        self.assertIn(HardwareCommand("magnet_off"), hardware.commands)

    def test_chess960_castling_remains_unsupported(self):
        board = chess.Board("r3k2r/8/8/8/8/8/8/R3K2R w KQkq - 0 1", chess960=True)
        with self.assertRaises(UnsupportedPhysicalMove):
            plan_physical_move(board, chess.Move.from_uci("e1h1"), GraveyardManager())

    def test_special_moves_are_rejected_before_board_change(self):
        cases = [
            (chess.Board("4k3/P7/8/8/8/8/8/4K3 w - - 0 1"), "a7a8q"),
        ]
        for board, uci in cases:
            before = board.fen()
            with self.assertRaises(UnsupportedPhysicalMove):
                plan_physical_move(board, chess.Move.from_uci(uci), GraveyardManager())
            self.assertEqual(board.fen(), before)


if __name__ == "__main__":
    unittest.main()
