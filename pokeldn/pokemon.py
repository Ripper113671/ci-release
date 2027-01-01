"""Legal Pokemon from PKHeX.Core, through the services/pkhex service, saved in the form each launcher reads."""
from __future__ import annotations
import base64
import glob
import json
import os
import re
import queue
import subprocess
import sys
import threading
import time
import atexit
from pathlib import Path
from uuid import uuid4

from pokeldn.app.paths import POKEMON, ROOT, SESSION

HERE = os.path.join(ROOT, "services", "pkhex")
EXE = "pokeldn-pkhex.exe" if sys.platform == "win32" else "pokeldn-pkhex"
# The file each game's launchers take as an offer.
EXTENSIONS = {"frlg": "pk3", "rse": "pk3", "lgpe": "pb7", "bdsp": "pb8", "swsh": "pk8", "pla": "pa8",
              "sv": "pk9", "za": "pa9"}
ZA_OFFER_HEADER = bytes.fromhex("0101b90300bc815801")   # SelectPokemon, round 0 (docs/za.md)
RECORD_SIZES = {"frlg": (80, 100), "rse": (80, 100), "lgpe": (232, 260), "bdsp": (328, 344),
                "swsh": (328, 344), "pla": (360, 376), "sv": (328, 344), "za": (328, 344)}
NATURES = ("Hardy", "Lonely", "Brave", "Adamant", "Naughty", "Bold", "Docile", "Relaxed", "Impish",
           "Lax", "Timid", "Hasty", "Serious", "Jolly", "Naive", "Modest", "Mild", "Quiet", "Bashful",
           "Rash", "Calm", "Gentle", "Sassy", "Careful", "Quirky")   # the index every record stores
CHECK_TIMEOUT = 10.0
COMMAND_TIMEOUT = 60.0   # every other command (make, species, options, sav_edit, ...): the builder
                         # may search encounters, but a hung builder must not hang the caller forever
RECORD_LIMIT = 768


class BuilderError(Exception):
    pass


def _command() -> list[str]:
    override = os.environ.get("POKELDN_PKHEX")
    if override:
        return ["dotnet", override] if override.endswith(".dll") else [override]
    # dist/ is the release build's single file; bin/ is a local `dotnet build -c Release`. The newest
    # wins: a dist/ left by a pack would otherwise hide every later source build.
    found = [path for path in (os.path.join(HERE, "dist", EXE),
                               *glob.glob(os.path.join(HERE, "bin", "Release", "*", "*", EXE)))
             if os.path.isfile(path)]
    if found:
        return [max(found, key=os.path.getmtime)]
    raise BuilderError("PKHeX is missing. From source, run: dotnet build -c Release services/pkhex")


class Service:
    def __init__(self):
        self.lock = threading.Lock()
        self.proc = None
        self.species_cache: dict[str, list[dict]] = {}
        # Settings.home_tracker; the app sets it, a run inherits it through the environment.
        self.home_tracker = os.environ.get("POKELDN_HOME_TRACKER") or "empty"
        # Settings.allow_illegal, reaching a run the same way; the GTS asks PKHeX itself and stays legal.
        self.allow_illegal = os.environ.get("POKELDN_ALLOW_ILLEGAL") == "1"
        self.bank_illegal = False   # Settings.bank_illegal: only the bank's import reads it

    def _ask(self, request: dict) -> dict:
        request = {**request, "home_tracker": self.home_tracker, "allow_illegal": self.allow_illegal}
        with self.lock:
            for attempt in range(2):
                if self.proc is None or self.proc.poll() is not None:
                    self._close()
                    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
                    command = _command()
                    self.proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                                 stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
                                                 creationflags=flags)
                line = self._exchange(request)
                if not line:
                    raise BuilderError("The Pokemon builder stopped.")
                try:
                    reply = json.loads(line)
                except (TypeError, ValueError) as error:
                    self._close()
                    raise BuilderError("The Pokemon builder sent an unreadable reply.") from error
                if not isinstance(reply, dict):
                    self._close()
                    raise BuilderError("The Pokemon builder sent an unreadable reply.")
                if not reply.get("ok"):
                    raise BuilderError(reply.get("error", "unknown error"))
                if request.get("cmd") != "check" or reply.get("parsed") is not False:
                    return reply
                self._close()
                if attempt:
                    raise BuilderError("PKHeX could not complete its legality analysis after restarting the builder.")

    def _exchange(self, request):
        proc = self.proc
        replies = queue.Queue(maxsize=1)

        def exchange():
            try:
                proc.stdin.write(json.dumps(request) + "\n")
                proc.stdin.flush()
                replies.put(proc.stdout.readline())
            except Exception as exc:
                replies.put(exc)

        # Every command exchanges on a worker so a builder that wedges mid-reply hits the timeout
        # below instead of blocking this thread forever (check used to be the only one).
        timeout = CHECK_TIMEOUT if request.get("cmd") == "check" else COMMAND_TIMEOUT
        worker = threading.Thread(target=exchange, name=f"pokemon {request.get('cmd')}", daemon=True)
        worker.start()
        try:
            reply = replies.get(timeout=timeout)
        except queue.Empty:
            proc.kill()
            proc.wait()
            worker.join(timeout=2)
            self._close()
            what = "check this Pokemon" if timeout == CHECK_TIMEOUT else "answer"
            raise BuilderError(f"PKHeX took too long to {what}.") from None
        if isinstance(reply, Exception):
            self._close()
            raise BuilderError("The Pokemon builder stopped.") from reply
        return reply

    def species(self, game: str) -> list[dict]:
        if game not in self.species_cache:
            self.species_cache[game] = sorted(self._ask({"cmd": "species", "game": game})["species"],
                                              key=lambda s: s["name"])
        return self.species_cache[game]

    def names(self, game: str, kind: str) -> list[dict]:
        """Names by ID; form IDs encode (national species << 8) | form, unlike cartridge species3 IDs."""
        key = f"{game}:{kind}"
        if key not in self.species_cache:
            names = self._ask({"cmd": "names", "game": game, "list": kind})["names"]
            self.species_cache[key] = sorted(names, key=lambda n: n["name"])
        return self.species_cache[key]

    def options(self, game: str, species: int, trainer: dict, version: str = "", form: int = 0) -> dict:
        """The forms, natures, abilities, held items, balls, effort kind and Tera Types an offer can ask for."""
        owner = tuple(trainer.get(field) for field in ("ot", "tid", "sid", "language", "gender"))
        key = f"{game}:options:{species}:{form}:{version}:{owner!r}:{self.allow_illegal}"
        if key not in self.species_cache:
            self.species_cache[key] = self._ask({"cmd": "options", "game": game, "species": species,
                                                 "form": form, "trainer": trainer, "version": version})
        return self.species_cache[key]

    def encounters(self, game: str, species: int, trainer: dict, version: str = "", form: int = 0) -> list[dict]:
        """The encounters a build can come from, one per group: key (make's options["encounter"]),
        kind, place, version, species when a pre-evolution's, egg, gift, level_min, level_max, shiny."""
        owner = tuple(trainer.get(field) for field in ("ot", "tid", "sid", "language", "gender"))
        key = f"{game}:encounters:{species}:{form}:{version}:{owner!r}"
        if key not in self.species_cache:
            self.species_cache[key] = self._ask({
                "cmd": "encounters", "game": game, "species": species, "form": form,
                "trainer": trainer, "version": version,
            })["encounters"]
        return self.species_cache[key]

    def locations(self, game: str, version: int) -> dict:
        """The met and egg locations PKHeX lists for one origin version."""
        return self._ask({"cmd": "locations", "game": game, "version": version})

    def gender_ratio(self, game: str, species: int, form: int = 0) -> int:
        """The species' personal gender byte: 0 male only, 254 female only, 255 genderless."""
        return self._ask({"cmd": "gender_ratio", "game": game, "species": species, "form": form})["ratio"]

    def make(self, game: str, species: int, trainer: dict, level: int = 0, shiny: bool = False,
             nickname: str = "", version: str = "", options: dict | None = None) -> dict:
        """options: form, nature, ability, gender, held_item, ball and tera (ids), friendship (0-255), moves
        (up to four ids), ivs / effort as {hp, atk, def, spa, spd, spe}, encounter (an encounters() key),
        sweet (Alcremie, 0-6), gigantamax and dynamax_level (Sword/Shield), tera (a type id or 99 for Stellar)."""
        reply = self._ask({"cmd": "make", "game": game, "species": species, "level": level, "shiny": shiny,
                           "nickname": nickname, "trainer": trainer, "version": version,
                           "options": options or {}})
        reply["file"] = self.keep(game, reply)
        return reply

    def remake(self, game: str, data: bytes, trainer: dict) -> dict:
        """Rebuild a finished reference Pokemon for `game` with `trainer` as its Original Trainer.

        Keeps the reference's displayed details (species, form, shiny, nature, ability, ball, moves,
        IVs and effort) where PKHeX can make them legal for this trainer and game.  Returns the helper's
        check-style reply without writing a file; callers validate it before keeping it."""
        return self._ask({
            "cmd": "remake", "game": game, "data": base64.b64encode(entity_bytes(game, data)).decode(),
            "trainer": trainer,
        })

    def paste(self, game: str, text: str, trainer: dict, version: str = "") -> list[dict]:
        """The Showdown sets in `text`, each as make's values with its errors and notes (services/pkhex Paste)."""
        return self._ask({"cmd": "paste", "game": game, "text": text, "trainer": trainer,
                          "version": version})["sets"]

    def check_bytes(self, game: str, data: bytes, *, fresh=False, fields=None, repair=False,
                    display_language: str = "") -> dict:
        """PKHeX's reading of `data`; `repair` cuts a refused trainer name or nickname and lists
        every change in "repaired"."""
        if not isinstance(game, str) or game not in RECORD_SIZES or len(data) > RECORD_LIMIT:
            raise BuilderError("This is not a Pokemon record of the selected game.")
        try:
            data = entity_bytes(game, data)
        except ValueError as exc:
            raise BuilderError("This is not a Pokemon record of the selected game.") from exc
        if len(data) not in RECORD_SIZES[game]:
            raise BuilderError("This is not a Pokemon record of the selected game.")
        request = {"cmd": "check", "game": game, "data": base64.b64encode(data).decode(),
                   "fresh": fresh, "fields": fields or {}, "repair": repair}
        if display_language:
            request["display_language"] = display_language
        return self._ask(request)

    def marks(self, game: str, path: str) -> list[dict]:
        """Every mark this game's record carries, with its current state and whether another
        encounter can legally carry it."""
        data = entity_bytes(game, Path(path).expanduser().read_bytes())
        return self._ask({"cmd": "marks", "game": game, "data": base64.b64encode(data).decode()})["marks"]

    def match_mark(self, game: str, path: str, mark_id: str) -> dict:
        """Rebuild the Pokemon at `path` with an encounter that can legally carry `mark_id`."""
        data = entity_bytes(game, Path(path).expanduser().read_bytes())
        reply = self._ask({"cmd": "match_mark", "game": game, "data": base64.b64encode(data).decode(),
                           "mark": mark_id})
        reply["file"] = self.keep(game, reply)
        return reply

    def ribbons(self, game: str, path: str) -> list[dict]:
        """The ribbons the Pokemon at `path` wears or may legally add."""
        data = entity_bytes(game, Path(path).expanduser().read_bytes())
        return self._ask({"cmd": "ribbons", "game": game, "data": base64.b64encode(data).decode()})["ribbons"]

    def check(self, game: str, path: str, fields=None) -> dict:
        return self.check_bytes(game, Path(path).expanduser().read_bytes(), fields=fields)

    def raid_boss(self, data: bytes, rank: int, shiny: bool | None = None) -> dict:
        """A Sword/Shield Max Raid boss as a den holds it, for the PK8 in `data` at star rank `rank` (0 to 4):
        data (the encrypted party record, raid.boss_record's `rolled` input), seed, rank (the nearest a den of
        it gives) and den (PKHeX's name for it). `shiny` defaults to the PK8's own (services/pkhex RaidBoss)."""
        request = {"cmd": "raid_boss", "game": "swsh", "data": base64.b64encode(bytes(data)).decode(), "rank": rank}
        if shiny is not None:
            request["shiny"] = shiny
        reply = self._ask(request)
        reply["data"] = base64.b64decode(reply["data"])
        return reply

    def owner(self, game: str, data: bytes) -> dict:
        """The owner of the Pokemon in `data`, as a console sends it, read with no legality check: species,
        shiny, egg, ot, tid and sid (16-bit), gender, language, handler (0 while it is still with its original
        trainer), the handling trainer's ht_name, ht_gender and ht_language (0 where the format keeps none), and
        version (PKHeX's number). BuilderError for a record PKHeX cannot read."""
        data = entity_bytes(game, data)
        return self._ask({"cmd": "owner", "game": game, "data": base64.b64encode(data).decode()})

    def import_file(self, game: str, path: str) -> dict:
        """A Pokemon file into the queue."""
        reply = self.check_bytes(game, Path(path).expanduser().read_bytes(), repair=True)
        if not reply["legal"] and not self.allow_illegal:
            raise BuilderError(reply.get("problems") or reply["report"])
        reply["file"] = self.keep(game, reply)
        return reply

    def import_records(self, data: bytes, name: str, trainers: dict[str, dict]) -> dict:
        """Each Pokemon in a Pokemon file or a game save, as the bank would keep it [services/pkhex Import].
        `trainers` maps every game to the trainer who receives a Pokemon HOME moves there."""
        return self._ask({"cmd": "import", "game": "sv", "name": name, "trainers": trainers,
                          "data": base64.b64encode(data).decode(), "bank_illegal": self.bank_illegal})

    def prepare(self, game: str, data: bytes, *, fresh=False, fields=None) -> bytes:
        reply = self.check_bytes(game, data, fresh=fresh, fields=fields,
                                 repair=True)
        if not reply["legal"] and not self.allow_illegal:
            raise BuilderError(reply.get("problems") or reply["report"])
        if reply.get("note"):
            print(f"[pokemon] the offer {reply['note']}", flush=True)
        for change in reply.get("repaired", []):
            print(f"[pokemon] {change}", flush=True)
        return base64.b64decode(reply["data"])

    def move(self, source: str, game: str, data: bytes, tracker: int, trainer: dict) -> dict:
        """The banked Pokemon as `game` takes it from `trainer`, legal there, or BuilderError with the reason.
        `tracker` fills a HOME tracker only under home_tracker "made"."""
        return self._ask({"cmd": "move", "game": game, "source": source, "tracker": str(tracker),
                          "trainer": trainer,
                          "data": base64.b64encode(entity_bytes(source, data)).decode()})

    def destinations(self, source: str, data: bytes, tracker: int, trainer: dict) -> dict[str, dict]:
        """Each game key -> {"ok", "reason", "home_tracker"}: whether `move` would give a legal Pokemon there."""
        return self._ask({"cmd": "destinations", "game": source, "tracker": str(tracker), "trainer": trainer,
                          "data": base64.b64encode(entity_bytes(source, data)).decode()})["games"]

    def events(self) -> list[dict]:
        """PKHeX's Gen 3 event gifts a FireRed/LeafGreen can be sent."""
        return self._ask({"cmd": "events", "game": "frlg"})["events"]

    def event(self, name: str, language: int = 0) -> tuple[bytes, str]:
        """-> (decrypted .pk3 party record, summary): a fresh legal copy of the named event."""
        reply = self._ask({"cmd": "event", "game": "frlg", "name": name, "language": language})
        return base64.b64decode(reply["data"]), reply["summary"]

    def gift_events(self, game: str, trainer: dict) -> list[dict]:
        """The game's Mystery Gift Pokemon in PKHeX's event database, newest first, as `trainer` would receive
        each: key, card_id, title, date, species, form, form_id, level, shiny (never, random or always), tera, the card's
        own ot and language where it fixes them, ball, held_item, moves, legal, refused (`gift_event`'s), and
        home_tracker: a gift HOME gave has the tracker the HOME tracker setting gives it (HOME_TRACKER_WARNINGS)."""
        key = f"{game}:gift_events:{self.home_tracker}:{sorted(trainer.items())}"
        if key not in self.species_cache:
            self.species_cache[key] = self._ask({"cmd": "gift_events", "game": game, "trainer": trainer})["events"]
        return self.species_cache[key]

    def gift_event(self, game: str, key: str, trainer: dict, version: str = "", keep: bool = True) -> dict:
        """A fresh copy of one of `gift_events`, as `trainer`'s save receives it, kept like a built Pokemon:
        check's reply with its key, its card's title, your_ot (the card gives the receiver's own trainer, so
        the copy carries `trainer`), refused and the file. refused says why no save like `trainer`'s received
        the card, in its language or, with `version`, on that version; "" when one did, and such a copy is never
        kept. A gift HOME gave has the tracker the HOME tracker setting gives it. `version` (PKHeX's name, SL or
        VL) makes it on that version alone, as that save would receive it; without `keep` no file is written."""
        request = {"cmd": "gift_event", "game": game, "key": key, "trainer": trainer}
        if version:
            request.update(version=version, only_version=True)
        reply = self._ask(request)
        if keep and not reply["refused"]:
            reply["file"] = self.keep(game, reply)
        return reply

    def save_read(self, data: bytes) -> dict:
        """A FireRed/LeafGreen .sav: trainer, party (each with PKHeX's legality verdict) and box contents."""
        return self._ask({"cmd": "sav_read", "game": "frlg", "data": base64.b64encode(data).decode()})

    def save_box(self, data: bytes, box: int) -> list[dict | None]:
        """One box's Pokemon with their legality, None for an empty slot."""
        return self._ask({"cmd": "sav_box", "game": "frlg", "data": base64.b64encode(data).decode(),
                          "box": box})["mons"]

    def save_edit(self, data: bytes, *, trainer: dict | None = None, party: list | None = None) -> tuple[bytes, dict]:
        """-> (the edited .sav, save_read of it). trainer: name, gender, money, coins; party: in order,
        {"keep": n} for the save's slot n or {"data": base64 PK3}."""
        request = {"cmd": "sav_edit", "game": "frlg", "data": base64.b64encode(data).decode(),
                   "trainer": trainer or {}}
        if party is not None:
            request["party"] = party
        reply = self._ask(request)
        return base64.b64decode(reply["data"]), reply

    def validate_gift(self, data):
        from pokeldn.swsh import wc8
        if not wc8.sealed(data):
            raise BuilderError("The WC8 size or checksum is invalid.")
        return self._ask({"cmd": "gift", "game": "swsh", "data": base64.b64encode(data).decode()})

    def close(self):
        with self.lock:
            self._close()

    def _close(self):
        if self.proc is not None:
            try:
                self.proc.stdin.close()
            except OSError:
                pass
            try:
                self.proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
            self.proc.stdout.close()
            self.proc = None

    def keep(self, game: str, reply: dict) -> str:
        """Writes a reply's record where the offer queue keeps built Pokemon; returns the path."""
        data = base64.b64decode(reply["data"])
        folder = POKEMON / game
        folder.mkdir(parents=True, exist_ok=True)
        species = reply.get("canonical", {}).get("species", reply["species"])
        name = re.sub(r"[^A-Za-z0-9]+", "", species) or "pokemon"
        path = folder / f"{name}-{time.strftime('%Y%m%d-%H%M%S')}-{uuid4().hex[:8]}.{EXTENSIONS[game]}"
        path.write_bytes(data)
        return str(path)


SERVICE = Service()
atexit.register(SERVICE.close)


# What a reply's "home_tracker" means for HOME (docs/gui.md, The bank).
HOME_TRACKER_WARNINGS = {"empty": "PKHeX flags the missing HOME tracker", "made": "Can't be deposited in HOME"}


def summary(info: dict, english: bool = True) -> str:
    """english: the record's own (canonical) names override the display ones; the app's own
    display passes False so a language pack's names show."""
    info = {**info, **(info.get("canonical", {}) if english else {})}
    parts = [f"{info['species']}-{info['form']}" if info.get("form") else info["species"], f"level {info['level']}"]
    if info.get("shiny"):
        parts.append("shiny")
    if info.get("nickname") and info.get("is_nicknamed", info["nickname"].lower() != info["species"].lower()):
        parts.append(f"'{info['nickname']}'")
    parts += [info.get("nature", ""), info.get("ability", ""), info.get("ball", "")]
    if info.get("tera"):
        parts.append(f"Tera {info['tera']}")
    if info.get("held_item"):
        parts.append(f"holding {info['held_item']}")
    return " · ".join(p for p in parts if p)


def entity_bytes(game, data):
    data = bytes(data)
    try:
        data = bytes.fromhex(data.decode("ascii").strip())
    except (ValueError, UnicodeDecodeError):
        pass
    if game == "za" and len(data) == 354:
        from pokeldn.za.pokemon import parse_offer
        data = parse_offer(data)[1]
    elif game == "sv" and len(data) in (348, 352):
        from pokeldn.gen9 import from_wire
        data = from_wire(data[-348:])
    return data


def prepare(game, data, *, fresh=False, fields=None):
    return SERVICE.prepare(game, data, fresh=fresh, fields=fields)


def validate(game, data):
    prepare(game, data)
    return data


def offer_bytes(game, data):
    if game == "lgpe":
        return data[:232]
    if game == "za":
        from pokeldn.za.pokemon import build_offer
        return build_offer(ZA_OFFER_HEADER, data)
    return data


def prepare_offer(game, data, *, fresh=False, fields=None, transform=None):
    """-> `data` as a host offers it, through the offer check every offer takes: `transform`, PKHeX's check
    (`prepare`) and the game's offer form. A Mystery Gift made during the trade takes it too
    (pokeldn.receiver_gift)."""
    data = entity_bytes(game, data)
    if transform is not None:
        data = entity_bytes(game, transform(data))
    return offer_bytes(game, prepare(game, data, fresh=fresh, fields=fields))


def prepare_file(game, path, *, fresh=False, fields=None, transform=None):
    data = prepare_offer(game, Path(path).expanduser().read_bytes(), fresh=fresh, fields=fields,
                         transform=transform)
    return offer_file(game, data)


def offer_file(game, data):
    """Write `data` as a new offer file in the run's offers folder."""
    folder = SESSION / "offers"
    folder.mkdir(parents=True, exist_ok=True)
    extension = "bin" if game == "za" else EXTENSIONS[game]
    target = folder / f"{game}-{uuid4().hex}.{extension}"
    target.write_bytes(data)
    return str(target)


def trade_path(path, n):
    """Where the n-th trade of one run writes what it received: `path` itself for the first."""
    if n <= 1 or not path:
        return path
    target = Path(path)
    return str(target.with_name(f"{target.stem}-{n}{target.suffix}"))


def save_received(game, path, data):
    from pokeldn.host_support import write_file
    data = entity_bytes(game, data)
    if game == "lgpe" and len(data) in (232, 260):
        # Let's Go sends the 232-byte box record. The app keeps the full 260-byte PB7:
        # PKHeX fills the 28-byte party tail, including the derived CP, height and weight.
        # Zero-padding that tail leaves CP=0 and makes the saved record fail its own check later.
        try:
            data = base64.b64decode(SERVICE.check_bytes("lgpe", data)["data"])
        except BuilderError:
            # A synthetic or damaged record can still be saved for inspection; never let a
            # saving convenience interrupt the trade that produced it.
            if len(data) == 232:
                data += bytes(28)
    write_file(path, data)


def save_shown(game, folder, data):
    """Writes a Pokemon the console showed on its trade screen to `folder`, traded or not, named by its
    encryption constant (a PK3's PID): a record shown again replaces its file. -> the path, or None."""
    if not folder or not data:
        return None
    from pokeldn.host_support import write_file
    data = entity_bytes(game, data)
    if game == "lgpe" and len(data) in (232, 260):
        try:
            data = base64.b64decode(SERVICE.check_bytes("lgpe", data)["data"])
        except BuilderError:
            if len(data) == 232:
                data += bytes(28)
    if len(data) not in RECORD_SIZES[game]:
        return None
    path = os.path.join(os.path.expanduser(folder), f"{game}-{data[:4][::-1].hex()}.{EXTENSIONS[game]}")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    write_file(path, data)
    print(f"[pokemon] saved the Pokemon the console showed, {path}", flush=True)
    return path
