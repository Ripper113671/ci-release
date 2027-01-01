import json
import re
import threading
from collections.abc import Callable
from datetime import date
from pathlib import Path

import flet as ft

from pokeldn import pokemon as builder
from pokeldn.app.command import offers
from pokeldn.app.settings import GEN3
from pokeldn.app.sprite_forms import display_form
from pokeldn.lgpe.session import CODE_PICKER, code_picks
from gui import drop, theme as t
from gui.views.sprites import EDGE, MINI, SIZE as SPRITE_SIZE, Sprite
from gui.views.widgets import PixelActivity, reloading, save_file
from gui.localization import SERVICE, error_message, summary_lines, summary_text, translate
from pokeldn.app.i18n import t as tr

VERSIONS = {"firered": "FR", "leafgreen": "LG", "emerald": "E", "ruby": "R", "sapphire": "S"}   # PKHeX's GameVersion names
MARK_GAMES = {"swsh", "bdsp", "pla", "sv", "za"}   # formats that store the Mark fields PKHeX reads
MINT_GAMES = {"swsh", "bdsp", "pla", "sv", "za"}   # formats that store original and minted natures separately

# A legality finding's option (services/pkhex Describe "findings") -> the form label it marks.
VERDICT_PREFIXES = ("非法： ", "Invalid: ", "非法：", "Invalid:")   # the badge already said it; a finding's line need not repeat it


def finding_label(field: str) -> str:
    if field == "held_item":
        return tr('pokemon.held_item_6af4a4', 'Held item')
    if field == "ball":
        return tr('pokemon.ball_ae5859', 'Ball')
    if field == "ability":
        return tr('pokemon.ability_9c40ae', 'Ability')
    if field == "form":
        return tr('pokemon.form_2e0e96', 'Form')
    if field == "nature":
        return tr('pokemon.nature_c71ce8', 'Nature')
    if field == "gender":
        return tr('pokemon.gender_a04630', 'Gender')
    if field == "level":
        return tr('pokemon.level_170930', 'Level')
    if field == "nickname":
        return tr('pokemon.nickname_label_8ac2b0', 'Nickname')
    if field == "shiny":
        return tr('pokemon.shiny_039a0a', 'Shiny')
    if field == "ivs":
        return tr('pokemon.ivs_39e3d6', 'IVs')
    if field == "effort":
        return tr('pokemon.effort_label_5b2c34', 'Effort')
    if field == "moves":
        return tr('pokemon.moves_label_61c0ad', 'Moves')
    if field == "encounter":
        return tr('pokemon.origin_encounter_c19164', 'Origin encounter')
    return tr('pokemon.other_label_f0d971', 'Other')


def pokemon_header(sprite: ft.Control, rows: list[ft.Control], spacing: float | None = None) -> ft.Row:
    """A full-size preview beside the fields, below the first row's 20 px label."""
    if spacing is None:
        spacing = SPRITE_SIZE + 2 * EDGE - 2 * t.control_height()
    tile = ft.Container(sprite, margin=ft.Margin(0, 20, 0, 0))
    return ft.Row([tile, ft.Column(rows, spacing=spacing, expand=True)], spacing=14,
                  vertical_alignment=ft.CrossAxisAlignment.START)


class PokemonPicker:
    """Pick a species and PKHeX builds a legal one for the game; or check a file someone brings."""

    def __init__(self, app, game: str, value: dict | None, on_change, version: str = "", on_team=None,
                 on_more=None, glow=None, trainer: dict | None = None, preserve_details: bool = False):
        """`on_team(sets)` places the sets after the first of a pasted team and says where they went;
        `on_more(paths)` places the files dropped with the first. `glow()` is what lights under a drag.
        `trainer` replaces the app's own as the Pokemon's original trainer."""
        self.app, self.game, self.on_change, self.version = app, game, on_change, version
        self.trainer = trainer
        self.preserve_details = preserve_details
        self.on_team, self.on_more = on_team, on_more
        self.value = dict(value or {})
        if "level" not in self.value:
            self.value["level"] = "100"
        self.species = t.dropdown([], None, on_select=self._pick, enable_filter=True, editable=True,
                                  menu_height=320, hint_text=tr('pokemon.loading_species_ef998d', 'Loading species...'), disabled=True)
        self.species.trailing_icon = PixelActivity(tr('pokemon.loading_species_90a6a5', 'Loading species'))
        self.level = t.field(value=str(self.value.get("level") or ""), hint=tr("pokemon.level_auto", "auto"), mono=True, width=90,
                             digits=True, limit=3,
                             on_change=lambda e: self._set("level", e.control.value))
        species_id = int(self.value.get("species") or 0)
        form_id = int((self.value.get("options") or {}).get("form") or 0)
        self.sprite = Sprite(app, species_id, bool(self.value.get("shiny")),
                             form=display_form(self.game, species_id, form_id, self.version))
        self.shiny = t.switch(bool(self.value.get("shiny")), self._shiny)
        self.nickname = t.field(value=self.value.get("nickname", ""), hint=tr('pokemon.nickname_optional_7cbcb9', 'Nickname (optional)'), expand=True,
                                limit=10 if game in GEN3 else 12,
                                on_change=lambda e: (ft.context.disable_auto_update(), self._set("nickname", e.control.value)))
        self.build_button = t.button(tr('pokemon.build_bdd254', 'Build'), self._build, disabled=True)
        self.extra_save_buttons = []
        self.on_saved = None
        self.options = OfferOptions(self)
        self.record_key = self._build_key()
        self._file_baseline_pending = False
        self._file_baseline_snapshot = ""
        if self.value.get("file"):
            self._file_baseline_snapshot = self._file_baseline_key()
            self._file_baseline_pending = True
        self.on_view = None
        self.result = ft.Container()
        self.advanced = AdvancedPanel(self)
        self.marks = MarkPanel(self)
        self.ribbons = RibbonPanel(self)
        self.marked: list = []          # the controls a not-legal build outlined (pokemon.findings)
        species = t.labeled_control(tr('pokemon.species_56205e', 'Species'), self.species, expand=True)
        level_shiny = [t.labeled_control(tr('pokemon.level_170930', 'Level'), self.level),
                       t.labeled_control(tr('pokemon.shiny_039a0a', 'Shiny'), ft.Container(
                           self.shiny, width=64, height=t.control_height(), alignment=ft.Alignment.CENTER))]
        top = ([ft.Row([species]), ft.Row(level_shiny, spacing=10)] if t.compact else   # a phone: species takes the line
               [ft.Row([species, *level_shiny], spacing=10, vertical_alignment=ft.CrossAxisAlignment.START)])
        self.nature_slot = ft.Container(t.text(tr('pokemon.random_67bc48', 'Random'), 12, t.MUTED), expand=True)
        self.stat_nature_slot = ft.Container(t.text(tr('pokemon.mint_none', 'No mint'), 12, t.MUTED), expand=True)
        self.gender_slot = ft.Container()
        gender = t.labeled_control(tr('pokemon.gender_a04630', 'Gender'), self.gender_slot,
                                   expand=True if t.compact else None, width=None if t.compact else 190)
        nature_fields = self.nature_fields()
        if t.compact:
            nature_gender = [*[ft.Row([field]) for field in nature_fields], ft.Row([gender])]
        elif len(nature_fields) > 1:
            nature_gender = [
                ft.Row(nature_fields, spacing=10, vertical_alignment=ft.CrossAxisAlignment.START),
                ft.Row([gender]),
            ]
        else:
            nature_gender = [ft.Row([nature_fields[0], gender], spacing=10,
                                    vertical_alignment=ft.CrossAxisAlignment.START)]
        form = pokemon_header(self.sprite.control, [
            *top,
            ft.Row([self.nickname], spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            *nature_gender,
        ])
        self.body = ft.Container(ft.Column([
            form,
            self.options.control,
            self.result,
            self.advanced.control,
            self.marks.control,
            self.ribbons.control,
        ], spacing=10), border_radius=12)
        self.control = drop.target(self.body, self._dropped, glow=glow or self.body)
        self._show_result()
        threading.Thread(target=self._load_species, daemon=True).start()

    def _set(self, key, value) -> None:
        self.value[key] = value

    def owner(self) -> dict:
        return self.trainer or self.app.settings.trainer(self.game)

    def _build_key(self) -> str:
        """The fields that require a fresh encounter; advanced details alone do not."""
        return json.dumps({
            "species": self.value.get("species"),
            "level": str(self.value.get("level") or ""),
            "shiny": bool(self.value.get("shiny")),
            "nickname": self.value.get("nickname", ""),
            "options": self.value.get("options") or {},
        }, sort_keys=True, separators=(",", ":"), default=str)

    def _file_baseline_key(self) -> str:
        """What the file itself named, ignoring options the form fills in for a new build."""
        options = self.value.get("options") or {}
        explicit = {key: value for key, value in options.items()
                    if key not in ("ivs", "effort", "alpha", "max_pp", "details")}
        return json.dumps({
            "species": self.value.get("species"),
            "level": str(self.value.get("level") or ""),
            "shiny": bool(self.value.get("shiny")),
            "nickname": self.value.get("nickname", ""),
            "options": explicit,
        }, sort_keys=True, separators=(",", ":"), default=str)

    def _core_changed(self) -> bool:
        return self.record_key != self._build_key()

    def _save_buttons(self) -> list[ft.Button]:
        return [self.build_button, *getattr(self, "extra_save_buttons", [])]

    def _set_build_disabled(self, disabled: bool) -> None:
        for button in self._save_buttons():
            button.disabled = disabled
            try:
                button.update()
            except RuntimeError:
                pass

    def view_changed(self) -> None:
        if (advanced := getattr(self, "advanced", None)) is not None:
            advanced.refresh()
        if (changed := getattr(self, "on_view", None)) is not None:
            changed()

    def _refresh_collections(self) -> None:
        if (advanced := getattr(self, "advanced", None)) is not None:
            advanced.refresh()
        if (marks := getattr(self, "marks", None)) is not None:
            marks.refresh()
        if (ribbons := getattr(self, "ribbons", None)) is not None:
            ribbons.refresh()

    def _sync_after_mark(self) -> None:
        """A mark that switched the encounter can change the visible options and IVs too."""
        if isinstance(getattr(self, "options", None), OfferOptions):
            chosen = self.value.get("options")
            if not isinstance(chosen, dict):
                chosen = self.value["options"] = {}
            self.options.chosen = chosen
            self.options.loaded_for = None
            self.options._field_controls = {}
            self.options._label()
            self.options._load()
        self.record_key = self._build_key()

    def set_nature(self, control) -> None:
        """The species' nature dropdown, built by OfferOptions once the species loads."""
        self.nature_slot.content = control
        try:
            self.nature_slot.update()
        except RuntimeError:
            pass

    def set_stat_nature(self, control) -> None:
        """The minted (stat) nature dropdown, alongside the original nature on Gen 8+ games."""
        self.stat_nature_slot.content = control
        try:
            self.stat_nature_slot.update()
        except RuntimeError:
            pass

    def nature_fields(self) -> list[ft.Control]:
        """The nature selectors shown above the options: one normally, two when mints can differ."""
        if self.game in MINT_GAMES:
            fields = (
                (tr('pokemon.original_nature_label', 'Original nature'), self.nature_slot),
                (tr('pokemon.mint_nature_label', 'Mint nature'), self.stat_nature_slot),
            )
        else:
            fields = ((tr('pokemon.nature_c71ce8', 'Nature'), self.nature_slot),)
        return [t.labeled_control(label, control, expand=True) for label, control in fields]

    def set_gender(self, control) -> None:
        # A species without a choice has no dropdown, but a blank field under the
        # label looks broken; say why the control is absent instead.
        self.gender_slot.content = control if control is not None else t.text(
            tr('pokemon.genderless', 'Genderless'), 12, t.MUTED)
        try:
            self.gender_slot.update()
        except RuntimeError:
            pass

    def set_gender_note(self, note: str) -> None:
        """A read-only gender value for a species whose gender cannot be chosen."""
        self.gender_slot.content = t.text(note, 12, t.MUTED)
        try:
            self.gender_slot.update()
        except RuntimeError:
            pass

    def show_sprite(self, update=True) -> None:
        species = int(self.value.get("species") or 0)
        form = display_form(getattr(self, "game", ""), species,
                            int(self.options.chosen.get("form") or 0), getattr(self, "version", ""))
        options = {"form": form}
        if self.options.chosen.get("sweet") is not None:
            options["sweet"] = self.options.chosen["sweet"]
        self.sprite.show(species, bool(self.value.get("shiny")), update=update, **options)

    def _pick(self, e) -> None:
        # An editable dropdown fires on_select with no value when typed text commits without a pick.
        value = e.control.value
        if value is None or not str(value).isdigit():
            return
        self.value["species"] = int(value)
        # A form or moveset chosen for the previous species rarely fits this one.
        for key in ("form", "moves", "encounter", "sweet"):
            self.options.chosen.pop(key, None)
        self.show_sprite()
        self.options.species_changed()
        self.view_changed()

    def _shiny(self, e) -> None:
        self._set("shiny", e.control.value)
        self.show_sprite()
        self.view_changed()

    def _load_species(self) -> None:
        try:
            species = SERVICE.species(self.game)
            error = ""
        except Exception as exc:
            species, error = [], error_message(exc)

        def show():
            self.species.trailing_icon = t.pixel_icon("chevron-down", color=t.MUTED)
            if error:
                self.species.hint_text = tr('pokemon.unavailable_ca1844', 'Unavailable')
                self._message(error_message(error), t.RED)
            else:
                self.species.options = [ft.DropdownOption(key=str(s["id"]), text=s["name"]) for s in species]
                t.fit_search(self.species)
                self.species.value = str(self.value["species"]) if self.value.get("species") else None
                self.species.hint_text = tr('pokemon.search_a_species_1ea995', 'Search a species')
                self.species.disabled = False
                self._set_build_disabled(False)
            try:
                self.control.update()
            except RuntimeError:    # the view moved on while the species loaded
                pass
            try:
                for button in self._save_buttons():
                    button.update()   # the Build sits in the dialog's actions, a sibling subtree
            except RuntimeError:
                pass
            self.view_changed()
        self.app.ui(show)

    def _build(self, e) -> None:
        if not self.value.get("species"):
            self._message(tr('pokemon.pick_a_species_first_48ebb5', 'Pick a species first.'), t.RED)
            self.control.update()
            return
        if problem := self.options.problem():
            self._message(problem, t.RED)
            self.control.update()
            return
        if error := getattr(self.app.settings, "name_error", lambda game: "")(self.game):
            self._message(error_message(ValueError(error)), t.RED)
            self.control.update()
            return
        current_file = self.value.get("file")
        check_current = bool(current_file) and not self._core_changed()
        options = dict(self.value.get("options") or {})
        details = {}
        try:
            if (advanced := getattr(self, "advanced", None)) is not None and advanced.control.visible:
                details = advanced._payload(full=getattr(self, "preserve_details", False) and not check_current)
        except Exception as exc:
            self._message(error_message(exc), t.RED)
            self.control.update()
            return
        if details:
            options["details"] = details
        try:
            level = int(self.value.get("level") or 0)
        except ValueError:
            level = 0
        build_species = int(self.value.get("species") or 0)
        build_shiny = bool(self.value.get("shiny"))
        build_nickname = str(self.value.get("nickname", ""))
        build_trainer = self.owner()
        build_key = self._build_key()
        self._set_build_disabled(True)
        self._message(tr('pokemon.finding_a_legal_encounter_952e05', 'Finding a legal encounter...'), t.MUTED, busy=True)
        self.control.update()

        def take(info: dict, file: str) -> None:
            canonical = info.get("canonical") or info
            self.value.update(
                file=file, summary=builder.summary(info, english=False), legal=info["legal"],
                source="built", encounter=canonical.get("encounter", ""),
                place=canonical.get("encounter_place", info.get("encounter_place", "")),
                moves=canonical.get("moves", []), findings=info.get("findings", []),
                details=info.get("details", {}), home_tracker=info.get("home_tracker", ""),
                mark=info.get("mark", ""), mark_id=info.get("mark_id", ""),
                report="" if info["legal"] else info.get("report", ""))
            self.record_key = build_key

        def work():
            success = False
            try:
                if check_current:
                    info = SERVICE.check(self.game, current_file, {"details": details})
                    if not info["legal"]:
                        raise builder.BuilderError(info.get("problems") or info.get("report")
                                                   or tr('pokemon.advanced_refused',
                                                         'PKHeX refused these changes.'))
                    take(info, SERVICE.keep(self.game, info))
                else:
                    ribbons = options.pop("ribbons", None)    # the panel's picks, put back on every build
                    info = SERVICE.make(self.game, build_species, build_trainer,
                                        level, build_shiny, build_nickname, VERSIONS.get(self.version, ""),
                                        options)
                    if ribbons:
                        worn = SERVICE.check(self.game, info["file"], {"ribbons": ribbons})
                        if worn["legal"]:
                            info = {**info, **worn, "file": SERVICE.keep(self.game, worn)}
                    take(info, info["file"])
                # set_value and _dialog_changed touch controls, settings and the dialog: they run on
                # the UI loop, queued ahead of shown() so the result renders after the change lands.
                built = dict(self.value)
                self.app.ui(lambda: self.on_change(built))
                done = self._show_result
                success = True
            except Exception as exc:
                message = error_message(exc)
                done = lambda: self._message(message, t.RED)   # noqa: E731

            def shown():
                # The button comes back first: a result that cannot render must not leave it
                # disabled, which reads as "pressing Build does nothing".
                self._set_build_disabled(False)
                try:
                    done()
                except Exception as exc:
                    self._message(error_message(exc), t.RED)
                self.control.update()
                if success and (saved := getattr(self, "on_saved", None)) is not None:
                    saved()
            self.app.ui(shown)

        threading.Thread(target=work, daemon=True).start()

    async def _use_file(self, e) -> None:
        files = await self.app.picker.pick_files(
            allowed_extensions=[builder.EXTENSIONS[self.game], "bin", "hex", "ek3"],
            file_type=ft.FilePickerFileType.CUSTOM)
        if files and files[0].path:
            self.load(files[0].path)

    def _dropped(self, paths: list[str]) -> None:
        self.load(paths[0])
        if len(paths) > 1:
            if self.on_more:
                self.on_more(paths[1:])
            else:
                self.result.content = t.text(tr('pokemon.files_dropped_the_first_was_used_7bb796', '{value0} files dropped; the first was used.', value0=len(paths)), 12, t.AMBER)
                self.control.update()

    def load(self, path: str) -> None:
        """A Pokemon file, or a text file of Showdown sets (a team fills the trades after this one)."""
        if drop.suffix(path) == "txt":
            try:
                text = Path(path).read_text(encoding="utf-8", errors="replace")
            except OSError as exc:
                self._message(tr('pokemon.could_not_read_ff2a4f', 'Could not read {value0}: {value1}', value0=Path(path).name, value1=exc), t.RED)
                self.control.update()
                return
            self._paste(None, text)
            return
        try:
            info = SERVICE.import_file(self.game, path)
        except Exception as exc:
            self._message(tr('pokemon.not_a_pokemon_this_game_can_take_cbe79a', 'Not a Pokemon this game can take: {value0}', value0=exc), t.RED)
            self.control.update()
            return
        details = info.get("details") or {}
        self.value.update(file=info["file"], summary=builder.summary(info, english=False), legal=info["legal"],
                          source="file",
                          encounter=info.get("canonical", info)["encounter"], moves=info.get("canonical", info)["moves"],
                          findings=info.get("findings", []),
                          details=details,
                          report="" if info["legal"] else info["report"], home_tracker=info.get("home_tracker", ""),
                          species=info["species_id"], shiny=info["shiny"],
                          mark=info.get("mark", ""), mark_id=info.get("mark_id", ""),
                          repaired=info.get("repaired", []))
        if self.species.options:
            self.species.value = str(info["species_id"])
        self.shiny.value = info["shiny"]
        self.options.chosen["form"] = info.get("form_id", 0)
        original_nature = details.get("original_nature_id")
        if original_nature is None:
            original_nature = info.get("nature_id")
        if original_nature is not None:
            self.options.chosen["nature"] = int(original_nature)
        else:
            self.options.chosen.pop("nature", None)
        if self.game in MINT_GAMES:
            stat_nature = details.get("nature_id")
            if stat_nature is None:
                stat_nature = info.get("nature_id")
            if stat_nature is not None:
                self.options.chosen["stat_nature"] = int(stat_nature)
            else:
                self.options.chosen.pop("stat_nature", None)
        else:
            self.options.chosen.pop("stat_nature", None)
        self.options._label()
        self.show_sprite(update=False)
        self._file_baseline_snapshot = self._file_baseline_key()
        self._file_baseline_pending = True
        self.options.species_changed()
        self.record_key = self._build_key()
        self.on_change(dict(self.value))
        self._show_result()
        self.control.update()

    def _paste(self, e, text: str = "") -> None:
        """A Showdown or Smogon set fills the form; Build then makes it. In a queue a team fills the trades
        after this one; anywhere else a team gives its first set. A `text` given is read at once."""
        editor = t.field(value=text, multiline=True, min_lines=12, max_lines=18, mono=True, autofocus=True,
                         hint=tr('pokemon.garchomp_choice_scarf_ability_rough_skin_evs_252_atk_4__556d7f', 'Garchomp @ Choice Scarf\nAbility: Rough Skin\nEVs: 252 Atk / 4 SpD / 252 Spe\nJolly Nature\n- Earthquake\n- Outrage'))
        status = ft.Container()
        apply = t.button(tr('pokemon.apply_31e392', 'Apply'), None)

        def close(_=None):
            self._dialog_open = False
            self.app.page.pop_dialog()

        def dismissed(e=None):
            self._dialog_open = False

        def show(lines: list[str], color: str):
            status.content = ft.Column([t.text(line, 12, color, selectable=True) for line in lines], spacing=2)

        def submit(_):
            text = editor.value or ""
            if not text.strip():
                show([tr('pokemon.paste_a_set_first_f319b6', 'Paste a set first.')], t.RED)
                status.update()
                return
            apply.disabled = True
            status.content = ft.Row([PixelActivity(tr('pokemon.reading_the_set_87cd8c', 'Reading the set')), t.text(tr('pokemon.reading_the_set_43964b', 'Reading the set...'), 12, t.MUTED)],
                                    spacing=8)
            status.update()
            apply.update()

            def work():
                try:
                    sets, error = SERVICE.paste(self.game, text, self.owner(),
                                                        VERSIONS.get(self.version, "")), ""
                except Exception as exc:
                    sets, error = [], error_message(exc)

                def done():
                    apply.disabled = False
                    used = sets if self.on_team else sets[:1]
                    problems = [error] if error else [
                        tr('pokemon._6a7768', '{value0}: {value1}', value0=found.get('species') or f'Set {n}', value1=problem) if len(used) > 1 else problem
                        for n, found in enumerate(used, start=1) for problem in found["errors"]]
                    if problems:
                        show(problems, t.RED)
                        status.update()
                        apply.update()
                        return
                    close()
                    notes = list(sets[0]["notes"])
                    if len(sets) > 1:
                        notes.insert(0, self.on_team(sets[1:]) if self.on_team else
                                     tr('pokemon.the_paste_holds_pokemon_the_first_was_imported_723947', 'The paste holds {value0} Pokemon; the first was imported.', value0=len(sets)))
                    self._apply_set(sets[0], notes)
                self.app.ui(done)
            threading.Thread(target=work, daemon=True).start()

        apply.on_click = submit
        self.app.page.show_dialog(t.dialog(
            title=t.text(tr('pokemon.import_a_showdown_set_a60d57', 'Import a Showdown set'), 17, weight=ft.FontWeight.W_600),
            content=ft.Container(ft.Column([
                t.text(tr('pokemon.paste_a_set_exported_from_pokemon_showdown_smogon_or_pk_49d726', 'Paste a set exported from Pokemon Showdown, Smogon or PKHeX. Its values fill the form; press Build to make a legal Pokemon from them.'), 13, t.MUTED),
                editor, status], spacing=10, tight=True,
                horizontal_alignment=ft.CrossAxisAlignment.STRETCH), width=520),
            actions=[t.secondary_button(tr('pokemon.cancel_19766e', 'Cancel'), close), apply],
            on_dismiss=dismissed,
        ))
        if text.strip():
            submit(None)

    def _apply_set(self, found: dict, notes: list[str]) -> None:
        for key in ("file", "summary", "legal", "encounter", "place", "moves", "report", "home_tracker",
                    "mark", "mark_id"):
            self.value.pop(key, None)
        self.value.update(species=found["species_id"], level=str(found["level"]), shiny=found["shiny"],
                          nickname=found["nickname"])
        self.options.chosen.clear()
        self.options.chosen.update(found["options"])
        self.record_key = ""
        if self.species.options:
            self.species.value = str(found["species_id"])
        self.level.value = self.value["level"]
        self.shiny.value = found["shiny"]
        self.nickname.value = found["nickname"]
        self.show_sprite(update=False)
        self.options.reveal()
        self.on_change(dict(self.value))
        name = f"{found['species']}-{found['form']}" if found["form"] else found["species"]
        lines = [t.text(tr('pokemon.imported_check_the_options_below_then_press_build_62320d', 'Imported {value0}. Check the options below, then press Build.', value0=name), 12, t.MUTED)]
        lines += [t.text(note, 12, t.AMBER) for note in notes]
        self.result.content = ft.Column(lines, spacing=2)
        self._refresh_collections()
        self.control.update()

    def _message(self, text: str, color: str, busy: bool = False) -> None:
        message = t.text(text, 12, color, selectable=True, expand=True if busy else None)
        self.result.content = (ft.Row([PixelActivity(tr('pokemon.building_pokemon_4ac59b', 'Building Pokemon')), message], spacing=8)
                               if busy else message)
        self._mark_findings([])   # a message replaces a result: last time's red outlines come off

    def _show_result(self) -> None:
        if not self.value.get("file"):
            self.result.content = None
            self._refresh_collections()
            return
        legal = self.value.get("legal", False)
        lines = [ft.Row([
            t.pixel_icon("shield" if legal else "warning-diamond",
                    color=t.GREEN if legal else t.RED),
            t.text(summary_text(self.value.get("summary", "")), 13, weight=ft.FontWeight.W_600, expand=True),
            t.badge(tr('pokemon.legal_4787ea', 'Legal') if legal else tr('pokemon.not_legal_c66729', 'Not legal'), t.GREEN if legal else t.RED,
                    "check" if legal else "warning-diamond"),
        ], spacing=8)]
        detail = " · ".join(x for x in (translate(self.value.get("encounter", "")), self.value.get("place", ""),
            tr("presentation.list_separator", ", ").join(translate(move) for move in self.value.get("moves", []))) if x)
        if detail:
            lines.append(t.text(detail, 12, t.MUTED))
        if warning := builder.HOME_TRACKER_WARNINGS.get(self.value.get("home_tracker", "")):
            lines.append(t.badge(translate(warning), t.AMBER, "warning-diamond"))
        findings = self.value.get("findings") or []
        if findings:
            # One row per complaint, naming the option it belongs to; the options turn red too.
            for found in findings:
                line = str(found.get("line", ""))
                for prefix in VERDICT_PREFIXES:
                    if line.startswith(prefix):
                        line = line[len(prefix):]
                        break
                lines.append(ft.Row([
                    t.pixel_icon("warning-diamond", color=t.RED),
                    t.text(f"{finding_label(str(found.get('field', 'misc')))}：{line}", 12, t.RED,
                           selectable=True),
                ], spacing=6))
        elif self.value.get("report"):
            lines.append(t.text(self.value["report"], 12, t.RED, selectable=True))
        for change in self.value.get("repaired", []):
            lines.append(t.text(translate(change), 12, t.AMBER, selectable=True))
        self.result.content = ft.Column(lines, spacing=4)
        self._mark_findings(findings)
        self._refresh_collections()

    def _mark_findings(self, findings) -> None:
        """A red border on each option a finding names; the last build's marks come off first."""
        for control in getattr(self, "marked", ()):
            t.mark_invalid(control, False)
        self.marked = []
        fields = {str(found.get("field")) for found in findings or ()}
        if not fields:
            return
        for control, key in [(self.level, "level"), (self.nickname, "nickname"),
                             *self.options.field_controls()]:
            if key in fields:
                t.mark_invalid(control, True)
                self.marked.append(control)


class MarkPanel:
    """Every mark the record's game carries, folded under its result. A mark legal on this
    record is usable now; an encounter-roll mark is selectable when another legal wild encounter
    can carry it, and the picker switches to that encounter. The rest stay visible but disabled.
    A fixed special mark cannot be taken off."""

    def __init__(self, picker: 'PokemonPicker'):
        self.picker = picker
        self.open = False
        self.loaded_for = None
        self.token = 0
        self.found: list[dict] = []
        self.dropdown: ft.Dropdown | None = None
        self.chevron = t.pixel_icon("chevron-right", color=t.FAINT)
        self.label = t.text("", 12, t.MUTED)
        self.body = ft.Container(visible=False)
        header = ft.Container(
            ft.Row([self.chevron, t.text(tr('pokemon.mark_cf91a0', 'Mark'), 13, t.TEXT,
                                         weight=ft.FontWeight.W_600), self.label], spacing=8),
            padding=ft.Padding(2, 4, 2, 4), border_radius=8, on_click=self._toggle)
        self.control = ft.Column([header, self.body], spacing=8, visible=False)

    def refresh(self) -> None:
        path = self.picker.value.get("file")
        self.control.visible = bool(path) and self.picker.game in MARK_GAMES
        if path == self.loaded_for:
            return
        self.loaded_for = None
        self.dropdown = None
        self.body.content = None
        self.label.value = ""
        if self.open and path:
            self._load()

    def _toggle(self, e) -> None:
        self.open = not self.open
        self.chevron.src = f"icons/chevron-{'down' if self.open else 'right'}.svg"
        self.body.visible = self.open
        if self.open and self.loaded_for != self.picker.value.get("file"):
            self._load()
        try:
            self.control.update()
        except RuntimeError:
            pass

    def _load(self) -> None:
        path = self.picker.value.get("file")
        if not path:
            return
        self.loaded_for = path
        self.token += 1
        token = self.token
        if self.dropdown is not None:
            self.dropdown.disabled = True
        self.body.content = reloading(
            [self.body.content] if self.body.content is not None else [],
            ft.Row([PixelActivity(tr('pokemon.mark_reading_9dd83b', 'Reading marks')),
                    t.text(tr('pokemon.mark_reading_ef9069', 'Reading marks...'), 12, t.MUTED)], spacing=8))[0]
        try:
            self.control.update()
        except RuntimeError:
            pass
        game = self.picker.game

        def work():
            try:
                found, error = SERVICE.marks(game, path), ""
            except Exception as exc:
                found, error = [], error_message(exc)

            def show():
                if token != self.token:
                    return
                self.found = found
                self._show(found, error)
            self.picker.app.ui(show)
        threading.Thread(target=work, daemon=True).start()

    def _show(self, marks: list[dict], error: str = "") -> None:
        self.found = marks
        current = next((mark for mark in marks if mark.get("value")), None)
        self.label.value = current["name"] if current else ""
        if error:
            self.dropdown = None
            self.loaded_for = None
            self.body.content = t.text(error, 12, t.RED, selectable=True)
        elif not marks:
            self.dropdown = None
            self.body.content = t.text(
                tr('pokemon.mark_no_legal_f4fb9d', 'PKHeX allows no mark on this Pokemon.'), 12, t.MUTED)
        else:
            options = [] if current and current.get("fixed") else [
                ("", tr('pokemon.mark_none_6bd1f7', 'None'))]
            for mark in marks:
                usable = bool(mark.get("legal") or mark.get("matchable"))
                options.append((mark["id"], mark["name"] if usable else
                                f"{mark['name']} · {tr('pokemon.mark_unavailable', 'Unavailable')}"))
            self.dropdown = t.dropdown(options, current["id"] if current else "",
                                       on_select=self._pick)
            self._disable_unusable(marks)
            hints = []
            if current and current.get("fixed"):
                hints.append(tr('pokemon.mark_fixed_0da25b', 'This mark comes from its encounter.'))
            elif any(mark.get("matchable") and not mark.get("legal") for mark in marks):
                hints.append(tr('pokemon.mark_encounter_switch',
                                'Choosing a mark marked as an encounter change switches to a compatible encounter.'))
            self.body.content = ft.Column(
                [self.dropdown, *[t.text(hint, 11, t.FAINT) for hint in hints]], spacing=4)
        self.body.visible = self.open
        try:
            self.control.update()
        except RuntimeError:
            pass

    def _disable_unusable(self, marks: list[dict]) -> None:
        """Grey out entries PKHeX accepts neither on this record nor on another encounter."""
        if self.dropdown is None:
            return
        usable = {mark["id"] for mark in marks if mark.get("legal") or mark.get("matchable")}
        for option in self.dropdown.options:
            if option.key:
                option.disabled = option.key not in usable

    def _pick(self, e) -> None:
        mark_id = e.control.value or ""
        path = self.picker.value.get("file")
        if not path:
            return
        mark = next((item for item in self.found if item["id"] == mark_id), None)
        if mark_id and mark is not None and not mark.get("legal") and not mark.get("matchable"):
            return
        switching = bool(mark_id and mark is not None and mark.get("matchable") and not mark.get("legal"))
        fixed = {}
        if switching:
            options = self.picker.value.get("options") or {}
            details = self.picker.value.get("details") or {}
            fixed = {key: options[key] for key in
                     ("form", "nature", "stat_nature", "ability", "gender", "ball", "held_item",
                      "moves", "friendship", "tera", "alpha", "ribbons") if key in options}
            fixed["ivs"] = options.get("ivs") or {}
            fixed["effort"] = options.get("effort") or {}
            fixed["details"] = {key: details[key] for key in
                                ("version", "met_location", "met_level", "met_date", "fateful",
                                 "height", "weight", "scale", "dynamax", "gigantamax", "tera_original",
                                 "tera_override") if key in details}
        if self.dropdown is not None:
            self.dropdown.disabled = True
        self.body.content = ft.Row([
            PixelActivity(tr('pokemon.mark_applying_64d019', 'Applying mark')),
            t.text(tr('pokemon.mark_applying_7c96fb', 'Applying mark...'), 12, t.MUTED),
        ], spacing=8)
        try:
            self.control.update()
        except RuntimeError:
            pass
        game = self.picker.game

        def work():
            try:
                if switching:
                    info = SERVICE.check(game, path, {"mark": mark_id, "options": fixed})
                else:
                    info = SERVICE.check(game, path, {"mark": mark_id})
                if not info["legal"]:
                    raise builder.BuilderError(info.get("problems") or info.get("report")
                                               or tr('pokemon.mark_refused_0da8fb', 'PKHeX refused this mark.'))
                file = SERVICE.keep(game, info)
                summary = info.get("summary") or builder.summary(info, english=False)

                def shown():
                    if self.picker.value.get("file") != path:
                        return
                    self.loaded_for = None
                    self.picker.value.update(
                        file=file, summary=summary, legal=True, report="",
                        level=info.get("level", self.picker.value.get("level", "")),
                        species=info.get("species_id", self.picker.value.get("species")),
                        shiny=info.get("shiny", self.picker.value.get("shiny", False)),
                        encounter=info.get("canonical", info).get("encounter", ""),
                        place=info.get("canonical", info).get("encounter_place", info.get("encounter_place", "")),
                        moves=info.get("canonical", info).get("moves", []),
                        findings=[], home_tracker=info.get("home_tracker", ""),
                        mark=info.get("mark", ""), mark_id=info.get("mark_id", ""),
                        details=info.get("details") or {},
                        options=info.get("options") or self.picker.value.get("options") or {})
                    if hasattr(self.picker, "level"):
                        self.picker.level.value = str(self.picker.value.get("level", ""))
                    if hasattr(self.picker, "shiny"):
                        self.picker.shiny.value = bool(self.picker.value.get("shiny"))
                    if hasattr(self.picker, "show_sprite"):
                        self.picker.show_sprite(update=False)
                    if info.get("options") and hasattr(self.picker, "options"):
                        self.picker.options.chosen = self.picker.value["options"]
                        self.picker.options._label()
                    if hasattr(self.picker, "_sync_after_mark"):
                        self.picker._sync_after_mark()
                    self.picker.on_change(dict(self.picker.value))
                    self.picker._show_result()
                    try:
                        self.picker.control.update()
                    except RuntimeError:
                        pass
                self.picker.app.ui(shown)
            except Exception as exc:
                message = error_message(exc)
                def failed():
                    if self.picker.value.get("file") == path:
                        self._show(self.found, message)
                self.picker.app.ui(failed)
        threading.Thread(target=work, daemon=True).start()


class RibbonPanel:
    """The ribbons a built Pokemon already wears or can legally add. Several ribbons stay on together;
    a ribbon the encounter gives cannot be removed."""

    def __init__(self, picker: 'PokemonPicker'):
        self.picker = picker
        self.open = False
        self.loaded_for = None
        self.token = 0
        self.found: list[dict] = []
        self.dropdown: ft.Dropdown | None = None
        self.chevron = t.pixel_icon("chevron-right", color=t.FAINT)
        self.label = t.text("", 12, t.MUTED)
        self.body = ft.Container(visible=False)
        header = ft.Container(
            ft.Row([self.chevron, t.text(tr('pokemon.ribbons', 'Ribbons'), 13, t.TEXT,
                                         weight=ft.FontWeight.W_600), self.label], spacing=8),
            padding=ft.Padding(2, 4, 2, 4), border_radius=8, on_click=self._toggle)
        self.control = ft.Column([header, self.body], spacing=8, visible=False)

    def refresh(self) -> None:
        path = self.picker.value.get("file")
        self.control.visible = bool(path or self.picker.value.get("species"))
        if not path:
            self.loaded_for = None
            self.label.value = ""
            self.dropdown = None
            self.body.content = t.text(
                tr('pokemon.ribbons_after_build',
                   'Build the Pokemon to choose its ribbons; later builds keep them.'), 12, t.MUTED)
        elif path == self.loaded_for:
            return
        else:
            self.loaded_for = None
            self.dropdown = None
            self.body.content = None
            self.label.value = ""
            if self.open:
                self._load()

    def _toggle(self, e) -> None:
        self.open = not self.open
        self.chevron.src = f"icons/chevron-{'down' if self.open else 'right'}.svg"
        self.body.visible = self.open
        if self.open and self.loaded_for != self.picker.value.get("file"):
            self._load()
        try:
            self.control.update()
        except RuntimeError:
            pass

    def _load(self) -> None:
        path = self.picker.value.get("file")
        if not path:
            return
        self.loaded_for = path
        self.token += 1
        token = self.token
        self.body.content = reloading(
            [self.body.content] if self.body.content is not None else [],
            ft.Row([PixelActivity(tr('pokemon.reading_ribbons', 'Reading ribbons')),
                    t.text(tr('pokemon.reading_ribbons', 'Reading ribbons'), 12, t.MUTED)], spacing=8))[0]
        game = self.picker.game

        def work():
            try:
                found, error = SERVICE.ribbons(game, path), ""
            except Exception as exc:
                found, error = [], error_message(exc)

            def show():
                if token != self.token:
                    return
                self.found = found
                self._show(found, error)
            self.picker.app.ui(show)
        threading.Thread(target=work, daemon=True).start()

    def _show(self, ribbons: list[dict], error: str = "") -> None:
        ribbons = [ribbon for ribbon in ribbons if ribbon.get("value") or ribbon.get("legal")]
        self.found = ribbons
        worn = [ribbon for ribbon in ribbons if ribbon.get("value")]
        self.label.value = tr('pokemon.ribbons_worn', '{value0} worn', value0=len(worn)) if worn else ""
        if error:
            self.dropdown = None
            self.loaded_for = None
            self.body.content = t.text(error, 12, t.RED, selectable=True)
        elif not ribbons:
            self.dropdown = None
            self.body.content = t.text(
                tr('pokemon.no_legal_ribbons', 'PKHeX allows no ribbon on this Pokemon.'), 12, t.MUTED)
        else:
            addable = [ribbon for ribbon in ribbons if ribbon.get("legal", 0) > ribbon.get("value", 0)]
            options = [("", tr('pokemon.add_a_ribbon', 'Add a ribbon'))]
            options += [(ribbon["id"], ribbon["name"]) for ribbon in addable]
            self.dropdown = t.dropdown(options, "", on_select=self._add)
            chips = ft.Row([self._chip(ribbon) for ribbon in worn], spacing=6, run_spacing=6, wrap=True)
            self.body.content = ft.Column([
                *([chips] if worn else []),
                *([self.dropdown] if addable else []),
            ], spacing=8)
        self.body.visible = self.open
        try:
            self.control.update()
        except RuntimeError:
            pass

    def _chip(self, ribbon: dict) -> ft.Control:
        fixed = bool(ribbon.get("fixed"))
        content = [t.text(ribbon["name"], 11.5, t.TEXT)]
        if fixed:
            content.append(t.text(tr('pokemon.ribbon_fixed', 'its encounter gives it'), 10, t.FAINT))
        return ft.Container(
            ft.Row([*content, *([] if fixed else [
                t.pixel_icon("close", size=12, color=t.MUTED)])], spacing=6),
            padding=ft.Padding(9, 5, 9, 5), border_radius=999,
            bgcolor=t.SELECTED, border=ft.Border.all(1, t.BORDER),
            tooltip=ribbon["name"],
            on_click=None if fixed else lambda e, r=ribbon: self._apply(r["id"], 0))

    def _add(self, e) -> None:
        ribbon_id = e.control.value or ""
        ribbon = next((item for item in self.found if item["id"] == ribbon_id), None)
        if ribbon is not None:
            self._apply(ribbon_id, int(ribbon.get("legal") or ribbon.get("top") or 1))

    def _apply(self, ribbon_id: str, value: int) -> None:
        path = self.picker.value.get("file")
        if not path:
            return
        if self.dropdown is not None:
            self.dropdown.disabled = True
        self.body.content = ft.Row([
            PixelActivity(tr('pokemon.applying_ribbon', 'Applying ribbon')),
            t.text(tr('pokemon.applying_ribbon', 'Applying ribbon'), 12, t.MUTED),
        ], spacing=8)
        try:
            self.control.update()
        except RuntimeError:
            pass
        game = self.picker.game

        def work():
            try:
                info = SERVICE.check(game, path, {"ribbons": {ribbon_id: value}})
                if not info["legal"]:
                    raise builder.BuilderError(info.get("problems") or info.get("report")
                                               or tr('pokemon.ribbon_refused', 'PKHeX refused this ribbon.'))
                file = SERVICE.keep(game, info)
                summary = info.get("summary") or builder.summary(info, english=False)

                def shown():
                    if self.picker.value.get("file") != path:
                        return
                    # The applied value is already in this panel. Point it at the new file before
                    # refreshing the result so refresh() does not start a second PKHeX read for it.
                    self.loaded_for = file
                    for ribbon in self.found:
                        if ribbon["id"] == ribbon_id:
                            ribbon["value"] = value
                            break
                    chosen = getattr(getattr(self.picker, "options", None), "chosen", None)
                    if not isinstance(chosen, dict):
                        chosen = self.picker.value.get("options")
                        if not isinstance(chosen, dict):
                            chosen = self.picker.value["options"] = {}
                    picks = chosen.get("ribbons")
                    if not isinstance(picks, dict):
                        picks = chosen["ribbons"] = {}
                    if ribbon_id and value:
                        picks[ribbon_id] = value
                    else:
                        picks.pop(ribbon_id, None)
                    if not picks:
                        chosen.pop("ribbons", None)
                    self._show(self.found)
                    self.picker.value.update(
                        file=file, summary=summary, legal=True, report="",
                        encounter=info.get("canonical", info).get("encounter", ""),
                        moves=info.get("canonical", info).get("moves", []),
                        findings=[], home_tracker=info.get("home_tracker", ""),
                        mark=info.get("mark", ""), mark_id=info.get("mark_id", ""),
                        details=info.get("details") or {},
                        options=chosen)
                    self.picker.on_change(dict(self.picker.value))
                    self.picker._show_result()
                    try:
                        self.picker.control.update()
                    except RuntimeError:
                        pass
                self.picker.app.ui(shown)
            except Exception as exc:
                message = error_message(exc)
                def failed():
                    if self.picker.value.get("file") == path:
                        self._show(self.found, message)
                self.picker.app.ui(failed)
        threading.Thread(target=work, daemon=True).start()


class AdvancedPanel:
    """The values PKHeX can preserve around a record: origin, eggs, full stats, relearn moves,
    PP Ups, size, Dynamax and Tera. Edits are checked as one record; illegal combinations stay refused."""

    def __init__(self, picker: 'PokemonPicker'):
        self.picker = picker
        self.open = False
        self.loaded_for = None
        self.loading_for = None
        self.details: dict = {}
        self.draft_details: dict = {}
        self.move_names: list[dict] = []
        self.controls: dict[str, ft.Control] = {}
        self.chevron = t.pixel_icon("chevron-right", color=t.FAINT)
        self.label = t.text("", 12, t.MUTED, expand=True, max_lines=1,
                            overflow=ft.TextOverflow.ELLIPSIS)
        self.body = ft.Container(visible=False)
        header = ft.Container(
            ft.Row([self.chevron, t.text(tr('pokemon.advanced_details', 'Advanced details'), 13, t.TEXT,
                                         weight=ft.FontWeight.W_600), self.label], spacing=8),
            padding=ft.Padding(2, 4, 2, 4), border_radius=8, on_click=self._toggle)
        self.control = ft.Column([header, self.body], spacing=8, visible=False)

    def refresh(self) -> None:
        path = self.picker.value.get("file")
        if not path:
            details = self.draft_details
            self.control.visible = bool(details)
            if details and details != self.details:
                self._show(details)
            return
        self.draft_details = {}
        details = self.picker.value.get("details") or {}
        self.control.visible = True
        if not details:
            if self.loading_for != path:
                self._load(path)
            return
        self.loading_for = None
        move_names = getattr(getattr(self.picker, "options", None), "move_names", []) or []
        if path == self.loaded_for and details == self.details and move_names == self.move_names:
            return
        self.loaded_for = path
        self.move_names = move_names
        self._show(details)

    def set_draft(self, details: dict | None) -> None:
        """Show the same advanced controls while a new Pokemon is being generated."""
        if self.picker.value.get("file"):
            return
        self.draft_details = details or {}
        self.loaded_for = None
        if self.draft_details:
            self.control.visible = True
            self._show(self.draft_details)
        else:
            self.control.visible = False
        self._parent_update()

    def _load(self, path: str) -> None:
        self.loading_for = path
        self.label.value = tr('pokemon.loading_47d2a5', 'Loading...')
        self.body.content = reloading(
            [self.body.content] if self.body.content is not None else [],
            ft.Row([PixelActivity(tr('pokemon.checking_advanced', 'Checking advanced changes')),
                    t.text(tr('pokemon.loading_47d2a5', 'Loading...'), 12, t.MUTED)], spacing=8))[0]
        try:
            self.control.update()
        except RuntimeError:
            pass
        game = self.picker.game

        def work():
            try:
                info, error = SERVICE.check(game, path), ""
            except Exception as exc:
                info, error = None, error_message(exc)

            def show():
                if self.loading_for != path:
                    return
                self.loading_for = None
                if error or not info or not info.get("details"):
                    self.body.content = t.text(error or tr('pokemon.advanced_refused',
                                                            'PKHeX refused these changes.'),
                                               12, t.RED, selectable=True)
                    try:
                        self.control.update()
                    except RuntimeError:
                        pass
                    return
                self.picker.value["details"] = info["details"]
                self.loaded_for = path
                self._show(info["details"])
                try:
                    self.control.update()
                except RuntimeError:
                    pass
            self.picker.app.ui(show)
        threading.Thread(target=work, daemon=True).start()

    def _toggle(self, e) -> None:
        self.open = not self.open
        self.chevron.src = f"icons/chevron-{'down' if self.open else 'right'}.svg"
        self.body.visible = self.open
        try:
            self.control.update()
        except RuntimeError:
            pass
        self._parent_update()

    def _parent_update(self) -> None:
        """Let the surrounding dialog recalculate its scroll extent after this panel grows."""
        for control in (getattr(self.picker, "parent_scroll", None), getattr(self.picker, "control", None)):
            if control is None:
                continue
            try:
                control.update()
            except RuntimeError:
                pass

    def _choice(self, key: str, label: str, items: list[dict], current, *,
                include_none: bool = False, search: bool = False, on_select=None) -> ft.Control:
        options = [("", tr('pokemon.none_7fd3ef', 'None'))] if include_none else []
        options += [(str(item["id"]), item["name"]) for item in items]
        wanted = "" if current is None or (include_none and not current) else str(current)
        if wanted and all(value != wanted for value, _ in options):
            options.insert(0, (wanted, wanted))
        control = t.dropdown(options, wanted or None, on_select=on_select,
                             enable_filter=search, editable=search, menu_height=320)
        self.controls[key] = control
        return t.labeled_control(label, control, expand=True)

    def _number(self, key: str, label: str, value, *, top: int = 255) -> ft.Control:
        control = t.field(value="" if value is None else str(value), hint="-", mono=True, digits=True,
                          limit=len(str(top)))
        self.controls[key] = control
        return t.labeled_control(label, control, width=130)

    def _date(self, key: str, label: str, value: str) -> ft.Control:
        control = t.field(value=value or "", hint="YYYY-MM-DD", mono=True, width=150)
        self.controls[key] = control
        return t.labeled_control(label, control)

    @staticmethod
    def _fact(label: str, value: str) -> ft.Row:
        return ft.Row([t.text(label, 11, t.MUTED, expand=True),
                       t.text(value or "—", 11, t.TEXT, font_family=t.MONO,
                              text_align=ft.TextAlign.RIGHT)])

    def _show(self, details: dict) -> None:
        self.details = details
        self.controls = {}
        raw_encounter = str(details.get("encounter") or "")
        encounter = translate(raw_encounter)
        self.label.value = encounter
        egg_origin = raw_encounter.casefold().startswith("egg")
        met_label = (tr('pokemon.hatch_location', 'Hatch location')
                     if egg_origin and not details.get("is_egg") else
                     tr('pokemon.met_location', 'Met location'))

        versions = details.get("versions") or []
        met_locations = details.get("met_locations") or []
        egg_locations = details.get("egg_locations") or []
        types = details.get("types") or []
        tera_types = list(types)
        if not any(item.get("id") == 99 for item in tera_types):
            tera_types.append({"id": 99, "name": translate("Stellar")})

        origin = [
            self._choice("version", tr('pokemon.origin_game', 'Origin game'), versions,
                         details.get("version"), on_select=self._version_changed),
            self._fact(tr('pokemon.origin_encounter_c19164', 'Origin encounter'), encounter),
            self._choice("met_location", met_label, met_locations,
                         details.get("met_location"), search=True),
            self._number("met_level", tr('pokemon.met_level', 'Met level'), details.get("met_level"), top=100),
            self._date("met_date", tr('pokemon.met_date', 'Met date'), details.get("met_date", "")),
            t.labeled_control(tr('pokemon.fateful', 'Fateful encounter'),
                              self._remember_switch("fateful", details.get("fateful")), width=180),
        ]
        if details.get("battle_version") is not None:
            origin.append(self._choice("battle_version", tr('pokemon.battle_version', 'Battle version'),
                                       versions, details.get("battle_version")))
        if details.get("obedience") is not None:
            origin.append(self._number("obedience", tr('pokemon.obedience', 'Obedience'),
                                       details.get("obedience"), top=100))

        egg = []
        if egg_origin or details.get("is_egg"):
            egg = [
                t.labeled_control(tr('pokemon.is_egg', 'Egg'),
                                  self._remember_switch("is_egg", details.get("is_egg")), width=120),
                self._choice("egg_location", tr('pokemon.egg_location', 'Egg location'), egg_locations,
                             details.get("egg_location"), search=True),
                self._date("egg_date", tr('pokemon.egg_date', 'Egg date'), details.get("egg_date", "")),
            ]
            if details.get("hatch_counter") is not None:
                egg.append(self._number("hatch_counter", tr('pokemon.hatch_counter', 'Hatch counter'),
                                        details.get("hatch_counter")))

        stat_values = details.get("stats") or []
        if details.get("draft"):
            stat_text = t.text(tr('pokemon.stats_after_build', 'Calculated stats appear after generation.'),
                               11, t.SOFT)
        else:
            stat_text = ft.Row([t.text(f"{stat_label(key)} {value}" if value is not None else f"{stat_label(key)} —",
                                       11, t.SOFT, font_family=t.MONO)
                                for key, value in zip(("hp", "atk", "def", "spa", "spd", "spe"), stat_values)],
                               spacing=10, wrap=True)
        stats = [stat_text]
        if current_name := details.get("nature_name"):
            current_id = details.get("nature_id", 0)
            current = nature_text({"id": current_id, "name": current_name})
            original_name, original_id = details.get("original_nature_name"), details.get("original_nature_id")
            if original_name and original_id is not None and original_id != current_id:
                stats.extend([
                    t.text(tr('pokemon.original_nature_c2e1a8', 'Original nature: {value0}',
                              value0=nature_text({"id": original_id, "name": original_name})),
                           11, t.SOFT),
                    t.text(tr('pokemon.current_nature_mint_7d4b9c', 'Current nature (mint): {value0}',
                              value0=current), 11, t.SOFT),
                ])
            else:
                stats.append(t.text(tr('pokemon.nature_effect', 'Nature: {value0}', value0=current),
                                    11, t.SOFT))
        if details.get("hidden_power") is not None:
            stats.append(self._choice("hidden_power", tr('pokemon.hidden_power', 'Hidden Power'),
                                      types, details.get("hidden_power")))
        hyper = details.get("hyper_train") or []
        if hyper:
            stats.append(t.text(tr('pokemon.hyper_training', 'Hyper training'), 11, t.MUTED))
            stats.append(ft.Row([
                t.labeled_control(stat_label(key),
                                  self._remember_switch(f"hyper_{key}", value), width=78)
                for key, value in zip(("hp", "atk", "def", "spa", "spd", "spe"), hyper)],
                spacing=6, wrap=True))

        move_names = getattr(getattr(self.picker, "options", None), "move_names", []) or []
        relearn = details.get("relearn") or [0, 0, 0, 0]
        relearn_controls = [
            self._choice(f"relearn{n}", tr('pokemon.relearn_move', 'Relearn {value0}', value0=n + 1),
                         [item for item in move_names if item.get("id")], relearn[n] if n < len(relearn) else 0,
                         include_none=True, search=True)
            for n in range(4)
        ]
        pp_ups = details.get("pp_ups") or []
        pp_controls = [
            self._number(f"pp_ups{n}", tr('pokemon.pp_ups_slot', 'Move {value0} PP Ups', value0=n + 1),
                         pp_ups[n] if n < len(pp_ups) else 0, top=3)
            for n in range(4)
        ] if details.get("pp_ups_available", True) else []
        move_flags = []
        if details.get("record_flags") or details.get("move_shop") or details.get("mastered"):
            move_flags.append(t.text(tr('pokemon.move_flags_kept',
                                        'Move record and mastery flags are kept legal by PKHeX.'),
                                     11, t.SOFT))

        size_controls = []
        for key, label in (("height", tr('pokemon.height', 'Height')),
                           ("weight", tr('pokemon.weight', 'Weight')),
                           ("scale", tr('pokemon.scale', 'Scale'))):
            if details.get(key) is not None:
                size_controls.append(self._number(key, label, details.get(key)))
        if details.get("cp") is not None:
            size_controls.append(self._number("cp", tr('pokemon.cp', 'CP'), details["cp"], top=65535))
        if details.get("size_class"):
            size_controls.append(self._fact(tr('pokemon.size_class', 'Size mark'),
                                            translate(details["size_class"])))

        gimmicks = []
        if details.get("dynamax") is not None:
            gimmicks.append(self._number("dynamax", tr('pokemon.dynamax_level', 'Dynamax level (0-10)'),
                                         details.get("dynamax"), top=10))
        if details.get("gigantamax") is not None:
            gimmicks.append(t.labeled_control(tr('pokemon.gigantamax', 'Gigantamax'),
                                              self._remember_switch("gigantamax", details.get("gigantamax")),
                                              width=150))
        if details.get("tera_original") is not None:
            gimmicks.append(self._choice("tera_original", tr('pokemon.tera_original', 'Original Tera Type'),
                                         tera_types, details.get("tera_original")))
        if details.get("tera_override") is not None:
            override_types = tera_types + [{"id": 19, "name": tr('pokemon.tera_none', 'Not overridden')}]
            gimmicks.append(self._choice("tera_override", tr('pokemon.tera_override', 'Tera Type override'),
                                         override_types, details.get("tera_override")))

        sections = [
            t.text(tr('pokemon.origin', 'Origin'), 12, t.TEXT, weight=ft.FontWeight.W_600),
            *origin,
        ]
        if egg:
            sections += [
                ft.Container(height=1, bgcolor=t.DIVIDER),
                t.text(tr('pokemon.egg', 'Egg'), 12, t.TEXT, weight=ft.FontWeight.W_600),
                *egg,
            ]
        sections += [
            ft.Container(height=1, bgcolor=t.DIVIDER),
            t.text(tr('pokemon.training', 'Training'), 12, t.TEXT, weight=ft.FontWeight.W_600),
            *stats,
            ft.Container(height=1, bgcolor=t.DIVIDER),
            t.text(tr('pokemon.relearn', 'Relearn moves'), 12, t.TEXT, weight=ft.FontWeight.W_600),
            *relearn_controls,
            *([t.text(tr('pokemon.pp_ups', 'PP Ups'), 12, t.TEXT, weight=ft.FontWeight.W_600),
               *pp_controls] if pp_controls else []),
            *move_flags,
        ]
        if size_controls or gimmicks:
            sections += [
                ft.Container(height=1, bgcolor=t.DIVIDER),
                t.text(tr('pokemon.size_gimmicks', 'Size and form data'), 12, t.TEXT,
                       weight=ft.FontWeight.W_600),
                *size_controls,
                *gimmicks,
            ]
        self.body.content = ft.Column(sections, spacing=7)
        self.body.visible = self.open
        try:
            self.body.update()
        except RuntimeError:
            pass
        self._parent_update()

    def _remember_switch(self, key: str, value) -> ft.Switch:
        control = t.switch(bool(value), lambda e: None)
        self.controls[key] = control
        return control

    def _version_changed(self, e) -> None:
        """Refresh location choices when the origin game changes."""
        try:
            version = int(e.control.value)
        except (TypeError, ValueError):
            return
        app = self.picker.app
        version_control = self.controls.get("version")

        def work():
            try:
                found = SERVICE.locations(self.picker.game, version)
            except Exception:
                return

            def show():
                current_control = self.controls.get("version")
                if current_control is not version_control or str(current_control.value or "") != str(version):
                    return
                for key, values in (("met_location", found.get("met") or []),
                                    ("egg_location", found.get("egg") or [])):
                    control = self.controls.get(key)
                    if control is None:
                        continue
                    current = str(control.value or "")
                    options = [ft.DropdownOption(key=str(item["id"]), text=item["name"])
                               for item in values]
                    control.options = options
                    if current not in {option.key for option in options}:
                        control.value = options[0].key if options else None
                    try:
                        control.update()
                    except RuntimeError:
                        pass
            app.ui(show)
        threading.Thread(target=work, daemon=True).start()

    def _payload(self, *, full: bool = False) -> dict:
        def text(key):
            control = self.controls.get(key)
            return "" if control is None else str(control.value or "")

        def number(key):
            raw = text(key).strip()
            return int(raw) if raw.isdigit() else None

        data = {}
        def add(key, value):
            if value is not None and (full or value != self.details.get(key)):
                data[key] = value

        for key in ("version", "met_location", "egg_location", "battle_version",
                    "tera_original", "tera_override", "hidden_power", "met_level",
                    "obedience", "hatch_counter", "dynamax", "cp"):
            add(key, number(key))
        for key in ("met_date", "egg_date"):
            if key in self.controls:
                value = text(key).strip()
                if value:
                    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
                        raise ValueError("Dates use YYYY-MM-DD.")
                    try:
                        date.fromisoformat(value)
                    except ValueError:
                        raise ValueError("Dates use YYYY-MM-DD.") from None
                add(key, value)
        for key in ("fateful", "is_egg", "gigantamax"):
            if key in self.controls:
                add(key, bool(self.controls[key].value))
        for key in ("relearn", "pp_ups"):
            if any(f"{key}{n}" in self.controls for n in range(4)):
                add(key, [number(f"{key}{n}") or 0 for n in range(4)])
        if any(f"hyper_{key}" in self.controls for key in ("hp", "atk", "def", "spa", "spd", "spe")):
            add("hyper_train", [bool(self.controls[f"hyper_{key}"].value)
                                for key in ("hp", "atk", "def", "spa", "spd", "spe")])
        size = {}
        for key in ("height", "weight", "scale"):
            value = number(key)
            if value is not None and (full or value != self.details.get(key)):
                size[key] = value
        if size:
            data["size"] = size
        return data

def entry_from_set(found: dict) -> dict:
    """A Showdown set as a queue entry: the params only, until a Build makes the file."""
    return {"species": found["species_id"], "level": str(found["level"]), "shiny": found["shiny"],
            "nickname": found["nickname"], "options": dict(found["options"])}


class OfferQueue:
    """The Pokemon one session trades, in order: a compact row per Pokemon, each edited in a dialog,
    up to `limit`. `read_only` is the Session-side preview."""

    def __init__(self, app, game: str, value, limit: int | None, on_change, version: str = "", on_edit=None,
                 read_only: bool = False):
        self.app, self.game, self.limit, self.on_change, self.version = app, game, limit, on_change, version
        self.on_edit = on_edit
        self.read_only = read_only
        self.slots: list[dict] = []
        self.rows = ft.Column(spacing=8)
        self.control = self.rows
        self.card: ft.Container | None = None    # the caller's card around `control`; it lights for one trade
        self.add_box = (None if read_only else
                        t.button(tr('games.queue_add_pokemon', 'Add a Pokemon'), self._add, "plus", filled=False))
        self.file_box = t.button(tr('pokemon.or_use_a_pokemon_file_26272a', 'Or use a Pokemon file'), self._use_file_home, "file", filled=False)
        self.paste_box = t.button(tr('pokemon.import_paste_1632a4', 'Import paste'), self._paste_home, "bulletlist", filled=False)
        self.import_row = ft.Row([self.file_box, self.paste_box], spacing=8, wrap=True)
        file_box = t.button(tr('pokemon.or_use_a_pokemon_file_26272a', 'Or use a Pokemon file'), self._use_file_home, "file", filled=False)
        paste_box = t.button(tr('pokemon.import_paste_1632a4', 'Import paste'), self._paste_home, "bulletlist", filled=False)
        # Placed by the caller under the rows; the add box is also the drop target for Pokemon files.
        self.footer = (ft.Container(visible=False) if read_only else
                       ft.Row([drop.target(self.add_box, self._append), file_box, paste_box],
                              spacing=8, alignment=ft.MainAxisAlignment.CENTER, wrap=True))
        for entry in offers(value)[:limit]:
            if entry.get("file") or entry.get("species"):
                self._slot(entry)
        self._render()

    def _slot(self, entry: dict, at: int | None = None) -> dict:
        slot = {"value": dict(entry), "row": ft.Row(spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER)}
        self.slots.insert(len(self.slots) if at is None else at, slot)
        return slot

    def _sprite(self, value: dict) -> ft.Control:
        if self.app is None:    # headless tests
            return ft.Container(width=MINI, height=MINI)
        species = int(value.get("species") or 0)
        form = int(value.get("form_id") or (value.get("options") or {}).get("form") or 0)
        return Sprite(self.app, species, bool(value.get("shiny")), size=MINI,
                      form=display_form(self.game, species, form, self.version)).control

    def _render_slot(self, slot: dict) -> None:
        value = slot["value"]
        row = slot["row"]
        row.controls = [self._sprite(value)]
        if value.get("summary"):
            head, rest = summary_lines(value["summary"])
            head = re.sub(r"\blevel (\d+)", r"Lv.\1", head)
            shiny = bool(value.get("shiny"))
            head = head.replace(" shiny", "").rstrip(" ·")
            lines = [ft.Row([t.text(head, 13, weight=ft.FontWeight.W_600, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, expand=True),
                             *( [t.badge(tr('pokemon.shiny_039a0a', 'Shiny'), t.AMBER)] if shiny else [] ),
                             t.pixel_icon("shield" if value.get("legal", False) else "warning-diamond",
                                          color=t.GREEN if value.get("legal", False) else t.RED)], spacing=6)]
            ivs = (value.get("options") or {}).get("ivs") or {}
            if ivs:
                full = sum(1 for v in ivs.values() if v >= 31)
                note = f"{full}V" if full >= 4 else "/".join(
                    str(ivs[s]) if ivs.get(s) is not None else "-"
                    for s in ("hp", "atk", "def", "spa", "spd", "spe"))
                rest = (rest + " · " if rest else "") + tr('pokemon.ivs_note_1d4c8b', 'IVs {value0}', value0=note)
            if rest:
                lines.append(t.text(rest, 12, t.MUTED, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS))
            if value.get("repaired"):
                lines.append(t.text(" · ".join(map(str, value["repaired"])), 11, t.AMBER,
                                    max_lines=2, overflow=ft.TextOverflow.ELLIPSIS))
        elif value.get("error"):
            lines = [t.text(str(value["error"]), 12, t.RED, max_lines=2,
                            overflow=ft.TextOverflow.ELLIPSIS)]
        elif value.get("file"):
            lines = [t.text(tr('games.queue_importing_5a8d1c', 'Reading the Pokemon file…'), 13, t.MUTED)]
        else:
            lines = [t.text(tr('games.queue_not_built_9b3f21', 'Not built yet: pick the params, then press Build.'), 13, t.AMBER)]
        info = ft.Column(lines, spacing=1, expand=True)
        row.controls.append(info)
        if not self.read_only:
            row.controls.append(t.icon_button(
                "upload", lambda e, s=slot: self.app.page.run_task(self._export, s),
                tr('pokemon.export', 'Export as a file')))
            row.controls.append(t.icon_button(
                "copy", lambda e, s=slot: self._duplicate(s),
                tr('pokemon.duplicate', 'Duplicate as a new trade')))
            row.controls.append(t.icon_button("edit", lambda e, s=slot: self.on_edit(s) if self.on_edit else self._open_dialog(s),
                                              tr('games.edit_trade_7cc1a3', "Edit this trade's Pokemon")))
            row.controls.append(t.icon_button("trash", lambda e, s=slot: self._remove(s),
                                              tr('pokemon.remove_this_trade_311a79', 'Remove this trade')))
        row.tooltip = summary_text(value["summary"]) if value.get("summary") else None

    def _render(self) -> None:
        for slot in self.slots:
            self._render_slot(slot)
        self.rows.controls = [slot["row"] for slot in self.slots]
        if not self.slots:
            self.rows.controls = [t.text(
                tr('games.no_pokemon_in_this_session_7db650', 'No Pokemon in this session yet.') if self.read_only else
                tr('games.queue_empty_unlimited', 'Nothing queued yet: add Pokemon as needed.')
                if self.limit is None else
                tr('games.queue_empty_hint_7d2b19', 'Nothing queued yet: add a Pokemon, params and all, up to {value0}.',
                   value0=self.limit), 12, t.FAINT)]
        full = self.limit is not None and len(self.slots) >= self.limit
        if self.add_box is not None:
            self.add_box.disabled = full
            self.add_box.text = (tr('games.queue_full_41b8e2', 'Queue full — one session trades at most {value0}', value0=self.limit)
                                 if full else
                                 tr('games.queue_add_pokemon', 'Add a Pokemon') + (
                                     "" if self.limit is None else " ("
                                     + tr('games.of_ca6c5e', '{value0} of {value1}', value0=len(self.slots),
                                          value1=self.limit) + ")"))

    @staticmethod
    def _occupied(slot: dict) -> bool:
        value = slot["value"]
        return bool(value.get("file") or value.get("species"))

    def _save(self) -> None:
        # Details includes the game's location/name tables; keep that transient and reload it
        # when the editor opens instead of writing it into Settings.
        self.on_change([{key: value for key, value in slot["value"].items() if key != "details"}
                        for slot in self.slots])

    def _changed(self, slot: dict, value: dict) -> None:
        slot["value"] = value
        self._save()

    def _add(self, e) -> None:
        if self.limit is not None and len(self.slots) >= self.limit:
            return
        self._open_dialog({"value": {}, "row": ft.Row()})   # the slot joins the queue once a Build makes its file

    def _remove(self, slot: dict) -> None:
        self.slots.remove(slot)
        self._render()
        self._save()
        try:
            self.control.update()
            self.footer.update()
        except RuntimeError:
            pass

    # The edit dialog

    def _open_dialog(self, slot: dict) -> None:
        """The trade's picker in a dialog: its Build is the dialog's confirm, and a fresh file closes it.
        A slot not in the queue yet joins it on that first Build. One dialog at a time: a double-click
        on the entry points must not stack two."""
        if getattr(self, "_dialog_open", False):
            return
        self._pending = slot
        self._dialog_open = True
        self._handled = False

        def close():
            self._handled = True
            self._dialog_open = False
            self.app.page.pop_dialog()

        editor = OfferEditor(self, slot, close, on_team=lambda sets, s=slot: self._team(s, sets),
                             on_more=lambda paths, s=slot: self._more(s, paths))

        def cancel(e=None):
            editor.cancel()

        def dismissed(e=None):
            # Flet fires on_dismiss for OUR pop_dialog too: a fresh Build must survive it.
            if self._handled:
                self._handled = False
                self._dialog_open = False
                return
            if not (slot["value"].get("file") or slot["value"].get("species")):
                editor.restore()      # the barrier or ESC closed an untouched draft
            self._dialog_open = False
        self._pending_dismiss = dismissed
        scroll = ft.Column([editor.control], spacing=0, scroll=ft.ScrollMode.AUTO)
        editor.picker.parent_scroll = scroll

        self.app.page.show_dialog(t.dialog(
            modal=True,
            on_dismiss=dismissed,
            alignment=ft.Alignment.TOP_CENTER if t.compact else ft.Alignment.CENTER,
            title=t.text(tr('games.edit_trade_7cc1a3', "Edit this trade's Pokemon"), 17, weight=ft.FontWeight.W_600),
            content=ft.Container(scroll,
                                 width=None if t.compact else 580, height=280 if t.compact else 560),
            actions=[t.secondary_button(tr('pokemon.cancel_19766e', 'Cancel'), cancel),
                     editor.build_button],
        ))
        self.app.page.update()

    def _restore_slot(self, slot: dict, original: dict) -> None:
        if slot in self.slots:
            if original.get("file") or original.get("species"):
                slot["value"] = dict(original)   # an edit thrown away
            else:
                self.slots.remove(slot)
            self._render()
            self._save()

    def _dialog_changed(self, slot: dict, value: dict, first_file: str | None,
                        close_on_build: bool = True) -> bool:
        joined = slot not in self.slots
        slot["value"] = value
        if joined and value.get("file"):
            self.slots.append(slot)   # a new trade's first Build places it in the queue
        self._save()
        self._render()
        try:
            self.control.update()
        except RuntimeError:
            pass
        built = bool(value.get("file") and value.get("file") != first_file)
        if built and close_on_build:
            self._handled = True
            self._dialog_open = False
            self.app.ui(self.app.page.pop_dialog)   # a fresh Build confirms the dialog
        return built

    # Files dropped on Add, and Showdown teams pasted in the dialog

    def _spread(self, at: int, items: list[dict]) -> list[dict]:
        """Appends `items` as new entries, up to the session's limit. Redraws the queue."""
        placed = []
        for item in items:
            if self.limit is not None and len(self.slots) >= self.limit:
                break
            placed.append(self._slot(dict(item), at))
            at += 1
        self._render()
        self._save()
        try:
            self.control.update()
            self.footer.update()
        except RuntimeError:
            pass
        return placed

    def _append(self, paths: list[str]) -> None:
        """Files dropped on "Add a Pokemon" fill the entries without a file at the end, then new ones."""
        at = len(self.slots)
        while at > 0 and not self._occupied(self.slots[at - 1]):
            at -= 1
        placed = self._spread(at, [{"file": path} for path in paths])
        for slot in placed:
            self._fill(slot)
        if len(placed) < len(paths):
            self._overflow(len(paths) - len(placed))

    def _fill(self, slot: dict) -> None:
        """A dropped file's summary, species and legality, read off the UI thread."""
        path = slot["value"]["file"]

        def work():
            try:
                info = SERVICE.import_file(self.game, path)
            except Exception as error:
                message = error_message(error)

                def failed():
                    if slot in self.slots and not slot["value"].get("summary"):
                        slot["value"]["error"] = tr(
                            'games.queue_file_unreadable', 'Could not read this Pokemon file: {value0}',
                            value0=message)
                        self._render()
                        self._save()
                        try:
                            self.control.update()
                        except RuntimeError:
                            pass
                if self.app is not None:
                    self.app.ui(failed)
                return

            def show():
                if slot not in self.slots or slot["value"].get("summary"):
                    return
                slot["value"].update(species=info["species_id"], shiny=info["shiny"], source="file",
                                     summary=builder.summary(info, english=False), legal=info["legal"],
                                     encounter=info.get("canonical", info)["encounter"],
                                     moves=info.get("canonical", info)["moves"],
                                     form_id=info.get("form_id", 0),
                                     repaired=info.get("repaired", []))
                self._save()
                self._render()
                try:
                    self.control.update()
                except RuntimeError:
                    pass
            if self.app is not None:
                self.app.ui(show)
        threading.Thread(target=work, daemon=True).start()

    async def _export(self, slot: dict) -> None:
        """Save one queued Pokemon in its game's format."""
        source = slot["value"].get("file")
        if not source or not Path(source).is_file():
            return
        extension = Path(source).suffix[1:]
        data = Path(source).read_bytes()
        path = await save_file(
            self.app.picker,
            dialog_title=tr('pokemon.export', 'Export as a file'),
            file_name=Path(source).name.split("-")[0] + "." + extension,
            file_type=ft.FilePickerFileType.CUSTOM,
            allowed_extensions=[extension], src_bytes=data)
        if not path:
            return
        path += "" if path.lower().endswith(f".{extension}") else f".{extension}"
        try:
            Path(path).write_bytes(data)
        except OSError as error:
            self._error_message(slot, str(error), t.RED)

    def _error_message(self, slot: dict, message: str, color: str) -> None:
        slot["value"]["error"] = message
        self._render()
        try:
            self.control.update()
        except RuntimeError:
            pass

    def _duplicate(self, slot: dict) -> None:
        """Insert a copy after `slot`; a built offer is rebuilt with the same choices and a new PID."""
        if self.limit is not None and len(self.slots) >= self.limit:
            return
        value = dict(slot["value"])
        at = self.slots.index(slot) + 1
        keep_file = value.get("source") == "file" or value.get("bank")
        if not keep_file:
            for key in ("file", "summary", "legal", "encounter", "place", "moves", "report",
                        "home_tracker", "gender", "repaired", "note"):
                value.pop(key, None)
        copy = self._slot(value, at)
        self._render()
        self._save()
        try:
            self.control.update()
            self.footer.update()
        except RuntimeError:
            pass
        if keep_file or not value.get("species") or self.app is None:
            return
        copy_slot = copy

        def work():
            try:
                info = SERVICE.make(
                    self.game, int(value["species"]), self.app.settings.trainer(self.game),
                    int(value.get("level") or 0), bool(value.get("shiny")),
                    str(value.get("nickname") or ""), VERSIONS.get(self.version, ""),
                    dict(value.get("options") or {}))
                made = {
                    "file": info["file"], "summary": builder.summary(info, english=False),
                    "legal": info["legal"], "species": info["species_id"], "shiny": info["shiny"],
                    "encounter": info.get("canonical", info).get("encounter", ""),
                    "moves": info.get("canonical", info).get("moves", []),
                    "gender": info.get("gender", 2), "source": "built",
                    "options": dict(value.get("options") or {}),
                }
            except Exception as error:
                made = {"error": error_message(error)}

            def done():
                if copy_slot not in self.slots:
                    return
                copy_slot["value"].update(made)
                self._save()
                self._render()
                try:
                    self.control.update()
                except RuntimeError:
                    pass
            self.app.ui(done)
        threading.Thread(target=work, daemon=True).start()

    def _more(self, slot: dict, paths: list[str]) -> None:
        placed = self._spread(self.slots.index(slot) + 1 if slot in self.slots else len(self.slots),
                              [{"file": path} for path in paths])
        for placed_slot in placed:
            self._fill(placed_slot)
        if len(placed) < len(paths):
            self._overflow(len(paths) - len(placed))

    async def _use_file_home(self, e) -> None:
        files = await self.app.picker.pick_files(
            allowed_extensions=[builder.EXTENSIONS[self.game], "bin", "hex", "ek3"],
            file_type=ft.FilePickerFileType.CUSTOM)
        if files:
            self._append([f.path for f in files if f.path])

    def _paste_home(self, e) -> None:
        """A Showdown paste on the home page: every set is built at once and joins the queue."""
        if getattr(self, "_dialog_open", False):
            return
        self._dialog_open = True
        editor = t.field(value="", multiline=True, min_lines=12, max_lines=18, mono=True, autofocus=True,
                         hint=tr('pokemon.garchomp_choice_scarf_ability_rough_skin_evs_252_atk_4__556d7f',
                                 'Garchomp @ Choice Scarf\nAbility: Rough Skin\nEVs: 252 Atk / 4 SpD / 252 Spe\nJolly Nature\n- Earthquake\n- Outrage'))
        status = ft.Container()
        apply = t.button(tr('pokemon.apply_31e392', 'Apply'), None)

        def close(_=None):
            self._dialog_open = False
            self.app.page.pop_dialog()

        def dismissed(e=None):
            self._dialog_open = False

        def show(lines: list[str], color: str):
            status.content = ft.Column([t.text(line, 12, color, selectable=True) for line in lines], spacing=2)
            status.update()

        def submit(_):
            text = editor.value or ""
            if not text.strip():
                show([tr('pokemon.paste_a_set_first_f319b6', 'Paste a set first.')], t.RED)
                return
            apply.disabled = True
            status.content = ft.Row([PixelActivity(tr('pokemon.reading_the_set_87cd8c', 'Reading the set')),
                                     t.text(tr('pokemon.reading_the_set_43964b', 'Reading the set...'), 12, t.MUTED)], spacing=8)
            status.update()
            apply.update()

            def work():
                try:
                    sets, error = SERVICE.paste(self.game, text, self.app.settings.trainer(self.game),
                                                VERSIONS.get(self.version, "")), ""
                except Exception as exc:
                    sets, error = [], error_message(exc)

                def done():
                    apply.disabled = False
                    if error and not sets:
                        show([error], t.RED)
                        apply.update()
                        return
                    buildable = [s for s in sets if not s["errors"]]
                    refused = [f"{s.get('species') or i}: {p}" for i, s in enumerate(sets, 1) for p in s["errors"]]
                    if not buildable:
                        show([*( [error] if error else [] ), *refused] or
                             [tr('pokemon.paste_a_set_first_f319b6', 'Paste a set first.')], t.RED)
                        apply.update()
                        return

                    def build():
                        entries = []
                        try:
                            for found in buildable:
                                info = SERVICE.make(self.game, found["species_id"],
                                                    self.app.settings.trainer(self.game), found["level"],
                                                    found["shiny"], found["nickname"],
                                                    VERSIONS.get(self.version, ""), found["options"])
                                entries.append({"file": info["file"], "summary": builder.summary(info, english=False),
                                                "legal": info["legal"], "species": found["species_id"],
                                                "shiny": found["shiny"], "options": dict(found["options"])})
                        except Exception as exc:
                            message = error_message(exc)
                            self.app.ui(lambda: show([message], t.RED))
                            return

                        def placed():
                            close()
                            added = self._spread(len(self.slots), entries)
                            notes = refused
                            if len(added) < len(buildable):
                                notes = notes + [tr('pokemon.did_not_fit_one_session_trades_at_most_5e240f',
                                                    '{value0} did not fit: one session trades at most {value1}.',
                                                    value0=len(buildable) - len(added), value1=self.limit)]
                            if notes:
                                self.rows.controls.append(ft.Column([t.text(n, 12, t.AMBER) for n in notes], spacing=2))
                            try:
                                self.control.update()
                            except RuntimeError:
                                pass
                        self.app.ui(placed)
                    threading.Thread(target=build, daemon=True).start()
                self.app.ui(done)
            threading.Thread(target=work, daemon=True).start()

        apply.on_click = submit
        self.app.page.show_dialog(t.dialog(
            title=t.text(tr('pokemon.import_a_showdown_set_a60d57', 'Import a Showdown set'), 17, weight=ft.FontWeight.W_600),
            content=ft.Container(ft.Column([
                t.text(tr('pokemon.paste_a_set_exported_from_pokemon_showdown_smogon_or_pk_49d726', 'Paste a set exported from Pokemon Showdown, Smogon or PKHeX. Its values fill the form; press Build to make a legal Pokemon from them.'), 13, t.MUTED),
                editor, status], spacing=10, tight=True,
                horizontal_alignment=ft.CrossAxisAlignment.STRETCH), width=520),
            actions=[t.secondary_button(tr('pokemon.cancel_19766e', 'Cancel'), close), apply],
            on_dismiss=dismissed,
        ))

    def _overflow(self, missed: int) -> None:
        self.rows.controls.append(t.text(tr('pokemon.did_not_fit_one_session_trades_at_most_5e240f',
                                            '{value0} did not fit: one session trades at most {value1}.',
                                            value0=missed, value1=self.limit), 12, t.AMBER))
        try:
            self.rows.update()
        except RuntimeError:
            pass

    def _team(self, first: dict, sets: list[dict]) -> str:
        """The rest of a pasted team goes into the trades after `first`."""
        at = self.slots.index(first) + 1 if first in self.slots else len(self.slots)
        placed = self._spread(at, [entry_from_set(found) for found in sets])
        numbers = [self.slots.index(slot) + 1 for slot in placed]
        message = (tr('pokemon.the_paste_holds_pokemon_the_others_went_to_8cb9c6', 'The paste holds {value0} Pokemon; the others went to {value1} {value2}.', value0=len(sets) + 1, value1=tr('pokemon.trade_276446', 'trade') if len(numbers) == 1 else tr('pokemon.trades_4e5f02', 'trades'), value2=', '.join(map(str, numbers))) if numbers else
                   tr('pokemon.the_paste_holds_pokemon_only_the_first_fit_8b4c2e', 'The paste holds {value0} Pokemon; only the first fit.', value0=len(sets) + 1))
        if self.limit is not None and len(placed) < len(sets):
            message += tr('pokemon.did_not_fit_one_session_trades_at_most_80d9e2', ' {value0} did not fit: one session trades at most {value1}.', value0=len(sets) - len(placed), value1=self.limit)
        return message


class OfferEditor:
    """One queued Pokemon in the existing picker, with one save/cancel path for the dialog and page."""

    def __init__(self, queue: OfferQueue, slot: dict, on_close, on_team=None, on_more=None):
        self.queue, self.slot, self.on_close = queue, slot, on_close
        self.first_file = slot["value"].get("file")
        self.saved = False
        # The options dict is shared with the picker's live form; copy it too so Cancel restores it.
        self.original = dict(slot["value"], options=dict(slot["value"].get("options") or {}))
        self.picker = PokemonPicker(queue.app, queue.game, slot["value"], on_change=self._changed,
                                    version=queue.version, on_team=on_team, on_more=on_more)
        self.picker.options.reveal()   # 个体信息自动展开
        self.control = self.picker.control
        self.build_button = self.picker.build_button
        self.build_button.content = tr('games.save_to_session_d4f3a1', 'Save and return')
        self.picker.on_saved = self.done

    def _changed(self, value: dict) -> None:
        self.queue._dialog_changed(self.slot, value, self.first_file, close_on_build=False)
        self.saved = True

    def done(self) -> None:
        self.on_close()

    def restore(self) -> None:
        self.queue._restore_slot(self.slot, self.original)

    def cancel(self) -> None:
        self.restore()
        self.on_close()


# Stat labels resolve through tr() at use, not import: a module constant would freeze whatever
# language happened to be selected when this file was first imported.
STAT_KEYS = ("hp", "atk", "def", "spa", "spd", "spe")


def stat_label(key: str) -> str:
    return {"hp": tr('pokemon.hp_9449a7', 'HP'), "atk": tr('pokemon.atk_f231c4', 'Atk'),
            "def": tr('pokemon.def_fcc0fc', 'Def'), "spa": tr('pokemon.spa_099d09', 'SpA'),
            "spd": tr('pokemon.spd_08fc8c', 'SpD'), "spe": tr('pokemon.spe_80f7bc', 'Spe')}[key]


NATURE_GRID = ("atk", "def", "spe", "spa", "spd")   # a nature's row and column in PKHeX's 0-24 table


def nature_text(entry: dict) -> str:
    """The nature's name with the stats it raises and lowers."""
    up, down = divmod(int(entry["id"]), 5)
    if up == down:
        return entry["name"]
    return f"{entry['name']} ({stat_label(NATURE_GRID[up])}↑ {stat_label(NATURE_GRID[down])}↓)"


def recommended_effort(base: dict, top: int = 252) -> dict:
    """A plain spread this species' own base stats suggest: `top` in its better attacking stat and in
    the faster of speed and HP, the leftover 4 in what remains."""
    offense = "atk" if base.get("atk", 0) >= base.get("spa", 0) else "spa"
    pace = "spe" if base.get("spe", 0) >= base.get("hp", 0) else "hp"
    rest = "hp" if pace == "spe" else "spe"
    return {offense: top, pace: top, rest: 4}
ANY = "-"
SWEETS = (tr('pokemon.sweet_strawberry', 'Strawberry'), tr('pokemon.sweet_berry', 'Berry'),
          tr('pokemon.sweet_love', 'Love'), tr('pokemon.sweet_star', 'Star'),
          tr('pokemon.sweet_clover', 'Clover'), tr('pokemon.sweet_flower', 'Flower'),
          tr('pokemon.sweet_ribbon', 'Ribbon'))
# PKHeX's GameVersion names, as an encounter lists them.
VERSION_NAMES = {"FR": "FireRed", "LG": "LeafGreen", "E": "Emerald", "R": "Ruby", "S": "Sapphire",
                 "GP": "Let's Go Pikachu", "GE": "Let's Go Eevee", "SW": "Sword", "SH": "Shield",
                 "BD": "Brilliant Diamond", "SP": "Shining Pearl", "PLA": "Legends Arceus", "SL": "Scarlet",
                 "VL": "Violet", "ZA": "Legends Z-A", "SV": "Scarlet/Violet", "SWSH": "Sword/Shield",
                 "GO": "Pokemon GO"}


def encounter_label(found: dict, versions: bool) -> str:
    """One encounters() group as a line: where, what kind, its levels and what sets it apart."""
    kind = re.sub(r"\s*\[[^\]]*\]", "", translate(found["kind"]))
    kind = re.sub(r"\s*\([A-Z0-9]{1,5}\)", "", kind).strip()
    low, high = found["level_min"], found["level_max"]
    parts = [translate(found["place"]), kind, tr('pokemon.encounter_level', 'Lv {value0}',
                                                 value0=low if low == high else f"{low}-{high}")]
    if versions and found["version"] in VERSION_NAMES:
        parts.append(translate(VERSION_NAMES[found["version"]]))
    if found["species"]:
        parts.append(tr('pokemon.encounter_as', 'as {value0}', value0=found["species"]))
    if not found["shiny"]:
        parts.append(tr('pokemon.encounter_never_shiny', 'never shiny'))
    return " · ".join(p for p in parts if p)


def effort_labels() -> dict[str, str]:
    return {"evs": tr('pokemon.evs_3f8987', 'EVs'), "avs": tr('pokemon.avs_a495d3', 'AVs'),
            "gvs": tr('pokemon.effort_levels_9996e7', 'Effort levels')}


def gender_labels() -> tuple[tuple[str, str], ...]:
    return (("0", tr('pokemon.male_03f8c1', 'Male')), ("1", tr('pokemon.female_e8cca8', 'Female')))


class OfferOptions:
    """Nature, ability, gender, held item, ball, friendship, moves, IVs, effort and Tera Type for the built Pokemon,
    folded under the form.

    The choices offered are the ones PKHeX permits for the species (services/pkhex Options); the build is
    still checked for legality as a whole."""

    def __init__(self, picker: 'PokemonPicker'):
        self.picker = picker
        self.chosen = picker.value.get("options")
        if not isinstance(self.chosen, dict):
            self.chosen = {}
            picker.value["options"] = self.chosen
        self.open = True
        self.loaded_for = None
        self._defaulted_for: tuple | None = None   # the species/form the editor's defaults were given to
        self.total = None    # the game's cap on all six effort values together, once the options are read
        self.base: dict = {}
        self.found: dict | None = None
        self.move_names: list[dict] = []
        self._field_controls: dict[str, list] = {}   # an option -> its controls, for findings to outline
        self.body = ft.Column([], spacing=10, visible=True)
        self.chevron = t.pixel_icon("chevron-down", color=t.FAINT)
        self.label = t.text("", 12, t.MUTED, expand=True, max_lines=1,
                            overflow=ft.TextOverflow.ELLIPSIS)
        header = ft.Container(ft.Row([self.chevron, t.text(tr('pokemon.individual_info', 'Individual info'), 13, t.TEXT, weight=ft.FontWeight.W_600),
                                      self.label],
                                     spacing=8),
                              padding=ft.Padding(2, 4, 2, 4), border_radius=8, on_click=self._toggle)
        self.control = ft.Column([header, self.body], spacing=8)
        self._label()

    def _label(self) -> None:
        count = sum(1 for k, v in self.chosen.items() if (v if isinstance(v, dict) else v is not None))
        self.label.value = tr('pokemon.set_f4c8f3', '{value0} set', value0=count) if count else tr('pokemon.random_67bc48', 'Random')

    def _toggle(self, e) -> None:
        self._show(not self.open)
        self.control.update()

    def _show(self, open: bool) -> None:
        self.open = open
        self.chevron.src = f"icons/chevron-{'down' if self.open else 'right'}.svg"
        self.body.visible = self.open
        if self.open:
            self._load()

    def reveal(self) -> None:
        """Opens the options on what an import chose."""
        self.loaded_for = None
        self._show(True)
        self._label()

    def species_changed(self) -> None:
        # The nature and gender dropdowns live on the picker's main form, so a species change
        # reloads them even while the rest of the options stay folded.
        self.loaded_for = None
        self._load()
        if self.open:
            try:
                self.control.update()
            except RuntimeError:
                pass

    def _load(self) -> None:
        species = int(self.picker.value.get("species") or 0)
        if not species:
            self.base = {}
            self.body.controls = [t.text(tr('pokemon.pick_a_species_first_48ebb5', 'Pick a species first.'), 12, t.MUTED)]
            return
        target = (species, int(self.chosen.get("form") or 0), getattr(SERVICE, "allow_illegal", False))
        if self.loaded_for == target:
            return
        self.loaded_for = target
        self.base = {}
        self.body.controls = reloading(self.body.controls,
                                      ft.Row([PixelActivity(tr('pokemon.loading_options_86dc28', 'Loading options')),
                                              t.text(tr('pokemon.reading_what_this_species_can_have_bdcc50', 'Reading what this species can have...'), 12, t.MUTED)], spacing=8))
        app = self.picker.app

        def work():
            try:
                version = VERSIONS.get(self.picker.version, "")
                found = dict(SERVICE.options(self.picker.game, species, self.picker.owner(), version, target[1]))
                found["encounters"] = SERVICE.encounters(self.picker.game, species, self.picker.owner(),
                                                         version, target[1])
                found["move_names"], error = SERVICE.names(self.picker.game, "moves"), ""
            except Exception as exc:
                found, error = None, error_message(exc)

            def show():
                if self.loaded_for != target:
                    return
                if error:
                    self.loaded_for = None
                    self.body.controls = [t.text(error, 12, t.RED)]
                else:
                    self.found = found
                    self.body.controls = self._form(found)
                self._label()
                try:
                    self.control.update()
                except RuntimeError:
                    pass
            app.ui(show)
        threading.Thread(target=work, daemon=True).start()

    def _form(self, found: dict) -> list[ft.Control]:
        # A choice the new species cannot have is dropped rather than sent.
        self.base = found.get("base") or {}
        self.move_names = found.get("move_names") or []
        self._field_controls = {}   # the controls below are new; the old outlines went with them
        for key, names in (("ability", found["abilities"]), ("ball", found["balls"]), ("held_item", found["held"])):
            if self.chosen.get(key) is not None and all(n["id"] != self.chosen[key] for n in names):
                self.chosen.pop(key)
        if not found["gendered"]:
            self.chosen.pop("gender", None)
        if "form" in self.chosen and all(f["id"] != self.chosen["form"] for f in found["forms"]):
            self.chosen.pop("form")
            self.picker.show_sprite()
        natures = found.get("natures") or []
        if natures:
            nature_ids = {n["id"] for n in natures}
            for key in ("nature", "stat_nature"):
                if self.chosen.get(key) is not None and self.chosen[key] not in nature_ids:
                    self.chosen.pop(key, None)
        mint = getattr(self.picker, "game", "") in MINT_GAMES
        if not mint:
            self.chosen.pop("stat_nature", None)
        teras = found.get("tera_types") or []
        if self.chosen.get("tera") is not None and all(t["id"] != self.chosen["tera"] for t in teras):
            self.chosen.pop("tera", None)
        encounters = found.get("encounters") or []
        if self.chosen.get("encounter") and all(n["key"] != self.chosen["encounter"] for n in encounters):
            self.chosen.pop("encounter", None)
        sweets = int(found.get("sweets") or 0)
        if self.chosen.get("sweet") is not None and not 0 <= int(self.chosen["sweet"]) < sweets:
            self.chosen.pop("sweet", None)
        for key, offered in (("gigantamax", found.get("gigantamax")),
                             ("dynamax_level", found.get("dynamax"))):
            if not offered:
                self.chosen.pop(key, None)
        if found.get("alpha_available"):
            self.chosen.setdefault("alpha", False)
        else:
            self.chosen.pop("alpha", None)
        species = int(self.picker.value.get("species") or 0)
        suggested = False
        if self._defaulted_for != (species, int(self.chosen.get("form") or 0)):
            # A species just picked starts from defaults Clear can always undo: 6V IVs, and an
            # effort spread its own base stats suggest.
            self._defaulted_for = (species, int(self.chosen.get("form") or 0))
            self.chosen.setdefault("ivs", {stat: 31 for stat in STAT_KEYS})
            if ("effort" not in self.chosen and found.get("effort", {}).get("kind") == "evs"
                    and found.get("base")):
                self.chosen["effort"] = recommended_effort(found["base"], found["effort"].get("max", 252))
                suggested = True
        nature_names = [dict(n, name=nature_text(n)) for n in natures]
        self.picker.set_nature(self._remember("nature", self._choice("nature", nature_names)))
        if mint:
            stat_nature = self._remember("stat_nature", self._choice(
                "stat_nature", nature_names, empty_label=tr('pokemon.mint_none', 'No mint')))
            if (setter := getattr(self.picker, "set_stat_nature", None)) is not None:
                setter(stat_nature)
        if found["gendered"]:
            self.picker.set_gender(self._remember("gender", self._choice("gender", [
                {"id": int(k), "name": n} for k, n in gender_labels()])))
        else:
            ratio = found.get("gender")
            note = (tr('pokemon.genderless', 'Genderless') if ratio == 255 else
                    tr('pokemon.gender_male_only', 'Male only') if ratio == 0 else
                    tr('pokemon.gender_female_only', 'Female only') if ratio == 254 else None)
            if note is not None and hasattr(self.picker, "set_gender_note"):
                self.picker.set_gender_note(note)
            else:
                self.picker.set_gender(None)
        first = []
        if len(found["forms"]) > 1:
            first.append(t.labeled_control(tr('pokemon.form_2e0e96', 'Form'), self._remember("form", self._choice("form", found["forms"], reload=True)),
                                          expand=True))
        if len(found["abilities"]) > 1:
            first.append(t.labeled_control(tr('pokemon.ability_9c40ae', 'Ability'), self._remember("ability", self._choice("ability", found["abilities"])), expand=True))
        held = (t.labeled_control(tr('pokemon.held_item_6af4a4', 'Held item'),
                                  self._remember("held_item", self._choice("held_item", found["held"], search=True)),
                                  expand=True) if found["held"] else None)
        ball = t.labeled_control(tr('pokemon.ball_ae5859', 'Ball'),
                                 self._remember("ball", self._choice("ball", found["balls"])), expand=True)
        friendship = t.labeled_control(tr('pokemon.friendship_0_255_30186d', 'Friendship (0-255)'),
                                       self._number("friendship", 255), width=130)
        sweet = (t.labeled_control(
            tr('pokemon.sweet', 'Sweet'),
            self._remember("sweet", self._choice("sweet", [
                {"id": i, "name": name} for i, name in enumerate(SWEETS[:sweets])])),
            expand=True) if sweets else None)
        tera = (t.labeled_control(tr('encounter.tera_type_f65f71', 'Tera Type'),
                                  self._remember("tera", self._choice("tera", teras)), expand=True)
                if teras else None)
        gmax = (t.labeled_control(tr('pokemon.gigantamax', 'Gigantamax'),
                                  self._remember("gigantamax", self._yes_no("gigantamax")), expand=True)
                if found.get("gigantamax") else None)
        dmax = (t.labeled_control(tr('pokemon.dynamax_level', 'Dynamax level (0-10)'),
                                  self._number("dynamax_level", 10), width=130)
                if found.get("dynamax") else None)
        alpha = (t.labeled_control(
            tr('pokemon.alpha', 'Alpha'),
            self._remember("alpha", t.switch(bool(self.chosen.get("alpha")), self._alpha_changed)),
            width=100) if found.get("alpha_available") else None)
        if t.compact:
            second = ([ft.Row([held], spacing=10)] if held else []) + \
                     [ft.Row([ball, friendship], spacing=10)] + \
                     ([ft.Row([sweet], spacing=10)] if sweet else []) + \
                     ([ft.Row([tera], spacing=10)] if tera else []) + \
                     ([ft.Row([gmax], spacing=10)] if gmax else []) + \
                     ([ft.Row([dmax], spacing=10)] if dmax else []) + \
                     ([ft.Row([alpha], spacing=10)] if alpha else [])
        else:
            second = [ft.Row([control for control in (held, ball, friendship, sweet) if control], spacing=10)]
            if tera:
                second.append(ft.Row([tera], spacing=10))
            if gmax or dmax:
                second.append(ft.Row([control for control in (gmax, dmax) if control], spacing=10))
            if alpha:
                second.append(ft.Row([alpha], spacing=10))
        effort = found["effort"]
        self.total = effort.get("total")
        limit = f"0-{effort['max']}" + (tr('pokemon.in_all_09ffde', ', {value0} in all', value0=effort['total']) if effort.get("total") else "")
        rows = [] if not first else [ft.Row(first, spacing=10)]
        rows = [self._encounter(encounters)] + rows + [*second,
                 self._moves(found["move_names"], bool(found.get("pp_ups_available"))),
                 self._stats("ivs", tr('pokemon.ivs_39e3d6', 'IVs'), 31, "0-31"),
                 self._stats("effort", effort_labels()[effort["kind"]], effort["max"], limit, effort.get("total"),
                             note=(tr('pokemon.recommended_from_its_base_stats_0a3b7c', 'recommended from its base stats')
                                   if suggested else "")),
                 ft.Row([t.text(tr('pokemon.empty_means_random_the_build_is_checked_by_pkhex_s_lega_14cf61', "Empty means random. The build is checked by PKHeX's legality analysis."), 12, t.FAINT,
                                expand=True),
                         t.link_button(tr('pokemon.clear_83b12c', 'Clear'), self._clear)])]
        if (advanced := getattr(self.picker, "advanced", None)) is not None:
            advanced.set_draft(found.get("details"))
        if getattr(self.picker, "_file_baseline_pending", False):
            if self.picker._file_baseline_key() == self.picker._file_baseline_snapshot:
                self.picker.record_key = self.picker._build_key()
            self.picker._file_baseline_pending = False
        if (changed := getattr(self.picker, "view_changed", None)) is not None:
            changed()
        return rows

    def _remember(self, key: str, control) -> ft.Control:
        """An option's control, kept so a legality finding can outline it."""
        self._field_controls.setdefault(key, []).append(control)
        return control

    def field_controls(self) -> list[tuple[ft.Control, str]]:
        return [(control, key) for key, controls in self._field_controls.items() for control in controls]

    def _choice(self, key: str, names: list[dict], search: bool = False, reload: bool = False,
                empty_label: str | None = None) -> ft.Dropdown:
        current = self.chosen.get(key)

        def picked(e):
            value = e.control.value
            if value == ANY:
                self.chosen.pop(key, None)
            elif value is None or not str(value).lstrip("-").isdigit():
                return   # typed text that selected nothing, not a choice
            else:
                self.chosen[key] = int(value)
            if key in ("form", "sweet"):
                self.picker.show_sprite()
            self._label()
            if reload:      # a form has its own abilities
                self._load()
                self.control.update()
        options = [(ANY, empty_label or tr('pokemon.random_67bc48', 'Random'))] + [(str(n["id"]), n["name"]) for n in
                                       (sorted(names, key=lambda n: n["name"]) if search else names)]
        return t.dropdown(options, ANY if current is None else str(current), on_select=picked,
                          enable_filter=search, editable=search, menu_height=320)

    def _encounter(self, encounters: list[dict]) -> ft.Control:
        """Where the Pokemon comes from: any legal encounter, or one PKHeX lists for the species."""
        keys = {n["key"] for n in encounters}

        def picked(e):
            value = e.control.value
            if value == ANY:
                self.chosen.pop("encounter", None)
            elif value in keys:
                self.chosen["encounter"] = value
            self._label()
            self.label.update()
        versions = len({n["version"] for n in encounters}) > 1
        options = [(ANY, tr('pokemon.encounter_any', 'Any legal encounter'))] + [
            (n["key"], encounter_label(n, versions)) for n in encounters]
        box = t.dropdown(options, self.chosen.get("encounter") or ANY, on_select=picked,
                         enable_filter=True, editable=True, menu_height=320)
        box.expand = True
        return t.labeled_control(tr('pokemon.encounter_count', 'Encounter ({value0} listed)',
                                    value0=len(encounters)), ft.Row([box]))

    def _yes_no(self, key: str) -> ft.Dropdown:
        def picked(e):
            if e.control.value == ANY:
                self.chosen.pop(key, None)
            else:
                self.chosen[key] = e.control.value == "yes"
            self._label()
            self.label.update()
        current = self.chosen.get(key)
        return t.dropdown([(ANY, tr('pokemon.random_67bc48', 'Random')),
                           ("yes", tr('pokemon.yes_85a39a', 'Yes')),
                           ("no", tr('pokemon.no_1ea442', 'No'))],
                          ANY if current is None else "yes" if current else "no", on_select=picked)

    def _alpha_changed(self, e) -> None:
        self.chosen["alpha"] = bool(e.control.value)
        self._label()
        try:
            self.control.update()
        except RuntimeError:
            pass

    def _moves(self, names: list[dict], pp_ups_available: bool = False) -> ft.Control:
        moves = (list(self.chosen.get("moves", [])) + [0] * 4)[:4]
        options = [(ANY, tr('pokemon.any_2b5055', 'Any'))] + [(str(n["id"]), n["name"]) for n in names]
        by_id = {int(n["id"]): n for n in names}
        labels: list[ft.Text] = []

        def pp_text(slot: int) -> str:
            move = moves[slot]
            found = by_id.get(move, {})
            base = int(found.get("pp") or 0)
            if not base:
                return ""
            pp_ups = 3 if self.chosen.get("max_pp") and found.get("pp_up", True) else 0
            value = base * (5 + pp_ups) // 5
            return tr('pokemon.pp_value', 'PP {value0}/{value1}', value0=value, value1=value)

        def picked(e, slot):
            value = e.control.value
            if value == ANY:
                moves[slot] = 0
            elif value is None or not str(value).isdigit():
                return   # typed text that selected nothing, not a move
            else:
                moves[slot] = int(value)
            if any(moves):
                self.chosen["moves"] = [m for m in moves if m]
            else:
                self.chosen.pop("moves", None)
            labels[slot].value = pp_text(slot)
            self._label()
            self.control.update()
        boxes = []
        for n, move in enumerate(moves):
            box = self._remember("moves", t.dropdown(
                options, str(move) if move else ANY, on_select=lambda e, slot=n: picked(e, slot),
                enable_filter=True, editable=True, menu_height=320))
            box.expand = True
            label = t.text(pp_text(n), 11, t.MUTED)
            label.expand = True
            labels.append(label)
            boxes.append(box)

        def max_all(e):
            self.chosen["max_pp"] = True
            for n, label in enumerate(labels):
                label.value = pp_text(n)
            self._label()
            self.control.update()

        title = t.text(tr('pokemon.moves_empty_means_the_encounter_s_own_c7b0d3', "Moves (empty means the encounter's own)"), 12, t.MUTED, expand=True)
        heading = [title]
        if pp_ups_available:
            heading.append(t.secondary_button(tr('pokemon.pp_max', 'Max PP'), max_all))
        return ft.Column([ft.Row(heading, spacing=8),
                          ft.Row(boxes[:2], spacing=6), ft.Row(labels[:2], spacing=6),
                          ft.Row(boxes[2:], spacing=6), ft.Row(labels[2:], spacing=6)], spacing=2)

    def _number(self, key: str, top: int) -> ft.TextField:
        def changed(e):
            raw = e.control.value.strip()
            if raw.isdigit() and int(raw) <= top:
                self.chosen[key] = int(raw)
            else:
                self.chosen.pop(key, None)
            t.mark_invalid(e.control, bool(raw) and key not in self.chosen)
            self._label()
            self.control.update()
        current = self.chosen.get(key)
        return t.field(value="" if current is None else str(current), hint="-", mono=True, digits=True,
                       limit=len(str(top)), on_change=changed)

    def _stats(self, group: str, title: str, top: int, limit: str, total: int | None = None,
               note: str = "") -> ft.Control:
        values = self.chosen.setdefault(group, {})
        boxes, fields = [], []

        def changed(e, stat):
            raw = e.control.value.strip()
            if raw.isdigit() and int(raw) <= top:
                values[stat] = int(raw)
            else:
                values.pop(stat, None)
            t.mark_invalid(e.control, bool(raw) and stat not in values)
            if not values:
                self.chosen.pop(group, None)
            else:
                self.chosen[group] = values
            self._label()
            self.control.update()

        for stat in STAT_KEYS:
            box = t.field(value=str(values.get(stat, "")), hint="-", mono=True, expand=True,
                          digits=True, limit=3,
                          on_change=lambda e, stat=stat: changed(e, stat))
            fields.append(box)
            boxes.append(t.labeled_control(stat_label(stat), self._remember(group, box), expand=True))
        if not values:
            self.chosen.pop(group, None)
        title_row = ft.Row([t.text(tr('pokemon._e11f55', '{value0} ({value1})', value0=title, value1=limit), 12, t.MUTED, expand=True)])
        if note:
            title_row.controls.append(t.text(note, 11, t.FAINT))

        def max_all(e):
            for stat, box in zip(STAT_KEYS, fields):
                box.value = "31"
                values[stat] = 31
            self.chosen[group] = values
            self._label()
            self.control.update()

        if group == "ivs" and top == 31:
            title_row.controls.append(t.secondary_button(tr('pokemon.set_all_31_64b2c9', 'Set all 31'), max_all))
        stat_rows = ([ft.Row(boxes[i:i + 3], spacing=6) for i in range(0, len(boxes), 3)]
                     if t.compact else [ft.Row(boxes, spacing=6)])
        return ft.Column([title_row, *stat_rows], spacing=4)

    def _clear(self, e) -> None:
        self.chosen.clear()
        self.picker.show_sprite()
        species, self.loaded_for = self.loaded_for, None
        if species:
            self._load()
        self._label()
        self.control.update()

    def problem(self) -> str:
        """Why the options cannot be sent as they stand, or an empty string."""
        if self.total and sum(self.chosen.get("effort", {}).values()) > self.total:
            return tr('pokemon.evs_add_up_to_at_most_641daf', 'EVs add up to at most {value0}.', value0=self.total)
        return ""


NAME_LISTS = {"species": "species", "move": "moves", "item": "items", "ball": "balls",
              "ribbon": "ribbons", "bag": "bag"}     # the items a Sword/Shield gift may carry
EMPTY = "-"


class NamePicker:
    """A searchable list of the species, moves, items or balls a game has, by name; the value is the id."""

    def __init__(self, app, game: str, kind: str, value: str, on_change, optional: bool = True,
                 names: list[dict] | Callable[[], list[dict]] | None = None, only=None, hint: str = ""):
        """`names` replaces the PKHeX list, directly or through a loader run off the UI thread, for a
        game whose ids differ from it; `only` keeps the ids it holds."""
        self.app, self.game, self.kind, self.optional = app, game, NAME_LISTS[kind], optional
        self.names, self.only, self.hint = names, only, hint
        self.dropdown = t.dropdown([], None, on_select=lambda e: on_change("" if e.control.value == EMPTY
                                                                           else e.control.value),
                                   enable_filter=True, editable=True, menu_height=320,
                                   hint_text=tr('pokemon.loading_47d2a5', 'Loading...'), disabled=True)
        self.value = value
        self.dropdown.trailing_icon = PixelActivity(tr('pokemon.loading_names_f355e4', 'Loading names'))
        self.control = self.dropdown
        threading.Thread(target=self._load, daemon=True).start()

    def _load(self) -> None:
        try:
            names = self.names() if callable(self.names) else self.names
            if names is None:
                names = SERVICE.names(self.game, self.kind)
        except Exception:
            names = None
        if names is not None and self.only is not None:
            names = [n for n in names if int(n["id"]) in self.only]

        def show():
            self.dropdown.trailing_icon = t.pixel_icon("chevron-down", color=t.MUTED)
            if names is None:
                self.dropdown.hint_text = tr('pokemon.unavailable_ca1844', 'Unavailable')
            else:
                options = [ft.DropdownOption(key=str(n["id"]), text=n["name"]) for n in names]
                if self.optional:
                    options.insert(0, ft.DropdownOption(key=EMPTY, text=tr('pokemon.not_set_4895f7', 'Not set')))
                self.dropdown.options = options
                t.fit_search(self.dropdown)
                self.dropdown.value = str(self.value) if self.value else (EMPTY if self.optional else None)
                self.dropdown.hint_text = self.hint or tr('pokemon.search_49c266', 'Search')
                self.dropdown.disabled = False
            try:
                self.dropdown.update()
            except RuntimeError:  # A dynamic editor may have removed this picker while names loaded.
                pass
        self.app.ui(show)


# The Let's Go link code picker, in its order (pokeldn.lgpe.session.CODE_PICKER): national dex numbers
# for the sprites and the names shown under them.
CODE_SPECIES = (25, 133, 1, 4, 7, 16, 10, 19, 39, 50)
CODE_NAMES = (tr('pokemon.pikachu_a7c280', 'Pikachu'), tr('pokemon.eevee_2df869', 'Eevee'), tr('pokemon.bulbasaur_41c74c', 'Bulbasaur'), tr('pokemon.charmander_f438cb', 'Charmander'), tr('pokemon.squirtle_f1ac88', 'Squirtle'),
              tr('pokemon.pidgey_a04203', 'Pidgey'), tr('pokemon.caterpie_12e8a7', 'Caterpie'), tr('pokemon.rattata_302ab8', 'Rattata'), tr('pokemon.jigglypuff_1bbcc9', 'Jigglypuff'), tr('pokemon.diglett_44bf8b', 'Diglett'))
CODE_TILE = MINI + 2 * EDGE


class LinkCodePicker:
    """Let's Go's link code: three slots, each filled from the ten Pokemon of the console's picker.
    The value is the three English names, comma-separated, as `--code` takes them."""

    def __init__(self, app, value: str, on_change):
        self.app, self.on_change = app, on_change
        self.picks = parse_code(value)
        self.open: int | None = None
        self.slots = ft.Row(spacing=10)
        self.grid = ft.Column(spacing=6, visible=False, tight=True)
        self.control = ft.Column([self.slots, self.grid], spacing=12, tight=True)
        self._render(update=False)

    def _tile(self, index: int | None, label: str, on_click, selected: bool = False) -> ft.Control:
        # The name stays under the sprite: a sprite never downloaded shows only a placeholder.
        species = CODE_SPECIES[index] if index is not None else 0
        art = (Sprite(self.app, species, size=MINI).control if index is not None else
               ft.Container(t.pixel_icon("plus", color=t.FAINT), width=CODE_TILE, height=CODE_TILE,
                            alignment=ft.Alignment.CENTER, border=ft.Border.all(EDGE, t.DIVIDER),
                            border_radius=10))
        return ft.Container(
            ft.Column([art, t.text(label, 11, t.TEXT if index is not None else t.FAINT,
                                   max_lines=1, overflow=ft.TextOverflow.ELLIPSIS)],
                      spacing=4, tight=True, horizontal_alignment=ft.CrossAxisAlignment.CENTER),
            width=CODE_TILE + 28, padding=ft.Padding(4, 6, 4, 6), border_radius=10,
            bgcolor=t.SELECTED if selected else None, on_click=on_click, ink=True)

    def _render(self, update: bool = True) -> None:
        self.slots.controls = [
            self._tile(pick, CODE_NAMES[pick] if pick is not None else tr('pokemon.slot_5f798c', 'Slot {value0}', value0=n + 1),
                       lambda e, n=n: self._toggle(n), selected=self.open == n)
            for n, pick in enumerate(self.picks)]
        self.grid.visible = self.open is not None
        # Two rows of five, as the console lays its picker out.
        tiles = [] if self.open is None else [
            self._tile(i, name, lambda e, i=i: self._choose(i), selected=self.picks[self.open] == i)
            for i, name in enumerate(CODE_NAMES)]
        self.grid.controls = [ft.Row(tiles[r:r + 5], spacing=6) for r in range(0, len(tiles), 5)]
        if update:
            try:
                self.control.update()
            except RuntimeError:    # not on the page yet
                pass

    def _toggle(self, slot: int) -> None:
        self.open = None if self.open == slot else slot
        self._render()

    def _choose(self, index: int) -> None:
        self.picks[self.open] = index
        empty = [n for n, pick in enumerate(self.picks) if pick is None]
        self.open = empty[0] if empty else None
        self._render()
        self.on_change(code_value(self.picks))


def parse_code(value) -> list[int | None]:
    """The three slots of a saved `--code` value; a slot that does not read is empty."""
    parts = [p for p in str(value or "").split(",")][:3]
    picks: list[int | None] = []
    for part in parts + [""] * (3 - len(parts)):
        try:
            picks.append(code_picks([part, 0, 0])[0] if part.strip() else None)
        except ValueError:
            picks.append(None)
    return picks


def code_value(picks: list[int | None]) -> str:
    return ",".join(CODE_PICKER[p] if p is not None else "" for p in picks)
