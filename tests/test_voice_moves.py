from io import StringIO
import unittest
from unittest.mock import patch

import chess

from main import MatchScreen, wait_for_voice_move
from voice_moves import grammar_phrases, resolve_spoken_moves


class FakeVoice:
    def __init__(self, *phrases):
        self.phrases = iter(phrases)
        self.calls = 0

    def get_text_nowait(self):
        self.calls += 1
        return next(self.phrases)


class VoiceMoveTests(unittest.TestCase):
    def test_legal_move_in_check_needs_no_confirmation(self):
        board = chess.Board("4k3/8/8/8/8/8/4r3/4K3 w - - 0 1")
        self.assertTrue(board.is_check())
        voice = FakeVoice("king e one to e two")
        with patch("main.viewer.pump"), patch("sys.stdout", new_callable=StringIO) as output:
            move = wait_for_voice_move(board, voice)
        self.assertEqual(move, chess.Move.from_uci("e1e2"))
        self.assertEqual(voice.calls, 1)
        self.assertNotIn("Quit game?", output.getvalue())

    def test_legal_pinned_piece_move_needs_no_confirmation(self):
        board = chess.Board("k3r3/8/8/8/8/8/4R3/4K3 w - - 0 1")
        voice = FakeVoice("rook e two to e three")
        with patch("main.viewer.pump"), patch("sys.stdout", new_callable=StringIO) as output:
            move = wait_for_voice_move(board, voice)
        self.assertEqual(move, chess.Move.from_uci("e2e3"))
        self.assertEqual(voice.calls, 1)
        self.assertNotIn("Quit game?", output.getvalue())

    def test_stray_quit_word_does_not_confirm_a_legal_move(self):
        board = chess.Board("4k3/8/8/8/8/8/4r3/4K3 w - - 0 1")
        voice = FakeVoice("king e one to e two quit")
        with patch("main.viewer.pump"):
            move = wait_for_voice_move(board, voice)
        self.assertEqual(move, chess.Move.from_uci("e1e2"))
        self.assertEqual(voice.calls, 1)

    def test_stray_standalone_quit_is_ignored(self):
        voice = FakeVoice("quit", "pawn e two to e four")
        with patch("main.viewer.pump"), patch("sys.stdout", new_callable=StringIO) as output:
            move = wait_for_voice_move(chess.Board(), voice)
        self.assertEqual(move, chess.Move.from_uci("e2e4"))
        self.assertEqual(voice.calls, 2)
        self.assertNotIn("(confirm)", output.getvalue())

    def test_explicit_quit_requires_yes_or_confirm(self):
        for response in ("yes", "confirm"):
            with self.subTest(response=response):
                voice = FakeVoice("quit game", response)
                with patch("main.viewer.pump"), patch("sys.stdout", new_callable=StringIO) as output:
                    move = wait_for_voice_move(chess.Board(), voice)
                self.assertIsNone(move)
                self.assertEqual(voice.calls, 2)
                self.assertIn("Quit game?", output.getvalue())

    def test_cancel_quit_returns_to_move_input(self):
        voice = FakeVoice("quit game", "no", "pawn e two to e four")
        with patch("main.viewer.pump"), patch("sys.stdout", new_callable=StringIO) as output:
            move = wait_for_voice_move(chess.Board(), voice)
        self.assertEqual(move, chess.Move.from_uci("e2e4"))
        self.assertEqual(voice.calls, 3)
        self.assertIn("Okay, continuing.", output.getvalue())


class LegalMoveResolverTests(unittest.TestCase):
    def assert_moves(self, board, phrases, *expected):
        if isinstance(board, str):
            board = chess.Board(board)
        for phrase in phrases:
            with self.subTest(phrase=phrase):
                before = board.fen()
                self.assertEqual({move.uci() for move in resolve_spoken_moves(board, phrase)}, set(expected))
                self.assertEqual(board.fen(), before)

    def test_coordinates_and_rank_connector_context(self):
        self.assert_moves(chess.Board(), (
            "pawn e two to e four", "pawn e two e four", "e2 e4", "e2 to e4", "e2e4",
            "e two to e four", "e two two e four", "e too to e four", "e to to e for",
            "e two e4", "pawn e2 e four", "e2-e4", "e 2 to e 4",
        ), "e2e4")
        self.assert_moves(chess.Board(), ("rook e two to e four", "pawn e2 takes e4",
                                          "pawn e two to e five", "pawn e2 e4 king",
                                          "pawn e2 e4 pawn", "e2 e4 queen", "pawn e2 e4 f5"))
        self.assert_moves(chess.Board(), ("knight g one to f three",), "g1f3")
        self.assert_moves("4k3/8/8/8/8/8/4K3/R7 w - - 0 1", ("rook a one a eight",), "a1a8")

    def test_capture_commands_and_constraints(self):
        board = "4k3/8/8/5p2/4P3/8/8/4K3 w - - 0 1"
        self.assert_moves(board, (
            "pawn e4 takes f5", "pawn e4 f5", "e4 to f5 capture", "e4 takes f5", "pawn takes f5",
            "pawn e four takes f five", "pawn e four f five", "e four to f five capture",
            "e four takes f five", "pawn takes f five", "pawn captures f five", "pawn capture f5",
            "pawn takes", "pawn f5", "takes f five", "pawn e4 to f5 captures",
        ), "e4f5")
        self.assert_moves(board, ("rook e4 takes f5", "pawn takes e5", "pawn e4 takes e5", "f5"))
        queen = "4k3/8/8/4p3/4Q3/8/8/4K3 w - - 0 1"
        self.assert_moves(queen, ("queen takes", "queen takes e5", "queen e four e five",
                                  "queen e four to e five captures"), "e4e5")
        self.assert_moves(queen, ("queen takes f5", "queen takes f five", "queen e three takes e5"))
        for fen, piece, move in (
            ("4k3/8/8/4p3/4R3/8/8/4K3 w - - 0 1", "rook", "e4e5"),
            ("4k3/8/8/3p4/8/2N5/8/4K3 w - - 0 1", "knight", "c3d5"),
            ("4k3/8/8/5p2/4B3/8/8/4K3 w - - 0 1", "bishop", "e4f5"),
            ("4k3/8/8/8/8/8/4r3/4K3 w - - 0 1", "king", "e1e2"),
        ):
            self.assert_moves(fen, (f"{piece} takes",), move)

    def test_pawn_destination_by_side_and_capture_type(self):
        self.assert_moves(chess.Board(), ("pawn e4", "pawn to e4", "pawn e four", "e4", "e four"), "e2e4")
        self.assert_moves("4k3/1p6/8/8/8/8/8/4K3 b - - 0 1", ("pawn b6", "b six"), "b7b6")
        self.assert_moves("4k3/8/8/4p3/8/8/8/4K3 b - - 0 1", ("pawn e four",), "e5e4")
        for fen, phrases, move in (
            ("4k3/8/8/3pP3/8/8/8/4K3 w - d6 0 1", ("d six", "pawn takes d six"), "e5d6"),
            ("4k3/8/8/8/3Pp3/8/8/4K3 b - d3 0 1", ("d three", "pawn takes d three"), "e4d3"),
        ):
            self.assert_moves(fen, phrases, move)
        ordinary = "4k3/8/3p4/4P3/8/8/8/4K3 w - - 0 1"
        self.assert_moves(ordinary, ("d six", "d6"))
        self.assert_moves(ordinary, ("pawn d six", "pawn takes d six", "e five d six"), "e5d6")
        mixed = "4k3/8/8/3pP3/8/8/8/4K3 w - - 0 1"
        self.assert_moves(mixed, ("d6",))

    def test_ambiguity_after_constraints(self):
        knights = "4k3/8/8/8/8/8/3p4/1N2KN2 w - - 0 1"
        self.assert_moves(knights, ("knight d two", "knight takes d two", "knight takes"), "b1d2", "f1d2")
        self.assert_moves(knights, ("knight b one to d two",), "b1d2")
        self.assert_moves(knights, ("f1 d2",), "f1d2")
        pawns = "4k3/8/8/8/3p4/2P1P3/8/4K3 w - - 0 1"
        self.assert_moves(pawns, ("pawn d four", "pawn takes d four"), "c3d4", "e3d4")
        self.assert_moves(pawns, ("d four",))
        self.assert_moves(pawns, ("pawn c three takes d four",), "c3d4")

    def test_castling_aliases_and_side_to_move(self):
        board = chess.Board("r3k2r/8/8/8/8/8/8/R3K2R w KQkq - 0 1")
        for rank, side in (("1", chess.WHITE), ("8", chess.BLACK)):
            board.turn = side
            short, long = f"e{rank}g{rank}", f"e{rank}c{rank}"
            self.assert_moves(board, ("castle", "castles"), short, long)
            self.assert_moves(board, ("king castle", "kingside castle", "king side castle", "short castle",
                                      "short castles", f"king e{rank} g{rank}"), short)
            self.assert_moves(board, ("queen castle", "queenside castle", "queen side castle", "long castle",
                                      f"e{rank} c{rank}"), long)
            self.assert_moves(board, ("rook castle", f"rook e{rank} g{rank}", f"king e{rank} takes g{rank}"))
        short_only = "4k3/8/8/8/8/8/8/4K2R w K - 0 1"
        self.assert_moves(short_only, ("castle", "castles"), "e1g1")
        self.assert_moves(short_only, ("long castle",))
        self.assert_moves(chess.Board(), ("castle", "short castle"))

    def test_promotion_choice_and_default(self):
        white = "4k3/P7/8/8/8/8/8/4K3 w - - 0 1"
        self.assert_moves(white, ("pawn a7 to a8 queen", "pawn a7 a8 queen", "a7 a8 queen",
                                  "pawn a8 queen", "a8 queen", "pawn a seven to a eight queen",
                                  "pawn a7 a8", "a8", "pawn a eight"), "a7a8q")
        for name, letter in (("knight", "n"), ("bishop", "b"), ("rook", "r"), ("queen", "q")):
            self.assert_moves(white, (f"pawn a eight {name}", f"a7 a8 {letter}"), f"a7a8{letter}")
        self.assert_moves(white, ("pawn a eight king", "a8 pawn", "pawn a7 a8 king", "a8 dragon"))
        black = "4k3/8/8/8/8/8/p7/4K3 b - - 0 1"
        self.assert_moves(black, ("pawn a one", "a2 a1"), "a2a1q")
        self.assert_moves(black, ("pawn a two to a one knight", "a one knight"), "a2a1n")
        capture = "r3k3/1P6/8/8/8/8/8/4K3 w - - 0 1"
        self.assert_moves(capture, ("pawn b7 takes a8 knight", "pawn b seven takes a eight knight",
                                    "b7 a8 capture knight", "b7 a8 knight capture"), "b7a8n")
        self.assert_moves(capture, ("pawn takes a8",), "b7a8q")
        self.assert_moves(capture, ("a8", "a8 knight"))
        ambiguous = "1r2k3/P1P5/8/8/8/8/8/4K3 w - - 0 1"
        self.assert_moves(ambiguous, ("pawn takes b eight",), "a7b8q", "c7b8q")
        self.assert_moves(ambiguous, ("pawn b eight rook",), "a7b8r", "c7b8r")
        self.assert_moves(ambiguous, ("pawn a seven takes b eight rook",), "a7b8r")

    def test_conflict_error_and_help_allow_retry(self):
        board = chess.Board("4k3/8/8/8/8/8/8/1N2KN2 w - - 0 1")
        voice = FakeVoice("knight d two", "knight takes d two", "help", "knight f one to d two")
        screen = MatchScreen(board)
        with patch("main.viewer.pump"), patch.object(screen, "set_status", wraps=screen.set_status) as status:
            move = wait_for_voice_move(board, voice, screen)
        self.assertEqual(move.uci(), "f1d2")
        self.assertEqual(voice.calls, 4)
        self.assertEqual([call.args[0] for call in status.call_args_list], [
            "Conflict. Say the move more precisely.", "No matching legal move. Try again.", MatchScreen.HELP_TEXT,
        ])

    def test_grammar_contains_shared_spoken_forms(self):
        phrases = grammar_phrases()
        for phrase in ("e two", "e to", "f five", "takes", "capture", "captures", "castle", "castles",
                       "king side castle", "queen side castle", "short castle", "long castle", "knight",
                       "to", "two", "quit game", "resign", "confirm", "help"):
            self.assertIn(phrase, phrases)


if __name__ == "__main__":
    unittest.main()
