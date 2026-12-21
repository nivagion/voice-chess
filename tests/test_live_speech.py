"""Recognition publication and UI checks without microphone or GPIO access."""
import json
import os
import unittest
from unittest.mock import patch, MagicMock

import chess

from always_on_voice import AlwaysOnVoiceListener
from main import MatchScreen, wait_for_voice_move
from voice_moves import grammar_phrases
import viewer


class LiveSpeechTests(unittest.TestCase):
    def listener(self):
        with patch("always_on_voice.Model"), patch("always_on_voice.KaldiRecognizer"):
            return AlwaysOnVoiceListener("unused", verbose=False)

    def test_recognizer_uses_shared_grammar(self):
        with patch("always_on_voice.Model"), patch("always_on_voice.KaldiRecognizer") as recognizer:
            voice = AlwaysOnVoiceListener("unused", verbose=False)
        model, sample_rate, grammar = recognizer.call_args.args
        self.assertIs(model, voice.model)
        self.assertEqual(sample_rate, voice.sample_rate)
        self.assertEqual(json.loads(grammar), grammar_phrases())

    def test_partial_publication_final_clear_and_pause(self):
        voice = self.listener()
        observed = []
        answers = iter([(False, {"partial": "pawn e two"}),
                        (False, {"partial": "pawn e two to wrong"}),
                        (True, {"text": "pawn e two to e four"})])

        def accept(_data):
            if observed:
                self.assertEqual(voice.get_speech_nowait()[0], observed[-1])
            accepted, result = next(answers)
            voice._rec.PartialResult.return_value = json.dumps(result)
            voice._rec.Result.return_value = json.dumps(result)
            observed.append(result.get("partial", ""))
            if accepted:
                voice._stop.set()
            return accepted

        voice._rec.AcceptWaveform.side_effect = accept
        for _ in range(3):
            voice._audio_q.put(b"fake audio")
        voice._proc_loop()
        self.assertEqual(observed, ["pawn e two", "pawn e two to wrong", ""])
        self.assertEqual(voice.get_speech_nowait(), ("", False))
        self.assertEqual(voice.get_text_nowait(), "pawn e two to e four")
        voice._set_partial("stale")
        voice.pause()
        self.assertEqual(voice.get_speech_nowait(), ("", True))
        with patch.object(voice, "_make_recognizer", return_value=MagicMock()):
            voice.resume()
        self.assertEqual(voice.get_speech_nowait(), ("", False))
        with voice._speech_lock:
            self.assertIsNone(voice.get_speech_nowait())

    def test_only_final_moves_and_invalid_final_stays_visible(self):
        board = chess.Board()
        screen = MatchScreen(board)
        voice = self.listener()
        texts = []
        iteration = 0

        def pump():
            nonlocal iteration
            iteration += 1
            if iteration == 1:
                voice._set_partial("pawn e two")
            elif iteration == 2:
                voice._set_partial("resign")
            elif iteration == 3:
                voice._set_partial("")
                voice._emit("e two to e five")
            elif iteration == 5:
                self.assertIn("Prepoznato: e two to e five", screen.speech)
                voice._set_partial("pawn e two to e four")
            elif iteration == 6:
                voice._set_partial("")
                voice._emit("pawn e two to e four")
            self.assertFalse(board.move_stack)
            self.assertIsNone(screen.pending)
            self.assertLess(iteration, 8)

        with patch.object(viewer, "pump", side_effect=pump), patch.object(viewer, "render"), patch.object(
            viewer, "set_speech", side_effect=texts.append,
        ):
            move = wait_for_voice_move(board, voice, screen)
            self.assertEqual(move.uci(), "e2e4")
            self.assertIn("Čujem: pawn e two", texts)
            self.assertIn("Čujem: resign", texts)
            self.assertEqual(screen.speech, "Prepoznato: pawn e two to e four")
            screen.update_speech(paused=True)
            self.assertNotIn("Slušam", screen.speech)

    def test_final_retention_and_listening_state(self):
        voice = self.listener()
        voice._set_partial("")
        screen = MatchScreen(chess.Board())
        with patch.object(viewer, "render"), patch("main.time.monotonic", return_value=10):
            screen.update_speech(final="wrong words")
        with patch.object(viewer, "render"), patch("main.time.monotonic", return_value=12):
            screen.update_speech(voice)
            self.assertEqual(screen.speech, "Prepoznato: wrong words")
        with patch.object(viewer, "render"), patch("main.time.monotonic", return_value=14):
            screen.update_speech(voice)
            self.assertEqual(screen.speech, "Slušam…")
            voice.pause()
            screen.update_speech(voice)
            self.assertEqual(screen.speech, "Mikrofon pauziran")

    def test_touch_display_portrait_and_landscape_footer(self):
        import pygame
        with patch.dict(os.environ, {"SDL_VIDEODRIVER": "dummy"}):
            for width, height in ((720, 1280), (1280, 720)):
                with self.subTest(resolution=(width, height)):
                    viewer.close()
                    viewer.configure(tile=80)
                    with patch.object(pygame.display, "Info", return_value=MagicMock(current_w=width, current_h=height)):
                        viewer.init()
                    try:
                        viewer.set_controls("Predati partiju?", (
                            ("Potvrdi", lambda: None), ("Nastavi partiju", lambda: None)))
                        viewer.set_speech("Prepoznato: pawn e two to e four queen wrong recognition extra words")
                        viewer.set_status('Odaberi potvrdu ili reci “yes” / “confirm”. Za odustajanje reci “no”.')
                        viewer.render(chess.Board())
                        origin_y = viewer.BORDER + viewer.PAD_TOP + viewer.TILE * 8 + 25
                        lines = sum(len(viewer.wrapped_lines(text, viewer._info_font,
                                   viewer._screen.get_width() - 96))
                                    for text in (viewer._heading, viewer._speech_message, viewer._status_message))
                        text_bottom = origin_y + lines * 20 + 12
                        for rect, _ in viewer._hitboxes:
                            self.assertGreaterEqual(rect.top, text_bottom)
                            self.assertLessEqual(rect.bottom, viewer._screen.get_height())
                            self.assertLessEqual(rect.right, viewer._screen.get_width())
                        self.assertLessEqual(viewer._screen.get_height(), height - 40)
                        self.assertLessEqual(viewer._screen.get_width(), width)
                    finally:
                        viewer.close()
