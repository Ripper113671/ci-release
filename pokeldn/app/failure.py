"""Why a run ended without doing its job, in one sentence a player can act on."""
from __future__ import annotations

import re
from dataclasses import dataclass

from pokeldn.app.i18n import t as tr
from pokeldn.ldn import LINK_PREFIX

DONE = re.compile(r"^\[done\] \w+ \d+ complete")


@dataclass(frozen=True)
class Failure:
    text: str
    action: str = ""     # board, settings, copy or "" (the console steps are already on the panel)
    retry: bool = False  # starting again may get past it (Settings, Retry failed trades)


def _board_dropped():
    return Failure(tr('failure.board_dropped', "The board's USB connection dropped. Unplug it, plug it back in "
                      "and start again; if it keeps happening, try another cable or USB port."), "board", retry=True)


def _port_busy():
    return Failure(tr('failure.port_busy', "The board's port is in use. Close any other program using it, "
                      "such as a second pokeforge window or a serial monitor, then start again."), "board")


def _old_firmware():
    return Failure(tr('failure.old_firmware', "The board's firmware does not match this app. Install the "
                      "firmware again from the Board page."), "board")


def _no_answer():
    return Failure(tr('failure.board_silent', "The board did not answer. Install pokeforge's firmware from the "
                      "Board page, or unplug the board and plug it back in."), "board")


def _usb_setup():
    return Failure(tr('failure.usb_setup',
                      "Android's USB connection could not be set up. Unplug the board, plug it back in, "
                      "then start again; if it keeps happening, try another USB cable or port."),
                   "board", retry=True)


def _keys(line: str):
    name = line.split("prod.keys has no ", 1)[1].split(";", 1)[0].strip()
    return Failure(tr('failure.keys_missing', "Your prod.keys has no {value0}. Choose a prod.keys dumped from "
                      "your console in Settings.", value0=name), "settings")


def _keys_unreadable():
    return Failure(tr('failure.keys_unreadable',
                      "This prod.keys file cannot be read. Choose a prod.keys dumped from your console in Settings."),
                   "settings")


def _join():
    return Failure(tr('failure.join_failed', "The board could not join the console's network. Keep the board "
                      "close to the console and start again."), retry=True)


def _network_start():
    return Failure(tr('failure.network_start',
                      "The wireless network could not start. Unplug the board, plug it back in and start "
                      "again; if it keeps happening, copy the log and send it with a bug report."),
                   "board", retry=True)


# (pattern, cause): the first line of a run that matches names the cause; later matches never replace it.
CAUSES = (
    (re.compile(r"\[esp32\] The board's USB connection failed|the board left USB|The board's USB link closed"), lambda line: _board_dropped()),
    (re.compile(r"the serial port reset while opening"), lambda line: _board_dropped()),
    (re.compile(r"CDC line coding failed|CDC line state failed|CP210x (?:setup|line state|baud rate) failed|"
                r"CH340 (?:setup|line state) failed|USB (?:open|interface claim|request init|request queue|"
                r"receive|write) failed|Android USB receive queue overflow|USB write queue overflow|"
                r"USB write flush timeout|Missing (?:CDC|CP210x|CH340) interfaces?|Missing bulk endpoints"),
     lambda line: _usb_setup()),
    (re.compile(r"Resource busy|Access is denied|PermissionError: \[Errno 13\]|could not exclusively lock"),
     lambda line: _port_busy()),
    (re.compile(r"board speaks protocol \d+, host speaks"), lambda line: _old_firmware()),
    (re.compile(r"RadioError: no reply 0x[0-9a-f]+ to command 0x01\b|FileNotFoundError: .*(/dev/|COM\d)"),
     lambda line: _no_answer()),
    (re.compile(r"prod\.keys is not a readable text file"), lambda line: _keys_unreadable()),
    (re.compile(r"prod\.keys has no "), _keys),
    (re.compile(r"the board could not join"), lambda line: _join()),
    (re.compile(r"nothing on the air|no console (?:advertised|joined)|no host"), lambda line: Failure(
        tr('failure.no_console', "The console never joined. Check that it is on the screen the console "
           "steps name, then start again."), retry=True)),
)


class Watch:
    """The facts `verdict` needs, read from one run's lines."""

    def __init__(self, linking: bool):
        self.linking = linking      # the run's radio prints [link] lines
        self.cause: Failure | None = None
        self.waited = False
        self.linked = False
        self.present = False
        self.done = 0
        self.traceback = False
        self.network_failed = False

    def line(self, line: str) -> None:
        if line.startswith(LINK_PREFIX):
            state = line[len(LINK_PREFIX):].strip()
            self.waited = self.waited or state == "waiting"
            if state in ("joined", "left"):
                self.present = state == "joined"
                self.linked = self.linked or self.present
            return
        if DONE.match(line):
            self.done += 1
        if line.startswith("Traceback (most recent call last)"):
            self.traceback = True
        if ("the network did not come up" in line or "LDN host bring-up FAILED" in line):
            self.network_failed = True
        if self.cause is None:
            for pattern, cause in CAUSES:
                if pattern.search(line):
                    self.cause = cause(line)
                    return

    def verdict(self, code: int, stopped: bool) -> Failure | None:
        """None for a run that did its job, or one the player stopped after it did."""
        if self.cause is not None:
            return self.cause
        if stopped or (self.done and not code):
            return None
        if self.linking and self.waited and not self.linked:
            return Failure(tr('failure.no_console', "The console never joined. Check that it is on the screen "
                              "the console steps name, then start again."), retry=True)
        if code and self.network_failed:
            return _network_start()
        if code and self.traceback:
            return Failure(tr('failure.unexpected', "The run stopped on an error pokeforge did not expect. Copy "
                              "the log and send it with a bug report."), "copy")
        return None
