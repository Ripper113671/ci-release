from __future__ import annotations

import flet as ft

from gui import theme as t
from pokeldn.app.i18n import t as tr
from pokeldn.app.settings import GEN3, VERSION_GAME, switch_ids_valid

GENDERS = (("0", tr('settings.male_03f8c1', 'Male')), ("1", tr('settings.female_e8cca8', 'Female')))
LANGUAGES = (
    ("2", tr('settings.language_english', 'English')),
    ("3", tr('settings.language_french', 'French')),
    ("5", tr('settings.language_german', 'German')),
    ("4", tr('settings.language_italian', 'Italian')),
    ("7", tr('settings.language_spanish', 'Spanish')),
    ("1", tr('settings.language_japanese', 'Japanese')),
    ("8", tr('settings.language_korean', 'Korean')),
    ("9", tr('settings.language_simplified_chinese', 'Simplified Chinese')),
    ("10", tr('settings.language_traditional_chinese', 'Traditional Chinese')),
    ("11", tr('settings.language_latin_american_spanish', 'Latin American Spanish')),
)


class TrainerHeader:
    """The game-level trainer summary, version switch, sync and inline editor.

    The Settings page keeps the shared trainer and the per-game toggle. Editing or syncing
    from here turns that toggle on and writes only the current game save's override.
    """

    def __init__(self, app, game: str, *, versions=(), version_labels=None,
                 on_version=None, on_changed=None):
        self.app = app
        self.game = game
        self.versions = tuple(versions)
        self.version_labels = version_labels or {}
        self.on_version = on_version
        self.on_changed = on_changed
        self.editing = False
        self.control = ft.Container()
        self.render()

    @property
    def settings(self):
        return self.app.settings

    @property
    def target(self) -> str:
        return self.settings.version(self.game) if self.versions else self.game

    @property
    def base(self) -> str:
        return VERSION_GAME.get(self.game, self.game)

    @property
    def shown(self) -> dict:
        return self.settings.own(self.game)

    def _version_label(self, key: str) -> str:
        return self.version_labels.get(key, key)

    def _target_label(self, key: str) -> str:
        return self.version_labels.get(key, key)

    def _id_label(self, shown: dict) -> str:
        if self.base in GEN3:
            return f"{int(shown['tid']):05d} · {int(shown['sid']):05d}"
        return f"{int(shown['tid']):06d} · {int(shown['sid'])}"

    def _status(self) -> str:
        if self.settings.per_game_trainer:
            return tr('games.trainer_independent', 'Separate trainer')
        return tr('games.trainer_default', 'Default trainer')

    def _version_switch(self) -> ft.Control | None:
        if not self.versions:
            return None
        active = self.settings.version(self.game)
        buttons = [
            ft.Container(
                t.text(self._version_label(key), 11,
                       t.TEXT if key == active else t.MUTED,
                       weight=ft.FontWeight.W_600),
                padding=ft.Padding(11, 5, 11, 5), border_radius=6,
                bgcolor=ft.Colors.with_opacity(0.18, t.BLUE) if key == active else None,
                on_click=lambda e, k=key: self._pick_version(k), ink=True)
            for key, _ in self.versions
        ]
        return ft.Container(ft.Row(buttons, spacing=2, tight=True),
                            padding=2, border_radius=8,
                            bgcolor=ft.Colors.with_opacity(0.045, "#FFFFFF"),
                            border=ft.Border.all(1, ft.Colors.with_opacity(0.1, "#FFFFFF")))

    def _pick_version(self, key: str) -> None:
        if self.on_version:
            self.on_version(key)

    def _store(self, key: str, value) -> None:
        if not self.settings.per_game_trainer:
            self.settings.per_game_trainer = True
        self.settings.set_own(self.target, key, value)
        self.settings.save()

    def _number(self, key: str, label: str, valid, size: int, value) -> ft.Column:
        def changed(e) -> None:
            text = e.control.value or ""
            good = text.isdigit() and valid(int(text))
            if good:
                self._store(key, int(text))
            t.mark_invalid(e.control, not good)
            getattr(e.control, "update", lambda: None)()

        return t.labeled_control(
            label,
            t.field(value=str(value), mono=True, digits=True, limit=size, on_change=changed),
            expand=True)

    def _editor(self) -> ft.Control:
        shown = self.shown
        if self.base in GEN3:
            tid = self._number("tid", tr('settings.id_c5d6a4', 'ID'),
                               lambda value: 0 <= value <= 65535, 5, shown["tid"])
            sid = self._number("sid", tr('settings.secret_id_795924', 'Secret ID'),
                               lambda value: 0 <= value <= 65535, 5, shown["sid"])
        else:
            tid = self._number("tid", tr('settings.id_c5d6a4', 'ID'),
                               lambda value: switch_ids_valid(value, self.shown["sid"]), 6, shown["tid"])
            sid = self._number("sid", tr('settings.secret_id_795924', 'Secret ID'),
                               lambda value: switch_ids_valid(self.shown["tid"], value), 4, shown["sid"])
        name = t.labeled_control(
            tr('settings.name_dcd1d5', 'Name'),
            t.field(value=shown["ot"], limit=12,
                    on_change=lambda e: self._store("ot", e.control.value[:12])),
            expand=True)
        gender = t.labeled_control(
            tr('settings.gender_a04630', 'Gender'),
            t.dropdown(list(GENDERS), str(shown["gender"]),
                       on_select=lambda e: self._store("gender", int(e.control.value))),
            expand=True)
        language = t.labeled_control(
            tr('settings.language_a4fe65', 'Language'),
            t.dropdown(list(LANGUAGES), str(shown["language"]),
                       on_select=lambda e: self._store("language", int(e.control.value))),
            expand=True)
        fields = [name, gender, language, tid, sid]
        if t.compact:
            body = ft.Column([ft.Row(fields[:2], spacing=10), ft.Row(fields[2:4], spacing=10),
                              ft.Row([fields[4]], spacing=10)], spacing=10, tight=True)
        else:
            body = ft.Column([
                ft.Row(fields[:3], spacing=10, vertical_alignment=ft.CrossAxisAlignment.START),
                ft.Row(fields[3:], spacing=10, vertical_alignment=ft.CrossAxisAlignment.START),
            ], spacing=10, tight=True)
        return ft.Container(body, padding=ft.Padding(12, 12, 12, 10), border_radius=9,
                            bgcolor=ft.Colors.with_opacity(0.2, "#000000"),
                            border=ft.Border.all(1, ft.Colors.with_opacity(0.12, "#FFFFFF")))

    def _sync_text(self, message: str, color: str = t.FAINT) -> None:
        self.sync_state.value, self.sync_state.color = message, color
        self.sync_state.visible = bool(message)
        self._update(self.sync_state)

    def _sync(self, e) -> None:
        found = self.settings.take_found(self.target)
        if found is None:
            self._sync_text(tr('games.trainer_sync_missing',
                               'No trainer read for {game} yet. Connect with this game once, '
                               'then try again.', game=self._target_label(self.target)), t.AMBER)
            return
        self.render()
        self._update(self.control)
        if self.on_changed:
            self.on_changed()
        shown = self.shown
        ident = (f"{int(shown['tid']):05d}" if self.base in GEN3
                 else f"{int(shown['tid']):06d}")
        self._sync_text(tr('games.trainer_sync_done', 'Synced to {value0}.',
                           value0=f"{found['ot']} · {ident}"), t.GREEN)

    def _toggle_edit(self, e) -> None:
        self.editing = not self.editing
        if self.editing and not self.settings.per_game_trainer:
            self.settings.per_game_trainer = True
            self.settings.save()
        self.render()
        self._update(self.control)

    def _update(self, control) -> None:
        try:
            control.update()
        except (RuntimeError, AssertionError):
            pass

    def render(self) -> None:
        shown = self.shown
        version = self._version_switch()
        tag = t.chip(self._status(), "user", t.GREEN if self.settings.per_game_trainer else t.MUTED)
        identity = ft.Column([
            t.text(shown["ot"] or "—", 15, t.TEXT, weight=ft.FontWeight.W_700),
            t.text((f"{self._target_label(self.target)} · " if self.versions else "")
                   + self._id_label(shown),
                   11, t.MUTED, font_family=t.MONO),
        ], spacing=3, tight=True)
        avatar = ft.Container(
            t.pixel_icon("user", size=18, color=t.BLUE),
            width=38, height=38, border_radius=19,
            alignment=ft.Alignment.CENTER,
            bgcolor=ft.Colors.with_opacity(0.12, t.BLUE))
        self.sync_button = t.button(tr('games.trainer_sync_mine', 'Sync my trainer'), self._sync,
                                    "refresh", filled=False)
        edit_label = (tr('games.trainer_done', 'Done') if self.editing
                      else tr('games.trainer_edit', 'Edit'))
        edit_button = t.secondary_button(edit_label, self._toggle_edit, "edit")
        actions = ft.Row([self.sync_button, edit_button], spacing=6, tight=True)
        self.sync_state = t.text("", 11, t.FAINT, expand=True, visible=False)
        top = [t.text(tr('games.trainer_section', "This game's trainer"), 12, t.MUTED,
                      weight=ft.FontWeight.W_600), tag]
        if version is not None:
            top.insert(1, version)
        if t.compact:
            identity_row = ft.Column([
                ft.Row([avatar, identity], spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                actions,
            ], spacing=8, tight=True)
        else:
            identity_row = ft.Row([
                avatar, identity, ft.Container(expand=True), actions,
            ], spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER)
        content = [
            ft.Row(top, spacing=8, wrap=True, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            identity_row,
            ft.Row([self.sync_state], spacing=0),
        ]
        if self.editing:
            content.append(self._editor())
        self.control.content = ft.Column(content, spacing=10, tight=True)
        self.control.padding = ft.Padding(14, 13, 14, 12)
        self.control.border_radius = 12
        self.control.bgcolor = ft.Colors.with_opacity(0.28, t.PANEL)
        self.control.border = ft.Border.all(1, ft.Colors.with_opacity(0.25, t.BLUE))
