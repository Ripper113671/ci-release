import json
import os
import random
import shutil
import threading
import time
import types
import unicodedata
from dataclasses import asdict, dataclass, field
from pathlib import Path

from pokeldn.app.paths import DATA, RECEIVED

PATH = DATA / "settings.json"
LANGUAGES = (("2", "English"), ("3", "French"), ("5", "German"), ("4", "Italian"), ("7", "Spanish"),
             ("1", "Japanese"), ("8", "Korean"))
# FireRed/LeafGreen's six trainer languages. Settings can name a newer language, so those fall back to English.
GEN3_LANGUAGES = {1: "japanese", 2: "english", 3: "french", 4: "italian", 5: "german", 7: "spanish"}
# PKHeX's LanguageID a save can be: Spanish (Latin America), 11, only Legends Z-A has.
LANGUAGE_IDS = frozenset({1, 2, 3, 4, 5, 7, 8, 9, 10, 11})
# Switch titles show the 32-bit trainer id as id % 10**6 and id // 10**6 (docs/gui.md, Your trainer).
SWITCH_TID_LIMIT = 1_000_000
GEN3 = ("frlg", "rse")      # games whose records keep a 16-bit TID and SID and a Gen III name
# A game sold as two versions keeps a trainer for each save. The first version is the default
# until the player chooses the one they are playing.
VERSIONS = {
    "frlg": (("firered", "FireRed"), ("leafgreen", "LeafGreen")),
    "lgpe": (("pikachu", "Let's Go Pikachu"), ("eevee", "Let's Go Eevee")),
    "swsh": (("sword", "Sword"), ("shield", "Shield")),
    "bdsp": (("bd", "Brilliant Diamond"), ("sp", "Shining Pearl")),
    "sv": (("scarlet", "Scarlet"), ("violet", "Violet")),
}
VERSION_GAME = {key: game for game, versions in VERSIONS.items() for key, _ in versions}
VERSION_NUMBERS = {
    "firered": 4, "leafgreen": 5,
    "pikachu": 42, "eevee": 43,
    "sword": 44, "shield": 45,
    "pla": 47, "bd": 48, "sp": 49,
    "scarlet": 50, "violet": 51, "za": 52,
}
VERSION_BY_NUMBER = {number: key for key, number in VERSION_NUMBERS.items()}
# The trainer slot of each save: paired versions keep their own slot, single games their game key.
TRAINER_TARGETS = frozenset(VERSION_GAME) | {"pla", "za"}


def trainer_target(game: str, version=None) -> str | None:
    """The save a console trainer belongs to, or None when the report cannot name one.

    A report names the game family (`sv`) and its version byte (51). Paired games map to
    their version (`violet`); single games (`pla`, `za`) are their own slot. A paired-game
    report without a recognised version is not stored: it must never be copied to its twin.
    """
    game = str(game or "").strip()
    if game in TRAINER_TARGETS:
        return game
    base = VERSION_GAME.get(game, game)
    try:
        number = int(version)
    except (TypeError, ValueError):
        number = 0
    detected = VERSION_BY_NUMBER.get(number)
    if detected and VERSION_GAME.get(detected, detected) == base:
        return detected
    if game == base and base in ("pla", "za"):
        return base
    return None


def _when(value) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def clean_found_trainers(records) -> dict:
    """Keep one valid console trainer per save; migrate the old `gba` / `switch` buckets."""
    if not isinstance(records, dict):
        return {}
    cleaned: dict = {}
    for key, record in records.items():
        if not isinstance(record, dict) or not record.get("ot"):
            continue
        target = trainer_target(record.get("game", ""), record.get("version"))
        if target is None or (key in TRAINER_TARGETS and key != target):
            continue
        previous = cleaned.get(target)
        if previous is None or _when(record.get("when")) >= _when(previous.get("when")):
            cleaned[target] = dict(record)
    return cleaned


@dataclass
class Settings:
    keys: str = str(Path.home() / ".switch" / "prod.keys")
    received: str = str(RECEIVED)
    radio_port: str = ""
    radio: str = ""         # external radio scheme (pokeldn.ldn.radios); empty: the board
    plugins: list = field(default_factory=list)   # plugin ids turned on
    app_language: str = ""   # language-pack plugin id; empty selects English
    baud: int = 921600
    board_trace: bool = False
    retry_trades: bool = False   # a failed trade starts again on the offers it did not complete
    sprites: bool = True    # download Pokemon sprites from PokeAPI; the cache is read either way
    check_updates: bool = True   # ask Gitee for a newer release at launch
    # "empty" or "made": what the bank and the builder put in a HOME tracker HOME never issued (docs/gui.md,
    # The bank); pokeldn.pokemon.Service sends it with every request.
    home_tracker: str = "empty"
    allow_illegal: bool = False   # PKHeX-flagged Pokemon may be built, kept and traded, never put on the GTS
    bank_illegal: bool = False    # an import keeps a PKHeX-flagged Pokemon in the bank
    # Trainer used for generated encounters.
    ot: str = "PKFORGE"
    tid: int = field(default_factory=lambda: random.randint(1, 65535))   # FireRed/LeafGreen, as shown
    sid: int = field(default_factory=lambda: random.randint(1, 65535))
    switch_tid: int | None = None   # the Switch titles' six-digit ID, as shown; None: the one tid/sid make
    switch_sid: int | None = None
    language: int = 2
    # 0 male, 1 female. Legends Z-A checks it before taking a Pokemon back as its trainer's, and Legends
    # Arceus's data exchange record carries it.
    gender: int = 0
    # save key (e.g. "violet", "firered", "za") -> the newest console trainer a run read for it.
    found_trainers: dict = field(default_factory=dict)
    # With per_game_trainer, game or version -> the trainer below it replaces for that save. A game
    # or version not edited keeps the shared trainer.
    per_game_trainer: bool = False
    game_trainers: dict = field(default_factory=dict)
    played: dict = field(default_factory=dict)   # game -> the version its tools run as
    receiver_owns: bool = False   # built offers are retrained for the receiving save during a trade
    board_names: dict = field(default_factory=dict)   # MAC -> name the user gave the board
    tool_values: dict = field(default_factory=dict)   # tool key -> {"values": {...}, "extra": {...}}
    bank_view: dict = field(default_factory=dict)     # the Bank's sort, filter and Pokedex choices
    lite_defaults: int = 0   # 1: the lite build already applied its first-launch Chinese default

    def __post_init__(self) -> None:
        if self.switch_tid is None or self.switch_sid is None:
            self.switch_sid, self.switch_tid = divmod(self.sid << 16 | self.tid, SWITCH_TID_LIMIT)
        self.found_trainers = clean_found_trainers(self.found_trainers)

    def save(self) -> None:
        PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = PATH.with_name(f"{PATH.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        try:
            tmp.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")
            os.replace(tmp, PATH)
        finally:
            tmp.unlink(missing_ok=True)

    def ids(self, game: str) -> tuple[int, int]:
        """The 16-bit TID and SID a record of `game` stores."""
        shown = self.own(game)
        if VERSION_GAME.get(game, game) in GEN3:
            return shown["tid"], shown["sid"]
        whole = shown["sid"] * SWITCH_TID_LIMIT + shown["tid"]
        return whole & 0xFFFF, whole >> 16

    def version(self, game: str) -> str:
        """The version `game`'s tools run as: the one picked, else its first version."""
        if game in VERSION_GAME:
            return game
        versions = [key for key, _ in VERSIONS.get(game, ())]
        return self.played.get(game) if self.played.get(game) in versions else (versions[0] if versions else game)

    def own(self, game: str) -> dict:
        """`game`'s trainer as the player sees it: name, gender, language and displayed IDs.

        A version key reads that save's overrides; a game key reads the picked version. With per-game
        trainers off, or no override, the shared trainer is returned.
        """
        base = VERSION_GAME.get(game, game)
        version = game if game in VERSION_GAME else self.version(base)
        shown = {
            "ot": self.ot,
            "gender": self.gender,
            "language": self.language,
            "tid": self.tid if base in GEN3 else self.switch_tid,
            "sid": self.sid if base in GEN3 else self.switch_sid,
        }
        if self.per_game_trainer:
            for key in (base, version):
                own = self.game_trainers.get(key)
                if isinstance(own, dict):
                    for field, value in own.items():
                        if field in shown and type(value) is type(shown[field]):
                            shown[field] = value
        return shown

    def split(self, game: str) -> bool:
        """Whether the game's saves hold different trainers and need a version choice."""
        versions = VERSIONS.get(game, ())
        return self.per_game_trainer and bool(versions) and len(
            {tuple(sorted(self.own(key).items())) for key, _ in versions}) > 1

    def names(self) -> list[str]:
        """Every trainer name a run can present, for masking private logs."""
        own = [entry.get("ot") for entry in self.game_trainers.values() if isinstance(entry, dict)] \
            if self.per_game_trainer else []
        return list(dict.fromkeys(name for name in [self.ot, *own] if isinstance(name, str) and name))

    def set_own(self, game: str, key: str, value) -> None:
        """Set one field of a game's or version's own trainer; the others keep their shared values."""
        own = {**self.own(game), key: value}
        self.game_trainers.pop(game, None)   # last in the dict: remember the last game edited
        self.game_trainers[game] = own
        self.save()

    def remember_trainer(self, message: dict) -> dict | None:
        """Keep a run's `[trainer]` message as the newest record for its exact game save."""
        target = trainer_target(message.get("game", ""), message.get("version"))
        if target is None or not message.get("ot"):
            return None
        record = {**message, "when": time.time()}
        self.found_trainers[target] = record
        self.save()
        return record

    def trainer_key(self, game: str) -> str:
        """The trainer slot a game or version key uses: the chosen version for a paired game."""
        if game in TRAINER_TARGETS:
            return game
        if game in VERSIONS:
            return self.version(game)
        return VERSION_GAME.get(game, game)

    def found_for(self, game: str) -> dict | None:
        """The console trainer remembered for this exact game save, if any."""
        found = self.found_trainers.get(self.trainer_key(game))
        return found if isinstance(found, dict) and found.get("ot") else None

    def take_found(self, game: str) -> dict | None:
        """Fill this game save's trainer from its own remembered console record, if one exists."""
        target = self.trainer_key(game)
        found = self.found_trainers.get(target)
        if not isinstance(found, dict) or not found.get("ot"):
            return None
        if not self.per_game_trainer:
            self.per_game_trainer = True
        self.adopt(found, game=target)
        self.save()
        return found

    def last_edited(self, games) -> str | None:
        """The newest of `games` with its own trainer, so Settings opens where it left off."""
        return next((game for game in reversed(self.game_trainers) if game in games), None)

    def language_name(self, game: str) -> str:
        """The language a Gen III tool reports; a language that game lacks falls back to English."""
        if VERSION_GAME.get(game, game) in GEN3:
            return GEN3_LANGUAGES.get(self._gen3_language(game), "english")
        return str(self.own(game)["language"])

    def trainer_language(self, game: str) -> int:
        """PKHeX's LanguageID for a Gen III record, mapped from the one trainer setting."""
        return self._gen3_language(game) if VERSION_GAME.get(game, game) in GEN3 \
            else int(self.own(game)["language"])

    @staticmethod
    def _gen3_name(name: str, *preferred: int) -> tuple[str, int] | None:
        """-> (the fitted name, language id) when a Gen III name can carry it."""
        from pokeldn.frlg.text import charmap
        raw = str(name).strip()
        if not raw:
            return None
        # Try the user's language first, then English before the other Gen III languages. A name
        # made of Latin letters is valid in Japanese's Roman range too, so trying Japanese too early
        # would silently turn a user's unsupported language setting into Japanese.
        languages = []
        for language in (*preferred, 2, *GEN3_LANGUAGES):
            if language in GEN3_LANGUAGES and language not in languages:
                languages.append(language)
        # A Japanese IME can type full-width Latin letters, ideographic or non-breaking spaces,
        # and half-width kana that look identical to the game's own half-width trainer entry. Try
        # the typed spelling first; only fall back to its compatibility spelling when no Gen III
        # language can carry it as typed (e.g. "Ｈ　Ｉ　Ｎケン" -> "H I Nケン").
        candidates = [raw]
        normalized = unicodedata.normalize("NFKC", raw).strip()
        if normalized and normalized != raw:
            candidates.append(normalized)
        for candidate in candidates:
            for language in languages:
                label = GEN3_LANGUAGES[language]
                limit = 5 if label == "japanese" else 7
                encoded = charmap.encode(candidate, language=label)
                if (charmap.decode(encoded, language=label) == candidate
                        and len(encoded) <= limit):
                    return candidate, language
        return None

    def _gen3_language(self, game: str) -> int:
        shown = self.own(game)
        found = self._gen3_name(str(shown.get("ot", "")), int(shown.get("language", 0)))
        current = int(shown.get("language", 0))
        return found[1] if found else current if current in GEN3_LANGUAGES else 2

    def name(self, game: str) -> str:
        """The trainer name `game` can hold: Japanese FRLG takes five Gen III characters."""
        base = VERSION_GAME.get(game, game)
        shown = self.own(game)
        if base not in GEN3:
            ot = str(shown["ot"]).strip()[:12]
            while ot and len(ot.encode("utf-16-le")) > 24:
                ot = ot[:-1]
            return ot if ot.strip() else "PKFORGE"
        shown_name = str(shown["ot"]).strip()
        if not shown_name:
            return "ポケモン" if self.language_name(game) == "japanese" else "PKFORGE"
        found = self._gen3_name(shown_name, int(shown.get("language", 0)))
        if found is None:
            return "ポケモン" if self.language_name(game) == "japanese" else "PKFORGE"
        return found[0]

    def name_error(self, game: str) -> str:
        """A clear refusal for a name the selected Gen III character set cannot hold."""
        base = VERSION_GAME.get(game, game)
        if base not in GEN3:
            return ""
        shown = self.own(game)
        name = str(shown.get("ot", "")).strip()
        if name and self._gen3_name(name, int(shown.get("language", 0))) is None:
            return f"The trainer name {name} cannot be encoded for this game."
        return ""

    def trainer(self, game: str) -> dict:
        tid, sid = self.ids(game)
        shown = self.own(game)
        return {"ot": self.name(game), "tid": tid, "sid": sid,
                "language": self.trainer_language(game), "gender": shown["gender"]}

    def adopt(self, trainer: dict, game: str | None = None) -> None:
        """Take a trainer record as ours.

        With a game and per-game trainers on, only that save's override changes; otherwise the
        shared trainer changes as before. A field the record cannot name keeps its value.
        """
        tid, sid = int(trainer["tid"]) & 0xFFFF, int(trainer["sid"]) & 0xFFFF
        if game and self.per_game_trainer:
            base = VERSION_GAME.get(game, game)
            name = str(trainer.get("ot", "")).strip()[:12]
            shown = {"ot": name,
                     "gender": trainer.get("gender", -1),
                     "language": trainer.get("language", 0)}
            if base in GEN3:
                values = {"tid": tid, "sid": sid}
                found = self._gen3_name(name, int(self.own(game).get("language", 0)),
                                        int(shown["language"]))
                if found:
                    values["ot"], values["language"] = found
            else:
                whole = sid << 16 | tid
                values = {"tid": whole % SWITCH_TID_LIMIT, "sid": whole // SWITCH_TID_LIMIT}
            values = {key: value for key, value in values.items()
                      if not isinstance(value, int) or value >= 0}
            if base not in GEN3 and shown["ot"]:
                values["ot"] = shown["ot"]
            if shown["gender"] in (0, 1):
                values["gender"] = shown["gender"]
            if base not in GEN3 and shown["language"] in LANGUAGE_IDS:
                values["language"] = shown["language"]
            self.set_own(game, "tid", values.get("tid", self.own(game)["tid"]))
            for key, value in values.items():
                if key not in ("tid",):
                    self.set_own(game, key, value)
            if base in VERSIONS and game not in VERSION_GAME:
                self.played[base] = self.version(base)
            elif game in VERSION_GAME:
                self.played[base] = game
            self.save()
            return
        self.tid, self.sid = int(trainer["tid"]) & 0xFFFF, int(trainer["sid"]) & 0xFFFF
        self.switch_sid, self.switch_tid = divmod(self.sid << 16 | self.tid, SWITCH_TID_LIMIT)
        name = str(trainer.get("ot", "")).strip()
        if name:
            base = VERSION_GAME.get(game, game) if game else None
            if base in GEN3:
                found = self._gen3_name(name, self.language, int(trainer.get("language", 0)))
                if found:
                    self.ot, self.language = found
                else:
                    self.ot = name[:12]
            else:
                self.ot = name[:12]
        if int(trainer.get("gender", -1)) in (0, 1):
            self.gender = int(trainer["gender"])
        if (VERSION_GAME.get(game, game) if game else None) not in GEN3 \
                and int(trainer.get("language", 0)) in LANGUAGE_IDS:
            self.language = int(trainer["language"])


def switch_ids_valid(tid: int, sid: int) -> bool:
    """A six-digit ID and its secret ID that one 32-bit trainer id can carry."""
    return 0 <= tid < SWITCH_TID_LIMIT and 0 <= sid and sid * SWITCH_TID_LIMIT + tid < 1 << 32


BAD = PATH.with_name("settings.json.bad")
STAGED = PATH.with_name("settings.restore.json")
damaged: dict | None = None


def apply_staged() -> bool:
    """At launch, put a restored settings file in place before the first load."""
    try:
        os.replace(STAGED, PATH)
        return True
    except FileNotFoundError:
        return False


def _fits(kind, value) -> bool:
    if isinstance(kind, types.UnionType):
        return any(_fits(part, value) for part in kind.__args__)
    if kind is type(None):
        return value is None
    if kind in (int, float):
        return isinstance(value, (int, float) if kind is float else int) and not isinstance(value, bool)
    return isinstance(value, kind)


def _set_aside(fields: list[str]) -> None:
    """Keep the original file before resetting only unreadable fields."""
    global damaged
    try:
        shutil.copyfile(PATH, BAD)
    except OSError:
        pass
    damaged = {"path": str(BAD), "fields": fields}


def load() -> Settings:
    apply_staged()
    try:
        data = json.loads(PATH.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("settings must be an object")
    except FileNotFoundError:
        settings = Settings()
        settings.save()   # keeps the trainer ids drawn above
        return settings
    except (OSError, ValueError, TypeError):
        _set_aside([])
        settings = Settings()
        settings.save()
        return settings
    known = Settings.__dataclass_fields__
    if data.get("ot") in ("PkCamp", "POKELDN"):   # defaults before PKFORGE
        data["ot"] = Settings.ot
        if data.get("language", 2) == 2:
            data["language"] = Settings.language
    wrong = [key for key, value in data.items()
             if key in known and not _fits(known[key].type, value)]
    if wrong:
        _set_aside(wrong)
    settings = Settings(**{key: value for key, value in data.items()
                           if key in known and key not in wrong})
    if wrong:
        settings.save()
    return settings
