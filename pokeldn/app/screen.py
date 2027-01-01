"""The ESP32 board's optional screen: the Pokemon a trade sends and receives, and the card a Mystery
Gift delivers. docs/hardware_esp32.md, The screen.

Every call returns at once and never raises: the work (PKHeX reading a record, a sprite download)
runs in order on one daemon thread, so a trio loop may call it. A board without a screen ignores it.
"""
from __future__ import annotations
import os
import queue
import threading

from pokeldn.app import i18n
from pokeldn.app.sprite_forms import sprite_key
from pokeldn.app.sprites import BASE, MIRROR_BASE, SpriteCache, pixels
from pokeldn.app.paths import DATA

# At most 10 characters: the title shares the top row with a 64-pixel sprite.
TITLES = {"frlg": "FR/LG", "lgpe": "Let's Go", "bdsp": "BD/SP", "swsh": "Sw/Sh", "pla": "Arceus",
          "sv": "Sc/Vi", "za": "Legends ZA"}
TITLES_ZH = {"frlg": "火红叶绿", "lgpe": "去皮去伊", "bdsp": "珍钻复刻", "swsh": "剑盾",
             "pla": "阿尔宙斯", "sv": "朱紫", "za": "传说ZA"}
# Seconds from the moment a launcher calls `received` (each title's last trade step, FRLG's START_TRADE)
# to the received Pokemon appearing on the console, measured once per title with hand-pressed marks
# (docs/<title> pages, "trade animation"). The board's ball starts in REVEAL_LEAD s before it, so it
# opens with the console's; a mark is late rather than early.
ARRIVAL_S = {"frlg": 22.7, "lgpe": 15.3, "bdsp": 18.6, "swsh": 15.0, "pla": 28.5, "sv": 19.8,
             "za": 26.2}
REVEAL_LEAD = 2.5
GIFTED_HOLD_S = 6
GBA_LAST = 386              # FireRed/LeafGreen draw every species to Deoxys, 64x64
SPRITE_COLOURS = 15         # the 16th nibble, 15, means clear (firmware scene.h)

# The GBA sprites suit a one-bit 64-row screen best; later species come from the default set.
GBA_PATH = "versions/generation-iii/firered-leafgreen"
GBA = SpriteCache(
    DATA / "sprites" / "screen-gba",
    f"{MIRROR_BASE}/{GBA_PATH}" if MIRROR_BASE else f"{BASE}/{GBA_PATH}",
    fallback=[f"{BASE}/{GBA_PATH}"] if MIRROR_BASE else None)
LATER = SpriteCache(DATA / "sprites" / "screen")

_jobs: queue.Queue = queue.Queue()
_worker: threading.Thread | None = None
_worker_lock = threading.Lock()
_joined: int | None = None


def title(game: str) -> str:
    """The short title the screen has room for, in the app's language."""
    return (TITLES_ZH if i18n.locale().startswith("zh") else TITLES).get(game, game)


def _luma(p) -> int:
    return (299 * p[0] + 587 * p[1] + 114 * p[2]) // 1000


def to_bits(png: bytes, size: int = 64) -> list[list[bool]] | None:
    """A sprite as one-bit rows at most `size` square: cropped to its visible pixels, scaled down by
    area when larger, lit where it is brighter than its own outline, dark along its inner lines."""
    image = pixels(png)
    if image is None:
        return None
    rows = image[2]
    seen = [(x, y) for y, row in enumerate(rows) for x, p in enumerate(row) if p[3]]
    if not seen:
        return None
    x0, x1 = min(x for x, _ in seen), max(x for x, _ in seen) + 1
    y0, y1 = min(y for _, y in seen), max(y for _, y in seen) + 1
    rows = [row[x0:x1] for row in rows[y0:y1]]
    height, width = len(rows), len(rows[0])
    if max(height, width) > size:
        f = max(height, width) / size
        scaled = []
        for ty in range(int(height / f)):
            row = []
            for tx in range(int(width / f)):
                box = [rows[y][x] for y in range(int(ty * f), max(int(ty * f) + 1, int((ty + 1) * f)))
                       for x in range(int(tx * f), max(int(tx * f) + 1, int((tx + 1) * f)))]
                shown = sorted(_luma(p) for p in box if p[3])
                # A dark third keeps an outline that crosses the box.
                row.append((shown[len(shown) // 3],) * 3 + (255,) if len(shown) * 2 >= len(box) else (0, 0, 0, 0))
            scaled.append(row)
        rows = scaled
    # The threshold follows the sprite: a dark Pokemon (Umbreon, Darkrai) keeps its body lit.
    lumas = sorted(_luma(p) for row in rows for p in row if p[3])
    cut = min(60, max(20, lumas[len(lumas) // 8] + 6))
    bits = [[bool(p[3]) and _luma(p) > cut for p in row] for row in rows]
    # Inner lines (eyes, mouth, limbs): a lit pixel well darker than its brightest neighbour goes dark.
    height, width = len(rows), len(rows[0])
    lines = [row[:] for row in bits]
    for y in range(height):
        for x in range(width):
            if not bits[y][x]:
                continue
            here = _luma(rows[y][x])
            near = [_luma(rows[j][i]) for i, j in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1))
                    if 0 <= i < width and 0 <= j < height and rows[j][i][3]]
            if near and max(near) - here > 40 and here < 0.72 * max(near):
                lines[y][x] = False
    return lines


def _reduce(counts: dict, limit: int = SPRITE_COLOURS) -> list[tuple[int, int, int]]:
    """Weighted median cut: at most `limit` colours for the board's 4-bit palette."""
    boxes = [list(counts.items())]
    while len(boxes) < limit:
        best = None
        for box in boxes:
            if len(box) < 2:
                continue
            spans = [max(c[0][k] for c in box) - min(c[0][k] for c in box) for k in range(3)]
            channel = spans.index(max(spans))
            score = spans[channel] * sum(n for _, n in box)
            if best is None or score > best[0]:
                best = score, box, channel
        if best is None:
            break
        _, box, channel = best
        box.sort(key=lambda c: c[0][channel])
        half, seen, cut = sum(n for _, n in box) / 2, 0, 1
        for i, (_, n) in enumerate(box[:-1]):
            seen += n
            cut = i + 1
            if seen >= half:
                break
        boxes = [b for b in boxes if b is not box] + [box[:cut], box[cut:]]
    palette = []
    for box in boxes:
        total = sum(n for _, n in box)
        colour = tuple(round(sum(c[k] * n for c, n in box) / total) for k in range(3))
        if colour not in palette:
            palette.append(colour)
    return palette


def to_colour(png: bytes, size: int = 64) -> tuple | None:
    """(width, height, [(r, g, b)], indices) at most `size` square: cropped, scaled down by the most
    common colour of each box, then reduced to the board's 15 colours; index 15 is clear."""
    image = pixels(png)
    if image is None:
        return None
    rows = image[2]
    seen = [(x, y) for y, row in enumerate(rows) for x, p in enumerate(row) if p[3]]
    if not seen:
        return None
    x0, x1 = min(x for x, _ in seen), max(x for x, _ in seen) + 1
    y0, y1 = min(y for _, y in seen), max(y for _, y in seen) + 1
    rows = [row[x0:x1] for row in rows[y0:y1]]
    rows = [[p[:3] if p[3] >= 128 else None for p in row] for row in rows]
    height, width = len(rows), len(rows[0])
    if max(height, width) > size:
        f = max(height, width) / size
        scaled = []
        for ty in range(int(height / f)):
            row = []
            for tx in range(int(width / f)):
                box = [rows[y][x] for y in range(int(ty * f), max(int(ty * f) + 1, int((ty + 1) * f)))
                       for x in range(int(tx * f), max(int(tx * f) + 1, int((tx + 1) * f)))]
                shown = [p for p in box if p is not None]
                if len(shown) * 2 < len(box):
                    row.append(None)
                else:
                    counts: dict = {}
                    for p in shown:
                        counts[p] = counts.get(p, 0) + 1
                    row.append(max(counts, key=counts.get))
            scaled.append(row)
        rows = scaled
    height, width = len(rows), len(rows[0])
    counts: dict = {}
    for row in rows:
        for p in row:
            if p is not None:
                counts[p] = counts.get(p, 0) + 1
    if not counts:
        return None
    palette = _reduce(counts)
    nearest = {c: min(range(len(palette)),
                      key=lambda i: sum((palette[i][k] - c[k]) ** 2 for k in range(3))) for c in counts}
    indices = [nearest[p] if p is not None else SPRITE_COLOURS for row in rows for p in row]
    return width, height, palette, indices


def _sprite_png(species: int, form: int = 0, gigantamax: bool = False):
    key = sprite_key(species, form, gigantamax)
    if key is None:
        return None
    from pokeldn.app import settings
    try:
        online = bool(settings.load().sprites)
    except Exception:
        online = True
    if isinstance(key, int) and key <= GBA_LAST:
        GBA.online = LATER.online = online
        return GBA.get(key) or LATER.get(key)
    LATER.online = online
    return LATER.get(key)


def sprite_bits(species: int, size: int = 64, *, form: int = 0,
                gigantamax: bool = False) -> list[list[bool]] | None:
    data = _sprite_png(species, form, gigantamax)
    return to_bits(data, size) if data else None


def sprite_colour(species: int, size: int = 64, *, form: int = 0,
                  gigantamax: bool = False) -> tuple | None:
    data = _sprite_png(species, form, gigantamax)
    return to_colour(data, size) if data else None


def describe(game: str, record: bytes) -> dict:
    """{species_id, species, nickname, shiny} from PKHeX, or {} when it cannot read the record."""
    try:
        from pokeldn.pokemon import SERVICE
        return SERVICE.check_bytes(game, record, display_language=i18n.locale())
    except Exception:
        return {}


def _name(info: dict) -> str:
    """The screen identifies the species; the record's nickname is never shown."""
    nickname, species = str(info.get("nickname", "")), str(info.get("species", ""))
    return species or nickname


def _send(payload: bytes) -> None:
    from pokeldn.ldn import esp32_wlan
    esp32_wlan.display(payload)


def _run() -> None:
    while True:
        job = _jobs.get()
        try:
            job()
        except Exception:
            pass                # the screen is a nicety: a trade never stops for it


def _submit(job) -> bool:
    global _worker
    if not os.environ.get("POKELDN_RADIO", "").startswith("esp32:"):
        return False
    with _worker_lock:
        if _worker is None:
            _worker = threading.Thread(target=_run, name="esp32-screen", daemon=True)
            _worker.start()
    _jobs.put(job)
    return True


def _sprite_payload(slot: str, species: int | None, size: int = 64, *, form: int = 0,
                    gigantamax: bool = False) -> bytes:
    """The sprite as the board's screen asks for it: its own colours on the CYD, one bit elsewhere."""
    from pokeldn.ldn import esp32, esp32_wlan
    if not species:
        return esp32.display_sprite_payload(slot, [])
    if esp32_wlan.colour_screen():
        sprite = sprite_colour(species, size, form=form, gigantamax=gigantamax)
        if sprite:
            return esp32.display_sprite_colour_payload(slot, sprite)
    bits = sprite_bits(species, size, form=form, gigantamax=gigantamax)
    return esp32.display_sprite_payload(slot, bits or [])


def _pokemon(slot: str, show: str, hold_s: int, game: str, record: bytes | None, species: int | None,
             name: str) -> None:
    from pokeldn.ldn import esp32
    info = describe(game, record) if record else {}
    species = species or info.get("species_id")
    _send(_sprite_payload(slot, species))   # an empty slot draws a Poke Ball
    _send(esp32.display_show_payload(show, hold_s, title(game), _name(info) or name))


def offer(game: str, record: bytes | None = None, *, species: int | None = None, name: str = "") -> bool:
    """The Pokemon this session offers, shown until the trade completes."""
    return _submit(lambda: _pokemon("ours", "trade", 0, game, record, species, name))


def received(game: str, record: bytes | None = None, *, species: int | None = None, name: str = "") -> bool:
    """The trade is sealed: ours leaves, the exchange runs while the console animates, then the
    Pokemon that arrived. Called at the trade's last step, before the console's animation."""
    wait = max(0, round(ARRIVAL_S.get(game, 0) - REVEAL_LEAD))
    return _submit(lambda: _pokemon("theirs", "traded", wait, game, record, species, name))


def arrived() -> bool:
    """The console's animation is over: the received Pokemon comes in now if it has not yet."""
    from pokeldn.ldn import esp32
    return _submit(lambda: _send(esp32.display_show_payload("arrived")))


def gift(title: str, line: str, *, species: int | None = None) -> bool:
    """A Mystery Gift on offer: its card, with the Pokemon it carries when it carries one."""
    def job():
        from pokeldn.ldn import esp32
        _send(_sprite_payload("gift", species, 40))     # an empty slot draws a gift box
        _send(esp32.display_show_payload("gift", 0, title, line))
    return _submit(job)


def delivered(line: str = "") -> bool:
    from pokeldn.ldn import esp32
    return _submit(lambda: _send(esp32.display_show_payload("gifted", GIFTED_HOLD_S, "", line)))


def lobby(title: str, species: int, name: str, seats: int, *, stars: int = 0, code: str = "",
          form: int = 0, gigantamax: bool = False) -> bool:
    """A hosted raid or Dynamax Adventure: its Pokemon, stars, the consoles joined of `seats` and the
    Link Code, until the session ends. `joined` updates the count."""
    global _joined
    _joined = 0
    code = code.replace(" ", "")
    shown_code = f"{code[:4]} {code[4:]}" if len(code) == 8 else code    # as the games print it

    def job():
        from pokeldn.ldn import esp32
        _send(_sprite_payload("ours", species, form=form, gigantamax=gigantamax))
        _send(esp32.display_lobby_payload(title, name, 0, seats, stars, shown_code))
    return _submit(job)


def joined(count: int) -> bool:
    """The consoles in the lobby `lobby` put up; sent only when the count changes."""
    global _joined
    if count == _joined:
        return False
    _joined = count
    from pokeldn.ldn import esp32
    return _submit(lambda: _send(esp32.display_joined_payload(count)))


def drain(timeout: float = 10.0) -> bool:
    """Waits for the queued work: a launcher about to close its board calls it first."""
    done = threading.Event()
    if not _submit(done.set):
        return True
    return done.wait(timeout)
