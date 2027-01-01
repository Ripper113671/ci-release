"""Every board plugged into this computer: what it runs, whether that is current, and the firmware it
can run instead [docs/gui.md, Boards and firmware]."""
from pokeldn.app.i18n import t as tr
import os
import re
import sys
import threading
import time
from dataclasses import dataclass

import flet as ft

from gui import board
from gui.app import NO_FIRMWARE, PORT_BUSY, PORT_DENIED
from pokeldn.app import android, runner
from pokeldn.app.paths import LOGS, SESSION
from gui import drop, theme as t
from gui.views.widgets import CodeBlock, Log, PixelActivity

PERCENT = re.compile(r"(\d{1,3}(?:\.\d)?)\s?%")
CHIP = re.compile(r"Firmware for (ESP32(?:-S3|-C3|-C6)?):")

PROBLEMS = ("wrong-port", "busy", "denied", "old")


@dataclass
class Facts:
    """What the page knows about one board."""
    key: str
    kind: str = ""          # radio, radio_cyd, or "" for no pokeldn firmware
    version: str = ""
    chip: str = ""
    state: str = "checking"   # checking, ready, none, old, wrong-port, busy, denied, unknown
    detail: str = ""
    port: board.Port | None = None
    mac: str = ""
    stock: bool = True      # False: a board-specific build the app's images would replace
    mode: str = "radio"
    hatch: bool = False

    @property
    def firmware(self) -> board.Firmware | None:
        return board.FIRMWARE_BY_KIND.get(self.kind)

    @property
    def update(self) -> str:
        return (board.update_for(self.version, self.kind, self.chip)
                if self.state == "ready" and (self.stock or self.kind == "radio_cyd") else "")


class BoardView:
    def __init__(self, app):
        self.app = app
        self.ports: list[board.Port] = []
        self.usb_changes = 0        # Android: plugs, unplugs and USB prompt answers seen so far
        self.selected: str = ""
        self.visible = False
        self.installing = ""        # the firmware being written, from the press until the board answers
        self.flash_kind = "radio"
        self.flash_device = ""
        self.confirming: tuple[str, str] | None = None  # device and expected firmware kind
        self.reporting = False
        self.list = ft.ListView(spacing=4, padding=8, expand=True)
        self.detail = ft.Column(spacing=t.GAP)
        self.log = Log(app.page, tr('boards.checks_and_installs_show_their_output_here_effc3a', 'Checks and installs show their output here.'),
                       private=lambda: app.settings.names())
        self.progress = ft.ProgressBar(value=None, color=t.BLUE, bgcolor=t.FIELD, height=4, border_radius=2)
        self.progress_text = t.text("", 12, t.MUTED)
        self.panes = t.Panes(
            (tr('boards.pane_boards', 'Boards'), "usb", t.panel(ft.Column([
                t.panel_header(tr('boards.boards_4fcd39', 'Boards'), t.icon_button("refresh", lambda e: self.scan(), tr('boards.look_again_d36fee', 'Look again'))),
                t.fade(self.list),
            ], spacing=0, expand=True), width=t.SIDEBAR_WIDTH)),
            (tr('boards.pane_board', 'Board'), "cpu", t.fade(ft.ListView([self.detail], padding=ft.Padding(0, 0, 0, 24), expand=True))),
            (tr('boards.pane_activity', 'Activity'), "bulletlist", t.panel(ft.Column([t.panel_header(tr('boards.activity_38da15', 'Activity')),
                               ft.Container(self.log.control, padding=16, expand=True)],
                              spacing=0, expand=True), width=t.SESSION_WIDTH)))
        self.control = self.panes.control
        app.board_listeners.append(self._checked)

    # The boards present, polled while the page is open so a board shows up when it is plugged in

    def enter(self, select: str = "", **_) -> None:
        self.selected = select or self.selected
        self.scan(update=False)
        if not self.visible:
            self.visible = True
            # A generation counter retires an earlier enter()'s poller: one that re-entered while
            # an old poller slept would otherwise come back to a `visible` it sees as True and
            # multiply, each copy re-scanning the ports.
            self._poll_generation = getattr(self, "_poll_generation", 0) + 1
            threading.Thread(target=self._poll, args=(self._poll_generation,), daemon=True).start()

    def leave(self) -> None:
        self.visible = False

    def _poll(self, generation: int) -> None:
        while self.visible and generation == self._poll_generation:
            time.sleep(2)
            present = board.ports()
            if sys.platform == "win32":
                hidden = [] if present else board.bridges_without_driver()
                if hidden != self.app.hidden_bridges:
                    self.app.hidden_bridges = hidden
                    self.app.ui(self.scan)
                    continue
            usb = android.changes() if android.active() else 0
            if self.visible and ([p.device for p in present] != [p.device for p in self.ports] or usb != self.usb_changes):
                self.usb_changes = usb
                self.app.ui(self.scan)

    def keys(self) -> list[str]:
        return [p.device for p in self.ports]

    def scan(self, update: bool = True) -> None:
        self.ports = board.ports()
        keys = self.keys()
        if self.confirming and self.confirming[0] not in keys:
            self.confirming = None
        if self.selected not in keys:
            self.selected = self.app.radio_port(self.ports) or (keys[0] if keys else "")
        self._check_selected()
        self.render()
        if not keys:   # on a phone the guidance and its buttons come forward
            self.panes.show(1, update=False)
        if update:
            self.control.update()

    def _check_selected(self) -> None:
        if self.installing or self.app.busy:
            return
        if self.selected and self.selected not in self.app.identities:
            self.log.add(f'[app] Checking {self.selected}; the board may restart.')
            self.app.check_board(self.selected, log=self.log.add)

    def _checked(self) -> None:
        if self.visible:
            self.scan()

    def port(self) -> board.Port | None:
        return next((p for p in self.ports if p.device == self.selected), None)

    # What each board is

    def facts(self, key: str) -> Facts:
        port = next((p for p in self.ports if p.device == key), None)
        f = Facts(key, port=port, chip=self.app.chips.get(key, ""))
        ident = self.app.identities.get(key)
        if isinstance(ident, board.Identity):
            f.kind = "radio_cyd" if "display=cyd" in ident.firmware.split() else "radio"
            f.version, f.mac = ident.firmware_version, ident.sta_mac
            f.stock = ident.stock
            f.mode, f.hatch = ident.mode, ident.hatch
            f.chip = ident.chip or f.chip
            f.state = "ready" if ident.current else "old"
        elif ident in (PORT_BUSY, PORT_DENIED, NO_FIRMWARE):
            status = self.app.board_status(self.ports, key)
            f.state = {"busy": "busy", "denied": "denied", "wrong-port": "wrong-port"}.get(status.state, "none")
            f.detail = status.detail
        elif isinstance(ident, board.PadIdentity):
            f.state = "unknown"
            f.detail = tr('boards.controller_firmware_version', 'Controller firmware {value0}.',
                          value0=ident.version)
        return f

    def name_of(self, f: Facts) -> str:
        if f.mac and (name := self.app.settings.board_names.get(f.mac)):
            return name
        return tr('boards.board_2be944', '{value0} board', value0=f.chip) if f.chip else tr('boards.esp32_board_088e33', 'ESP32 board')

    def line(self, f: Facts) -> str:
        """The firmware and its version, as the list and the header say it."""
        if f.state == "checking":
            return tr('boards.checking_2e5f79', 'Checking...')
        if f.state in ("busy", "denied", "wrong-port"):
            return tr('boards.needs_attention_c1ebc7', 'Needs attention')
        if f.firmware is None:
            return tr('boards.no_pokeldn_firmware_091f1a', 'No pokeforge firmware')
        return tr('boards._54ef3b', '{value0} {value1}', value0=f.firmware.name, value1=f.version).strip()

    # The page

    def render(self) -> None:
        keys = self.keys()
        session_port = self.app.radio_port(self.ports)
        rows = []
        for key in keys:
            f = self.facts(key)
            active = key == self.selected
            dot = (t.BLUE if f.update else t.GREEN if f.state == "ready" else
                   t.FAINT if f.state in ("checking", "unknown") else t.RED)
            rows.append(ft.Container(ft.Row([
                t.pixel_icon(f.firmware.icon if f.firmware else "cpu", color=t.BLUE if active else t.FAINT),
                ft.Column([
                    t.text(self.name_of(f), 13, t.TEXT if active else t.SOFT, weight=ft.FontWeight.W_600),
                    t.text(self.line(f), 11, t.MUTED),
                ], spacing=1, expand=True),
                t.badge(tr('boards.in_use_750af7', 'In use'), t.BLUE, "checkbox-on") if len(self.ports) > 1 and key == session_port else
                ft.Container(width=8, height=8, border_radius=4, bgcolor=dot),
            ], spacing=10), padding=ft.Padding(10, 8, 10, 8), border_radius=12,
                bgcolor=t.SELECTED if active else None, on_click=lambda e, k=key: self._select(k)))
        if not rows:
            rows.append(ft.Container(ft.Column([
                t.pixel_icon("usb", color=t.FAINT),
                t.text(tr('boards.no_board_found_6df721', 'No board found'), 13, t.MUTED, weight=ft.FontWeight.W_600),
                t.text(tr('boards.plug_it_into_this_computer_with_a_data_cable_it_shows_u_ca5481', 'Plug it into this computer with a data cable. It shows up here on its own.'), 12,
                       t.FAINT, text_align=ft.TextAlign.CENTER),
            ], horizontal_alignment=ft.CrossAxisAlignment.CENTER, spacing=6), padding=24))
        self.list.controls = rows
        if self.confirming:
            device, kind = self.confirming
            if device in self.app.identities:
                self.confirming = None
                f = self.facts(device)
                if not f.kind:
                    self._unconfirmed()
                elif f.kind != kind:
                    self.progress_text.color = t.AMBER
                    self.progress_text.value = tr('boards.flash_wrong_firmware', 'Installed, but the board runs a different firmware. Install it again.')
                elif f.state == "old":
                    self.progress_text.color = t.AMBER
                    self.progress_text.value = tr('boards.flash_incompatible', 'Installed, but this firmware is too old for the app. Update it below.')
                else:
                    self.progress_text.color = t.GREEN
                    self.progress_text.value = tr('boards.installed_ready_to_use', 'Installed. Ready to use.')
        if self.selected:
            f = self.facts(self.selected)
            cards = [self.header(f), self.firmware_card(f), self.about_card(f)]
            if f.state in PROBLEMS or f.state == "none":
                cards.append(self.help_card())
        else:
            cards = [self.empty_card(), self.help_card()]
        self.detail.controls = cards

    def _select(self, key: str) -> None:
        self.panes.show(1, update=False)
        if self.installing or self.confirming:
            return
        self.progress_text.value = ""
        self.selected = key
        self._check_selected()
        self.render()
        self.control.update()

    def _mode(self, f: Facts, mode: str) -> None:
        self._board_action(lambda: board.set_mode(f.key, mode), f"switch to {mode}", f.key)

    def _hatch(self, f: Facts, action: str, minutes: int = 0) -> None:
        self._board_action(lambda: board.hatch(f.key, action, minutes), f"hatch {action}")

    def _board_action(self, action, label: str, recheck: str = "") -> None:
        def run() -> None:
            try:
                self.log.add(f"[hatch] {label}...")
                action()
                time.sleep(1.0)
                if recheck:
                    self.app.identities.pop(recheck, None)
                    time.sleep(2.5)   # the board reboots into the other app slot
                self.log.add(f"[hatch] {label} sent")
            except Exception as error:
                self.log.add(f"[hatch] {error}")
            self.app.ui(self.scan)

        threading.Thread(target=run, daemon=True).start()

    def empty_card(self) -> ft.Control:
        status = self.app.board_status(self.ports)
        rows = [ft.Row([
            t.pixel_icon("usb", size=48, color=t.FAINT),
            ft.Column([t.text(status.title, 17, weight=ft.FontWeight.W_600),
                       t.text(status.detail, 13, t.MUTED)], spacing=2, expand=True),
        ], spacing=14, vertical_alignment=ft.CrossAxisAlignment.START)]
        if android.active():   # the two things a phone's player can fix from here
            actions = ([t.button(tr('boards.android_allow_usb', 'Allow USB access'), lambda e: android.ask_permission(), "usb")]
                       if status.state == "denied" else
                       [t.secondary_button(tr('boards.android_settings', 'Open Settings'), lambda e: android.open_settings(), "gear")])
            rows.append(ft.Row(actions, alignment=ft.MainAxisAlignment.END))
        else:
            rows.append(ft.Row([self.report_button()], alignment=ft.MainAxisAlignment.END))
        return t.surface(ft.Container(ft.Column(rows, spacing=14), padding=ft.Padding(18, 16, 18, 18)))

    def header(self, f: Facts) -> ft.Control:
        """Name, firmware and version, one status line and the one action that status calls for."""
        subtitle = " · ".join(x for x in (self.line(f) if f.firmware else "", f.chip,
                                          "USB" if f.port else "") if x)
        busy = self.app.busy or bool(self.installing)
        flashing = bool(self.installing) and self.flash_device == f.key
        action: list[ft.Control] = []
        if flashing:
            icon, color, title, detail = None, t.BLUE, tr('boards.installing_firmware_298596', 'Installing {value0} firmware', value0=board.FIRMWARE_BY_KIND[self.installing].name), \
                tr('boards.keep_the_board_plugged_in_about_a_minute_e30db9', 'Keep the board plugged in. About a minute.')
        elif f.state == "checking":
            icon, color, title, detail = None, t.BLUE, tr('boards.checking_the_board_f7ce4a', 'Checking the board'), (
                tr('boards.asking_the_board_for_its_firmware_21d622', 'Asking the board for its firmware.'))
        elif f.state == "unknown":
            icon, color, title, detail = "circle-info", t.AMBER, tr('boards.version_unknown_e83ee0', 'Version unknown'), f.detail
            action.append(t.secondary_button(tr('boards.check_again_fb7099', 'Check again'), self._identify, "refresh",
                                             disabled=busy))
        elif f.state == "none":
            radio = board.FIRMWARE_BY_KIND["radio"]
            icon, color, title, detail = "warning-diamond", t.AMBER, tr('boards.no_pokeldn_firmware_091f1a', 'No pokeforge firmware'), (
                tr('boards.install_a_firmware_below_the_wireless_firmware_is_the_o_7af2bf', 'Install a firmware below. The Wireless firmware is the one every Games tool needs.'))
            action.append(t.button(tr('boards.install_fa4031', 'Install {value0}', value0=radio.name), lambda e: self.confirm(radio), "download",
                                   disabled=busy))
        elif f.state == "old":
            icon, color, title, detail = "warning-diamond", t.AMBER, tr('boards.update_required_210dda', 'Update required'), (
                tr('boards.this_firmware_speaks_an_older_protocol_than_this_app_up_a32c13', 'This firmware speaks an older protocol than this app. Update it to use the board.'))
            action.append(t.button(tr('boards.update_c1c100', 'Update'), lambda e: self.install(f.kind), "download", disabled=busy))
        elif f.state in PROBLEMS:
            status = self.app.board_status(self.ports, f.key)
            icon, color, title, detail = "warning-diamond", t.RED, status.title, status.detail
            action.append(t.secondary_button(tr('boards.check_again_fb7099', 'Check again'), self._identify, "refresh", disabled=busy))
        elif f.update:
            icon, color, title, detail = "download", t.BLUE, tr('boards.update_available_54d35d', 'Update available: {value0}', value0=f.update), (
                tr('boards.firmware_is_included_with_this_app_this_board_runs_1e3819', '{value0} firmware {value1} is included with this app. This board runs {value2}.', value0=f.firmware.name, value1=f.update, value2=f.version))
            action.append(t.button(tr('boards.update_c1c100', 'Update'), lambda e: self.install(f.kind), "download", disabled=busy))
        else:
            icon, color, title, detail = "checkbox-on", t.GREEN, tr('boards.up_to_date_ce29b7', 'Up to date'), (
                tr('boards.firmware_is_the_newest_this_app_includes_ae0469', '{value0} firmware {value1} is the newest this app includes.', value0=f.firmware.name, value1=f.version) if f.version else
                tr('boards.firmware_8d2ff6', '{value0} firmware.', value0=f.firmware.name))
        if f.state == "ready" and f.mode == "hatch":
            icon, color, title, detail = "gamepad", t.BLUE, tr('boards.hatch_mode', 'Hatch mode'), tr(
                'boards.hatch_controller_taken_over',
                'Switch controller taken over; it will spin and hatch eggs after starting.')
        if not flashing and f.state == "ready":
            several = len(self.ports) > 1
            if several and f.key != self.app.radio_port(self.ports):
                action.append(t.secondary_button(tr('boards.use_for_trades_9f2fdb', 'Use for trades'), self._use, "check"))
            if f.hatch and f.mode == "radio":
                action.append(t.secondary_button(tr('boards.hatch_mode', 'Hatch mode'), lambda e: self._mode(f, "hatch"), "gamepad", disabled=busy))
            elif f.mode == "hatch":
                action.append(t.secondary_button(tr('boards.hatch_start_15_minutes', 'Start 15 minutes'), lambda e: self._hatch(f, "start", 15), "gamepad", disabled=busy))
                action.append(t.secondary_button(tr('boards.hatch_stop', 'Stop'), lambda e: self._hatch(f, "stop"), "check", disabled=busy))
                action.append(t.secondary_button(tr('boards.return_to_wireless', 'Return to wireless'), lambda e: self._mode(f, "radio"), "globe", disabled=busy))
            if f.mode != "hatch":
                action.append(t.button(tr('boards.go_to_games_dc2f59', 'Go to Games'), lambda e: self.app.navigate("games"), "gamepad",
                                       filled=not f.update))
        lead = (PixelActivity(tr('boards.working_a92f04', 'Working')) if icon is None else t.pixel_icon(icon, size=18, color=color))
        status_row = ft.Row([
            ft.Container(lead, width=20, height=20, alignment=ft.Alignment.CENTER),
            ft.Column([t.text(title, 14, weight=ft.FontWeight.W_600),
                       *([t.text(detail, 12, t.MUTED)] if detail else [])], spacing=2, expand=True),
            *action,
        ], spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER)
        body = [
            ft.Row([
                t.pixel_icon(f.firmware.icon if f.firmware else "cpu", size=48, color=t.BLUE),
                ft.Column([t.text(self.name_of(f), 20, weight=ft.FontWeight.W_600),
                           t.text(subtitle or tr('boards.pokeldn_board_cc6998', 'pokeforge board'), 13, t.MUTED)], spacing=2, expand=True),
            ], spacing=14),
            ft.Divider(height=1, color=ft.Colors.with_opacity(0.08, "#FFFFFF")),
            status_row,
        ]
        if flashing or (not self.installing and self.progress_text.value and self.flash_device == f.key):
            body.append(ft.Column([self.progress, self.progress_text], spacing=6))
        return t.surface(ft.Container(ft.Column(body, spacing=14, tight=True), padding=ft.Padding(20, 18, 20, 18)))

    def firmware_card(self, f: Facts) -> ft.Control:
        busy = self.app.busy or bool(self.installing) or f.state in ("checking", "busy", "denied")
        rows = []
        if not f.stock and f.kind != "radio_cyd" and f.state in ("ready", "old"):
            rows.append(t.text(tr('boards.this_board_runs_its_own_display_firmware_use_an_image_built_for_it',
                                  "This board runs firmware built for its own display. Use Install from a file with an image built for this board; the bundled images would replace it."),
                               12, t.MUTED))
        else:
            for fw in board.FIRMWARES:
                if f.kind == "radio_cyd" and fw.kind != "radio_cyd":
                    continue
                installed = fw.kind == f.kind and f.state in ("ready", "old")
                fits = not f.chip or f.chip in fw.chips
                if installed:
                    trailing = t.chip(tr('boards.installed_b9a401', 'Installed · {value0}', value0=f.version) if f.version else tr('boards.installed_f8b32f', 'Installed'), "check", t.GREEN)
                elif not fits:
                    trailing = t.text(tr('boards.not_available_on_40a206', 'Not available on {value0}', value0=f.chip), 12, t.FAINT)
                else:
                    trailing = t.secondary_button(tr('boards.install_569ca4', 'Install'), lambda e, w=fw: self.confirm(w), "download",
                                                  disabled=busy or not self.available(fw))
                rows.append(ft.Container(ft.Row([
                    t.pixel_icon(fw.icon, size=24, color=t.BLUE if installed else t.MUTED),
                    ft.Column([t.text(fw.name, 14, weight=ft.FontWeight.W_600),
                               t.text(fw.summary, 12, t.MUTED)], spacing=2, expand=True),
                    trailing,
                ], spacing=12, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                    padding=ft.Padding(12, 10, 12, 10), border_radius=12,
                    bgcolor=ft.Colors.with_opacity(0.04, "#FFFFFF") if installed else None))
        # Packaged builds carry the images; a source checkout uses "Install from a file...".
        rows.append(ft.Row([t.link_button(tr('boards.install_from_a_file_d6ca85', 'Install from a file...'), self._choose_file)], spacing=8))
        return drop.target(t.card(tr('boards.firmware_c2a314', 'Firmware'), ft.Column(rows, spacing=4),
                                  tr('boards.a_board_runs_one_firmware_at_a_time_switching_takes_abo_537d4a', 'A board runs one firmware at a time. Switching takes about a minute, and you can switch back whenever you like.')), self._dropped)

    def about_card(self, f: Facts) -> ft.Control:
        def info(label, value):
            return ft.Row([t.text(label, 12, t.MUTED, width=110),
                           value if isinstance(value, ft.Control) else t.text(value, 13)],
                          vertical_alignment=ft.CrossAxisAlignment.CENTER)

        rows = [info(tr('boards.chip_722389', 'Chip'), f.chip or tr('boards.unknown_b764cd', 'Unknown')),
                info(tr('boards.firmware_c2a314', 'Firmware'), tr('boards._54ef3b', '{value0} {value1}', value0=f.firmware.name, value1=f.version).strip() if f.firmware else tr('boards.none_dc937b', 'None'))]
        if f.port:
            rows += [info(tr('boards.connection_639a40', 'Connection'), tr('boards.usb_serial_408b47', 'USB serial, {value0}', value0=f.port.bridge)),
                     info(tr('boards.port_72e9a5', 'Port'), t.text(f.port.device, 13, font_family=t.MONO))]
        if f.mac:
            rows.append(info(tr('boards.wi_fi_mac_2fce70', 'Wi-Fi MAC'), t.text(f.mac, 13, font_family=t.MONO)))
            name = t.field(value=self.app.settings.board_names.get(f.mac, ""), hint=tr('boards.living_room_spare_4247ed', 'Living room, spare...'),
                           width=220, on_submit=lambda e: self._rename(e.control, f.mac))
            rows.append(info(tr('boards.name_dcd1d5', 'Name'), ft.Row([name, t.icon_button("check", lambda e: self._rename(name, f.mac),
                                                                 tr('boards.save_the_name_4a4b36', 'Save the name'))], spacing=4)))
            rows.append(ft.Row([t.secondary_button(tr('boards.blink_the_led_8c40f1', 'Blink the LED'), self._blink, "lightbulb",
                                                   disabled=self.app.busy)]))
        rows.append(ft.Row([self.report_button()]))
        return t.card(tr('boards.about_this_board_8bfcb1', 'About this board'), ft.Column(rows, spacing=10))

    def report_button(self) -> ft.Control:
        reporting = getattr(self, "reporting", False)
        return t.secondary_button(
            tr('boards.copying_ad61bf', 'Copying...') if reporting
            else tr('boards.copy_board_details_e0d595', 'Copy board details'),
            self._report, "copy", disabled=reporting or bool(getattr(self, "installing", "")))

    def _report(self, e) -> None:
        from gui import board_report
        device = self.selected if self.selected and self.selected != "controller" else ""
        running = bool(self.app.process and self.app.process.running)
        identity, activity = self.app.identities.get(device), self.log.text()
        self.reporting = True
        self.log.add(f'[app] Gathering board details{" for " + device + "; the board may restart" if device and not running else ""}.')
        self.render()
        self.control.update()

        def work():
            path = ""
            try:
                text = board_report.report(device, probe=bool(device) and not running,
                                           identity=identity, activity=activity)
                try:
                    LOGS.mkdir(parents=True, exist_ok=True)
                    target = LOGS / time.strftime("board-report-%Y%m%d-%H%M%S.txt")
                    target.write_text(text, encoding="utf-8")
                    path = str(target)
                except OSError:
                    pass
                self.app.page.run_task(self.app.copy, text)
                self.log.add('[app] Board details copied: paste them into your message.'
                             + (f' A copy is in {path}.' if path else ''))
            except Exception as error:
                self.log.add(f'[app] Could not gather board details: {error}')
            finally:
                self.reporting = False
                self.app.identities.pop(device, None)
                self.app.ui(self.scan)

        threading.Thread(target=work, daemon=True).start()

    def _rename(self, field, mac: str) -> None:
        names = self.app.settings.board_names
        if field.value.strip():
            names[mac] = field.value.strip()
        else:
            names.pop(mac, None)
        self.app.settings.save()
        self.render()
        self.control.update()

    def _use(self, e) -> None:
        self.app.settings.radio_port = self.selected
        self.app.settings.save()
        self.log.add(f'[app] Trades now use {self.selected}.')
        self.render()
        self.control.update()

    def _identify(self, e, blink: bool = False) -> None:
        if self.app.busy:
            return
        self.app.identities.pop(self.selected, None)
        self.log.add(f'[app] Checking {self.selected}; the board may restart.')
        self.app.check_board(self.selected, blink=blink, log=self.log.add)
        self.render()
        self.control.update()

    def _blink(self, e) -> None:
        self._identify(e, blink=True)

    # Installing

    def available(self, fw: board.Firmware) -> bool:
        return any(os.path.isfile(board.image_for(fw.kind, chip)) for chip in fw.chips)

    def confirm(self, fw: board.Firmware, image: str = "") -> None:
        f = self.facts(self.selected)
        lines = [fw.summary]
        if f.firmware and f.firmware.kind != fw.kind and f.state == "ready":
            lines.append(tr('boards.it_replaces_the_firmware_the_board_stops_working_as_unt_3007cd', 'It replaces the {value0} firmware: the board stops working as {value1} until you install {value2} again.', value0=f.firmware.name, value1=f.firmware.role, value2=f.firmware.name))
        lines.append(tr('boards.keep_the_board_plugged_into_this_computer_it_takes_abou_32b6e2', 'Keep the board plugged into this computer. It takes about a minute.'))
        if image:
            lines.append(tr('boards.from_the_file_fc5a8d', 'From the file {value0}.', value0=os.path.basename(image)))

        def go(e):
            self.app.page.pop_dialog()
            self.install(fw.kind, image)

        self.app.page.show_dialog(t.dialog(
            title=t.text(tr('boards.install_firmware_acb11c', 'Install {value0} firmware?', value0=fw.name), 17, weight=ft.FontWeight.W_600),
            content=ft.Column([t.text(line, 13, t.MUTED) for line in lines], tight=True, spacing=8, width=420),
            actions=[t.secondary_button(tr('boards.cancel_19766e', 'Cancel'), lambda e: self.app.page.pop_dialog()),
                     t.button(tr('boards.install_569ca4', 'Install'), go, "download")]))

    def install(self, kind: str, image: str = "") -> None:
        if self.app.busy or self.installing:
            return
        self.installing = kind
        self.progress.value = None
        self.progress_text.value, self.progress_text.color = tr('boards.starting_82b936', 'Starting...'), t.MUTED
        self.log.clear()
        self._flash(kind, image)   # a serial port: esptool resets the chip into its loader
        self.render()
        self.control.update()

    def _flash(self, kind: str, image: str = "") -> None:
        device = self.selected
        serial = next((p.serial_number for p in getattr(self, "ports", ()) if p.device == device), "")
        self.flash_kind, self.flash_device = kind, device
        args = ["--module", "gui.board", "--port", device, "--kind", kind]
        if image:
            args += ["--firmware", image]
        self.log.add(f'[app] Installing {board.FIRMWARE_BY_KIND[kind].name} firmware on {device}.')
        self.progress_text.value = tr('boards.connecting_5f04ae', 'Connecting...')
        env = dict(os.environ, NO_COLOR="1", PYTHONUNBUFFERED="1", POKELDN_MANAGED_RUN="1")
        env.pop("POKELDN_RADIO", None)
        self.app.process_label = "flash"
        self.app.process = runner.Process(args, str(SESSION), env, self._flash_line,
                                          lambda code: self._flashed(code, device, kind, serial),
                                          popups=self.app.popups, label=tr('boards.board_installer_517967', 'Board installer'))

    def _flash_line(self, line: str) -> None:
        self.log.add(line)
        if chip := CHIP.search(line):
            self.app.chips[self.flash_device] = chip[1]
        found = PERCENT.findall(line)
        if found and "Writing" in line:
            value = min(float(found[-1]), 100.0) / 100

            def show():
                self.progress.value = value
                self.progress_text.value = tr('boards.writing_4cc3d7', 'Writing {value0:.0%}', value0=value)
                self.progress.update()
                self.progress_text.update()
            self.app.ui(show)

    def _flashed(self, code: int, device: str, kind: str, serial: str) -> None:
        def done():
            self.app.identities.pop(device, None)
            if code:
                self._failed(tr('boards.the_install_did_not_finish_5f28a2', 'The install did not finish.'))
                return
            self.progress.value = 1
            self.progress_text.color = t.GREEN
            self.progress_text.value = tr('boards.installed_checking_the_board_72e948', 'Installed. Checking the board...')
            self.render()
            self.control.update()
            # A native-USB board comes back under a new port name.
            threading.Timer(3.0, lambda: self.app.ui(
                lambda: self._after_install(device, kind, serial))).start()
        self.app.ui(done)

    def _unconfirmed(self) -> None:
        self.progress_text.color = t.AMBER
        self.progress_text.value = tr('boards.flash_unconfirmed', 'Installed, but the board did not answer.')

    def _after_install(self, device: str, kind: str, serial: str, waited: int = 0) -> None:
        """Linux and macOS may give a native-USB board a new node after its reset; its USB serial
        number (the MAC) follows it. A first HELLO before the firmware has booted gets no reply."""
        present = board.ports()
        same = next((p.device for p in present if serial and p.serial_number == serial), "")
        if not same and any(p.device == device for p in present):
            same = device
        if (not same or self.app.busy) and waited < 10:
            threading.Timer(1.0, lambda: self.app.ui(
                lambda: self._after_install(device, kind, serial, waited + 1))).start()
            return
        self.installing = ""
        self.flash_device = same
        self.selected = same
        if same and not self.app.busy:
            self.app.identities.pop(same, None)
            if kind != "pad":
                self.confirming = (same, kind)
            self.log.add(f'[app] Checking {same}; the board may restart.')
            self.app.check_board(same, log=self.log.add, attempts=4)
        elif kind != "pad":
            self._unconfirmed()
        self.scan()

    def _failed(self, why: str) -> None:
        def show():
            self.installing = ""
            self.log.add(f'[app] {why}')
            self.progress.value = 0
            self.progress_text.color = t.RED
            self.progress_text.value = (
                tr('boards.unplug_the_board_hold_its_boot_button_while_plugging_it_afc88d', '{value0} Unplug the board, hold its BOOT button while plugging it back in, let go, then choose Install again on the board that appears. On a board with two USB ports, use the one marked USB.', value0=why))
            self.render()
            self.control.update()
        self.app.ui(show)

    def _dropped(self, paths: list[str]) -> None:
        """A firmware image dropped on the Firmware card installs it, after the same confirmation."""
        path = next((p for p in paths if drop.suffix(p) == "bin"), "")
        if path and not self.app.busy:
            self._confirm_file(path)

    async def _choose_file(self, e) -> None:
        files = await self.app.picker.pick_files(allowed_extensions=["bin"],
                                                 file_type=ft.FilePickerFileType.CUSTOM)
        if files and files[0].path:
            self._confirm_file(files[0].path)

    def _confirm_file(self, path: str) -> None:
        project, version = board.image_info(path)
        kind = board.PROJECTS.get(project)
        if kind is None:
            self.log.add(f'[app] {os.path.basename(path)} is not a pokeforge firmware image.')
            return
        self.confirm(board.FIRMWARE_BY_KIND[kind], path)

    def help_card(self) -> ft.Control:
        def link(label, url):
            return t.secondary_button(label, lambda e: self.app.page.run_task(self.app.open_url, url),
                                      "external-link")

        lines = [t.text(tr('boards.try_another_cable_or_usb_port_many_cables_only_charge_d90a3a', 'Try another cable or USB port. Many cables only charge.'), 13)]
        if android.active():   # Bridge.java drives native USB and the CP210x and CH340 bridges
            lines += [t.text(tr('boards.android_boards', "A phone drives an ESP32-S3, C3 or C6 through its native USB port, the one marked USB. A classic ESP32 with a CP210x or CH340 USB chip also works."), 13, t.MUTED),
                      t.text(tr('boards.android_adapter', "A phone with a USB-C socket needs a USB-C cable or an OTG adapter; a USB-A board cable alone does not fit."), 13, t.MUTED)]
            return t.card(tr('boards.board_not_listed_or_not_answering_1a424c', 'Board not listed, or not answering?'), ft.Column(lines, spacing=8))
        if sys.platform == "win32":
            lines += [
                t.text(tr('boards.windows_needs_the_driver_for_the_board_s_usb_chip_print_d650ec', "Windows needs the driver for the board's USB chip, printed on the chip next to the USB socket (CP2102 or CH340):"), 13),
                ft.Row([link(tr('boards.cp210x_driver_59da78', 'CP210x driver'), board.DRIVERS["Silicon Labs CP210x"]),
                        link(tr('boards.ch340_driver_bcd43f', 'CH340 driver'), board.DRIVERS["WCH CH340"])], spacing=6, wrap=True),
                t.text(tr('boards.cp210x_b37fe7', 'CP210x: {value0}', value0=board.DRIVER_STEPS['Silicon Labs CP210x']), 13, t.MUTED),
                t.text(tr('boards.ch340_7c8bd8', 'CH340: {value0}', value0=board.DRIVER_STEPS['WCH CH340']), 13, t.MUTED)]
        elif sys.platform.startswith("linux"):
            lines += [
                t.text(tr('boards.allow_serial_ports_then_log_out_and_back_in_f868b9', 'Allow serial ports, then log out and back in:'), 13),
                CodeBlock(self.app, tr('boards.sudo_usermod_ag_dialout_user_227ed4', 'sudo usermod -aG dialout $USER')).control,
                t.text(tr('boards.arch_and_its_derivatives_name_the_group_uucp_instead_of_7a2225', 'Arch and its derivatives name the group uucp instead of dialout.'), 13, t.MUTED)]
        lines += [
            t.text(tr('boards.use_a_classic_esp32_esp32_d0wd_wroom_32e_or_an_esp32_s3_4aea9d', 'Use a classic ESP32 (ESP32-D0WD, WROOM-32E), or an ESP32-S3, C3 or C6 through its native USB port, the one marked USB. S2 boards are not supported.'), 13, t.MUTED),
            t.text(tr('boards.an_install_stuck_on_connecting_hold_the_board_s_boot_bu_891091', "An install stuck on Connecting: hold the board's BOOT button until writing starts."), 13,
                   t.MUTED)]
        return t.card(tr('boards.board_not_listed_or_not_answering_1a424c', 'Board not listed, or not answering?'), ft.Column(lines, spacing=8))
