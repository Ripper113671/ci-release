"""A single-file pack of finished reference Pokemon.

The records are real, legal Pokemon (with a default trainer) used for the Bank's preview,
search and selection.  When a template is sent to its game, the helper rebuilds a fresh
legal record for that game's current trainer.  Keeping the pack separate from a fixed record
lets one download work for every player's trainer IDs.
"""
from __future__ import annotations

import io
import json
import zipfile
from dataclasses import dataclass
from pathlib import PurePosixPath

from pokeldn.pokemon import EXTENSIONS, RECORD_SIZES

FORMAT = "pokeforge-template-pack"
VERSION = 1
GAMES = ("frlg", "lgpe", "swsh", "bdsp", "pla", "sv", "za")
MANIFEST = "manifest.json"
MAX_PACK = 64 << 20
MAX_RECORD = 4096


@dataclass(frozen=True)
class Template:
    id: str
    game: str
    file: str
    data: bytes
    species: str
    species_id: int
    shiny: bool
    summary: str
    legal: bool = True


@dataclass(frozen=True)
class Pack:
    name: str
    records: list[Template]


def _text(value, name: str, *, limit: int = 500) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f"A template pack has an invalid {name}.")
    return value


def _path(value, game: str) -> str:
    name = _text(value, "file name")
    path = PurePosixPath(name)
    if name != str(path) or path.is_absolute() or any(part in ("", ".", "..") for part in path.parts):
        raise ValueError("A template pack has an unsafe file name.")
    if path.suffix[1:].lower() != EXTENSIONS[game]:
        raise ValueError(f"A {game} template has the wrong file extension.")
    return name


def _member(archive: zipfile.ZipFile, name: str, limit: int) -> bytes:
    try:
        member = archive.getinfo(name)
    except KeyError:
        raise ValueError(f"A template pack is missing {name}.") from None
    if member.file_size > limit:
        raise ValueError("A template pack contains a file that is too large.")
    try:
        with archive.open(member) as source:
            data = source.read(limit + 1)
    except (OSError, RuntimeError, NotImplementedError, zipfile.BadZipFile) as error:
        raise ValueError("A template pack file could not be read.") from error
    if len(data) > limit:
        raise ValueError("A template pack contains a file that is too large.")
    return data


def read_pack(data: bytes) -> Pack | None:
    """Read a template pack; None when this is some other ZIP file, ValueError when malformed."""
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        return None
    with archive:
        names = set(archive.namelist())
        if MANIFEST not in names:
            return None
        raw = _member(archive, MANIFEST, 16 << 20)
        try:
            manifest = json.loads(raw.decode("utf-8"))
        except (UnicodeError, ValueError):
            return None
        if not isinstance(manifest, dict) or manifest.get("format") != FORMAT:
            return None
        if manifest.get("version") != VERSION:
            raise ValueError("This template pack version is not supported.")
        entries = manifest.get("entries")
        if not isinstance(entries, list) or not entries:
            raise ValueError("This template pack has no Pokemon.")
        pack_name = manifest.get("name", "")
        if not isinstance(pack_name, str):
            raise ValueError("A template pack has an invalid name.")
        records: list[Template] = []
        ids: set[str] = set()
        total = 0
        for entry in entries:
            if not isinstance(entry, dict):
                raise ValueError("A template pack has an invalid entry.")
            ident = _text(entry.get("id"), "id", limit=200)
            if ident in ids:
                raise ValueError("A template pack repeats a template id.")
            ids.add(ident)
            game = entry.get("game")
            if game not in GAMES:
                raise ValueError("A template pack names an unsupported game.")
            file = _path(entry.get("file"), game)
            member = archive.getinfo(file) if file in names else None
            if member is None:
                raise ValueError(f"A template pack is missing {file}.")
            payload = _member(archive, file, MAX_RECORD)
            total += len(payload)
            if total > MAX_PACK:
                raise ValueError("This template pack is too large.")
            if len(payload) not in RECORD_SIZES[game]:
                raise ValueError(f"A {game} template has the wrong record size.")
            species = _text(entry.get("species"), "species", limit=80)
            species_id = entry.get("species_id")
            if type(species_id) is not int or not 1 <= species_id <= 2000:
                raise ValueError("A template pack has an invalid species id.")
            shiny = entry.get("shiny")
            if type(shiny) is not bool:
                raise ValueError("A template pack has an invalid shiny flag.")
            summary = _text(entry.get("summary"), "summary")
            if entry.get("legal") is not True:
                raise ValueError("A template pack contains a Pokemon that is not legal.")
            records.append(Template(ident, game, file, payload, species, species_id, shiny, summary))
        return Pack(pack_name, records)


def write_pack(name: str, records: list[dict]) -> bytes:
    """Build a template pack from records with id, game, file, data and info (a PKHeX check reply)."""
    from pokeldn.pokemon import summary

    entries = []
    payloads: dict[str, bytes] = {}
    for record in records:
        ident = _text(record.get("id"), "id", limit=200)
        game = record.get("game")
        if game not in GAMES:
            raise ValueError("A template pack names an unsupported game.")
        file = _path(record.get("file"), game)
        if file in payloads:
            raise ValueError("A template pack repeats a file name.")
        data = record.get("data")
        if not isinstance(data, (bytes, bytearray)):
            raise ValueError("A template record must contain bytes.")
        info = record.get("info") or {}
        if not info.get("legal"):
            raise ValueError("A template record must be legal.")
        species = record.get("species") or info.get("canonical", {}).get("species") or info.get("species")
        species_id = record.get("species_id") or info.get("species_id")
        shiny = record.get("shiny") if "shiny" in record else info.get("shiny")
        summary_text = record.get("summary") or summary(info)
        entries.append({"id": ident, "game": game, "file": file, "species": species,
                        "species_id": species_id, "shiny": shiny, "summary": summary_text, "legal": True})
        payloads[file] = bytes(data)
    manifest = {"format": FORMAT, "version": VERSION, "name": name, "entries": entries}
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(MANIFEST, json.dumps(manifest, ensure_ascii=False, separators=(",", ":")))
        for file, data in payloads.items():
            archive.writestr(file, data)
    result = buffer.getvalue()
    read_pack(result)
    return result
