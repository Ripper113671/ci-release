"""The gifts a player made or was given, kept as files in the Gifts folder: .pokegift, .wc3 and .wc8."""
import os
import shutil
from dataclasses import dataclass
from pathlib import Path

from pokeldn import gifts
from pokeldn.app.paths import GIFTS

NATIVE = {"frlg": "wc3", "rse": "wc3", "swsh": "wc8"}


@dataclass(frozen=True)
class Kept:
    path: str
    name: str


def folder() -> Path:
    return GIFTS


def _names(game: str) -> tuple[str, ...]:
    return (f".{gifts.EXTENSION}", f".{NATIVE[game]}")


def _listed() -> list[Path]:
    """The gift files in the folder, newest first; an absent folder has none."""
    try:
        found = [(p, p.stat().st_mtime) for p in GIFTS.iterdir()
                 if p.is_file() and not p.name.startswith(".") and not p.name.endswith(".part")]
    except OSError:
        return []
    return [p for p, _ in sorted(found, key=lambda pair: (-pair[1], pair[0].name.casefold()))]


def entries(game: str) -> list[Kept]:
    """The kept gifts `game` can send, newest first."""
    out = []
    for path in _listed():
        if path.suffix.lower() not in _names(game):
            continue
        try:
            gifts.load(str(path), game=game)
        except (OSError, ValueError, KeyError, TypeError):
            continue                    # another game's
        out.append(Kept(str(path), path.stem))
    return out


def _free(stem: str, suffix: str) -> Path:
    GIFTS.mkdir(parents=True, exist_ok=True)
    stem = "".join(c if c.isalnum() or c in " -_" else "" for c in stem).strip()[:60] or "Gift"
    path, n = GIFTS / f"{stem}{suffix}", 2
    while path.exists():
        path, n = GIFTS / f"{stem} {n}{suffix}", n + 1
    return path


def add(path: str, game: str) -> Kept:
    """Copy a gift file into the folder; ValueError when `game` cannot send it."""
    source = Path(path)
    gifts.load(str(source), game=game)
    if source.parent.resolve() == GIFTS.resolve():
        return Kept(str(source), source.stem)
    target = _free(source.stem, source.suffix.lower())
    shutil.copyfile(source, target)
    return Kept(str(target), target.stem)


def keep(gift, name: str) -> Kept:
    path = _free(name, f".{gifts.EXTENSION}")
    gifts.save(str(path), gift)
    return Kept(str(path), path.stem)


def _inside(path: str) -> Path:
    source = Path(path)
    if source.parent.resolve() != GIFTS.resolve():
        raise ValueError(f"{source.name} is not in the Gifts folder")
    return source


def rename(path: str, name: str) -> str:
    """Rename a kept gift, keeping its extension when the new name does not end with it; -> its new path."""
    name = " ".join(str(name).split())
    if not name or name.startswith(".") or any(c in name for c in '/\\:*?"<>|'):
        raise ValueError("A file name cannot be empty, start with a dot or hold / \\ : * ? \" < > |.")
    source = _inside(path)
    if not name.lower().endswith(source.suffix.lower()):
        name += source.suffix
    target = source.with_name(name)
    if target == source:
        return str(source)
    if target.exists():
        try:
            same_file = target.samefile(source)
        except OSError:
            same_file = False
        if not same_file:
            raise FileExistsError(f"{name} is already in the Gifts folder.")
        temporary = source.with_name(f".{source.name}.renaming")
        count = 2
        while temporary.exists():
            temporary = source.with_name(f".{source.name}.renaming-{count}")
            count += 1
        os.rename(source, temporary)
        try:
            os.rename(temporary, target)
        except OSError:
            try:
                os.rename(temporary, source)
            except OSError:
                pass
            raise
    else:
        os.rename(source, target)
    return str(target)


def delete(path: str) -> None:
    _inside(path).unlink(missing_ok=True)
