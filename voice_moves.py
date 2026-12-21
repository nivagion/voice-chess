"""Shared English voice vocabulary and hardware-free legal move resolution."""

import re

import chess


PIECE_WORDS = {chess.piece_name(piece): piece for piece in chess.PIECE_TYPES}
PROMOTION_WORDS = {word: PIECE_WORDS[word] for word in ("queen", "rook", "bishop", "knight")}
PROMOTION_WORDS.update({chess.piece_symbol(piece): piece for piece in PROMOTION_WORDS.values()})
RANK_WORDS = dict(zip(("one", "two", "three", "four", "five", "six", "seven", "eight"), "12345678"))
RANK_WORDS.update({"to": "2", "too": "2", "tree": "3", "free": "3", "for": "4", "ate": "8"})
CONNECTORS = {"to", "two", "too", "2"}
CAPTURE_WORDS = {"takes", "capture", "captures"}
CASTLE_WORDS = ("castle", "castles")
CASTLE_SIDES = {
    "king": True, "king side": True, "kingside": True, "short": True,
    "queen": False, "queen side": False, "queenside": False, "long": False,
}
CONTROL_PHRASES = {
    "help": "help", "quit game": "quit", "exit game": "quit",
    "resign": "resign", "resign game": "resign",
}
CONFIRM_WORDS = ("yes", "confirm", "yeah", "yep")
CANCEL_WORDS = ("no", "cancel", "continue")
FILLER_WORDS = {"piece", "on", "from", "the", "my", "your", "at"}


def grammar_phrases() -> list[str]:
    """Phrases supported by the bundled Vosk English model."""
    squares = [f"{file} {rank}" for file in chess.FILE_NAMES for rank in RANK_WORDS]
    # The model has "king side" and "queen side", but lacks the joined words.
    castles = [f"{side} {castle}" for side in CASTLE_SIDES
               if side not in ("kingside", "queenside") for castle in CASTLE_WORDS]
    words = (set(PIECE_WORDS) | set(PROMOTION_WORDS) | CAPTURE_WORDS |
             (CONNECTORS - {"2"}) | FILLER_WORDS)
    return (squares + sorted(words) + list(CASTLE_WORDS) + castles +
            list(CONTROL_PHRASES) + list(CONFIRM_WORDS) + list(CANCEL_WORDS))


def spoken_control(text: str) -> str | None:
    tokens = _tokens(text)
    if "help" in tokens:
        return "help"
    return CONTROL_PHRASES.get(" ".join(tokens))


def _tokens(text: str) -> list[str]:
    return text.lower().replace("->", " ").replace("-", " ").replace(".", " ").split()


def _take_square(tokens: list[str]) -> int | None:
    """Consume one compact or spoken square, interpreting rank aliases in context."""
    if tokens and re.fullmatch(r"[a-h][1-8]", tokens[0]):
        return chess.parse_square(tokens.pop(0))
    if len(tokens) >= 2 and tokens[0] in chess.FILE_NAMES:
        rank = RANK_WORDS.get(tokens[1], tokens[1])
        if rank in chess.RANK_NAMES:
            square = chess.parse_square(tokens[0] + rank)
            del tokens[:2]
            return square
    return None


def resolve_spoken_moves(board: chess.Board, text: str) -> list[chess.Move]:
    """Return all legal moves satisfying the complete spoken command."""
    tokens = _tokens(text)
    if tokens and tokens[-1] == "quit":
        # Preserve recognition of a complete move followed by a stray quit word.
        tokens.pop()
    tokens = [word for word in tokens if word not in FILLER_WORDS]
    if not tokens:
        return []

    if tokens[-1] in CASTLE_WORDS:
        side = " ".join(tokens[:-1])
        if side and side not in CASTLE_SIDES:
            return []
        return [move for move in board.legal_moves if board.is_castling(move)
                and (not side or board.is_kingside_castling(move) == CASTLE_SIDES[side])]

    piece = None
    if tokens[0] in PIECE_WORDS:
        piece = PIECE_WORDS[tokens.pop(0)]
    # Also accept compact UCI coordinates, including a promotion suffix.
    if len(tokens) == 1 and re.fullmatch(r"[a-h][1-8][a-h][1-8][qrbn]?", tokens[0]):
        uci = tokens[0]
        tokens = [uci[:2], uci[2:4]] + ([uci[4]] if len(uci) == 5 else [])

    capture = bool(tokens and tokens[0] in CAPTURE_WORDS)
    if capture or (tokens and tokens[0] in CONNECTORS):
        tokens.pop(0)

    first = _take_square(tokens)
    source = None
    destination = first
    if first is not None:
        separator = bool(tokens and tokens[0] in CONNECTORS)
        if separator:
            tokens.pop(0)
        if tokens and tokens[0] in CAPTURE_WORDS:
            capture = True
            tokens.pop(0)
        second = _take_square(tokens)
        if second is not None:
            source, destination = first, second
        elif separator:
            return []
    elif not (piece is not None and capture and not tokens):
        return []

    if tokens and tokens[0] in CAPTURE_WORDS:
        capture = True
        tokens.pop(0)

    promotion = None
    if tokens and tokens[0] in PROMOTION_WORDS and destination is not None:
        promotion = PROMOTION_WORDS[tokens.pop(0)]
    if tokens and tokens[0] in CAPTURE_WORDS:
        capture = True
        tokens.pop(0)
    if tokens:
        return []

    bare_destination = piece is None and source is None and not capture
    if bare_destination:
        piece = chess.PAWN

    matches = []
    for move in board.legal_moves:
        if piece is not None and board.piece_type_at(move.from_square) != piece:
            continue
        if source is not None and move.from_square != source:
            continue
        if destination is not None and move.to_square != destination:
            continue
        if capture and not board.is_capture(move):
            continue
        if bare_destination and board.is_capture(move) and not board.is_en_passant(move):
            continue
        if promotion is not None and move.promotion != promotion:
            continue
        if promotion is None and move.promotion not in (None, chess.QUEEN):
            continue
        matches.append(move)
    return matches
