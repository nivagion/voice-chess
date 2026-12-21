# Voice-Controlled Physical Chess Robot

<!-- Add project photo/GIF here -->

A Raspberry Pi chess system that turns spoken moves into physical board movement. The application recognizes English move commands offline, validates them against the current game, asks Stockfish for the opponent's response, and drives a two-axis carriage and electromagnet to move the real pieces.

The repository separates chess rules, speech recognition, visualization, geometry, motion planning, and GPIO access so that the physical planner can be tested without energizing hardware.

## Demo

A photo or short video of the assembled robot should be added here. The repository currently contains chess-piece sprites for the software viewer, but no media showing the physical system.

## Current Status

This is an active hardware prototype, not a finished consumer product.

- **Implemented:** offline English speech recognition, legal-move validation, Stockfish responses, the software board viewer, fake and Raspberry Pi hardware drivers, lane-based movement planning, captures, both sides of castling, en passant, and hardware-free movement tests.
- **In development:** calibration and repeatability testing on the assembled mechanism, physical edge-case validation, recovery procedures, and demo documentation.
- **Planned:** automatic promotion piece replacement, closed-loop homing or position feedback, and a recorded end-to-end hardware demo.

## Features

- Offline, always-on speech recognition with Vosk and a constrained chess vocabulary
- Spoken move normalization into UCI notation, followed by legality checks with `python-chess`
- Stockfish integration with ten selectable difficulty levels and a random legal-move fallback
- Pygame board visualization with last-move highlighting and physical-movement status
- Raspberry Pi GPIO driver for two stepper control channels and an electromagnet
- Test double for safe development of the movement pipeline without physical hardware
- Deterministic lane-based routes that carry pieces between, rather than across, occupied square centers
- Captured-piece tracking by graveyard slot and direct end-of-match restoration from confirmed occupancy
- Separate horizontal and vertical steps-per-square calibration
- Safety behavior that pauses microphone input during movement and leaves it paused after a motion error

## How It Works

```text
Voice input
    -> Vosk speech recognition
    -> spoken phrase to UCI move parsing
    -> python-chess legality validation
    -> Stockfish opponent selection
    -> physical movement planner
    -> stepper motors and electromagnet
```

`main.py` owns the game loop. A move is committed to the in-memory board only after the physical movement completes successfully. If the configured Stockfish executable cannot be found, the application explicitly warns and falls back to a random legal move.

## System Architecture

- `always_on_voice.py` runs Vosk recognition in a background thread and exposes pause/resume controls.
- `voice_moves.py` defines the spoken command vocabulary and resolves transcripts against legal chess moves.
- `main.py` coordinates turns, voice commands, and viewer updates.
- `bot_engine.py` wraps Stockfish through the `python-chess` UCI engine API.
- `physical_geometry.py` maps chess squares and graveyard slots to carriage coordinates and motor steps.
- `physical_movement.py` plans piece operations, executes them, tracks carriage state, and coordinates recovery behavior.
- `physical_hardware.py` provides real GPIO and fake in-memory drivers behind the same interface.
- `viewer.py` renders the logical board and movement status with Pygame.

## Hardware

The implementation targets a Raspberry Pi connected to:

- two direction/stepper control channels for the XY carriage
- an electromagnet for picking up pieces
- a microphone for spoken commands
- a display for the launcher and Pygame board

BCM pin assignments, pulse timing, and calibration values live in `physical_config.py`. Pin assignments should be reviewed against the assembled electronics before running on hardware.

## Raspberry Pi GPIO spajanje

Brojevi u Python kodu koriste **BCM numeraciju**, dok upute za Raspberry Pi
Touch Display 2 koriste **fizičke brojeve pinova** na 40-pinskom konektoru.

| Funkcija | BCM GPIO | Fizički pin |
| --- | ---: | ---: |
| Motor 1 DIR | 20 | 38 |
| Motor 1 STEP | 21 | 40 |
| Motor 2 DIR | 23 | 16 |
| Motor 2 STEP | 24 | 18 |
| Elektromagnet | 17 | 11 |

### Raspberry Pi Touch Display 2 (7 inča)

- DSI plosnati kabel prenosi sliku i dodir.
- Tvornički tropinski kabel za napajanje zaslona postavlja se preko fizičkih
  pinova **2, 4 i 6**: crvena žica mora biti na fizičkom pinu **2 (5 V)**, a
  crna na fizičkom pinu **6 (GND)**.
- Fizički pinovi 2, 4 i 6 rezervirani su za konektor zaslona. Projekt ih ne
  koristi za motore ili elektromagnet, pa nije potrebna promjena GPIO postavki.
- Ako su na pinove 2, 4 ili 6 već spojene žice za napajanje drugih sklopova,
  nemoj ih prebacivati na slobodan signalni GPIO. Napajanje treba razvesti preko
  odgovarajuće 5 V/GND razvodne točke, uz provjeru ukupne struje i zajedničke
  mase.
- Prema trenutačnoj konfiguraciji projekta fizički pin **9** je slobodan GND i
  može zamijeniti GND vod s fizičkog pina 6. Za 5 V vodove s pinova 2 ili 4 nema
  trećeg 5 V pina na zaglavlju; upotrijebi odgovarajući razdjelnik, prolazni
  konektor ili zasebnu 5 V razvodnu točku, nikada signalni GPIO pin.

Prije bilo kakvog prespajanja potpuno isključi napajanje Raspberry Pija.

## Physical Movement System

Board square centers and the graveyard columns are represented on a half-square coordinate grid. Odd coordinates form lanes between square centers. When carrying a piece, the planner moves from the source center into an adjacent lane, travels through the lane network, and enters the destination center only for placement. Magnet-off carriage travel uses a predictable horizontal-then-vertical route.

The executor tracks the last known carriage position. A failed motor segment marks the position as unknown, forces the magnet off, and blocks further automatic movement until the operator restores the board and carriage manually.

## Capture Handling

Each piece color has 16 deterministic graveyard positions outside the board. For a normal capture, the planner:

1. reserves the next graveyard slot,
2. removes the captured piece,
3. deposits it in that slot,
4. moves the attacking piece to the destination square.

The reservation is released if execution fails before the captured piece is deposited. En passant moves the attacking pawn before removing the captured pawn from its actual square. Castling parks the king, moves the rook through a separate lane, then finishes the king's move.

After the magnet releases a piece, the game records the operation and updates confirmed occupancy. **Pospremi figure** simulates a new plan from that occupancy, including both graveyards. Correctly placed pieces stay in place. Interchangeable pieces are assigned to initial squares by minimum corridor distance. Black pieces are completed first, with white blockers relocated as necessary, followed by white pieces. Cycles use a recorded empty temporary square or graveyard slot. This deterministic strategy favors ready destinations and short transfers, without claiming a globally optimal motion plan.

Every carried segment is checked against occupied positions. The planner tries the existing calibrated route first, then searches the same half-square corridor network when blocked. Clearance assumes the combined radius of the carried piece and any stationary piece is at most **3.325 cm**, with 7 cm squares and 3.5 cm centre-to-lane spacing. This envelope has not been measured on the robot. Measure the widest pair of pieces, lateral wobble, overhang, outer-edge clearance and clearance around occupied graveyard slots before real operation.

The viewer shows confirmed physical positions, both graveyards, the planned path and source/destination highlights. Positions change only after a successful release. A failed transfer preserves the last confirmed layout and marks the active transfer uncertain. Automatic continuation remains blocked until manual verification and recovery. No automatic fallback to the old reverse-history plan occurs. State remains in memory, so a restart requires manual restoration.

Promotion identity follows each promoted piece, including captures into a graveyard. Before restoration, the viewer asks the operator to replace each promoted piece with its original pawn at its current location. Once complete, the executor verifies the initial board and graveyard layout, then parks the empty carriage at its starting intersection.

## Calibration

`physical_config.py` is the single source of truth for square size, horizontal and vertical steps per square, pulse timing, GPIO pins, and startup states. `calibrate_square_movement.py` is an interactive Raspberry Pi utility for moving exactly one square per key press, stopping motion, toggling the magnet, and reviewing calibration values.

Calibration controls real hardware and must be run manually on the robot. A typical recalculation is:

```text
new_steps = old_steps * target_distance_cm / measured_distance_cm
```

## Software Stack

- Python 3.10+
- Vosk and `sounddevice`
- `python-chess`
- Stockfish
- Pygame
- `gpiozero` and Raspberry Pi `pinctrl`

## Project Structure

```text
start_voice_chess.sh            Desktop and diagnostic entry point
voice_chess_launcher.py         Tkinter launcher and settings dialog
voice_chess_settings.py         Local preferences and keyboard/pregame choices
motor_and_magnet.py             Manual jog and magnet calibration window
main.py                         Game loop and match controls
voice_moves.py                  Shared voice vocabulary and legal move resolver
always_on_voice.py              Background Vosk listener
bot_engine.py                   Stockfish adapter and difficulty mapping
physical_config.py              GPIO, timing, and calibration values
physical_geometry.py            Board coordinates and lane-path planning
physical_hardware.py            Real and fake hardware drivers
physical_movement.py            Capture planning, execution, and safety state
calibrate_square_movement.py    Manual hardware calibration utility
viewer.py                       Pygame board visualization
tests/                          Hardware-free movement tests
figures/                        Viewer piece sprites
models/                         Offline Vosk model files
```

## Setup

Create a virtual environment and install the Python dependencies:

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install python-chess sounddevice vosk pygame gpiozero evdev
```

On Windows, activate the environment with `.venv\Scripts\activate`. Raspberry Pi audio and GPIO packages may also require system libraries appropriate to the OS image.

Install Stockfish through the operating system or place its executable in one of the paths searched by `bot_engine.py`:

```text
engines/windows/stockfish.exe
engines/linux/stockfish
engines/arm64/stockfish
```

Alternatively, set `STOCKFISH_PATH` to an executable file.

## Running

On the Raspberry Pi, double-click **Voice Chess** on the desktop.
**Nova partija** prepares a standard starting board and empty graveyards.
**Kreni iz pozicije** offers six ready test positions for White/Black kingside
and queenside castling and en passant. Selecting a preset updates the board,
selects the player on move and shows the spoken test command. **Vlastiti FEN**
opens manual FEN entry and **Prikaži FEN** validates it and shows whose turn it is. Color and difficulty are selected before every match, with an option
to remember those choices.

Both flows show the board with White at the bottom, coordinates and a blue
cross at the carriage starting position. Arrange or check the physical pieces,
then confirm the actual board, graveyards, carriage
at the D/E and 4/5 intersection, and the magnet being off. The three confirmations stay beside the start button, with a message naming
what still needs confirming. Starting becomes available when they are complete. FEN preserves turn, castling rights and
en passant. In **Kreni iz pozicije**, tap a graveyard square beside the board
to select a piece or **Prazno**. Each slot is identified by its physical column
(0, 1, 10 or 11) and rank. FEN does not determine
which captured or promoted pieces are physically present in the graveyards.

**Otvori kalibraciju** opens calibration from setup and preserves the FEN and
graveyard choices on return. Confirm the carriage again afterwards.
**Kako postaviti?** explains the preparation steps. Long setup pages scroll,
with large start/cancel controls kept at the bottom of the window.

**Kalibracija magneta** runs the repository's `motor_and_magnet.py`.
Hold the arrows to jog and press **M** to toggle the magnet. The window shows
**Magnet: uključen / isključen**, updated on the next UI tick (15 ms).
Use **Završi kalibraciju** to return. **Kako radi?** contains the technical
directions, Q/Ctrl+C exit shortcuts and the fact that the chosen keyboard
also controls calibration outside the window.

**Settings → Preferred keyboard** shows the saved calibration keyboard.
**Change** selects a different device and **Forget** clears the setting. The
chooser lists readable devices that have all four arrow keys, **M** and **Q**.
A stable `/dev/input/by-id/…-event-kbd` is preferred, with a `by-path` fallback.
A uniquely matched saved keyboard skips selection. If it is missing, choose
again from the available devices. Preferences are stored in
`${XDG_CONFIG_HOME:-$HOME/.config}/voice-chess/settings.json`.

Say a move such as `pawn e two to e four`. **Resign / Predaj**, `resign` and
`resign game` request resignation. **Završi partiju (prekid)**, `quit game`
and `exit game` request an interruption. Confirm in the window or say
`yes` / `confirm` while the microphone is listening. Say `no` to cancel.
The window remains responsive during movement. The microphone pauses during
physical moves, so use the buttons to confirm an end request at that time.
Restoration becomes available once the full move and any manual promotion step
have finished.

The same result screen handles wins, losses, draws, resignations and
interruptions. **Pospremi figure** restores the confirmed starting layout of
that match, including any graveyard pieces already present at setup, then
centers the carriage. Standard matches return to the standard board and empty
graveyards. The viewer continues to show the confirmed physical positions. **Natrag bez pospremanja** leaves the pieces and carriage in place.
If movement fails, check the last reported position, piece and graveyards, with
power isolated before handling the mechanism. The journal lives in the running
game. After a partial failure, leaving without restoring, a crash or a restart,
manually restore the starting layout and center the carriage before another game.

The launcher uses `venv` or `.venv` and runs each game or calibration in a
supervised process. A per-user lock prevents another game or calibration from
this checkout's entry points from opening the board until the first exits and
cleanup finishes. Closing the chessboard window exits immediately through GPIO
cleanup. Terminal closure, Ctrl+C and SIGTERM request shutdown. An unresponsive
child is killed after five seconds before the supervisor drives BCM 17, 21, 24,
20, and 23 low with pull-downs enabled. Cleanup attempts every pin and reports
failures. `VOICE_CHESS_FAKE_HARDWARE=1` skips GPIO use and the supervisor reset.

Software cleanup cannot guarantee pin levels after SIGKILL of the supervisor,
an OS crash, power loss, or GPIO-command failures. External pull-downs on the
motor-driver inputs and magnet switching input are required for an electrical
fail-safe when GPIO is released or the Pi is unavailable. Verify these on the
assembled circuit; software changes do not replace them.

To run from a terminal for logs or diagnostics:

```bash
./start_voice_chess.sh
./start_voice_chess.sh --chess --side w --difficulty 5
./start_voice_chess.sh --calibrate
VOICE_CHESS_FAKE_HARDWARE=1 ./start_voice_chess.sh
```

Fake hardware simulates GPIO and piece motion. It still uses the keyboard for
interactive calibration and the microphone for interactive play. Automated
tests use prerecorded text or mock inputs and do not open either device.

Do not run the real hardware modes until the pin assignments, carriage origin,
emergency-stop procedure, and magnet polarity have been checked.

## Voice Commands

Speak chess squares in English using a file letter (`a`–`h`) and a rank
(`one`–`eight`), such as “e four”. Compact squares such as `e4` also work in
transcripts. The game checks every command against the legal moves of the
current side. A single match is played immediately. If several moves match,
“Conflict. Say the move more precisely.” appears; supply the source square or
another missing detail in a new command. If no move matches, try again.

| Command | Examples |
| --- | --- |
| Source and destination | `pawn e two to e four`, `rook a one a eight`, `e2 e4` |
| Piece and destination | `pawn e4`, `pawn to e four`, `knight f three` |
| Pawn destination | `e4`, `b six` |
| Capture with source | `pawn e4 takes f5`, `pawn e4 f5`, `e4 takes f5`, `e4 to f5 capture` |
| Capture with piece and target | `pawn takes f five`, `queen captures f5` |
| Capture by piece alone | `queen takes`, `knight takes`, `pawn takes` |
| Castle | `castle`, `castles`, `short castle`, `long castle` |
| Promotion | `pawn a7 to a8 queen`, `pawn a8 knight`, `a7 a8 rook`, `a8 bishop`, `pawn b7 takes a8 knight` |

- Piece names, source and destination squares, capture words, castle sides and
  promotion choices all constrain the move. `takes`, `capture` and `captures`
  require a legal capture. With both squares given, the capture word is optional.
  A capture word with only a target and no piece name (e.g. `takes f5`) searches
  for a unique legal capture to that square.
- A bare destination selects a pawn of the side to move. It allows a quiet move
  or en passant (e.g. `d six`). For an ordinary capture, specify a piece name,
  a source square or a capture word. Named pawns can capture by destination.
- Castling accepts `king castle`, `kingside castle`, `king side castle` and `short castle`
  for kingside, and `queen castle`, `queenside castle`, `queen side castle` and
  `long castle` for queenside. `castle` alone requires exactly one legal castle.
  Coordinate-based castling also works.
- Promotion defaults to queen. Specify `queen`, `rook`, `bishop` or `knight`
  (or `q`, `r`, `b`, `n`) to choose a promotion piece. The board prompts for the
  manual replacement and touch confirmation after moving the pawn, for either color.
- Rank aliases include `to`/`too` for two, `tree`/`free` for three, `for` for four,
  and `ate` for eight. Between squares, `to`, `two` and `too` act as connectors.
- Say `help` to display examples. `quit game`, `exit game`, `resign` and
  `resign game` request confirmation. Answer `yes`, `confirm`, `yeah` or `yep`
  to confirm, or `no`, `cancel` or `continue` to cancel.

The vocabulary and command resolver live in `voice_moves.py`. Its
`grammar_phrases()` function supplies the grammar used by the Vosk recognizer
in `always_on_voice.py`. When adding aliases or command forms, update the shared
vocabulary, parser and hardware-free transcript tests together. Use
`vosk.Model.vosk_model_find_word()` with the bundled English model to check the
individual words in any new grammar phrase. The model recognizes `king side`
and `queen side` as separate words; the resolver also accepts the joined
spellings. Compact numeric squares are transcript inputs, while the grammar
uses spoken rank words.

## Limitations

- Automatic piece replacement for promotion and physical Chess960 castling are unavailable.
- The lane planner is deterministic and does not perform global obstacle detection.
- Carriage position is tracked in software; there is no closed-loop position feedback in the current code.
- Recovery after partial movement requires the operator to restore the physical board and re-center the carriage.
- Speech commands and the bundled recognition grammar are English-only.
- Hardware operation and calibration require manual testing on the assembled robot.

## Future Work

- Automate replacing promoted pieces and returning their pawns during restoration.
- Add homing or position sensors for closed-loop recovery.
- Validate movement paths against physical piece dimensions and edge cases on the assembled board.
- Add a recorded hardware demo and assembly documentation.

## Thesis / Academic Context

This project was developed as an academic physical-computing system combining speech interaction, chess software, motion planning, and embedded hardware. Related thesis material and hardware photographs are maintained separately from the runtime code.
