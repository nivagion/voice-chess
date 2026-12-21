"""Validated, explicitly confirmed physical setup shared by launcher and game."""
import json
from dataclasses import dataclass

import chess
from physical_geometry import graveyard_center
from physical_movement import GraveyardManager


@dataclass
class MatchPosition:
    fen: str
    graveyard: dict
    custom: bool = False

    def board(self):
        board = chess.Board(self.fen)
        if not board.is_valid():
            raise ValueError(f"Pozicija nije valjana (status {board.status()}).")
        return board

    def slots(self):
        result = {}
        for key, symbol in self.graveyard.items():
            try:
                column, rank = map(int, key.split(","))
                point = graveyard_center(column, rank)
                piece = chess.Piece.from_symbol(symbol)
                if piece.piece_type == chess.KING:
                    raise ValueError("Kralj ne može biti u groblju.")
                if piece.color != (column in (0, 1)):
                    raise ValueError("Boja figure ne odgovara groblju.")
                result[point] = piece
            except (TypeError, AttributeError) as exc:
                raise ValueError("Nevaljan zapis utora groblja.") from exc
        return result

    def validate(self):
        self.board()
        self.slots()
        return self

    def payload(self):
        self.validate()
        return json.dumps({"fen": self.fen, "graveyard": self.graveyard, "custom": self.custom})

    @classmethod
    def from_payload(cls, text):
        data = json.loads(text)
        if not isinstance(data, dict) or not isinstance(data.get("graveyard"), dict):
            raise ValueError("Nevaljano početno postavljanje.")
        return cls(data["fen"], data["graveyard"], bool(data.get("custom"))).validate()

    def initialize(self):
        board = self.board()
        graveyard = GraveyardManager()
        graveyard.load_confirmed(self.slots())
        return board, graveyard
