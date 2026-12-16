"""Deterministic restoration from occupancy, with simulated corridor clearance.

The clearance envelope is a combined moving/stationary piece radius of
3.325 cm on the 7 cm board (0.95 half-square units). This matches the existing
half-square lane model with a small margin. Validate the envelope on hardware.
"""
from collections import Counter
from functools import lru_cache
import heapq

import chess

from physical_geometry import (
    Point, Segment, board_square_center, graveyard_center, plan_carried_path,
    point_within_bounds,
)

CLEARANCE_X2 = 0.95


def path_clear(path, occupied, source):
    for segment in path:
        for point in occupied:
            if point == source:
                continue
            x = min(max(point.x2, min(segment.start.x2, segment.end.x2)),
                    max(segment.start.x2, segment.end.x2))
            y = min(max(point.y2, min(segment.start.y2, segment.end.y2)),
                    max(segment.start.y2, segment.end.y2))
            if (point.x2 - x) ** 2 + (point.y2 - y) ** 2 < CLEARANCE_X2 ** 2:
                return False
    return True


def route(source, target, occupied):
    if target in occupied:
        raise ValueError(f"Zauzeto odredište {target.display()}")
    preferred = plan_carried_path(source, target)
    if path_clear(preferred, occupied, source):
        return preferred
    # Search the same half-square corridor network, including outer lanes.
    queue = [(0, source)]
    distances = {source: 0}
    previous = {}
    while queue:
        cost, point = heapq.heappop(queue)
        if cost != distances[point]:
            continue
        if point == target:
            points = [point]
            while point != source:
                point = previous[point]
                points.append(point)
            points.reverse()
            segments = []
            for start, end in zip(points, points[1:]):
                segment = Segment(start, end)
                if segments and segments[-1].axis == segment.axis:
                    segment = Segment(segments.pop().start, end)
                segments.append(segment)
            return tuple(segments)
        for dx, dy in ((-1, 0), (0, -1), (0, 1), (1, 0)):
            next_point = Point(point.x2 + dx, point.y2 + dy)
            if not point_within_bounds(next_point):
                continue
            if not next_point.is_on_lane and next_point != target:
                continue
            segment = Segment(point, next_point)
            if not path_clear((segment,), occupied, source):
                continue
            if cost + 1 < distances.get(next_point, float("inf")):
                distances[next_point] = cost + 1
                previous[next_point] = point
                heapq.heappush(queue, (cost + 1, next_point))
    raise ValueError(f"Nema provjerenog koridora {source.display()} → {target.display()}")


def length(path):
    return sum(abs(s.end.x2 - s.start.x2) + abs(s.end.y2 - s.start.y2) for s in path)


def assignments(pieces, initial):
    """Minimum distance matching within each interchangeable piece group."""
    if Counter(pieces.values()) != Counter(initial.values()):
        raise ValueError("Broj i vrste figura ne odgovaraju početnom rasporedu. Provjeri promocije.")
    result = {}
    for color in (chess.BLACK, chess.WHITE):
        for kind in chess.PIECE_TYPES:
            piece = chess.Piece(kind, color)
            sources = sorted(p for p, value in pieces.items() if value == piece and initial.get(p) != piece)
            targets = sorted(p for p, value in initial.items() if value == piece and pieces.get(p) != piece)

            @lru_cache(None)
            def match(index, mask):
                if index == len(sources):
                    return 0, ()
                options = []
                for i, target in enumerate(targets):
                    if mask & (1 << i):
                        continue
                    cost, suffix = match(index + 1, mask | (1 << i))
                    distance = length(plan_carried_path(sources[index], target))
                    options.append((cost + distance, (i,) + suffix))
                return min(options)

            for source, index in zip(sources, match(0, 0)[1]):
                result[source] = targets[index]
    return result


def plan_restore(pieces, initial):
    """Simulate every placement before returning any operations."""
    from physical_movement import PieceOperation

    layout = pieces.copy()
    pending = assignments(layout, initial)
    operations = []
    temporary = []
    parking = tuple(graveyard_center(column, rank) for column in (0, 1, 10, 11) for rank in range(8))
    parking += tuple(board_square_center(chess.square_name(sq)) for sq in chess.SQUARES)

    def transfer(source, target, *, temporary_move=False):
        path = route(source, target, layout)
        piece = layout[source]
        names = {chess.PAWN: "pješak", chess.KNIGHT: "skakač", chess.BISHOP: "lovac",
                 chess.ROOK: "top", chess.QUEEN: "dama", chess.KING: "kralj"}
        color = "crni" if piece.color == chess.BLACK else "bijeli"
        operations.append(PieceOperation(source, target, path, f"{color} {names[piece.piece_type]}"))
        layout[target] = layout.pop(source)
        destination = pending.pop(source)
        if temporary_move:
            pending[target] = destination
            temporary.append(target)

    def park(source):
        candidates = []
        for point in parking:
            if point in layout or point in initial:
                continue
            try:
                path = route(source, point, layout)
            except ValueError:
                continue
            candidates.append((length(path), point))
        if not candidates:
            raise ValueError(f"Nema slobodnog privremenog mjesta za {source.display()}")
        transfer(source, min(candidates)[1], temporary_move=True)

    def place(source, visiting):
        target = pending[source]
        blocker = target if target in layout else None
        if blocker is not None:
            if blocker in visiting:
                park(blocker)
            elif layout[blocker].color == chess.WHITE and layout[source].color == chess.BLACK:
                # A white blocker may go home directly when that home is empty.
                if pending[blocker] not in layout:
                    transfer(blocker, pending[blocker])
                else:
                    park(blocker)
            else:
                place(blocker, visiting | {source})
        # A cycle may have moved this source to a temporary slot.
        if source in pending:
            transfer(source, pending[source])

    for color in (chess.BLACK, chess.WHITE):
        while any(layout[source].color == color for source in pending):
            sources = [source for source in pending if layout[source].color == color]
            # Prefer ready destinations, then the shortest carried route.
            source = min(sources, key=lambda p: (
                pending[p] in layout, length(plan_carried_path(p, pending[p])), p,
            ))
            place(source, set())
    if layout != initial:
        raise ValueError("Simulirani završni raspored nije početni raspored")
    return tuple(operations), tuple(temporary)
