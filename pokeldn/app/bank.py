"""The Pokemon the app keeps between games: each record in the bank folder with a `.json` beside it
[docs/gui.md, The bank]. A trade's received Pokemon is deposited on its own; one queued for a trade
carries {"bank": id} in the offer queue and leaves the bank when that trade completes."""
from __future__ import annotations
import base64
import hashlib
import json
import os
import random
import re
import time
from dataclasses import dataclass
from pathlib import Path

from pokeldn.app import template_pack
from pokeldn.app.paths import BANK
from pokeldn.pokemon import EXTENSIONS

FILES = re.compile(r"\.(pk3|pb7|pk8|pb8|pa8|pk9|pa9)$", re.IGNORECASE)
# A .pk3 is FireRed's: Ruby, Sapphire and Emerald share the format and come after it.
GAME_OF = {extension: game for game, extension in reversed(EXTENSIONS.items())}


@dataclass(frozen=True)
class Entry:
    id: str               # the record's file name without its extension
    path: str
    game: str             # the catalog key of the game it is in now
    species_id: int
    shiny: bool
    summary: str          # pokeldn.pokemon.summary
    legal: bool
    tracker: int          # the HOME tracker a move under the "made" setting gives it, never 0
    created: float
    origin: str           # the Received file it came from, "" when unknown
    home_tracker: str     # "empty" or "made" when its record's tracker is one HOME did not issue, else ""
    template: bool = False  # rebuilt for the game's current trainer when sent

    @property
    def when(self) -> str:
        return time.strftime("%d %b %Y, %H:%M", time.localtime(self.created))


def library() -> Path:
    """The folder; created by the first deposit, never by a listing."""
    return BANK


def _meta_path(path) -> Path:
    return Path(path).with_suffix(".json")


def _read_meta(path) -> dict:
    try:
        meta = json.loads(_meta_path(path).read_text(encoding="utf-8"))
        return meta if isinstance(meta, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_meta(path, meta: dict) -> None:
    target = _meta_path(path)
    tmp = target.with_suffix(".tmp")
    tmp.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    os.replace(tmp, target)


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _banked(folder: Path) -> set[str]:
    return {_read_meta(p).get("sha256") for p in folder.glob("*.json")} if folder.is_dir() else set()


def _entry(path: Path) -> Entry | None:
    game = GAME_OF.get(path.suffix[1:].lower())
    meta = _read_meta(path)
    if game is None or not meta:
        return None
    try:
        species_id = int(meta.get("species_id") or 0)
        created = float(meta.get("created") or 0)
    except (TypeError, ValueError):
        return None
    try:
        tracker = int(meta.get("tracker", "0"))
    except (TypeError, ValueError):
        tracker = 0
    return Entry(path.stem, str(path), game, species_id, bool(meta.get("shiny")),
                 str(meta.get("summary", "")), meta.get("legal") is not False, tracker,
                 created, str(meta.get("origin", "")), _home_tracker(game, meta),
                 meta.get("template") is True)


# Before the setting, an import through HOME's conversion into a game with a tracker always made one.
TRACKED = {"bdsp": "PB8", "swsh": "PK8", "pla": "PA8", "sv": "PK9", "za": "PA9"}


def _home_tracker(game: str, meta: dict) -> str:
    if "home_tracker" in meta:
        return str(meta["home_tracker"])
    imported = meta.get("imported")
    converted = isinstance(imported, dict) and imported.get("from") not in (None, TRACKED.get(game))
    return "made" if game in TRACKED and converted else ""


def entries(folder=None) -> list[Entry]:
    """Every banked Pokemon, newest first."""
    folder = Path(folder or BANK)
    if not folder.is_dir():
        return []
    found = [e for path in folder.iterdir() if FILES.search(path.name) and (e := _entry(path))]
    return sorted(found, key=lambda e: (e.created, e.id), reverse=True)


def find(entry_id: str, folder=None) -> Entry | None:
    return next((e for e in entries(folder) if e.id == entry_id), None)


def data(entry: Entry) -> bytes:
    return Path(entry.path).read_bytes()


def deposit(game: str, source: str, info: dict, folder=None) -> Entry | None:
    """Keep a copy of the record at `source`, which PKHeX read as `info`. None when the bank already holds
    these bytes: a received file is read again while it grows, and on every later scan."""
    content = Path(source).read_bytes()
    if game == "lgpe" and info.get("data"):
        # Store the normalized 260-byte PB7 (derived party stats included), not the 232-byte
        # wire record or an older zero-padded file. The bank can then move it back to Let's Go.
        content = base64.b64decode(info["data"])
    return _keep(game, content, info, Path(folder or BANK), str(source))


def _keep(game: str, content: bytes, info: dict, folder: Path, origin: str, banked: set[str] | None = None,
          *, summary_text: str | None = None, **extra) -> Entry | None:
    """`banked` is the SHA-256 of each record in the folder, read once for many deposits and kept up to date."""
    digest = _digest(content)
    if banked is None:
        banked = _banked(folder)
    if digest in banked:
        return None
    banked.add(digest)
    from pokeldn.pokemon import summary
    # Display-service replies also enter here when a trade's received file is banked.
    info = {**info, **info.get("canonical", {})}
    folder.mkdir(parents=True, exist_ok=True)
    name = re.sub(r"[^A-Za-z0-9]+", "", str(info.get("species", ""))) or "pokemon"
    stem = f"{name}-{time.strftime('%Y%m%d-%H%M%S')}-{random.getrandbits(32):08x}"
    path = folder / f"{stem}.{EXTENSIONS[game]}"
    path.write_bytes(content)
    try:
        _write_meta(path, {
            "game": game, "species": info.get("species", ""), "species_id": int(info.get("species_id") or 0),
            "shiny": bool(info.get("shiny")), "summary": summary_text if summary_text is not None else summary(info),
            "legal": bool(info.get("legal")),
            # HOME gives each Pokemon a tracker when it enters; a string, since JSON readers lose 64-bit precision.
            "tracker": str(int(info.get("tracker") or 0) or random.randrange(1, 1 << 63)), "created": time.time(),
            "home_tracker": str(info.get("home_tracker", "")), "origin": origin, "sha256": digest, **extra,
        })
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return _entry(path)


# Importing

# The largest file read: PKHeX takes a save of any size it knows, the biggest a few megabytes.
IMPORT_LIMIT = 64 << 20
LEDGER = ".imported"      # one services/pkhex Import key per line: what was imported, even if since traded


@dataclass(frozen=True)
class ImportedPokemon:
    where: str            # "Party, slot 1", "Box 2, slot 3"; "" for a Pokemon file
    species: str
    species_id: int
    shiny: bool
    state: str            # "banked", "already", "gone" (imported before, since traded or removed) or "refused"
    game: str             # the bank game it is kept in; "" when refused
    detail: str           # what HOME's way in took off ("Left its Oran Berry behind"), or why it was refused
    key: str = ""         # its services/pkhex Import key


@dataclass
class Imported:
    name: str             # the file's name
    save: str             # "Black 2, ROSA" for a game save, "" for a Pokemon file
    pokemon: list[ImportedPokemon]
    template: bool = False
    path: str = ""        # the file read, for import_again

    def count(self, state: str) -> int:
        return sum(p.state == state for p in self.pokemon)


def import_file(path: str, trainers: dict[str, dict], folder=None) -> Imported:
    """Bank each Pokemon in a Pokemon file or a game save PKHeX reads; the file is only read [docs/gui.md,
    Importing]. A record imported once is not imported again, even after it left the bank in a trade.
    `trainers` maps each game to who receives a Pokemon HOME moves there. OSError or BuilderError."""
    from pokeldn.pokemon import HOME_TRACKER_WARNINGS, SERVICE, BuilderError
    folder = Path(folder or BANK)
    source = Path(path)
    if source.stat().st_size > IMPORT_LIMIT:
        raise BuilderError("This file is too big to be a Pokemon or a game save.")
    raw = source.read_bytes()
    try:
        pack = template_pack.read_pack(raw)
    except ValueError as error:
        raise BuilderError(str(error)) from None
    if pack is not None:
        return _import_template_pack(pack, source, folder)
    reply = SERVICE.import_records(raw, source.name, trainers)
    ledger = folder / LEDGER
    try:
        seen = set(ledger.read_text(encoding="utf-8").split())
    except OSError:
        seen = set()
    result, banked = Imported(source.name, reply.get("save", ""), [], path=str(source)), _banked(folder)
    held = None
    for record in reply["pokemon"]:
        if "refusal" in record:
            refusal = str(record.get("refusal") or "").strip()
            state, detail = "refused", refusal.splitlines()[0] if refusal else "Not legal"
        else:
            key, content = record["key"], base64.b64decode(record["data"])
            entry = None if key in seen else _keep(
                record["game"], content, record, folder, str(source), banked,
                imported={"file": source.name, "where": record["where"], "from": record["source"],
                          "notes": record["notes"], "key": key})
            warning = HOME_TRACKER_WARNINGS.get(record["home_tracker"])
            if entry is None and key in seen and held is None:
                held = _held(folder)
            gone = entry is None and key in seen and not held & {
                key.upper(), _digest(content).upper(), (source.name, record["where"])}
            state, detail = ("gone" if gone else "already", "") if entry is None else (
                "banked", " · ".join([*record["notes"], *([warning] if warning else [])]))
            if key not in seen:
                seen.add(key)
                folder.mkdir(parents=True, exist_ok=True)
                with ledger.open("a", encoding="utf-8") as out:
                    out.write(key + "\n")
        result.pokemon.append(ImportedPokemon(record["where"], record["species"], int(record["species_id"]),
                                              bool(record["shiny"]), state, record.get("game", ""), detail,
                                              record.get("key", "")))
    return result


def _held(folder: Path) -> set:
    """What marks a banked record as already imported: key, digest and original file/slot."""
    held = set()
    for meta in (_read_meta(p) for p in folder.glob("*.json")):
        imported = meta.get("imported") if isinstance(meta.get("imported"), dict) else {}
        held |= {str(k).upper() for k in (imported.get("key"), meta.get("sha256")) if k}
        if imported.get("file"):
            held.add((imported["file"], imported.get("where", "")))
    return held


def import_again(path: str, key: str, trainers: dict[str, dict], folder=None) -> ImportedPokemon | None:
    """Bank again one record that the ledger still remembers after a trade or removal."""
    folder = Path(folder or BANK)
    _drop_keys(folder, {key.upper()})
    return next((p for p in import_file(path, trainers, folder).pokemon if p.key == key), None)


def _import_template_pack(pack, source: Path, folder: Path) -> Imported:
    """Bank each legal reference record from a template pack; repeated imports skip existing ids."""
    folder.mkdir(parents=True, exist_ok=True)
    result = Imported(source.name, "", [], template=True)
    existing = {str(meta.get("template_id", "")) for path in folder.glob("*.json")
                if (meta := _read_meta(path)).get("template_id")}
    written: set[str] = set()
    for record in pack.records:
        if record.id in existing:
            state = "already"
        else:
            info = {"species": record.species, "species_id": record.species_id,
                    "shiny": record.shiny, "legal": record.legal}
            entry = _keep(record.game, record.data, info, folder, str(source), written,
                          summary_text=record.summary, template=True, template_id=record.id)
            state = "banked" if entry is not None else "already"
            if entry is not None:
                existing.add(record.id)
        result.pokemon.append(ImportedPokemon(
            "", record.species, record.species_id, record.shiny, state, record.game, ""))
    return result


def edit(entry: Entry, fields: dict) -> Entry:
    """Change what a player could change in the game (nickname, level, moves, held item) and keep the result,
    or BuilderError with the reason. A legal Pokemon stays legal: an edit PKHeX rejects is refused."""
    from pokeldn.pokemon import SERVICE, BuilderError, summary
    reply = SERVICE.check_bytes(entry.game, data(entry), fields=fields)
    if entry.legal and not reply["legal"] and not SERVICE.allow_illegal:
        raise BuilderError(reply["problems"])
    content = base64.b64decode(reply["data"])
    path = Path(entry.path)
    old_content = path.read_bytes()
    meta_path = _meta_path(path)
    try:
        old_meta = meta_path.read_bytes()
    except OSError:
        old_meta = None
    meta = _read_meta(path)
    meta.update({"species": reply["species"], "species_id": int(reply["species_id"]), "shiny": bool(reply["shiny"]),
                 "summary": summary(reply), "legal": bool(reply["legal"]), "sha256": _digest(content),
                 "edited": time.time()})
    tmp = path.with_name(path.name + ".tmp")
    meta_tmp = meta_path.with_name(meta_path.name + ".tmp")
    try:
        tmp.write_bytes(content)
        meta_tmp.write_text(json.dumps(meta, indent=2), encoding="utf-8")
        os.replace(tmp, path)
        os.replace(meta_tmp, meta_path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        meta_tmp.unlink(missing_ok=True)
        path.write_bytes(old_content)
        if old_meta is None:
            meta_path.unlink(missing_ok=True)
        else:
            meta_path.write_bytes(old_meta)
        raise
    return _entry(path)


def replace(entry: Entry, game: str, source: str, info: dict, folder=None) -> Entry:
    """Replace a banked record with a newly built one, keeping its bank id and place.

    The Bank's full editor rebuilds a record in its source game.  The resulting file lives with the
    other generated offers until this function copies it into the bank; the old record is removed
    only after the new bytes have been written.
    """
    from pokeldn.pokemon import summary

    content = Path(source).read_bytes()
    old_path = Path(entry.path)
    folder = Path(folder or old_path.parent)
    extension = EXTENSIONS[game]
    path = folder / old_path.with_suffix(f".{extension}").name
    if path != old_path and path.exists():
        raise OSError(f"The bank already has a {extension.upper()} record with this id.")
    old_content = old_path.read_bytes()
    meta_path = _meta_path(path)
    try:
        old_meta = meta_path.read_bytes()
    except OSError:
        old_meta = None
    meta = _read_meta(old_path)
    meta.update({
        "game": game,
        "species": info.get("species", ""),
        "species_id": int(info.get("species_id") or 0),
        "shiny": bool(info.get("shiny")),
        "summary": summary(info),
        "legal": bool(info.get("legal")),
        "sha256": _digest(content),
        "home_tracker": str(info.get("home_tracker", "")),
        "edited": time.time(),
        "tracker": str(entry.tracker or random.randrange(1, 1 << 63)),
    })
    record_tmp = path.with_suffix(path.suffix + ".tmp")
    meta_tmp = meta_path.with_suffix(".tmp")
    try:
        record_tmp.write_bytes(content)
        meta_tmp.write_text(json.dumps(meta, indent=2), encoding="utf-8")
        os.replace(record_tmp, path)
        os.replace(meta_tmp, meta_path)
        if path != old_path:
            old_path.unlink()
    except BaseException:
        record_tmp.unlink(missing_ok=True)
        meta_tmp.unlink(missing_ok=True)
        try:
            if path != old_path:
                path.unlink(missing_ok=True)
            else:
                restore = path.with_suffix(path.suffix + ".restore")
                restore.write_bytes(old_content)
                os.replace(restore, path)
            if old_meta is None:
                meta_path.unlink(missing_ok=True)
            else:
                restore_meta = meta_path.with_suffix(".restore")
                restore_meta.write_bytes(old_meta)
                os.replace(restore_meta, meta_path)
        except OSError:
            pass
        raise
    return _entry(path)


def duplicate(entry: Entry) -> Entry:
    """A second copy beside the first, with its own bank id and HOME tracker."""
    source = Path(entry.path)
    meta = _read_meta(source)
    stem = f"{source.stem.split('-')[0]}-{time.strftime('%Y%m%d-%H%M%S')}-{random.getrandbits(32):08x}"
    path = source.with_name(stem + source.suffix)
    path.write_bytes(source.read_bytes())
    _write_meta(path, {**meta, "tracker": str(random.randrange(1, 1 << 63)), "created": time.time(),
                       "duplicate_of": entry.id, "sha256": _digest(path.read_bytes())})
    return _entry(path)


def remove(entry_id: str, folder=None, *, forget: bool = True) -> None:
    """`forget` lets a manual removal import the file again; a completed trade keeps the ledger."""
    folder = Path(folder or BANK)
    if forget:
        _forget(folder, entry_id)
    for path in folder.iterdir() if folder.is_dir() else ():
        if path.stem == entry_id and (FILES.search(path.name) or path.suffix == ".json"):
            path.unlink(missing_ok=True)


def _forget(folder: Path, entry_id: str) -> None:
    meta = next((_read_meta(p) for p in folder.glob(f"{entry_id}.*") if FILES.search(p.name)), {})
    imported = meta.get("imported") if isinstance(meta.get("imported"), dict) else {}
    _drop_keys(folder, {str(k).upper() for k in (imported.get("key"), meta.get("sha256")) if k})


def _drop_keys(folder: Path, keys: set[str]) -> None:
    ledger = folder / LEDGER
    try:
        lines = ledger.read_text(encoding="utf-8").split()
    except OSError:
        return
    kept = [k for k in lines if k.upper() not in keys]
    if len(kept) != len(lines):
        ledger.write_text("".join(k + "\n" for k in kept), encoding="utf-8")


# The offer queues

def destinations(entry: Entry, trainer: dict, *, service=None) -> dict[str, dict]:
    """Each game -> {ok, reason, home_tracker}, using the same conversion rules as offer."""
    if entry.template:
        keys = (*template_pack.GAMES, "rse")
        return {key: {"ok": key == entry.game,
                      "reason": "" if key == entry.game else
                                "This template is only exchanged in its own game.",
                      "home_tracker": ""} for key in keys}
    from pokeldn.pokemon import SERVICE
    return (service or SERVICE).destinations(entry.game, data(entry), entry.tracker, trainer)


TEMPLATE_DETAILS_CHANGED = (
    "This template cannot be made legal for the current trainer without changing its details.")
TEMPLATE_TRAINER_CHANGED = "This template cannot be rebuilt with the current trainer."


def _template_details(info: dict, game: str) -> dict:
    """The visible details a rebuilt template must keep, as comparable values."""
    battle = info.get("battle") or {}
    details = info.get("details") or {}
    ivs = list(battle.get("ivs") or [])
    hyper = list(details.get("hyper_train") or [])
    effective = [31 if i < len(hyper) and hyper[i] else value for i, value in enumerate(ivs)]
    return {
        "species": info.get("species_id"),
        "form": info.get("form_id"),
        "shiny": bool(info.get("shiny")),
        "level": info.get("level"),
        "nature": info.get("nature_id"),
        "ability": None if game == "za" else info.get("ability_id"),
        "gender": info.get("gender"),
        "ball": info.get("ball_id"),
        "held item": info.get("held_item_id"),
        "moves": tuple(info.get("move_ids") or ()),
        "IVs": tuple(effective),
        "effort": tuple(battle.get("effort") or ()),
        "Tera Type": info.get("tera") if game == "sv" else None,
        "alpha": bool(info.get("is_alpha")) if game in ("pla", "za") else None,
    }


def _template_differences(before: dict, after: dict, game: str) -> list[str]:
    old, new = _template_details(before, game), _template_details(after, game)
    ignored = set()
    if game == "lgpe":
        # Let's Go raises AVs to the legal floor for the levels a Pokemon gained. A lower requested AV
        # is corrected upward rather than making the rebuilt record illegal.
        old_effort, new_effort = old["effort"], new["effort"]
        if len(old_effort) == len(new_effort) and all(b >= a for a, b in zip(old_effort, new_effort)):
            ignored.add("effort")
    return [name for name in old if name not in ignored and old[name] != new[name]]


def _template_owner(owner: dict, trainer: dict) -> bool:
    return (owner.get("ot") == trainer.get("ot")
            and owner.get("tid") == trainer.get("tid")
            and owner.get("sid") == trainer.get("sid")
            and owner.get("language") == trainer.get("language")
            and owner.get("gender") == trainer.get("gender"))


def offer(entry: Entry, game: str, trainer: dict) -> dict:
    """The queue item that trades this banked Pokemon into `game`: moved there by PKHeX's HOME conversion
    and legal there, or BuilderError with the reason. `trainer` is the bank's owner, who handles it."""
    from pokeldn.pokemon import SERVICE, BuilderError, summary
    if entry.template:
        if game != entry.game:
            raise BuilderError("This template is only exchanged in its own game.")
        raw = data(entry)
        before = SERVICE.check_bytes(entry.game, raw)
        if not before.get("legal"):
            raise BuilderError(before.get("problems") or before.get("report") or "The template is not legal.")
        rebuilt = None
        error = None
        for _ in range(4):
            try:
                rebuilt = SERVICE.remake(entry.game, raw, trainer)
                break
            except BuilderError as problem:
                error = problem
        if rebuilt is None:
            raise error or BuilderError("The template could not be rebuilt.")
        new_data = base64.b64decode(rebuilt["data"])
        after = SERVICE.check_bytes(entry.game, new_data)
        if not after.get("legal"):
            raise BuilderError(after.get("problems") or after.get("report") or "The template is not legal.")
        if not _template_owner(SERVICE.owner(entry.game, new_data), trainer):
            raise BuilderError(TEMPLATE_TRAINER_CHANGED)
        if _template_differences(before, after, entry.game):
            raise BuilderError(TEMPLATE_DETAILS_CHANGED)
        return {"file": SERVICE.keep(entry.game, after), "summary": summary(after),
                "species": after["species_id"], "shiny": after["shiny"], "legal": after["legal"],
                "encounter": after["encounter"], "moves": after["moves"], "report": "",
                "home_tracker": after.get("home_tracker", ""), "bank": entry.id}
    reply = SERVICE.move(entry.game, game, data(entry), entry.tracker, trainer)
    return {"file": SERVICE.keep(game, reply), "summary": summary(reply), "species": reply["species_id"],
            "shiny": reply["shiny"], "legal": reply["legal"], "encounter": reply["encounter"],
            "moves": reply["moves"], "report": "", "home_tracker": reply["home_tracker"], "bank": entry.id}


class TradeSession:
    """Snapshot the ordered offers for one run; only confirmed trades remove their bank entries."""

    def __init__(self, offers: list[dict], folder=None):
        self._ids = tuple(item.get("bank", "") for item in offers)
        self._folder = Path(folder or BANK)
        self._completed = 0

    @property
    def completed(self) -> int:
        return self._completed

    def advance(self, count: int) -> int:
        """Apply a cumulative completed-trade count; repeats are harmless, invalid counts raise ValueError."""
        if type(count) is not int or count < 0:
            raise ValueError("Completed trades must be a nonnegative integer.")
        while self._completed < min(count, len(self._ids)):
            entry_id = self._ids[self._completed]
            if entry_id:
                remove(entry_id, folder=self._folder, forget=False)
            self._completed += 1
        self._completed = max(self._completed, count)
        return self._completed


def queued(settings, entry_id: str) -> list[str]:
    """The tool keys whose offer queue holds this banked Pokemon."""
    return list(dict.fromkeys(
        tool for tool, stored in settings.tool_values.items()
        for value in stored.get("values", {}).values() if isinstance(value, list)
        if any(isinstance(v, dict) and v.get("bank") == entry_id for v in value)))


def queued_ids(settings) -> set[str]:
    """Every banked Pokemon some offer queue holds."""
    return {v["bank"] for stored in settings.tool_values.values()
            for value in stored.get("values", {}).values() if isinstance(value, list)
            for v in value if isinstance(v, dict) and v.get("bank")}


def _queue(settings, tool, field) -> list[dict]:
    from pokeldn.app.command import offers
    stored = settings.tool_values.get(tool.key, {}).get("values", {})
    return [v for v in offers(stored.get(field.key, field.default)) if v.get("file")]


def room(settings, tool, field) -> int | None:
    """How many more Pokemon a tool's queue takes, or None when unlimited."""
    if field.queue is None:
        return None
    return max(0, field.queue - len(_queue(settings, tool, field)))


def enqueue(settings, tool, field, item: dict) -> str:
    """Append a moved Pokemon to a tool's queue; why it cannot be, or ""."""
    from pokeldn.app.command import offers
    stored = settings.tool_values.setdefault(tool.key, {"values": {}, "extra": {}})
    values = stored.setdefault("values", {})
    existing = offers(values.get(field.key, field.default))
    queue = [v for v in existing if v.get("file")]
    if field.queue is not None and len(queue) >= field.queue:
        return f"{tool.name} already has {field.queue} Pokemon queued."
    values[field.key] = [*existing, item]
    settings.save()
    return ""


def dequeue(settings, *entry_ids: str) -> None:
    """Take banked Pokemon out of every queue; they stay in the bank."""
    _drop(settings, lambda v: v.get("bank") in entry_ids)


def prune(settings, held: set[str] | None = None) -> None:
    """Drop queued Pokemon whose bank record is gone: traded away, or removed from the folder. `held` is
    the ids of entries() when the caller just listed them."""
    if not BANK.is_dir():     # an unplugged or unreadable folder says nothing about what was traded
        return
    if held is None:
        held = {e.id for e in entries()}
    _drop(settings, lambda v: bool(v.get("bank")) and v["bank"] not in held)


def _drop(settings, gone) -> None:
    changed = False
    for stored in settings.tool_values.values():
        for key, value in stored.get("values", {}).items():
            if isinstance(value, list) and any(isinstance(v, dict) and gone(v) for v in value):
                stored["values"][key] = [v for v in value if not (isinstance(v, dict) and gone(v))]
                changed = True
    if changed:
        settings.save()
