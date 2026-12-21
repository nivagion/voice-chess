"""Move classification, planning, transactional execution, and state tracking."""

from __future__ import annotations

import enum
import threading
import time
from dataclasses import dataclass
from typing import Callable, Protocol

import chess

from physical_config import MAGNET_PICKUP_SETTLE_TIME
from physical_geometry import (
    START_POSITION,
    Point,
    Segment,
    board_square_center,
    graveyard_center,
    plan_carriage_path,
    plan_carried_path,
)
from physical_hardware import HardwareDriver


class MovementState(enum.Enum):
    LISTENING = "LISTENING"
    MOVE_RECOGNIZED = "MOVE_RECOGNIZED"
    PLANNING = "PLANNING"
    MOVING = "MOVING"
    MOVE_COMPLETE = "MOVE_COMPLETE"
    ERROR = "ERROR"


class UnsupportedPhysicalMove(ValueError):
    pass


class PausableListener(Protocol):
    def pause(self) -> None: ...
    def resume(self) -> None: ...


@dataclass(frozen=True)
class GraveyardReservation:
    color: chess.Color
    point: Point


class GraveyardManager:
    """Tracks 16 deterministic slots for each captured-piece color."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self._occupied: dict[chess.Color, dict[Point, chess.Piece | None]] = {
            chess.WHITE: {point: None for point in self._ordered_points(chess.WHITE)},
            chess.BLACK: {point: None for point in self._ordered_points(chess.BLACK)},
        }
        self._reserved: set[Point] = set()

    @staticmethod
    def _ordered_points(color: chess.Color) -> tuple[Point, ...]:
        columns = (1, 0) if color == chess.WHITE else (10, 11)
        return tuple(graveyard_center(column, rank) for column in columns for rank in range(8))

    def reserve(self, color: chess.Color) -> GraveyardReservation:
        for point, piece in self._occupied[color].items():
            if piece is None and point not in self._reserved:
                self._reserved.add(point)
                return GraveyardReservation(color, point)
        raise RuntimeError(f"No free {'white' if color else 'black'} graveyard slot")

    def commit(self, reservation: GraveyardReservation, piece: chess.Piece) -> None:
        if reservation.point not in self._reserved:
            raise RuntimeError("Graveyard slot is not reserved")
        if self._occupied[reservation.color][reservation.point] is not None:
            raise RuntimeError("Graveyard slot is already occupied")
        self._occupied[reservation.color][reservation.point] = piece
        self._reserved.remove(reservation.point)

    def release(self, reservation: GraveyardReservation) -> None:
        self._reserved.discard(reservation.point)

    def occupied_points(self, color: chess.Color) -> tuple[Point, ...]:
        return tuple(point for point, piece in self._occupied[color].items() if piece is not None)

    def load_confirmed(self, pieces):
        self.reset()
        for point, piece in pieces.items():
            if point not in self._occupied[piece.color]:
                raise ValueError("Piece is in the wrong graveyard")
            self._occupied[piece.color][point] = piece

    def pieces(self):
        return {point: piece for slots in self._occupied.values()
                for point, piece in slots.items() if piece is not None}

    def update_slot(self, point: Point, piece: chess.Piece | None) -> None:
        for slots in self._occupied.values():
            if point in slots:
                slots[point] = piece
                return

    def remove(self, reservation: GraveyardReservation) -> None:
        self._occupied[reservation.color][reservation.point] = None


@dataclass(frozen=True)
class PieceOperation:
    source: Point
    destination: Point
    carried_segments: tuple[Segment, ...]
    description: str

    def reversed(self) -> PieceOperation:
        return PieceOperation(
            self.destination, self.source,
            tuple(Segment(segment.end, segment.start) for segment in reversed(self.carried_segments)),
            self.description,
        )


@dataclass(frozen=True)
class CompletedOperation:
    operation: PieceOperation
    graveyard_slot: GraveyardReservation | None


@dataclass(frozen=True)
class ManualPromotion:
    square: chess.Square
    piece: chess.Piece
    location: Point | None = None


@dataclass(frozen=True)
class PhysicalMovePlan:
    move: chess.Move
    operations: tuple[PieceOperation, ...]
    captured_piece: chess.Piece | None = None
    graveyard_reservation: GraveyardReservation | None = None


@dataclass
class CarriageState:
    position: Point = START_POSITION
    position_known: bool = True
    magnet_on: bool = False

    def reset_to_board_center(self) -> None:
        """Reset software tracking only after manual physical repositioning."""
        self.position = START_POSITION
        self.position_known = True
        self.magnet_on = False


@dataclass
class ExecutionFailure(RuntimeError):
    message: str
    operation_index: int
    segment_index: int | None
    last_known_position: Point
    position_known: bool

    def __str__(self) -> str:
        segment = "" if self.segment_index is None else f", carried segment {self.segment_index + 1}"
        return f"{self.message}; operation {self.operation_index + 1}{segment}, last position {self.last_known_position.display()}"


def _plan_castling_move(board: chess.Board, move: chess.Move) -> PhysicalMovePlan:
    """Park the king above the rank while the rook travels below it."""
    if board.chess960:
        raise UnsupportedPhysicalMove("Chess960 castling is not physically implemented.")

    king_source = board_square_center(chess.square_name(move.from_square))
    king_target = board_square_center(chess.square_name(move.to_square))
    rank = chess.square_rank(move.from_square) + 1
    kingside = board.is_kingside_castling(move)
    rook_source = board_square_center(f"{'h' if kingside else 'a'}{rank}")
    rook_target = board_square_center(f"{'f' if kingside else 'd'}{rank}")

    upper_y2 = king_source.y2 + 1
    lower_y2 = king_source.y2 - 1
    # Park above the border shared by the king's and rook's final squares.
    king_park = Point((king_target.x2 + rook_target.x2) // 2, upper_y2)
    king_upper_start = Point(king_source.x2, upper_y2)
    king_upper_target = Point(king_target.x2, upper_y2)
    rook_lower_start = Point(rook_source.x2, lower_y2)
    rook_lower_target = Point(rook_target.x2, lower_y2)

    return PhysicalMovePlan(move, (
        PieceOperation(king_source, king_park, (
            Segment(king_source, king_upper_start),
            Segment(king_upper_start, king_park),
        ), "park castling king"),
        PieceOperation(rook_source, rook_target, (
            Segment(rook_source, rook_lower_start),
            Segment(rook_lower_start, rook_lower_target),
            Segment(rook_lower_target, rook_target),
        ), "move castling rook"),
        PieceOperation(king_park, king_target, (
            Segment(king_park, king_upper_target),
            Segment(king_upper_target, king_target),
        ), "finish castling king"),
    ))


def _plan_en_passant_move(
    board: chess.Board,
    move: chess.Move,
    graveyard: GraveyardManager,
) -> PhysicalMovePlan:
    source = board_square_center(chess.square_name(move.from_square))
    destination = board_square_center(chess.square_name(move.to_square))
    captured_square = chess.square(chess.square_file(move.to_square), chess.square_rank(move.from_square))
    captured_piece = board.piece_at(captured_square)
    if captured_piece is None or captured_piece.piece_type != chess.PAWN or captured_piece.color == board.turn:
        raise ValueError("En passant capture square has no opposing pawn")
    captured_source = board_square_center(chess.square_name(captured_square))

    forward = 1 if board.turn == chess.WHITE else -1
    source_lane = Point(source.x2, source.y2 + forward)
    crossing_x2 = (source.x2 + destination.x2) // 2
    crossing_start = Point(crossing_x2, source_lane.y2)
    crossing_end = Point(crossing_x2, destination.y2 + forward)
    destination_lane = Point(destination.x2, crossing_end.y2)
    # Enter from beyond the destination so the carried pawn stays clear of
    # the captured pawn, which remains on the board until the next operation.
    attacker = PieceOperation(source, destination, (
        Segment(source, source_lane),
        Segment(source_lane, crossing_start),
        Segment(crossing_start, crossing_end),
        Segment(crossing_end, destination_lane),
        Segment(destination_lane, destination),
    ), "move en passant pawn")

    reservation = graveyard.reserve(captured_piece.color)
    captured = PieceOperation(
        captured_source,
        reservation.point,
        plan_carried_path(captured_source, reservation.point, departure_y2=captured_source.y2 - forward),
        "remove en passant pawn",
    )
    return PhysicalMovePlan(move, (attacker, captured), captured_piece, reservation)


def plan_physical_move(
    board: chess.Board,
    move: chess.Move,
    graveyard: GraveyardManager,
    *,
    manual_promotion=False,
) -> PhysicalMovePlan:
    if move not in board.legal_moves:
        raise ValueError(f"Move is not legal in the current position: {move.uci()}")
    if board.is_castling(move):
        return _plan_castling_move(board, move)
    if board.is_en_passant(move):
        return _plan_en_passant_move(board, move, graveyard)
    if move.promotion is not None and not manual_promotion:
        raise UnsupportedPhysicalMove("Promotion is recognized but physical execution is not implemented yet.")

    source = board_square_center(chess.square_name(move.from_square))
    destination = board_square_center(chess.square_name(move.to_square))
    # Legal straight moves have a clear rank or file. On captures the target
    # is removed before this operation, leaving the destination clear too.
    if source.x2 == destination.x2 or source.y2 == destination.y2:
        attacker_path = (Segment(source, destination),)
    else:
        attacker_path = plan_carried_path(source, destination)
    attacker = PieceOperation(source, destination, attacker_path, "move attacking piece")

    if not board.is_capture(move):
        return PhysicalMovePlan(move, (attacker,))

    captured_piece = board.piece_at(move.to_square)
    if captured_piece is None:
        raise ValueError("Capture target has no piece")
    reservation = graveyard.reserve(captured_piece.color)
    captured = PieceOperation(
        destination,
        reservation.point,
        plan_carried_path(destination, reservation.point),
        "remove captured piece",
    )
    return PhysicalMovePlan(move, (captured, attacker), captured_piece, reservation)


class PhysicalMoveExecutor:
    def __init__(self, hardware: HardwareDriver, carriage: CarriageState | None = None) -> None:
        self.hardware = hardware
        self.carriage = carriage or CarriageState()

    def _move_segment(self, segment: Segment, operation_index: int, segment_index: int | None) -> None:
        try:
            self.hardware.move(segment)
        except BaseException as exc:
            # Without feedback, a failed segment may have moved partially.
            self.carriage.position_known = False
            raise ExecutionFailure(
                f"{segment.start.display()} → {segment.end.display()}: {exc}", operation_index, segment_index,
                self.carriage.position, self.carriage.position_known,
            ) from exc
        self.carriage.position = segment.end

    def move_empty(self, destination: Point, operation_index: int = 0) -> None:
        if not self.carriage.position_known:
            raise RuntimeError("Carriage position is unknown; verify its physical position")
        for segment in plan_carriage_path(self.carriage.position, destination):
            self._move_segment(segment, operation_index, None)

    def execute_operation(self, operation: PieceOperation, operation_index: int) -> None:
        stage = "approaching source"
        try:
            self.move_empty(operation.source, operation_index)
            stage = "picking up piece"
            self.hardware.magnet_on()
            self.carriage.magnet_on = True
            time.sleep(MAGNET_PICKUP_SETTLE_TIME)
            for segment_index, segment in enumerate(operation.carried_segments):
                self._move_segment(segment, operation_index, segment_index)
            stage = "releasing piece at destination"
            self.hardware.magnet_off()
        except BaseException as exc:
            try:
                self.hardware.magnet_off()
            except Exception as cleanup_error:
                print(f"Magnet shutoff failed: {cleanup_error}")
            if isinstance(exc, ExecutionFailure):
                raise
            raise ExecutionFailure(
                f"{stage}: {exc}", operation_index, None,
                self.carriage.position, self.carriage.position_known,
            ) from exc
        finally:
            self.carriage.magnet_on = False

    def execute(
        self, plan: PhysicalMovePlan, graveyard: GraveyardManager,
        on_complete: Callable[[CompletedOperation], None] = lambda _operation: None,
    ) -> None:
        reservation = plan.graveyard_reservation
        try:
            for index, operation in enumerate(plan.operations):
                self.execute_operation(operation, index)
                slot = reservation if reservation and operation.destination == reservation.point else None
                if slot is not None:
                    graveyard.commit(slot, plan.captured_piece)
                on_complete(CompletedOperation(operation, slot))
        finally:
            if reservation is not None:
                graveyard.release(reservation)


class PhysicalMoveCoordinator:
    """Track physical operations independently of the committed chess moves."""

    def __init__(
        self, executor: PhysicalMoveExecutor, graveyard: GraveyardManager,
        initial_board: chess.Board | None = None,
    ) -> None:
        self.executor = executor
        self.graveyard = graveyard
        self.state = MovementState.LISTENING
        self.last_error: BaseException | None = None
        self.initial_pieces = None
        self.pieces: dict[Point, chess.Piece] = {}
        self.history: list[CompletedOperation | ManualPromotion] = []
        self._move_start = None
        self._worker = None
        self.promoted_points = set()
        self.restore_plan = ()
        self.temporary_points = ()
        self.active_operation = None
        self.uncertain_operation = None
        if initial_board is not None:
            self._record_initial_board(initial_board)

    def _record_initial_board(self, board: chess.Board) -> None:
        self.initial_pieces = {
            board_square_center(chess.square_name(square)): piece
            for square, piece in board.piece_map().items()
        }
        self.initial_pieces.update(self.graveyard.pieces())
        self.initial_graveyard = self.graveyard.pieces().copy()
        self.pieces = self.initial_pieces.copy()

    def _run_hardware(self, action, pump) -> None:
        failure = None

        def run():
            nonlocal failure
            try:
                action()
            except BaseException as exc:
                failure = exc

        worker = self._worker = threading.Thread(target=run, name="physical-move", daemon=False)
        worker.start()
        while worker.is_alive():
            pump()
            worker.join(timeout=0.01)
        self._worker = None
        if failure is not None:
            raise failure

    def wait_for_hardware(self) -> None:
        if self._worker is not None and self._worker.ident is not None:
            self._worker.join()

    def _move_piece(self, operation: PieceOperation) -> None:
        self.pieces[operation.destination] = self.pieces.pop(operation.source)
        if operation.source in self.promoted_points:
            self.promoted_points.remove(operation.source)
            self.promoted_points.add(operation.destination)

    def _record_completed(self, completed: CompletedOperation) -> None:
        self._move_piece(completed.operation)
        self.history.append(completed)

    def perform_move(
        self,
        board: chess.Board,
        move: chess.Move,
        listener: PausableListener,
        *,
        pump: Callable[[], None] = lambda: None,
        status: Callable[[str], None] = lambda _message: None,
        promote: Callable[[ManualPromotion, bool], None] | None = None,
    ) -> PhysicalMovePlan:
        if self.state is MovementState.ERROR:
            raise RuntimeError("Verify the physical board and carriage after the previous error")
        if self.initial_pieces is None:
            self._record_initial_board(board)
        self._move_start = len(self.history)
        self.state = MovementState.MOVE_RECOGNIZED
        status(f"Prepoznat potez {move.uci()}")
        self.state = MovementState.PLANNING
        plan = None
        try:
            plan = plan_physical_move(board, move, self.graveyard, manual_promotion=promote is not None)
            listener.pause()
            self.state = MovementState.MOVING
            status(f"U tijeku je potez {move.uci()}")
            self._run_hardware(lambda: self.executor.execute(plan, self.graveyard, self._record_completed), pump)
            if move.promotion is not None:
                promotion = ManualPromotion(move.to_square, chess.Piece(move.promotion, board.turn))
                promote(promotion, False)
                self.pieces[board_square_center(chess.square_name(promotion.square))] = promotion.piece
                self.history.append(promotion)
                self.promoted_points.add(board_square_center(chess.square_name(promotion.square)))
        except UnsupportedPhysicalMove:
            self.state = MovementState.LISTENING
            raise
        except Exception as exc:
            self.state = MovementState.ERROR
            self.last_error = exc
            if plan is not None and plan.graveyard_reservation is not None:
                self.graveyard.release(plan.graveyard_reservation)
            raise

        board.push(move)
        self._move_start = None
        self.state = MovementState.MOVE_COMPLETE
        status(f"Izvršen potez {move.uci()}")
        self.state = MovementState.LISTENING
        listener.resume()
        return plan

    def restore(self, *, pump, status, promote=None, refresh=lambda: None) -> None:
        from physical_restore import plan_restore

        if self.state is MovementState.ERROR or not self.executor.carriage.position_known:
            raise RuntimeError("Verify the physical board and carriage before moving again")
        self.state = MovementState.PLANNING
        self._move_start = None
        try:
            tracked_graveyard = self.graveyard.pieces()
            physical_graveyard = {point: piece for point, piece in self.pieces.items()
                                  if point.x2 < 4 or point.x2 > 18}
            if tracked_graveyard != physical_graveyard:
                raise RuntimeError("Graveyard tracking differs from confirmed physical occupancy")
            # Promoted pieces retain their identity as they move or are captured.
            normalized = self.pieces.copy()
            for point in sorted(self.promoted_points):
                piece = normalized[point]
                normalized[point] = chess.Piece(chess.PAWN, piece.color)
            self.restore_plan, self.temporary_points = plan_restore(normalized, self.initial_pieces)
            for point in sorted(self.promoted_points):
                piece = self.pieces[point]
                if promote is None:
                    raise RuntimeError("Potrebna je potvrda ručnog povrata promovirane figure u pješaka")
                square = chess.square(point.x2 // 2 - 2, point.y2 // 2) if 4 <= point.x2 <= 18 else chess.A1
                promote(ManualPromotion(square, piece, point), True)
                self.pieces[point] = normalized[point]
                self.graveyard.update_slot(point, normalized[point])
                self.promoted_points.remove(point)
                refresh()
            self.state = MovementState.MOVING
            total = len(self.restore_plan)
            for index, operation in enumerate(self.restore_plan):
                self.active_operation = operation
                source = operation.source
                target = operation.destination
                def label(point):
                    if 4 <= point.x2 <= 18 and 0 <= point.y2 <= 14:
                        return chess.square_name(chess.square(point.x2 // 2 - 2, point.y2 // 2))
                    return f"groblje {point.display()}"
                status(f"Pospremanje {index + 1}/{total} · {operation.description} · {label(source)} -> {label(target)}")
                refresh()
                try:
                    self._run_hardware(lambda: self.executor.execute_operation(operation, index), pump)
                except Exception as exc:
                    raise RuntimeError(f"Pospremanje {index + 1}/{total} · {operation.description}. {exc}") from exc
                self._move_piece(operation)
                for color in chess.COLORS:
                    if source in self.graveyard.occupied_points(color):
                        self.graveyard.remove(GraveyardReservation(color, source))
                self.graveyard.update_slot(target, self.pieces[target])
                self.active_operation = None
                refresh()
            if self.pieces != self.initial_pieces or self.graveyard.pieces() != self.initial_graveyard:
                raise RuntimeError("Restored positions do not match the starting layout")
            status("Vraćanje nosača na sjecište d4/e4/d5/e5.")
            self._run_hardware(lambda: self.executor.move_empty(START_POSITION), pump)
        except Exception as exc:
            self.state = MovementState.ERROR
            self.last_error = exc
            self.uncertain_operation = self.active_operation
            refresh()
            raise
        self.history.clear()
        self.state = MovementState.MOVE_COMPLETE

    def acknowledge_error_after_manual_recovery(self, listener: PausableListener) -> None:
        """After a failed move, acknowledge restoring the pre-move layout and centring the carriage."""
        if self.state is not MovementState.ERROR or self._move_start is None:
            raise RuntimeError("There is no failed game move to acknowledge")
        self.executor.hardware.magnet_off()
        self.executor.carriage.reset_to_board_center()
        for completed in reversed(self.history[self._move_start:]):
            self._move_piece(completed.operation.reversed())
            if completed.graveyard_slot is not None:
                self.graveyard.remove(completed.graveyard_slot)
        del self.history[self._move_start:]
        self._move_start = None
        self.last_error = None
        listener.resume()
        self.state = MovementState.LISTENING
