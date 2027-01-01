import asyncio
import copy
import os
import shutil
import tempfile
import threading
from pathlib import Path

import flet as ft

from gui import theme as t
from gui.app import keys_problem
from gui.localization import SERVICE as DISPLAY_SERVICE
from pokeldn import __version__, pokemon, plugins
from pokeldn.app.sprites import CACHE
from pokeldn.app.settings import GEN3, VERSION_GAME, switch_ids_valid
from pokeldn.app import backup, settings as settings_module, storage
from gui.views.widgets import PathField, open_folder
from pokeldn.app.i18n import t as tr

LANGUAGES = (("2", tr("settings.language_english", "English")),
             ("3", tr("settings.language_french", "French")),
             ("5", tr("settings.language_german", "German")),
             ("4", tr("settings.language_italian", "Italian")),
             ("7", tr("settings.language_spanish", "Spanish")),
             ("1", tr("settings.language_japanese", "Japanese")),
             ("8", tr("settings.language_korean", "Korean")),
             ("9", tr("settings.language_simplified_chinese", "Simplified Chinese")),
             ("10", tr("settings.language_traditional_chinese", "Traditional Chinese")),
             ("11", tr("settings.language_latin_american_spanish", "Latin American Spanish")))

# The trainer names are shown as saves, so a game sold as two versions lists each version.
TRAINER_GAMES = (
    ("firered", tr("settings.game_firered", "FireRed")),
    ("leafgreen", tr("settings.game_leafgreen", "LeafGreen")),
    ("pikachu", tr("settings.game_pikachu", "Let's Go Pikachu")),
    ("eevee", tr("settings.game_eevee", "Let's Go Eevee")),
    ("sword", tr("settings.game_sword", "Sword")),
    ("shield", tr("settings.game_shield", "Shield")),
    ("bd", tr("settings.game_brilliant_diamond", "Brilliant Diamond")),
    ("sp", tr("settings.game_shining_pearl", "Shining Pearl")),
    ("pla", tr("settings.game_legends_arceus", "Legends Arceus")),
    ("scarlet", tr("settings.game_scarlet", "Scarlet")),
    ("violet", tr("settings.game_violet", "Violet")),
    ("za", tr("settings.game_legends_z_a", "Legends Z-A")),
)


class SettingsView:
    def __init__(self, app):
        self.app = app
        self.keys_state = ft.Container()
        self.sprite_state = t.text("", 12, t.MUTED)
        self.storage_state = t.text(tr('settings.checking_local_files_77c76c', 'Checking local files...'), 12, t.MUTED)
        self.storage_result = t.text("", 12, t.MUTED, visible=False)
        self.storage_inventory = storage.Inventory()
        self.storage_work = False
        self.clear_button = t.button(tr('settings.clear_local_files_2f0392', 'Clear local files'), self._clear_local, "folder", filled=False,
                                     disabled=True)
        self.backup_state = t.text("", 12, t.MUTED, visible=False)
        self.backup_work = False
        self.trainer_game = app.settings.last_edited(dict(TRAINER_GAMES)) or "firered"
        self.update_state = t.text("", 12, t.MUTED)
        self.update_check = t.button(tr('settings.check_now_2937cf', 'Check now'), self._check_update,
                                     "refresh", filled=False)
        self.update_install = t.button(tr('main.update_now_63bf04', 'Update now'),
                                       lambda e: self.app.navigate("update"), "download")
        self.update_install.visible = False
        self.shown = False
        self.show_advanced = False
        self.column = ft.Column(spacing=t.GAP, width=None if t.compact else 760, expand=t.compact)
        self.scroll = ft.ListView([ft.Row([self.column], alignment=ft.MainAxisAlignment.CENTER)],
                                  padding=ft.Padding(4, 8, 4, 24), expand=True)
        self.control = t.fade(self.scroll)
        app.update_listeners.append(self._update_shown)
        self._update_text()
        self.render()

    def enter(self, **_) -> None:
        self.shown = True
        self._storage_refresh()

    def leave(self) -> None:
        self.shown = False

    def save(self, name: str, value) -> None:
        setattr(self.app.settings, name, value)
        self.app.settings.save()

    def render(self) -> None:
        s = self.app.settings
        home = lambda: os.path.expanduser("~")   # noqa: E731
        keys = PathField(self.app.picker, home, s.keys, "file", ("keys",), self._keys)
        received = PathField(self.app.picker, home, s.received, "dir", on_change=lambda v: self.save("received", v))
        self._keys(s.keys, update=False)
        speed = t.dropdown([("921600", tr('settings.921600_default_1702d5', '921600 (default)')), ("1500000", tr('settings.1500000_faster_needs_a_good_cable_f5b9b7', '1500000 (faster, needs a good cable)'))],
                           str(s.baud), on_select=lambda e: self.save("baud", int(e.control.value)))

        trainer = self._trainer()

        def switch(name, label, help_):
            return t.card(label, None, help_,
                          trailing=t.switch(getattr(s, name), lambda e: self.save(name, e.control.value)))

        def section(label):
            return ft.Container(t.text(label, 12, t.MUTED, weight=ft.FontWeight.W_600),
                                padding=ft.Padding(4, 8, 0, 0))

        advanced = [
            t.card(tr('settings.serial_speed_1ed128', 'Serial speed'), speed, tr('settings.how_fast_the_computer_talks_to_the_board_keep_the_defau_4942ca', 'How fast the computer talks to the board. Keep the default unless a guide says otherwise.')),
            switch("board_trace", tr('settings.record_the_board_s_serial_traffic_e599a1', "Record the board's serial traffic"),
                   tr('settings.adds_the_board_s_counters_and_every_serial_message_to_t_615de0', "Adds the board's counters and every serial message to a trace file. Only for radio problems someone asked you to report.")),
            t.card(tr('settings.home_tracker_2e98ab', 'HOME tracker'), t.dropdown([("empty", tr('settings.leave_it_empty_default_3eca45', 'Leave it empty (default)')), ("made", tr('settings.make_one_495c86', 'Make one'))],
                                              s.home_tracker, on_select=lambda e: self._home_tracker(e.control.value)),
                   tr('settings.what_the_bank_the_pokemon_builder_and_mystery_gift_simu_2ba22b', 'What the bank, the Pokemon builder and Mystery Gift - Simulated put in the HOME tracker of a Pokemon moved to another game or received from a Mystery Gift. PKHeX flags an empty one; HOME refuses a made one.')),
            t.card(tr('settings.allow_illegal', 'Allow non-legal Pokemon'), None,
                   tr('settings.allow_illegal_detail', "Build, import, keep and trade Pokemon PKHeX finds illegal: any level, moves, ability, ball or shininess. When no legal Pokemon has what you asked for, the builder makes it anyway and marks it Not legal. A broken Pokemon can crash the other game when it is drawn, so back your save up."),
                   trailing=t.switch(s.allow_illegal, lambda e: self._allow_illegal(e.control.value))),
            t.card(tr('settings.bank_illegal', 'Import non-legal Pokemon into the bank'), None,
                   tr('settings.bank_illegal_detail', "Keep a Pokemon PKHeX finds illegal when you import a file or a save into your bank, marked Not legal. Moving it to a game or trading it still needs Allow non-legal Pokemon."),
                   trailing=t.switch(s.bank_illegal, lambda e: self._bank_illegal(e.control.value))),
            t.card(tr('settings.pokemon_sprites_bba928', 'Pokemon sprites'), ft.Row([t.button(tr('settings.clear_the_cache_883bc1', 'Clear the cache'), self._clear_sprites, "refresh",
                                                        filled=False), self.sprite_state], spacing=10),
                   tr('settings.pixel_art_sprites_come_from_pokeapi_and_are_kept_on_thi_a49320', 'Pixel-art sprites come from PokeAPI and are kept on this computer after the first download. The app works without them.'),
                   trailing=t.switch(s.sprites, lambda e: self.save("sprites", e.control.value))),
        ]
        recovery = ([t.card(
            tr('settings.settings_recovered', 'Settings were repaired'),
            t.text(
                tr('settings.settings_recovered_detail',
                   'The unreadable fields were reset and the original settings file was kept at {value0}.',
                   value0=settings_module.damaged["path"]),
                12, t.MUTED, selectable=True),
            tr('settings.settings_recovered_help',
               'Everything that could still be read was kept.'))]
            if settings_module.damaged else [])
        self.column.controls = [
            ft.Container(ft.Row([t.pixel_icon("gear", size=24, color=t.RED),
                                 t.text(tr('settings.settings_74a883', 'Settings'), 22, weight=ft.FontWeight.W_600)], spacing=10),
                         padding=ft.Padding(4, 12, 0, 0)),
            *recovery,
            section(tr('settings.your_setup_d0e2ca', 'Your setup')),
            t.card(tr('settings.app_language_b8352b', 'App language'), t.dropdown(
                [("", tr('settings.english_ba118b', 'English')), *((p.id, p.name) for p in plugins.discover() if p.locale and not p.error)],
                s.app_language, on_select=lambda e: self._language(e.control.value)),
                tr('settings.community_language_packs_restart_pokeldn_to_apply_this__f11c09', 'Community language packs. Restart pokeforge to apply this choice.')),
            t.card(tr('settings.switch_keys_f1b42d', 'Switch keys'), ft.Column([keys.control, self.keys_state], spacing=8),
                   tr('settings.prod_keys_dumped_from_your_own_console_needed_to_talk_t_26673c', 'prod.keys dumped from your own console. Needed to talk to the games; it never leaves this computer.')),
            t.card(tr('settings.your_trainer_d70afb', 'Your trainer'), trainer,
                   tr('settings.the_original_trainer_of_every_pokemon_the_app_builds_fo_3e4326', 'The original trainer of every Pokemon the app builds for you. Put your own name, gender and IDs to make them yours, so a traded Pokemon keeps its friendship: FireRed and LeafGreen show a five-digit ID, the Switch games a six-digit one. FireRed and LeafGreen use English when the chosen language did not exist there. The IDs were drawn at random on first launch. Turn on a different trainer for each game to use separate details for each save.')),
            switch("receiver_owns", tr('settings.receiver_owns', "Give traded Pokemon to the receiver's trainer"),
                   tr('settings.receiver_owns_detail', "Use the receiving console's trainer and IDs for Pokemon the app builds. Pokemon files and banked Pokemon keep their own trainer.")),
            switch("retry_trades", tr('settings.retry_trades', 'Retry failed trades'),
                   tr('settings.retry_trades_detail', 'After a failed trade, try again with the Pokemon that have not traded yet.')),
            t.card(tr('settings.received_pokemon_1d657d', 'Received Pokemon'), ft.Row([ft.Container(received.control, expand=True),
                                               t.icon_button("external-link",
                                                             lambda e: open_folder(os.path.expanduser(s.received)),
                                                             tr('settings.open_it_acfe1b', 'Open it'))]),
                   tr('settings.where_the_pokemon_a_console_sends_you_are_saved_29cb57', 'Where the Pokemon a console sends you are saved.')),
            section(tr('settings.storage_a69c4d', 'Storage')),
            t.card(tr('settings.local_files_3eb956', 'Local files'), ft.Column([
                self.storage_state,
                ft.Row([self.clear_button], spacing=10),
                self.storage_result,
            ], spacing=8),
                   tr('settings.free_space_used_by_session_records_logs_temporary_offer_f7ffba', 'Free space used by session working files, logs, temporary offers and unused built Pokemon. Your received Pokemon, selected offers, keys, firmware and settings are kept.')),
            t.card(tr('settings.backup', 'Backup and restore'), ft.Column([
                ft.Row([
                    t.button(tr('settings.backup_make', 'Back up...'), self._backup, "download",
                             filled=False, disabled=self.backup_work),
                    t.button(tr('settings.backup_restore', 'Restore...'), self._pick_restore,
                             "upload", filled=False, disabled=self.backup_work),
                ], spacing=10, wrap=True),
                self.backup_state,
            ], spacing=8),
                   tr('settings.backup_detail',
                      'One file with your settings, Bank, received and built Pokemon, and gifts. Game saves and console keys are never in it.')),
            section(tr('settings.app_section', 'The app')),
            t.card(tr('settings.updates_22e2ba', 'Updates'),
                   ft.Row([self.update_check, self.update_install, self.update_state], spacing=10, wrap=True),
                   tr('settings.asks_github_for_a_newer_pokeldn_when_the_app_starts_and_b07880',
                      'Asks Gitee for a newer pokeforge when the app starts. Nothing about you, your games or your keys is sent.'),
                   trailing=t.switch(s.check_updates, lambda e: self.save("check_updates", e.control.value))),
            ft.Row([t.link_button(tr('settings.hide_advanced_settings_82557c', 'Hide advanced settings') if self.show_advanced else tr('settings.show_advanced_settings_c0d5bf', 'Show advanced settings'),
                                  self._toggle_advanced)]),
            *(advanced if self.show_advanced else []),
        ]

    def _trainer(self) -> ft.Control:
        """The shared trainer or the selected game's own trainer."""
        s = self.app.settings
        game = self.trainer_game if s.per_game_trainer else None
        shown = s.own(game) if game else {
            "ot": s.ot, "gender": s.gender, "language": s.language,
            "tid": s.tid, "sid": s.sid,
        }

        def store(key, value) -> None:
            if game:
                s.set_own(game, key, value)
            else:
                self.save(key, value)

        def column(label: str, control: ft.Control) -> ft.Column:
            return ft.Column([t.text(label, 11, t.MUTED), control], spacing=4, expand=True,
                             alignment=ft.MainAxisAlignment.SPACE_BETWEEN)

        def number(key: str, label: str, valid, size: int, value) -> ft.Control:
            def changed(e) -> None:
                text = e.control.value or ""
                good = text.isdigit() and valid(int(text))
                if good:
                    store(key, int(text))
                t.mark_invalid(e.control, not good)
                getattr(e.control, "update", lambda: None)()
            return column(label, t.field(value=str(value), mono=True, digits=True, limit=size,
                                         on_change=changed))

        def ids(row: str, tid_key: str, sid_key: str, label: str, tid, sid) -> ft.Row:
            if row == "gba":
                gba = lambda value: 0 <= value <= 65535   # noqa: E731
                number_controls = [
                    number(tid_key, label, gba, 5, tid),
                    number(sid_key, tr('settings.secret_id_795924', 'Secret ID'), gba, 5, sid),
                ]
            else:
                current = (lambda: s.own(game)) if game else \
                    (lambda: {"tid": s.switch_tid, "sid": s.switch_sid})
                number_controls = [
                    number(tid_key, label, lambda value: switch_ids_valid(value, current()["sid"]), 6, tid),
                    number(sid_key, tr('settings.secret_id_795924', 'Secret ID'),
                           lambda value: switch_ids_valid(current()["tid"], value), 4, sid),
                ]
            return ft.Row(number_controls, spacing=10, intrinsic_height=True,
                          vertical_alignment=ft.CrossAxisAlignment.END)

        rows: list[ft.Control] = [
            ft.Row([
                t.text(tr('settings.trainer_per_game', 'A different trainer for each game'), 13,
                       t.TEXT, expand=True),
                t.switch(s.per_game_trainer, self._per_game),
            ], vertical_alignment=ft.CrossAxisAlignment.CENTER),
        ]
        if game:
            rows.append(column(tr('settings.trainer_game', 'Game'),
                               t.dropdown(list(TRAINER_GAMES), game, on_select=self._trainer_game)))
        name_control = column(tr('settings.name_dcd1d5', 'Name'),
                              t.field(value=shown["ot"], limit=12,
                                      on_change=lambda e: store("ot", e.control.value[:12])))
        gender_control = column(tr('settings.gender_a04630', 'Gender'),
                                t.dropdown([("0", tr('settings.male_03f8c1', 'Male')),
                                            ("1", tr('settings.female_e8cca8', 'Female'))],
                                           str(shown["gender"]),
                                           on_select=lambda e: store("gender", int(e.control.value))))
        language_control = column(tr('settings.language_a4fe65', 'Language'),
                                  t.dropdown(list(LANGUAGES), str(shown["language"]),
                                             on_select=lambda e: store("language", int(e.control.value))))
        if t.compact:
            rows.append(ft.Row([name_control, gender_control], spacing=10,
                               intrinsic_height=True, vertical_alignment=ft.CrossAxisAlignment.STRETCH))
            rows.append(ft.Row([language_control], spacing=10, intrinsic_height=True,
                               vertical_alignment=ft.CrossAxisAlignment.STRETCH))
        else:
            rows.append(ft.Row([name_control, gender_control, language_control], spacing=10,
                               intrinsic_height=True, vertical_alignment=ft.CrossAxisAlignment.STRETCH))
        if game:
            row = "gba" if VERSION_GAME.get(game, game) in GEN3 else "switch"
            rows.append(ids(row, "tid", "sid", tr('settings.id_c5d6a4', 'ID'),
                            shown["tid"], shown["sid"]))
        else:
            rows.append(ids("gba", "tid", "sid",
                            tr('settings.id_firered_and_leafgreen_d6b2c2', 'ID, FireRed and LeafGreen'),
                            shown["tid"], shown["sid"]))
            rows.append(ids("switch", "switch_tid", "switch_sid",
                            tr('settings.id_switch_games_296c3a', 'ID, Switch games'),
                            s.switch_tid, s.switch_sid))
        return ft.Column(rows, spacing=10)

    def _per_game(self, e) -> None:
        self.save("per_game_trainer", bool(e.control.value))
        self.render()
        self.column.update()

    def _trainer_game(self, e) -> None:
        self.trainer_game = e.control.value
        if self.trainer_game in VERSION_GAME:
            self.app.settings.played[VERSION_GAME[self.trainer_game]] = self.trainer_game
            self.app.settings.save()
        self.render()
        self.column.update()

    def _check_update(self, e) -> None:
        self.app.check_update()
        self._update_text()
        if self.shown:
            self.control.update()

    def _update_text(self) -> None:
        release, state = self.app.update, self.app.update_state
        self.update_state.value = {
            "checking": tr('settings.checking_2e5f79', 'Checking...'),
            "current": tr('settings.latest_version', 'You have the latest version ({value0}).',
                          value0=__version__),
            "offline": tr('settings.github_did_not_answer_check_your_connection_c1e29b',
                          'Gitee did not answer. Check your connection.'),
            "available": tr('settings.version_available', 'pokeforge {value0} is available.',
                            value0=release.version) if release else "",
        }.get(state, "")
        self.update_state.color = t.GREEN if state == "available" else t.MUTED
        self.update_install.visible = state == "available" and release is not None

    def _update_shown(self) -> None:
        self._update_text()
        if self.shown:
            self.control.update()

    def _language(self, plugin_id: str) -> None:
        if plugin_id and plugin_id not in self.app.settings.plugins:
            self.save("plugins", [*self.app.settings.plugins, plugin_id])
        self.save("app_language", plugin_id)

    def _home_tracker(self, value: str) -> None:
        self.save("home_tracker", value)
        pokemon.SERVICE.home_tracker = value

    def _allow_illegal(self, value: bool) -> None:
        self.save("allow_illegal", value)
        pokemon.SERVICE.allow_illegal = value
        DISPLAY_SERVICE.set_allow_illegal(value)

    def _bank_illegal(self, value: bool) -> None:
        self.save("bank_illegal", value)
        pokemon.SERVICE.bank_illegal = value

    def _toggle_advanced(self, e) -> None:
        self.show_advanced = not self.show_advanced
        self.render()
        self.control.update()

    def _clear_sprites(self, e) -> None:
        self.sprite_state.value = tr('settings.files_removed_78e092', '{value0} files removed', value0=CACHE.clear())
        self.sprite_state.update()

    def _storage_refresh(self, inventory=None) -> None:
        if self.storage_work:
            return
        self.storage_work = True
        self.clear_button.disabled = True
        self.storage_state.value = tr('settings.clearing_local_files_a2d4fd', 'Clearing local files...') if inventory is not None else tr('settings.checking_local_files_77c76c', 'Checking local files...')
        if self.shown:
            self.app.ui(self.control.update)
        settings = copy.deepcopy(self.app.settings)

        def work():
            try:
                result = storage.clear(inventory, settings) if inventory is not None else None
                found = storage.scan(settings)
                self.app.ui(lambda: self._storage_done(found, result))
            except OSError as error:
                self.app.ui(lambda message=str(error): self._storage_done(storage.Inventory(errors=1),
                                                                          error=message))
            finally:
                if inventory is not None:
                    self.app.storage_busy = False

        threading.Thread(target=work, daemon=True).start()

    def _storage_done(self, inventory, result=None, error="") -> None:
        self.storage_work = False
        self.storage_inventory = inventory
        count = len(inventory.files)
        self.clear_button.disabled = not count
        self.storage_state.value = (tr('settings.can_be_freed_files_57c49a', '{value0} can be freed · {value1} files', value0=storage.size_text(inventory.size), value1=count)
                                    if count else tr('settings.no_local_files_to_clear_9fe2b9', 'No local files to clear.'))
        if inventory.errors:
            self.storage_state.value += tr('settings.some_folders_could_not_be_read_a6ffe1', ' Some folders could not be read.')
        if result is not None:
            self.storage_result.value = tr('settings.freed_files_removed_abb414', 'Freed {value0} · {value1} files removed.', value0=storage.size_text(result.size), value1=result.files)
            if result.errors:
                self.storage_result.value += tr('settings.files_could_not_be_removed_try_again_0e7489', ' {value0} files could not be removed; try again.', value0=result.errors)
            if result.skipped:
                self.storage_result.value += tr('settings.files_in_use_or_changed_since_the_check_were_kept_b24a31', ' Files in use or changed since the check were kept.')
        if error:
            self.storage_result.value = tr('settings.could_not_clear_local_files_7e6283', 'Could not clear local files: {value0}', value0=error)
        self.storage_result.visible = bool(self.storage_result.value)
        if self.shown:
            self.control.update()

    def _backup_say(self, text: str, color=t.MUTED) -> None:
        self.backup_state.value, self.backup_state.color = text, color
        self.backup_state.visible = bool(text)
        if self.shown:
            self.control.update()

    def _backup_busy(self, busy: bool) -> None:
        self.backup_work = busy
        self.render()
        if self.shown:
            self.column.update()

    async def _backup(self, e) -> None:
        if self.backup_work:
            return
        self._backup_busy(True)
        self._backup_say(tr('settings.backup_making', 'Making the backup...'))
        name = backup.default_name()
        received = self.app.settings.received
        path = ""
        failed = None
        try:
            with tempfile.TemporaryDirectory(prefix="pokeforge-backup-") as temporary:
                made = Path(temporary) / name
                summary = await asyncio.to_thread(backup.create, made, received)
                path = await self.app.picker.save_file(
                    dialog_title=tr('settings.backup_make', 'Back up...'), file_name=name,
                    file_type=ft.FilePickerFileType.CUSTOM, allowed_extensions=["zip"],
                    src_bytes=made.read_bytes())
                if path:
                    path += "" if path.lower().endswith(".zip") else ".zip"
                    shutil.move(made, path)
        except OSError as error:
            failed = error
        if failed:
            self._backup_say(tr('settings.backup_failed', 'The backup failed: {value0}',
                                value0=failed), t.RED)
        elif path:
            self._backup_say(tr('settings.backup_made',
                                'Backed up {value0} files ({value1}) to {value2}.',
                                value0=summary.files, value1=storage.size_text(summary.size),
                                value2=path))
        else:
            self._backup_say("")
        self._backup_busy(False)

    async def _pick_restore(self, e) -> None:
        if self.backup_work:
            return
        files = await self.app.picker.pick_files(
            dialog_title=tr('settings.backup_restore', 'Restore...'),
            allowed_extensions=["zip"], file_type=ft.FilePickerFileType.CUSTOM)
        if not files or not files[0].path:
            return
        source = files[0].path
        try:
            summary = backup.inspect(source)
        except backup.BackupError as error:
            self._backup_say(str(error), t.RED)
            return

        def go(_):
            self.app.page.pop_dialog()
            self._restore(source)

        self.app.page.show_dialog(t.dialog(
            title=t.text(tr('settings.backup_restore_title', 'Restore this backup?'), 17,
                         weight=ft.FontWeight.W_600),
            content=ft.Column([
                t.text(line, 13, t.MUTED, selectable=True) for line in (
                    tr('settings.backup_restore_what', '{value0} files ({value1}) from {value2}.',
                       value0=summary.files, value1=storage.size_text(summary.size),
                       value2=os.path.basename(source)),
                    tr('settings.backup_restore_overwrite',
                       'Files with the same name are replaced; your other files stay. Your settings are replaced the next time Pokeforge starts.'),
                    tr('settings.backup_restore_safety',
                       'Your files as they are now are backed up first.'),
                )
            ], tight=True, spacing=8, width=420),
            actions=[
                t.secondary_button(tr('settings.cancel', 'Cancel'),
                                   lambda _: self.app.page.pop_dialog()),
                t.button(tr('settings.backup_restore_go', 'Restore'), go, "upload"),
            ]))

    def _restore(self, source: str) -> None:
        self._backup_busy(True)
        self._backup_say(tr('settings.backup_restoring', 'Restoring...'))
        received = self.app.settings.received

        def work():
            try:
                summary = backup.restore(source, received, safety=backup.safety_path())
                text, color = (tr('settings.backup_restored',
                                  'Restored {value0} files. Restart Pokeforge to use the restored settings.',
                                  value0=summary.files), t.GREEN)
            except (backup.BackupError, OSError) as error:
                text, color = (tr('settings.backup_restore_failed',
                                  'The restore stopped: {value0}', value0=error), t.RED)

            def done():
                self._backup_say(text, color)
                self._backup_busy(False)
            self.app.ui(done)

        threading.Thread(target=work, daemon=True).start()

    def _clear_local(self, e) -> None:
        if self.storage_work:
            return
        if self.app.busy:
            self.storage_result.value = tr('settings.finish_the_current_run_or_board_check_before_clearing_l_0e8d2c', 'Finish the current run or board check before clearing local files.')
            self.storage_result.visible = True
            self.storage_result.update()
            return
        inventory = self.storage_inventory
        if not inventory.files:
            self._storage_refresh()
            return

        def close(e):
            self.app.page.pop_dialog()

        def clear(e):
            close(e)
            if self.app.busy or self.storage_work:
                self.storage_result.value = tr('settings.finish_the_current_run_or_board_check_before_clearing_l_0e8d2c', 'Finish the current run or board check before clearing local files.')
                self.storage_result.visible = True
                self.storage_result.update()
                return
            self.app.storage_busy = True
            self._storage_refresh(inventory)

        self.app.page.show_dialog(t.dialog(
            title=t.text(tr('settings.clear_local_files_5d39aa', 'Clear local files?'), 17, weight=ft.FontWeight.W_600),
            content=ft.Container(t.text(
                tr('settings.remove_files_and_free_about_this_deletes_saved_session__3f93fe', 'Remove {value0} files and free about {value1}. This deletes session working files, logs, temporary offers and unused built Pokemon. Your received Pokemon, selected offers, keys, firmware and settings are kept.', value0=len(inventory.files), value1=storage.size_text(inventory.size)), 13, t.MUTED), width=460),
            actions=[t.secondary_button(tr('settings.cancel_19766e', 'Cancel'), close), t.button(tr('settings.clear_files_a16c81', 'Clear files'), clear)],
        ))

    def _keys(self, value: str, update: bool = True) -> None:
        self.save("keys", value)
        problem = keys_problem(value)
        ok = not problem
        self.keys_state.content = ft.Row([
            t.pixel_icon("checkbox-on" if ok else "warning-diamond",
                    color=t.GREEN if ok else t.RED),
            t.text(tr('settings.found_b0ee31', 'Found') if ok else problem, 12,
                   t.GREEN if ok else t.RED)], spacing=6)
        if update:
            self.keys_state.update()
