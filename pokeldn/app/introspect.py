"""Reads an entry point's own argparse parser, so every flag it accepts can be shown without a copy."""
from __future__ import annotations
import argparse
import importlib
import importlib.util
import os
import threading
from dataclasses import dataclass

from pokeldn.app.paths import ROOT

_cache: dict[str, tuple[int, int, object]] = {}
_cache_lock = threading.Lock()


@dataclass(frozen=True)
class Flag:
    option: str
    help: str
    kind: str          # "switch", "choice", "value"
    choices: tuple = ()
    default: object = None
    group: str = ""


def _load(script: str):
    if os.environ.get("POKELDN_PLATFORM") == "android" and script.startswith("bin/"):
        # The APK carries the launchers compiled only (runner._execute, examples/android).
        return importlib.import_module("bin." + os.path.basename(script)[:-3])
    path = os.path.join(ROOT, script)
    try:
        stamp = os.stat(path)
        version = (stamp.st_mtime_ns, stamp.st_size)
    except OSError:
        version = (-1, -1)
    with _cache_lock:
        cached = _cache.get(path)
        if cached is not None and cached[:2] == version:
            return cached[2]
    name = f"_pokeldn_entry_{os.path.basename(script)[:-3]}"
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ValueError(f"cannot load the entry script {script!r}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with _cache_lock:
        _cache[path] = (*version, module)
    return module


def parser_of(script: str) -> argparse.ArgumentParser:
    module = _load(script)
    return module.build_parser()


def flags_of(script: str) -> list[Flag]:
    parser = parser_of(script)
    actions = []
    titles = {}
    for group in parser._action_groups:
        for action in group._group_actions:
            if not action.option_strings or isinstance(action, argparse._HelpAction):
                continue
            actions.append(action)
            titles[id(action)] = group.title
    # A parser can spell one boolean with two separate store actions (for example
    # --stop-on-reply and --no-stop-on-reply). The action that differs from the default is the
    # one that changes it; showing both would put a no-op switch in the All options tab.
    groups: dict[str, list] = {}
    for action in actions:
        groups.setdefault(action.dest, []).append(action)
    flags = []
    for choices in groups.values():
        action = choices[0]
        if len(choices) > 1 and all(choice.nargs == 0
                                    and not isinstance(choice, argparse.BooleanOptionalAction)
                                    for choice in choices):
            action = next((choice for choice in choices
                           if getattr(choice, "const", object()) != choice.default), action)
        if isinstance(action, argparse.BooleanOptionalAction):
            # The switch is an override of the parser default. Show the positive spelling for
            # a default-off option and the negative spelling for a default-on option, so
            # turning the switch on always changes the value.
            options = [option for option in action.option_strings if option.startswith("--")]
            positive = [option for option in options if not option.startswith("--no-")]
            negative = [option for option in options if option.startswith("--no-")]
            option = (negative if action.default is True else positive or negative or options)[0]
        else:
            option = max(action.option_strings, key=len)
        flags.append(Flag(option, (action.help or "").replace("%%", "%"),
                          "switch" if action.nargs == 0 else "choice" if action.choices else "value",
                          tuple(str(c) for c in action.choices or ()),
                          None if action.default is argparse.SUPPRESS else action.default,
                          "" if titles[id(action)] in ("options", "optional arguments")
                          else titles[id(action)]))
    return flags
