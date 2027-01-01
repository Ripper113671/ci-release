"""A gift tool's one value: a preset, a built gift or an opened file. Each game's builder module
(pokeldn.frlg.gift.builder, pokeldn.swsh.gift_builder) supplies KINDS, PRESETS, blank(), compile()
and describe(); a built gift reaches the launcher as a .pokegift through --gift-file."""
from __future__ import annotations

import importlib
import os

from pokeldn import gifts
from pokeldn.app.paths import SESSION

GAMES = {"frlg-gift": "frlg", "rse-gift": "rse", "swsh-gift": "swsh"}
MODULES = {"frlg": "pokeldn.frlg.gift.builder", "rse": "pokeldn.rse.gift_builder",
           "swsh": "pokeldn.swsh.gift_builder"}
# The lite app has no save-management surface.
MODES = (("preset", "Use a preset", "gift"), ("event", "Official events", "book-open"),
         ("build", "Build your own", "sliders-horizontal"), ("file", "Open a file", "folder"))
SAVE_GAMES = ()             # the lite app has no save-management surface
SAVE_PRESETS = frozenset({"boosts", "mom-resident", "trainer-id", "dump-sav2", "dump-sav1"})


def modes(game):
    """The modes a game's tool offers: official events only where the builder ships them, the
    save only on FireRed and LeafGreen."""
    return [m for m in MODES if (m[0] != "event" or hasattr(module(game), "OFFICIAL"))
            and (m[0] != "save" or game in SAVE_GAMES)
            and (m[0] != "build" or getattr(module(game), "BUILD", True))]


def module(game):
    return importlib.import_module(MODULES[game])


def visible_presets(game):
    """The presets the lite app exposes; save readouts and save-backed boosts stay hidden."""
    return tuple(preset for preset in module(game).PRESETS if preset.key not in SAVE_PRESETS)


def normalized(game, value):
    """Any stored value -> {"mode", "preset", "options", "build", "file"}; a bare path is an opened file.
    "options" holds each preset's settings by preset key."""
    builder = module(game)
    if isinstance(value, str):
        value = {"mode": "file" if value else "preset", "file": value}
    value = dict(value or {})
    value.setdefault("mode", "preset")
    if not isinstance(value.get("options"), dict):
        value["options"] = {}
    if value.get("preset") in getattr(builder, "ALIASES", {}):
        value["preset"], settings = builder.ALIASES[value["preset"]]
        value["options"][value["preset"]] = {**value["options"].get(value["preset"], {}), **settings}
    if value["mode"] == "save" and game not in SAVE_GAMES:
        pass                    # an older settings file: refuse it below rather than send a different gift
    elif value["mode"] not in {m[0] for m in modes(game)}:
        value["mode"] = "preset"
    if hasattr(builder, "OFFICIAL") and value.get("event") not in builder.OFFICIAL.by_key():
        value["event"] = builder.OFFICIAL.load()[0]["key"]
    if not isinstance(value.get("event_ids"), dict):
        value["event_ids"] = {}         # a card id chosen per event card, over the one it was distributed with
    if value.get("preset") not in builder.PRESET:
        value["preset"] = builder.PRESETS[0].key
    value.setdefault("file", "")
    if not isinstance(value.get("save"), dict):
        value["save"] = {}
    value["save"].setdefault("action", "backup")
    value["save"].setdefault("file", "")
    if not isinstance(value.get("build"), dict):
        value["build"] = builder.blank()
    return value


def preset_args(game, value):
    """The flags a preset sent as flags passes, its settings applied."""
    preset = module(game).PRESET[value["preset"]]
    arguments = getattr(preset, "arguments", None)
    return list(arguments(value["options"].get(preset.key)) if arguments else preset.args)


def owned_flags(tool) -> frozenset[str]:
    """Every flag the builder can send. An All options value for one of them came after the builder's
    and overrode it: a stale --gift beat --gift event-pokemon, a --buffer-script clashed with a
    preset's --gift, and the launcher refused both before the radio opened."""
    game = GAMES[tool.key]
    found = {"--gift-file"}
    if game in SAVE_GAMES:
        found |= {"--save-backup", "--save-restore", "--save-resume-dir"}
    for preset in module(game).PRESETS:
        variants = [preset.args]
        for member in getattr(preset, "members", ()):
            variants += [preset.arguments({"on": [member.key], "keep": keep}) for keep in (False, True)]
        found |= {arg for args in variants for arg in args if str(arg).startswith("--")}
    return frozenset(found)


def output(tool):
    return str(SESSION / "gifts" / f"{tool.key}.pokegift")


def _built_state(game, value):
    """The form state the launcher gets as a file, or None when a preset goes as flags."""
    if value["mode"] == "event":
        return {}
    if value["mode"] == "build":
        return value["build"]
    if value["mode"] == "preset":
        preset = module(game).PRESET[value["preset"]]
        return None if preset.args else preset.state
    return None


def args(tool, value):
    game = GAMES[tool.key]
    value = normalized(game, value)
    if value["mode"] == "save":
        return []
    if value["mode"] == "file":
        if not value["file"]:
            return []
        if value.get("icon") is not None:
            prepare(tool, value)
            return ["--gift-file", output(tool)]
        return ["--gift-file", value["file"]]
    if _built_state(game, value) is None:
        return preset_args(game, value)
    prepare(tool, value)
    return ["--gift-file", output(tool)]


def compile(tool, value):
    game = GAMES[tool.key]
    value = normalized(game, value)
    if value["mode"] == "save":
        raise ValueError("A save backup or restore sends no gift.")
    if value["mode"] == "file":
        if not value["file"]:
            raise ValueError("Open a gift file, or choose a preset.")
        gift = gifts.load(value["file"], game=game)
        if value.get("icon") is not None:
            gift = gifts.adapter(game).with_icon(gift, value["icon"])
        return gift
    if value["mode"] == "event":
        return module(game).OFFICIAL.gift(value["event"], value["event_ids"].get(value["event"]))
    state = _built_state(game, value)
    if state is None:
        raise ValueError("This preset is sent as flags, not as a gift file.")
    return module(game).compile(state)


def prepare(tool, value):
    """Write the built gift where args() points the launcher. A preset sent as flags needs nothing."""
    game = GAMES[tool.key]
    value = normalized(game, value)
    if value["mode"] == "save":
        return
    if _built_state(game, value) is None and not (value["mode"] == "file" and value.get("icon") is not None):
        return
    path = output(tool)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    gifts.save(path, compile(tool, value))


def problem(tool, value) -> str:
    """Why the gift cannot be sent as it stands, or ""."""
    game = GAMES[tool.key]
    value = normalized(game, value)
    if value["mode"] == "save":
        return "Save backup and restore are not available in this app."
    if value["mode"] == "preset" and _built_state(game, value) is None:
        preset = module(game).PRESET[value["preset"]]
        check = getattr(preset, "problem", None)
        return check(value["options"].get(preset.key)) if check else ""
    try:
        compile(tool, value)
    except (OSError, ValueError) as exc:
        return str(exc)
    return ""
