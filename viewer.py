import os
import chess

from physical_geometry import LEFT_GRAVEYARD_COLUMNS, RIGHT_GRAVEYARD_COLUMNS, RANKS


# veličina polja u pikselima
TILE = 80
# širina okvira oko ploče u pikselima
BORDER = 20
# boje polja
LIGHT = (240, 217, 181)
DARK  = (181, 136, 99)
# boja zadnjeg poteza
HL_LAST = (246, 246, 105)

# padding oko ploče za ispis oznaka (file/rank) i info linije
PAD_LEFT   = 28  # brojevi rankova
PAD_RIGHT  = 28  # brojevi rankova
PAD_TOP    = 22  # bvoje fileova
PAD_BOTTOM = 310
LAYOUT_MARGIN = 8
GRAVEYARD_COLUMNS = LEFT_GRAVEYARD_COLUMNS + RIGHT_GRAVEYARD_COLUMNS

# Putanja do foldera sa slikama figura
FIGURES_DIR = os.path.join(os.path.dirname(__file__), "figures")

# Ove varijable viewer koristi kao flagove / cache
_enabled = False  # True ako je init() uspio i prozor je aktivan
_warned = False
_piece_cache = {}
_screen = None
_info_font = None
_status_message = ""
_speech_message = ""
_heading = ""
_buttons = ()
_hitboxes = []
_physical_pieces = None
_active_operation = None
_uncertain_operation = None

# Mapiranje tipa figure na slovo iz imena PNG datoteka
PIECE_LETTER = {
    chess.PAWN: 'p', chess.KNIGHT: 'n', chess.BISHOP: 'b',
    chess.ROOK: 'r', chess.QUEEN: 'q', chess.KING: 'k',
}

def configure(*, figures_dir: str | None = None, tile: int | None = None):
    """Zvati prije init() ako se želi promijeniti default lokaciju za slike ili veličinu polja."""
    global FIGURES_DIR, TILE
    if figures_dir:
        FIGURES_DIR = figures_dir
    if tile:
        TILE = int(tile)

def tile_for_width(width):
    """Fit the eight board files and four physical graveyard columns."""
    return max(1, (width - 2 * LAYOUT_MARGIN - PAD_LEFT - PAD_RIGHT) // 12)


def board_origin(width, tile):
    return (width - 8 * tile) // 2, BORDER + PAD_TOP


def graveyard_rects(width, tile):
    """Image-relative square bounds keyed by (physical column, zero-based rank)."""
    x, y = board_origin(width, tile)
    return {
        (column, rank): (
            x + (column - 2) * tile + (-PAD_LEFT if column < 2 else PAD_RIGHT),
            y + (7 - rank) * tile, tile, tile,
        )
        for column in GRAVEYARD_COLUMNS for rank in RANKS
    }


def physical_pixel(point, width, tile):
    x, y = board_origin(width, tile)
    x += (point.x2 - 3) * tile / 2
    # The extra space beside the board contains the rank labels. Keep paths
    # through the adjacent physical lane centred in that space.
    if point.x2 <= 2:
        x -= PAD_LEFT
    elif point.x2 == 3:
        x -= PAD_LEFT / 2
    elif point.x2 >= 20:
        x += PAD_RIGHT
    elif point.x2 == 19:
        x += PAD_RIGHT / 2
    return round(x), round(y + (15 - point.y2) * tile / 2)


def preview_tile(width):
    return min(48, tile_for_width(width))


def init(width: int | None = None, height: int | None = None, caption="Voice Chess — Board View", hidden=False) -> bool:
                # width/height su ili int ili None, a funkcija vraća bool koji kaže je li viewer aktivan
    """
    Inicijalizira viewer. Vraća True ako je prozor uspješno pokrenut, False ako je viewer onemogućen
    (npr. nema pygame-a ili asseta).
    Funkciju je sigurno zvati više puta; ako je već inicijalizirano, napravi se no-op.
    """
    global _enabled, _screen, _info_font, _warned, TILE
    if _enabled:  # već je sve spremno
        return True
    try:
        import pygame
    except Exception:
        if not _warned:
            print("[viewer] pygame not available; viewer disabled.")
            _warned = True
        return False

    pygame.display.init()
    pygame.font.init()
    display = pygame.display.Info()
    screen_height = display.current_h
    if screen_height and height is None:
        TILE = min(TILE, max(24, (screen_height - BORDER * 2 - PAD_TOP - PAD_BOTTOM - 55) // 8))
    available_width = width if width is not None else display.current_w - 40
    if available_width > 0:
        TILE = min(TILE, tile_for_width(available_width))
    # izračunaj window size (ploča + border + padovi za oznake)
    board_size = TILE * 8
    w = TILE * 12 + 2 * LAYOUT_MARGIN + PAD_LEFT + PAD_RIGHT
    if width is None and display.current_w:
        w = min(display.current_w - 40, max(w, 660))
    h = board_size + BORDER*2 + PAD_TOP + PAD_BOTTOM
    if width is not None:
        w = width
    if height is not None:
        h = height
    _screen = pygame.display.set_mode((w, h), flags=pygame.HIDDEN if hidden else 0)
    pygame.display.set_caption(caption)
    _info_font = pygame.font.SysFont("DejaVu Sans", 20)
    _enabled = True
    return True

def pump():
    """Obrađuje pygame evente da prozor ostane responzivan; omogućuje zatvaranje prozora bez rušenja igre."""
    global _enabled, _screen
    if not _enabled or _screen is None:
        return
    import pygame
    for ev in pygame.event.get():
        if ev.type == pygame.QUIT:
            close()
            raise SystemExit(0)
        if ev.type == pygame.MOUSEBUTTONUP and ev.button == 1:
            for rect, action in _hitboxes:
                if rect.collidepoint(ev.pos):
                    action()
                    break

def set_status(message: str):
    """Set an application status line displayed on the next render."""
    global _status_message
    _status_message = message


def set_physical(pieces=None, operation=None, uncertain=None):
    global _physical_pieces, _active_operation, _uncertain_operation
    _physical_pieces = None if pieces is None else pieces.copy()
    _active_operation = operation
    _uncertain_operation = uncertain


def set_speech(message):
    global _speech_message
    _speech_message = message


def wrapped_lines(text, font, width):
    """Wrap even unusually long recognition tokens within the footer."""
    lines = []
    line = ""
    for word in text.split():
        if line and font.size(f"{line} {word}")[0] > width:
            lines.append(line)
            line = ""
        for character in word:
            if font.size(line + character)[0] > width:
                lines.append(line)
                line = ""
            line += character
        line += " "
    if line:
        lines.append(line.rstrip())
    return lines


def set_controls(heading="", buttons=()):
    global _heading, _buttons
    _heading, _buttons = heading, buttons

def render(board: chess.Board):
    """Iscrtava trenutno stanje šahovske ploče. Ako viewer nije aktivan, funkcija ne radi ništa."""
    if not _enabled or _screen is None:
        return
    import pygame

    def square_to_rc(square: int):
        # Pretvara indeks polja (0-63) u redak i stupac
        rank = 7 - chess.square_rank(square)
        file = chess.square_file(square)
        return rank, file

    def get_piece_image(piece: chess.Piece):
        # uzima Surface za figuru iz cachea ili je učitava s diska i sprema u cache
        key = (piece.piece_type, piece.color, TILE)
        if key in _piece_cache:
            return _piece_cache[key]
        letter = PIECE_LETTER[piece.piece_type]   # 'p','r','n','b','q','k'
        color_ch = 'l' if piece.color == chess.WHITE else 'd'
        filename = f"Chess_{letter}{color_ch}t60.png"
        path = os.path.join(FIGURES_DIR, filename)
        if not os.path.isfile(path):
            nonlocal_warn_missing(path)
            # fallback ako nema figure
            img = pygame.Surface((TILE, TILE), pygame.SRCALPHA)
            pygame.draw.circle(
                img,
                (0, 0, 0) if piece.color == chess.BLACK else (255, 255, 255),
                (TILE // 2, TILE // 2),
                TILE // 3,
                0,
            )
        else:
            img = pygame.image.load(path).convert_alpha()
            if img.get_width() != TILE or img.get_height() != TILE:
                img = pygame.transform.smoothscale(img, (TILE, TILE))
        _piece_cache[key] = img
        return img

    def nonlocal_warn_missing(path):
        # print upozorenje za nedostajuću sliku samo jednom po nazivu datoteke
        key = ("missing", os.path.basename(path))
        if key not in _piece_cache:
            print(f"[viewer] Missing piece image: {path}")
            _piece_cache[key] = True

    board_size = TILE * 8

    # Početne koordinate (gornji lijevi kut polja a8)
    origin_x, origin_y = board_origin(_screen.get_width(), TILE)
    label_font = pygame.font.SysFont("DejaVu Sans", min(20, max(12, TILE // 2)))

    # Pozadina oko ploče
    footer_lines = sum(len(wrapped_lines(text, _info_font, _screen.get_width() - 48))
                       for text in (_heading, _speech_message, _status_message))
    required_height = origin_y + board_size + 25 + footer_lines * 26 + 100
    if required_height > _screen.get_height():
        pygame.display.set_mode((_screen.get_width(), required_height))
    _screen.fill((230, 230, 230))

    # Iscrtavanje polja (svijetlo/tamno)
    for row in range(8):
        for col in range(8):
            color = LIGHT if (row + col) % 2 == 0 else DARK
            rect = pygame.Rect(origin_x + col*TILE, origin_y + row*TILE, TILE, TILE)
            pygame.draw.rect(_screen, color, rect)

    # Isticanje zadnjeg poteza (iz polja i u polje)
    if board.move_stack and _physical_pieces is None:
        last = board.peek()
        for sq in (last.from_square, last.to_square):
            r, c = square_to_rc(sq)
            rect = pygame.Rect(origin_x + c*TILE, origin_y + r*TILE, TILE, TILE)
            s = pygame.Surface((TILE, TILE), pygame.SRCALPHA)
            s.fill((*HL_LAST, 60))
            _screen.blit(s, rect.topleft)

    if _physical_pieces is not None:
        board = chess.Board(None)
        for point, piece in _physical_pieces.items():
            if 4 <= point.x2 <= 18 and 0 <= point.y2 <= 14:
                board.set_piece_at(chess.square(point.x2 // 2 - 2, point.y2 // 2), piece)

    # Crtanje figura
    for sq in chess.SQUARES:
        piece = board.piece_at(sq)
        if not piece:
            continue
        r, c = square_to_rc(sq)
        img = get_piece_image(piece)
        _screen.blit(img, (origin_x + c*TILE, origin_y + r*TILE))

    if _physical_pieces is not None:
        from physical_geometry import graveyard_center
        for (column, rank), bounds in graveyard_rects(_screen.get_width(), TILE).items():
            rect = pygame.Rect(bounds)
            # Neutral slots with a distinct outline, including empty slots.
            pygame.draw.rect(_screen, (211, 211, 211), rect)
            pygame.draw.rect(_screen, (138, 138, 138), rect, 1)
            piece = _physical_pieces.get(graveyard_center(column, rank))
            if piece:
                _screen.blit(get_piece_image(piece), rect.topleft)
            if rank == 7:
                label = label_font.render(str(column), True, (10, 10, 10))
                _screen.blit(label, label.get_rect(midbottom=(rect.centerx, origin_y - 6)))

        operation = _uncertain_operation or _active_operation
        if operation:
            color = (195, 35, 40) if _uncertain_operation else (25, 115, 205)
            def pixel(point):
                return physical_pixel(point, _screen.get_width(), TILE)
            for segment in operation.carried_segments:
                pygame.draw.line(_screen, color, pixel(segment.start), pixel(segment.end), 3)
            for point in (operation.source, operation.destination):
                pygame.draw.circle(_screen, color, pixel(point), max(10, TILE // 3), 3)
            if _uncertain_operation:
                _screen.blit(_info_font.render("?", True, color), pixel(operation.source))

    # Oznake fileova (a-h) dolje i gore
    files = "abcdefgh"
    for col in range(8):
        ch = files[col]
        t = label_font.render(ch, True, (10, 10, 10))
        # dolje
        rect_b = t.get_rect(midtop=(origin_x + col*TILE + TILE/2, origin_y + board_size + 6))
        _screen.blit(t, rect_b)
        # gore
        rect_t = t.get_rect(midbottom=(origin_x + col*TILE + TILE/2, origin_y - 6))
        _screen.blit(t, rect_t)

    # Oznake rankova (8-1) lijevo i desno
    for row in range(8):
        ch = str(8 - row)
        t = label_font.render(ch, True, (10, 10, 10))
        cy = origin_y + row*TILE + TILE/2
        # lijevo
        rect_l = t.get_rect(center=(origin_x - PAD_LEFT / 2, cy))
        _screen.blit(t, rect_l)
        # desno
        rect_r = t.get_rect(center=(origin_x + board_size + PAD_RIGHT / 2, cy))
        _screen.blit(t, rect_r)

    y = origin_y + board_size + 25
    available_width = _screen.get_width() - 48
    if _heading:
        for line in wrapped_lines(_heading, _info_font, available_width):
            _screen.blit(_info_font.render(line, True, (10, 10, 10)), (24, y))
            y += 26

    # Speech and movement status occupy separate wrapped blocks.
    for message, color in (
        (_speech_message, (25, 65, 110)),
        (_status_message or f"Turn: {'White' if board.turn == chess.WHITE else 'Black'}", (30, 30, 30)),
    ):
        for line in wrapped_lines(message, _info_font, available_width):
            _screen.blit(_info_font.render(line, True, color), (24, y))
            y += 26
        y += 6

    _hitboxes.clear()
    x = 24
    button_y = max(y + 24, _screen.get_height() - 72)
    for label, action in _buttons:
        surface = _info_font.render(label, True, (250, 250, 250))
        rect = pygame.Rect(x, button_y, surface.get_width() + 32, 54)
        if rect.right > _screen.get_width() - 24 and x != 24:
            x = 24
            button_y += 64
            rect.topleft = (x, button_y)
        if rect.bottom + 16 > _screen.get_height():
            pygame.display.set_mode((_screen.get_width(), rect.bottom + 16))
        pygame.draw.rect(_screen, (48, 62, 54), rect, border_radius=5)
        _screen.blit(surface, surface.get_rect(center=rect.center))
        _hitboxes.append((rect, action))
        x = rect.right + 8

    pygame.display.flip()

def close():
    """Zatvara viewer prozor (opcionalno; sigurno zvati više puta)."""
    global _enabled, _screen
    if not _enabled or _screen is None:
        return
    import pygame
    pygame.display.quit()
    pygame.quit()
    _screen = None
    _enabled = False
    _hitboxes.clear()
    set_controls()
    set_status("")
    set_speech("")
    set_physical()


def preview_png(board, pieces, *, start, width=600):
    """Render the existing physical board view for a Tk setup preview."""
    import io
    import pygame

    configure(tile=preview_tile(width))
    try:
        init(width=width, height=BORDER + PAD_TOP + TILE * 8 + PAD_BOTTOM, hidden=True)
        set_physical(pieces)
        set_controls()
        set_status("")
        render(board)
        x, y = physical_pixel(start, _screen.get_width(), TILE)
        pygame.draw.line(_screen, (20, 100, 210), (x - 12, y), (x + 12, y), 4)
        pygame.draw.line(_screen, (20, 100, 210), (x, y - 12), (x, y + 12), 4)
        image = _screen.subsurface((0, 0, _screen.get_width(), BORDER + PAD_TOP + TILE * 8 + 27))
        output = io.BytesIO()
        pygame.image.save(image, output, "preview.png")
        return output.getvalue()
    finally:
        close()
