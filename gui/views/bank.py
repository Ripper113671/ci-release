"""The bank: every Pokemon a trade brought in, and the way to trade one into another game
[pokeldn.app.bank, docs/gui.md, The bank]."""
from pokeldn.app.i18n import t as tr
import dataclasses
import os
import shutil
import threading

import flet as ft

from gui import drop, theme as t
from gui.views.games import MASCOTS, tool_role
from gui.views.pokemon import MINT_GAMES, PokemonPicker
from gui.views.sprites import MINI, SIZE, Sprite
from gui.views.widgets import open_folder, save_file
from gui.localization import (SERVICE, date_time, summary as localized_summary,
                              summary_lines, summary_text, translate)
from pokeldn import pokemon
from pokeldn.app import android, bank
from pokeldn.app.settings import GEN3
from pokeldn.app.catalog import GAMES

NAMES = {game.key: game.name for game in GAMES}
ALL = "all"
DEX = "dex"   # the Pokedex: every species a bank game holds, and whether the bank has one
STAT_KEYS = ("hp", "atk", "def", "spa", "spd", "spe")
INITIAL_BATCH = 60   # cards built before the first scroll; later batches follow the same size
SORTS = {"newest": lambda e: (-e.created, e.id), "oldest": lambda e: (e.created, e.id),
         "dex": lambda e: (e.species_id, -e.created), "name": lambda e: (e.summary.split(" · ")[0].casefold(), -e.created)}
ONLY = ("any", "shiny", "queued", "illegal")
DEX_ONLY = ("all", "have", "missing", "shiny")


def stat_label(key: str) -> str:
    """Resolve at draw time, so switching language does not need a restart."""
    return {"hp": tr('pokemon.hp_9449a7', 'HP'), "atk": tr('pokemon.atk_f231c4', 'Atk'),
            "def": tr('pokemon.def_fcc0fc', 'Def'), "spa": tr('pokemon.spa_099d09', 'SpA'),
            "spd": tr('pokemon.spd_08fc8c', 'SpD'), "spe": tr('pokemon.spe_80f7bc', 'Spe')}[key]


def trade_tools(game_key: str) -> list:
    """(tool, its offer field) for each trade tool of a game."""
    game = next(g for g in GAMES if g.key == game_key)
    return [(tool, field) for tool in game.tools if not tool.unavailable
            for field in tool.fields
            if field.kind == "pokemon" and field.queued and not field.events]


def game_icon(app, key: str, size: int = 20) -> ft.Control:
    """A game's mark, using the same mascot sprite as the Games list."""
    return Sprite(app, MASCOTS.get(key, 0), size=size).control


def _stats(values) -> dict:
    values = list(values or [])
    return {key: int(value) for key, value in zip(STAT_KEYS, values) if value is not None}


def editor_value(entry: bank.Entry, info: dict) -> dict:
    """The existing record as the full Pokemon editor's value.

    The picker normally receives a generated offer's form values.  A bank record only has its
    `.pk*` file, so the check reply supplies the same form values again.  Keeping the file itself
    means unchanged advanced fields are checked in place rather than regenerated unnecessarily.
    """
    details = info.get("details") or {}
    battle = info.get("battle") or {}
    options = {}
    for source, target in (("form_id", "form"), ("gender", "gender"),
                           ("ability_id", "ability"), ("ball_id", "ball")):
        value = info.get(source)
        if value is not None and not (target == "ball" and value == 0):
            options[target] = int(value)
    original_nature = details.get("original_nature_id")
    if original_nature is None:
        original_nature = info.get("nature_id")
    if original_nature is not None:
        options["nature"] = int(original_nature)
    if entry.game in MINT_GAMES and info.get("nature_id") is not None:
        options["stat_nature"] = int(info["nature_id"])
    if info.get("held_item_id"):
        options["held_item"] = int(info["held_item_id"])
    if info.get("move_ids"):
        options["moves"] = [int(move) for move in info["move_ids"]]
    if info.get("friendship") is not None:
        options["friendship"] = int(info["friendship"])
    if details.get("tera_original") is not None:
        options["tera"] = int(details["tera_original"])
    if battle.get("ivs"):
        options["ivs"] = _stats(battle["ivs"])
    if battle.get("effort"):
        options["effort"] = _stats(battle["effort"])
    if info.get("alpha_available"):
        options["alpha"] = bool(info.get("is_alpha"))
    moves = info.get("move_ids") or []
    pp_ups = info.get("move_pp_ups") or []
    if (info.get("pp_ups_available") and moves and len(pp_ups) >= len(moves)
            and all(int(n) == 3 for n in pp_ups[:len(moves)])):
        options["max_pp"] = True
    return {
        "file": entry.path,
        "species": int(info["species_id"]),
        "level": str(info.get("level", "")),
        "shiny": bool(info.get("shiny")),
        "nickname": info.get("nickname", "") if info.get("is_nicknamed") else "",
        "options": options,
        "summary": pokemon.summary(info, english=False),
        "legal": bool(info.get("legal")),
        "encounter": info.get("encounter", ""),
        "moves": info.get("moves", []),
        "findings": info.get("findings", []),
        "details": details,
        "home_tracker": info.get("home_tracker", ""),
        "mark": info.get("mark", ""),
        "mark_id": info.get("mark_id", ""),
        "form_id": int(info.get("form_id") or 0),
    }


class Tile:
    """One banked Pokemon in the grid, built once and repainted in place: a click redraws one tile, not the box."""

    def __init__(self, view, entry: bank.Entry, queued: bool):
        self.entry, self.queued = entry, queued
        self.check = ft.Container(left=2, top=2, bgcolor=t.BG, border_radius=4, visible=False)
        self.control = ft.Container(ft.Stack([
            Sprite(view.app, entry.species_id, entry.shiny, size=MINI).control,
            ft.Container(game_icon(view.app, entry.game, 16), right=0, bottom=0),
            ft.Container(t.pixel_icon("arrows-horizontal", size=12, color=t.BLUE), right=2, top=2, visible=queued),
            self.check,
        ]), padding=4, border_radius=14, tooltip=view._summary(entry),
            on_click=lambda e: view.click(entry.id), on_long_press=lambda e: view.pick(entry.id))

    def paint(self, active: bool, picking: bool, picked: bool) -> None:
        self.control.border = ft.Border.all(2, t.BLUE if active or picked else ft.Colors.TRANSPARENT)
        self.control.bgcolor = t.SELECTED if picked else None
        self.check.visible = picking
        self.check.content = t.pixel_icon("checkbox-on" if picked else "checkbox", size=18,
                                          color=t.BLUE if picked else t.MUTED)


class BankView:
    def __init__(self, app):
        self.app = app
        self.visible = False
        self.shown = ALL                  # the game whose Pokemon the grid shows
        self.items: list[bank.Entry] = []
        self.selected: str = ""           # an Entry.id
        self.target: str = ""             # the game chosen to send the selected Pokemon to
        self.routes: dict[str, dict] = {}   # Entry.id -> pokemon.Service.destinations
        self.battle: dict[str, dict] = {}   # Entry.id -> the helper's "battle": IVs, effort, stats, Showdown set
        self.info: dict[str, dict] = {}      # Entry.id -> localized check reply, for the display summary
        self.working = False
        self.tiles: dict[str, Tile] = {}
        self.picking = False              # several Pokemon are being chosen for one action
        self.picked: set[str] = set()
        self.picked_target = ""           # the game chosen to send the picked Pokemon to
        self.checking: set[str] = set()   # Entry.ids whose destinations PKHeX is reading
        self.load_token = 0                # invalidates an entry load when the page is left
        kept = app.settings.bank_view
        self.query = ""
        self.sort = kept.get("sort") if kept.get("sort") in SORTS else "newest"
        self.only = kept.get("only") if kept.get("only") in ONLY else "any"
        self.dex_names: dict[int, str] = {}   # species id -> name, every species one of the bank's games holds
        self.dex_only = kept.get("dex_only") if kept.get("dex_only") in DEX_ONLY else "all"
        self.queued: set[str] = set()       # bank.queued_ids, read once per render
        self.visible_count = INITIAL_BATCH   # only this many cards are created at a time
        self.total_shown = 0                 # all entries matching the current search and filters
        self.ordered: list[bank.Entry] | None = None
        self.rendered_ids: list[str] = []
        self.boxes = ft.ListView(spacing=2, padding=ft.Padding(8, 8, 8, 8), expand=True)
        # A batched grid: only the first page is built; scrolling appends the next page.
        self.grid = ft.GridView(max_extent=64, spacing=6, run_spacing=6, padding=ft.Padding(0, 0, 0, 24),
                                expand=True)
        self.grid.on_scroll = self._grid_scrolled
        self.dex = ft.GridView(max_extent=64, spacing=6, run_spacing=6, padding=ft.Padding(0, 0, 0, 24), expand=True)
        self.heading = t.text("", 12, t.MUTED)
        self.search = t.field(hint=tr('bank.search_by_name', 'Search'), on_change=self._search, expand=True)
        self.pick_button = t.secondary_button(tr('bank.select_several', 'Select'), lambda e: self._picking(not self.picking),
                                              "checkbox")
        self.actions = ft.Row(spacing=8, run_spacing=8, wrap=True, visible=False)
        self.detail = ft.Column(spacing=24, scroll=ft.ScrollMode.AUTO, expand=True)
        self.note = t.text("", 12, t.MUTED)
        self.load_more_label = t.text("", 11, t.MUTED)
        self.load_more_button = t.link_button(
            tr('bank.load_more', 'Load more'), lambda e: self._load_more())
        self.load_more = ft.Container(
            ft.Row([self.load_more_label, self.load_more_button], spacing=8,
                   alignment=ft.MainAxisAlignment.CENTER),
            padding=ft.Padding(0, 0, 0, 18), visible=False)
        self.create_button = t.secondary_button(
            tr('bank.create_pokemon', 'Create Pokemon'), self._create, "sparkles", expand=True)
        self.create_row = ft.Container(
            ft.Row([self.create_button], spacing=0),
            padding=ft.Padding(12, 0, 12, 8),
        )
        self.panes = t.Panes(
            (tr('bank.pane_boxes', 'Boxes'), "archive", t.panel(ft.Column([
                t.panel_header(tr('bank.bank_676c47', 'Bank'),
                               t.icon_button("plus", self._pick, tr('bank.import_a_file', 'Import Pokemon, a game save, a PKSM bank or a template pack')),
                               t.icon_button("folder", lambda e: open_folder(str(self._folder())),
                                             tr('bank.open_the_bank_folder_438a67', 'Open the bank folder')),
                               t.icon_button("refresh", lambda e: self._load_async(), tr('bank.refresh_0e9161', 'Refresh'))),
                t.fade(self.boxes),
            ], spacing=0, expand=True), width=t.SIDEBAR_WIDTH)),
            (tr('bank.pane_box', 'Box'), "package", drop.target(ft.Container(ft.Column([
                self.create_row,
                ft.Row([self.search], spacing=8),
                box_tools := ft.Column(spacing=8),
                dex_tools := ft.Row([
                    t.dropdown([("all", tr('bank.dex_all', 'Every species')),
                                ("have", tr('bank.dex_have', 'In the bank')),
                                ("missing", tr('bank.dex_missing', 'Missing')),
                                ("shiny", tr('bank.dex_no_shiny', 'No shiny yet'))], self.dex_only,
                               on_select=lambda e: self._dex_only(e.control.value)),
                ], spacing=8, visible=False),
                self.actions,
                ft.Container(self.heading, padding=ft.Padding(4, 0, 4, 0)),
                grid_box := t.fade(self.grid),
                self.load_more,
                dex_box := t.fade(self.dex),
            ], spacing=10, expand=True), padding=ft.Padding(0, 14, 0, 0), expand=True, border_radius=16),
                self._import, expand=True)),
            (tr('bank.pane_pokemon', 'Pokemon'), "user", t.panel(ft.Column([
                t.panel_header(tr('bank.pokemon_224642', 'Pokemon')),
                ft.Container(ft.Column([self.detail, self.note], spacing=8, expand=True),
                             padding=ft.Padding(18, 8, 18, 18), expand=True),
            ], spacing=0, expand=True), width=t.SESSION_WIDTH)))
        self.box_tools, self.dex_tools = box_tools, dex_tools
        self.sort_menu = t.dropdown([("newest", tr('bank.sort_newest', 'Newest first')),
                                     ("oldest", tr('bank.sort_oldest', 'Oldest first')),
                                     ("dex", tr('bank.sort_dex', 'Pokedex number')),
                                     ("name", tr('bank.sort_name', 'Name'))], self.sort,
                                    on_select=lambda e: self._sorted(e.control.value))
        self.only_menu = t.dropdown([("any", tr('bank.only_any', 'Every Pokemon')),
                                     ("shiny", tr('bank.only_shiny', 'Shiny')),
                                     ("queued", tr('bank.only_queued', 'Waiting to trade')),
                                     ("illegal", tr('bank.only_illegal', 'Not legal'))], self.only,
                                    on_select=lambda e: self._only(e.control.value))
        self.relayout()
        self.grid_box, self.dex_box = grid_box, dex_box   # the grids' fades: a hidden grid's fade would still fill
        self.control = self.panes.control
        self.panes.show(1, update=False)   # a phone opens on the box itself

    def enter(self, **_) -> None:
        self.visible = True
        self.routes.clear()     # the HOME tracker setting may have changed what a move gives
        self.info = {}          # the selected language may have changed while this view was away
        if self.picking and self.picked:
            self.refresh(update=False)
            self.app.ui(self._picked_changed)
            return
        self._load_async()

    def leave(self) -> None:
        self.visible = False
        self.load_token += 1

    @staticmethod
    def _folder():
        folder = bank.library()
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    # The listing

    def relayout(self) -> None:
        """Side by side, or on a phone each menu on its own row with Select under them: two menus and a
        button in a phone's width cut the menus' text."""
        if t.compact:
            self.box_tools.controls = [ft.Row([self.sort_menu]), ft.Row([self.only_menu]), ft.Row([self.pick_button])]
        else:
            self.box_tools.controls = [ft.Row([self.sort_menu, self.only_menu, self.pick_button], spacing=8)]

    def refresh(self, update: bool = True, items: list[bank.Entry] | None = None) -> None:
        self.items = bank.entries() if items is None else items
        if self.shown in NAMES and not any(entry.game == self.shown for entry in self.items):
            self.shown = ALL
        self.visible_count = INITIAL_BATCH
        self._invalidate_grid()
        held = {e.id for e in self.items}
        bank.prune(self.app.settings, held)
        if self.selected not in held:
            self.selected, self.target = "", ""
        self.picked &= held
        self.tiles = {key: tile for key, tile in self.tiles.items() if key in held}
        self.info = {key: value for key, value in getattr(self, "info", {}).items() if key in held}
        self.render_boxes()
        self.render_grid()
        self.render_detail()
        if update:
            self.control.update()

    def _load_async(self, select_id: str = "", note: tuple[str, str] | None = None) -> None:
        """Show the Bank shell immediately, then read and draw a large bank off the UI thread."""
        self.load_token += 1
        token = self.load_token
        self.items = []
        self.visible_count = INITIAL_BATCH
        self._invalidate_grid()
        self.boxes.controls = []
        self.grid.controls = []
        self.heading.value = tr('bank.loading_bank', 'Loading the Bank...')
        self.detail.controls = [t.text(tr('bank.loading_bank', 'Loading the Bank...'), 13, t.MUTED)]
        try:
            self.control.update()
        except RuntimeError:
            pass

        def work():
            try:
                items = bank.entries()
                problem = ""
            except OSError as error:
                items, problem = [], str(error)

            def done():
                if token != self.load_token or not self.visible:
                    return
                if problem:
                    self._say(tr('bank.could_not_read_bank', 'Could not read the Bank: {value0}',
                                 value0=translate(problem)), t.RED)
                    return
                if select_id:
                    self.selected, self.target = select_id, ""
                self.refresh(update=False, items=items)
                self.control.update()
                if select_id:
                    self.select(select_id)
                elif entry := self._entry():
                    threading.Thread(target=self._find_routes, args=(entry,), daemon=True).start()
                if note is not None:
                    self._say(*note)
            self.app.ui(done)
        threading.Thread(target=work, daemon=True).start()

    def render_boxes(self) -> None:
        counts = {key: sum(e.game == key for e in self.items) for key in NAMES}
        rows = [self._box(ALL, tr('bank.all_pokemon_fe268d', 'All Pokemon'), len(self.items), t.pixel_icon("package", color=t.MUTED))]
        held = len({e.species_id for e in self.items})
        rows.append(self._box(DEX, tr('bank.pokedex', 'Pokedex'),
                              f"{held} / {len(self.dex_names)}" if self.dex_names else held,
                              t.pixel_icon("book-open", color=t.MUTED)))
        rows += [self._box(key, NAMES[key], counts[key], game_icon(self.app, key, 28)) for key in NAMES if counts[key]]
        self.boxes.controls = rows

    def _box(self, key: str, label: str, count: int | str, icon: ft.Control) -> ft.Control:
        active = key == self.shown
        return ft.Container(ft.Row([
            ft.Container(icon, width=32, alignment=ft.Alignment.CENTER),
            t.text(label, 13, t.TEXT if active else t.SOFT, weight=ft.FontWeight.W_600, expand=True),
            t.text(str(count), 12, t.MUTED),
        ], spacing=10), padding=ft.Padding(8, 8, 10, 8), border_radius=12,
            bgcolor=t.SELECTED if active else None, on_click=lambda e, k=key: self._show(k))

    def _show(self, key: str) -> None:
        self.shown = key
        self.visible_count = INITIAL_BATCH
        self._invalidate_grid()
        if key == DEX and self.picking:
            self._picking(False)
        self.render_boxes()
        self.render_grid()
        self.control.update()
        if key == DEX and not self.dex_names:
            threading.Thread(target=self._load_dex, daemon=True).start()

    def _keep(self, name: str, key: str) -> None:
        setattr(self, name, key)
        self.app.settings.bank_view[name] = key
        self.app.settings.save()

    def _only(self, key: str) -> None:
        self._keep("only", key)
        self.visible_count = INITIAL_BATCH
        self._invalidate_grid()
        self.render_grid()
        self.control.update()

    def _search(self, e) -> None:
        self.query = e.control.value.strip().casefold()
        self.visible_count = INITIAL_BATCH
        self._invalidate_grid()
        self.render_grid()
        self.control.update()

    def _sorted(self, key: str) -> None:
        self._keep("sort", key)
        self.visible_count = INITIAL_BATCH
        self._invalidate_grid()
        self.render_grid()
        self.control.update()

    def _matches(self, entry: bank.Entry) -> bool:
        if self.only == "shiny" and not entry.shiny or self.only == "illegal" and entry.legal:
            return False
        if self.only == "queued" and entry.id not in self.queued:
            return False
        return self.shown in (ALL, entry.game) and (not self.query or self.query in self._haystack(entry))

    def _haystack(self, entry: bank.Entry) -> str:
        """What the search reads: the summary as shown and in English (species, nickname, nature, ability, ball),
        and the game it is in."""
        return " ".join((self._summary(entry), entry.summary, NAMES.get(entry.game, entry.game))).casefold()

    def _summary(self, entry: bank.Entry) -> str:
        """The bank keeps canonical English; show the game's display names once PKHeX has read them."""
        info = getattr(self, "info", {}).get(entry.id)
        return localized_summary(info) if info else summary_text(entry.summary)

    def _shown(self) -> list[bank.Entry]:
        return [e for e in self.items if self._matches(e)]

    def _grid_scrolled(self, e) -> None:
        """Append the next batch when the grid approaches its bottom edge."""
        if self.shown == DEX:
            return
        threshold = max(160, (getattr(e, "viewport_dimension", 0) or 0) * 0.75)
        remaining = (getattr(e, "max_scroll_extent", 0) or 0) - (getattr(e, "pixels", 0) or 0)
        if remaining <= threshold:
            self._load_more()

    def _load_more(self) -> None:
        if self.visible_count >= self.total_shown:
            return
        self.visible_count += INITIAL_BATCH
        self.render_grid()
        try:
            self.control.update()
        except RuntimeError:
            pass

    def render_grid(self) -> None:
        """Build the current batch, so a large bank creates only the cards it can show."""
        dex = self.shown == DEX
        queued = bank.queued_ids(self.app.settings)
        if queued != self.queued:
            self.queued = queued
            self.ordered = None
            self.rendered_ids = []
            self.grid.controls = []
        self.grid_box.visible, self.dex_box.visible = not dex, dex
        self.box_tools.visible, self.dex_tools.visible = not dex, dex
        self.load_more.visible = False
        if dex:
            self.render_dex()
            self.render_actions()
            return
        if self.ordered is None:
            self.ordered = sorted(self._shown(), key=SORTS[self.sort])
        ordered = self.ordered
        self.total_shown = len(ordered)
        visible = ordered[:self.visible_count]
        where = tr('bank.in_the_bank_f69744', 'in the bank') if self.shown == ALL else tr('bank.from_7f2df4', 'from {value0}', value0=NAMES[self.shown])
        self.heading.value = (tr('bank.pokemon_3a4d02', '{value0} Pokemon {value1}', value0=len(ordered), value1=where) if ordered else
                              tr('bank.nothing_matches', 'No Pokemon matches this search.') if (self.query or self.only != "any") and self.items else
                              tr('bank.the_bank_is_empty_every_pokemon_a_trade_brings_in_lands_e05ff4', 'The bank is empty. Every Pokemon a trade brings in lands here, from any game.')
                              + (tr('bank.drop_a_file_here', ' Drop a Pokemon file, game save, PKSM bank or template pack here to import what it holds.')
                                 if drop.AVAILABLE else ""))
        rendered_prefix = visible[:len(self.rendered_ids)]
        if [entry.id for entry in rendered_prefix] != self.rendered_ids:
            self.grid.controls = []
            self.rendered_ids = []
        new_entries = visible[len(self.rendered_ids):]
        self.grid.controls.extend(self._tile(e, e.id in self.queued) for e in new_entries)
        self.rendered_ids.extend(e.id for e in new_entries)
        self.load_more.visible = len(visible) < len(ordered)
        self.load_more_label.value = tr('bank.showing_count', '{visible} of {total} shown',
                                        visible=len(visible), total=len(ordered))
        self.render_actions()

    def _invalidate_grid(self) -> None:
        self.ordered = None
        self.rendered_ids = []
        self.grid.controls = []

    # The Pokedex

    def _load_dex(self) -> None:
        names: dict[int, str] = {}
        try:
            for key in NAMES:
                names.update({s["id"]: s["name"] for s in SERVICE.species(key)})
        except (OSError, pokemon.BuilderError) as error:
            message = str(error)
            self.app.ui(lambda: self._say(message, t.RED))
            return

        def done():
            self.dex_names = names
            if self.visible:
                self.render_boxes()
                self.render_grid()
                self.control.update()
        self.app.ui(done)

    def render_dex(self) -> None:
        """One cell per species: its sprite while the bank holds one, its number while it does not."""
        held: dict[int, list[bank.Entry]] = {}
        for entry in self.items:
            held.setdefault(entry.species_id, []).append(entry)
        shiny = {s for s, entries in held.items() if any(e.shiny for e in entries)}
        if not self.dex_names:
            self.heading.value = tr('bank.dex_loading', 'Reading the species of every game...')
            self.dex.controls = []
            return
        keep = {"all": lambda s: True, "have": lambda s: s in held, "missing": lambda s: s not in held,
                "shiny": lambda s: s not in shiny}[self.dex_only]
        self.heading.value = tr('bank.dex_heading', '{held} of {total} species in the bank, {shiny} of them shiny',
                                held=len(held.keys() & self.dex_names.keys()), total=len(self.dex_names),
                                shiny=len(shiny & self.dex_names.keys()))
        self.dex.controls = [self._dex_cell(s, name, held.get(s, []), s in shiny)
                             for s, name in sorted(self.dex_names.items())
                             if keep(s) and (not self.query or self.query in name.casefold())]

    def _dex_cell(self, species: int, name: str, entries: list[bank.Entry], shiny: bool) -> ft.Control:
        number = t.text(f"{species:04d}", 10, t.FAINT if entries else t.MUTED)
        if not entries:
            return ft.Container(ft.Column([number, t.text(name, 9, t.FAINT, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS)],
                                          spacing=2, horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                                          alignment=ft.MainAxisAlignment.CENTER),
                                padding=4, tooltip=name)
        tip = tr('bank.dex_cell_tip', '{name}: {count} in the bank', name=name, count=len(entries))
        return ft.Container(ft.Stack([
            Sprite(self.app, species, shiny, size=MINI).control,
            ft.Container(t.pixel_icon("sparkles", size=12, color=t.AMBER), right=2, top=2, visible=shiny),
            ft.Container(t.text(str(len(entries)), 10, t.SOFT, weight=ft.FontWeight.W_600), right=4, bottom=2,
                         visible=len(entries) > 1),
        ]), padding=4, border_radius=14, tooltip=tip, on_click=lambda e: self._find(name))

    def _dex_only(self, key: str) -> None:
        self._keep("dex_only", key)
        self.render_grid()
        self.control.update()

    def _find(self, name: str) -> None:
        """A held species opens the box searched for it."""
        self.query = name.casefold()
        self.search.value = name
        self._show(ALL)

    def _tile(self, entry: bank.Entry, queued: bool) -> ft.Control:
        tile = self.tiles.get(entry.id)
        if tile is None or tile.entry != entry or tile.queued != queued:
            tile = self.tiles[entry.id] = Tile(self, entry, queued)
        tile.control.tooltip = self._summary(entry)
        self._paint(entry.id)
        tile.control.visible = self._matches(entry)
        return tile.control

    def _paint(self, entry_id: str, update: bool = False) -> None:
        if tile := self.tiles.get(entry_id):
            tile.paint(entry_id == self.selected and not self.picking, self.picking, entry_id in self.picked)
            if update and tile.control.page:
                tile.control.update()

    # Several at once

    def click(self, entry_id: str) -> None:
        if not self.picking:
            self.select(entry_id)
            return
        self.picked ^= {entry_id}
        self._paint(entry_id, update=True)
        self.render_actions()
        self.actions.update()
        self._picked_changed()

    def pick(self, entry_id: str) -> None:
        """A long press starts choosing several, with that one chosen."""
        if not self.picking:
            self._picking(True)
        if entry_id not in self.picked:
            self.click(entry_id)

    def _picking(self, on: bool) -> None:
        self.picking = on
        self.picked.clear()
        self.picked_target = ""
        for key in self.tiles:
            self._paint(key)
        self.render_actions()
        self.render_detail()
        self.control.update()

    def _pick_all(self, on: bool) -> None:
        self.picked = {e.id for e in self._shown()} if on else set()
        for key in self.tiles:
            self._paint(key)
        self.render_actions()
        self.control.update()
        self._picked_changed()

    def _picked_changed(self) -> None:
        missing = [e for e in self.items if e.id in self.picked and e.id not in self.routes and e.id not in self.checking]
        self.checking.update(e.id for e in missing)
        if missing:
            threading.Thread(target=lambda: [self._find_routes(e) for e in missing], daemon=True).start()
        self.render_detail()
        self.detail.update()
        if self.picked:
            self.panes.show(2)

    def _picked_entries(self) -> list[bank.Entry]:
        shown = {e.id: n for n, e in enumerate(sorted(self.items, key=SORTS[self.sort]))}
        return sorted((e for e in self.items if e.id in self.picked), key=lambda e: shown[e.id])

    def render_picked(self) -> None:
        chosen = self._picked_entries()
        queued = bank.queued_ids(self.app.settings)
        free = [e for e in chosen if e.id not in queued]
        sprites = [Sprite(self.app, e.species_id, e.shiny, size=MINI).control for e in chosen[:24]]
        if len(chosen) > 24:
            sprites.append(ft.Container(t.text(f"+{len(chosen) - 24}", 12, t.MUTED), width=MINI, height=MINI,
                                        alignment=ft.Alignment.CENTER))
        controls = [ft.Column([
            t.text(tr('bank.picked_count', '{count} selected', count=len(chosen)), 15, weight=ft.FontWeight.W_600),
            ft.Row(sprites, spacing=4, run_spacing=4, wrap=True),
            *([t.text(tr('bank.picked_already_queued', '{count} already waiting to trade; they stay where they are.',
                         count=len(chosen) - len(free)), 12, t.MUTED)] if len(free) < len(chosen) else []),
        ], spacing=10)]
        if free:
            controls.append(t.section(tr('bank.send_them_to_a_game', 'Send them to a game'), self._picked_routes(free)))
        self.detail.controls = controls

    def _picked_routes(self, free: list[bank.Entry]) -> ft.Control:
        waiting = sum(e.id not in self.routes for e in free)
        if waiting:
            return t.badge(tr('bank.pkhex_is_checking_many', 'PKHeX is checking each game, {done} of {count}...',
                              done=len(free) - waiting, count=len(free)), t.BLUE, "refresh")
        rows = []
        for key in NAMES:
            fit = len(self._can_go(free, key))
            chosen = key == self.picked_target
            why = (tr('bank.none_can_go', 'None of them can go there.') if not fit else
                   tr('bank.all_can_go', 'All {count} can go', count=fit) if fit == len(free) else
                   tr('bank.some_can_go', '{fit} of {count} can go', fit=fit, count=len(free)))
            rows.append(ft.Container(ft.Row([
                game_icon(self.app, key, 24),
                ft.Column([t.text(NAMES[key], 13, t.TEXT if fit else t.FAINT, weight=ft.FontWeight.W_600),
                           t.text(why, 11, t.MUTED if fit else t.FAINT)], spacing=0, expand=True),
                t.pixel_icon("chevron-right", color=t.BLUE) if chosen else ft.Container(),
            ], spacing=10), padding=ft.Padding(8, 6, 8, 6), border_radius=10,
                bgcolor=t.SELECTED if chosen else None,
                on_click=(lambda e, k=key: self._choose_picked(k)) if fit else None))
        body = [ft.Column(rows, spacing=2)]
        if self.picked_target:
            going = self._can_go(free, self.picked_target)
            body.append(t.text(tr('bank.queue_them_for_a_trade', 'Queue them for a {game} trade (one Pokemon per trade):',
                                  game=NAMES[self.picked_target]), 12, t.MUTED))
            buttons = []
            for n, (tool, field) in enumerate(trade_tools(self.picked_target)):
                room = bank.room(self.app.settings, tool, field)
                label = (tr('bank.tool_queue_n', '{tool}: queue {count}', tool=tool.name, count=len(going))
                         if room is None else
                         tr('bank.tool_room', '{tool}: queue {count} ({free} free)',
                            tool=tool.name, count=min(room, len(going)), free=room) if room else
                         tr('bank.tool_full', '{tool}: queue full', tool=tool.name))
                buttons.append(t.button(label, lambda e, x=tool, f=field: self._send_picked(going, x, f),
                                        "arrows-horizontal", filled=n == 0, disabled=self.working or room == 0,
                                        tooltip=tool_role(tool)))
            body.append(ft.Row(buttons, spacing=8, wrap=True))
        return ft.Column(body, spacing=10)

    def _can_go(self, entries: list[bank.Entry], key: str) -> list[bank.Entry]:
        return [e for e in entries if self.routes.get(e.id, {}).get(key, {}).get("ok")]

    def _choose_picked(self, key: str) -> None:
        self.picked_target = key
        self.render_detail()
        self.detail.update()

    def _send_picked(self, going: list[bank.Entry], tool, field) -> None:
        game = self.picked_target
        room = bank.room(self.app.settings, tool, field)
        going = going if room is None else going[:room]
        self.working = True
        self._say(tr('bank.moving_many', 'Moving {count} to {game}...', count=len(going), game=NAMES[game]), t.BLUE)
        self.render_detail()
        self.detail.update()

        def work():
            sent, problems = 0, []
            for entry in going:
                try:
                    item = bank.offer(entry, game, self.app.settings.trainer(game))
                    problem = bank.enqueue(self.app.settings, tool, field, item)
                except (OSError, pokemon.BuilderError) as error:
                    problem = translate(str(error))
                if problem:
                    problems.append(f"{self._summary(entry).split(' · ')[0]}: {problem}")
                else:
                    sent += 1

            def done():
                self.working = False
                if problems:
                    self.render_grid()
                    self.render_detail()
                    self.control.update()
                    self._say(tr('bank.queued_some', '{sent} queued. {problems}', sent=sent,
                                 problems=" ".join(problems)), t.RED)
                    return
                self._picking(False)
                self.app.navigate("games", game=game, tool=tool.key)
            self.app.ui(done)
        threading.Thread(target=work, daemon=True).start()

    def render_actions(self) -> None:
        self.pick_button.content = tr('bank.done_selecting', 'Done') if self.picking else tr('bank.select_several', 'Select')
        self.actions.visible = self.picking
        if not self.picking:
            return
        count = len(self.picked)
        queued = bank.queued_ids(self.app.settings) & self.picked
        everything = count and count == len(self._shown())
        self.actions.controls = [
            ft.Container(t.text(tr('bank.picked_count', '{count} selected', count=count) if count else
                                tr('bank.pick_some', 'Click Pokemon to select them.'), 13, t.SOFT),
                         height=t.control_height(), alignment=ft.Alignment.CENTER_LEFT),
            t.secondary_button(tr('bank.select_none', 'Select none') if everything else tr('bank.select_all', 'Select all'),
                               lambda e: self._pick_all(not everything), "checkbox-on"),
            *([] if android.active() else [
                t.secondary_button(tr('bank.export_366489', 'Export'),
                                   lambda e: self.app.page.run_task(self._export_picked),
                                   "upload", disabled=not count)]),
            *([t.secondary_button(tr('bank.take_them_out', 'Take out of trades'), lambda e: self._dequeue_picked(),
                                  "close")] if queued else []),
            t.button(tr('bank.remove_c3812f', 'Remove'), lambda e: self._remove_picked(), "trash", color=t.RED,
                     disabled=not count),
        ]

    async def _export_picked(self) -> None:
        if android.active():
            return
        folder = await self.app.picker.get_directory_path(dialog_title=tr('bank.export_pokemon_0cfbf8', 'Export Pokemon'))
        if not folder:
            return
        chosen = [e for e in self.items if e.id in self.picked]
        try:
            for entry in chosen:
                name, extension = os.path.splitext(os.path.basename(entry.path))
                path, n = os.path.join(folder, name + extension), 1
                while os.path.exists(path):
                    n += 1
                    path = os.path.join(folder, f"{name} ({n}){extension}")
                shutil.copyfile(entry.path, path)
            self._say(tr('bank.exported_many', '{count} Pokemon exported to {folder}', count=len(chosen), folder=folder), t.MUTED)
        except OSError as error:
            self._say(str(error), t.RED)

    def _dequeue_picked(self) -> None:
        bank.dequeue(self.app.settings, *self.picked)
        self.render_grid()
        self.render_detail()
        self.control.update()

    def _remove_picked(self) -> None:
        chosen = [e for e in self.items if e.id in self.picked]
        if not chosen:
            return

        def done(e):
            bank.dequeue(self.app.settings, *(entry.id for entry in chosen))
            for entry in chosen:
                bank.remove(entry.id)
            self.app.page.pop_dialog()
            self.picking = False
            self.picked.clear()
            self.refresh()
            self._say(tr('bank.removed_many', '{count} Pokemon removed.', count=len(chosen)), t.MUTED)

        names = ", ".join(self._summary(e).split(" · ")[0] for e in chosen[:6]) + (", ..." if len(chosen) > 6 else "")
        self.app.page.show_dialog(t.dialog(
            title=t.text(tr('bank.remove_many_title', 'Remove {count} Pokemon?', count=len(chosen)), 18),
            content=t.text(tr('bank.remove_many_detail', '{names} are deleted from the bank on this computer. Export them first to keep files.',
                              names=names), 13, t.MUTED, width=380),
            actions=[t.button(tr('bank.cancel_19766e', 'Cancel'), lambda e: self.app.page.pop_dialog(), filled=False),
                     t.button(tr('bank.remove_c3812f', 'Remove'), done, color=t.RED)]))

    # The selected Pokemon

    def select(self, entry_id: str) -> None:
        previous = self.selected
        self.selected, self.target = entry_id, ""
        self.note.value = ""
        self._paint(previous, update=True)
        self._paint(entry_id, update=True)
        self.render_detail()
        self.detail.update()
        self.note.update()
        self.panes.show(2)
        entry = self._entry()
        if entry and entry.id not in self.routes:
            threading.Thread(target=self._find_routes, args=(entry,), daemon=True).start()

    def _entry(self) -> bank.Entry | None:
        return next((e for e in self.items if e.id == self.selected), None)

    def _find_routes(self, entry: bank.Entry) -> None:
        trainer = self.app.settings.trainer(entry.game)
        try:
            routes = bank.destinations(entry, trainer, service=SERVICE)
        except (OSError, pokemon.BuilderError) as error:
            routes = {key: {"ok": key == entry.game, "reason": str(error)} for key in NAMES}
        try:
            info = SERVICE.check_bytes(entry.game, bank.data(entry))
            battle = info.get("battle", {})
        except Exception:   # the battle card is optional; never lose the route results if it fails
            info = {}
            battle = {}

        def done():
            self.routes[entry.id] = routes
            self.battle[entry.id] = battle
            if info:
                if not hasattr(self, "info"):
                    self.info = {}
                self.info[entry.id] = info
            self.checking.discard(entry.id)
            if (tile := getattr(self, "tiles", {}).get(entry.id)) and tile.control.page:
                tile.control.tooltip = self._summary(entry)
                tile.control.update()
            if self.visible and (self.selected == entry.id or self.picking and entry.id in self.picked):
                self.render_detail()
                self.detail.update()
        self.app.ui(done)

    def render_detail(self) -> None:
        if self.picking and self.picked:
            self.render_picked()
            return
        entry = self._entry()
        if entry is None:
            self.detail.controls = [t.text(tr('bank.pick_a_pokemon_to_see_where_it_can_go_3b278b', 'Pick a Pokemon to see where it can go.'), 13, t.MUTED)]
            return
        head, rest = summary_lines(self._summary(entry))
        about = ft.Column([
            t.text(head, 15, weight=ft.FontWeight.W_600),
            t.text(rest, 12, t.MUTED),
            ft.Row([game_icon(self.app, entry.game),
                    t.text(tr('bank.source_is', 'Source: {value0}', value0=NAMES[entry.game]), 12, t.SOFT)],
                   spacing=6),
            t.text(tr('bank.banked_faf7b7', 'Banked {value0}', value0=date_time(entry.created)), 12, t.FAINT),
            t.badge(tr('bank.legal_4787ea', 'Legal'), t.GREEN, "checkbox-on") if entry.legal else
            t.badge(tr('bank.pkhex_finds_it_not_legal_58cc49', 'PKHeX finds it not legal'), t.AMBER, "warning-diamond"),
            *([t.badge(translate(warning), t.AMBER, "warning-diamond")]
              if (warning := pokemon.HOME_TRACKER_WARNINGS.get(entry.home_tracker)) else []),
        ], spacing=4, expand=True)
        controls = [ft.Row([Sprite(self.app, entry.species_id, entry.shiny, size=SIZE).control, about],
                           spacing=14, vertical_alignment=ft.CrossAxisAlignment.START)]
        queued = bank.queued(self.app.settings, entry.id)
        if queued:
            tools = {tool.key: tr('bank._54ef3b', '{value0} {value1}', value0=NAMES[g.key], value1=tool.name) for g in GAMES for tool in g.tools}
            controls.append(t.section(tr('bank.waiting_to_trade_4a46c7', 'Waiting to trade'), ft.Column([
                t.text(tr('bank.queued_in_it_leaves_the_bank_when_that_trade_completes_e6f058', 'Queued in {value0}. It leaves the bank when that trade completes.', value0=', '.join((tools.get(k, k) for k in queued))), 12, t.MUTED),
                ft.Row([t.secondary_button(tr('bank.open_the_trade_fdac5d', 'Open the trade'), lambda e: self._open(queued[0]), "play"),
                        t.secondary_button(tr('bank.take_it_out_5a1e31', 'Take it out'), lambda e: self._dequeue(entry), "close")],
                       spacing=8, wrap=True),
            ], spacing=10)))
        else:
            controls.append(t.section(tr('bank.send_it_to_a_game_da82fb', 'Send it to a game'), self._routes(entry)))
        if battle := self.battle.get(entry.id):
            controls.append(t.section(tr('bank.battle_set', 'Battle set'), self._battle(battle)))
        controls.append(ft.Row([
            *([] if queued else [t.secondary_button(tr('bank.edit_464c4f', 'Edit'), lambda e: self._edit(entry), "edit")]),
            t.secondary_button(tr('bank.duplicate', 'Duplicate'), lambda e: self._duplicate(entry), "copy"),
            t.secondary_button(tr('bank.export_366489', 'Export'), lambda e: self.app.page.run_task(self._export, entry), "upload"),
            t.secondary_button(tr('bank.remove_c3812f', 'Remove'), lambda e: self._remove(entry), "trash"),
        ], spacing=8, wrap=True))
        self.detail.controls = controls

    def _battle(self, battle: dict) -> ft.Control:
        effort = {"evs": tr('bank.evs', 'EVs'), "avs": tr('bank.avs', 'AVs'), "gvs": tr('bank.gvs', 'GVs')}
        columns = [("", [stat_label(key) for key in STAT_KEYS]), (tr('bank.ivs', 'IVs'), battle["ivs"]),
                   (effort[battle["effort_kind"]], battle["effort"]), (tr('bank.stat', 'Stat'), battle["stats"])]
        table = ft.Row([ft.Column([t.text(head, 11, t.MUTED, weight=ft.FontWeight.W_600),
                                   *(t.text(str(v), 12, t.SOFT if n == 0 else t.TEXT) for v in values)],
                                  spacing=4, width=56 if n == 0 else 44,
                                  horizontal_alignment=ft.CrossAxisAlignment.START if n == 0 else ft.CrossAxisAlignment.END)
                        for n, (head, values) in enumerate(columns)], spacing=12)
        return ft.Column([table, t.secondary_button(
            tr('bank.copy_as_showdown_set', 'Copy as a Showdown set'),
            lambda e: self.app.page.run_task(self.app.copy, battle["showdown"]), "copy")], spacing=12)

    def _routes(self, entry: bank.Entry) -> ft.Control:
        routes = self.routes.get(entry.id)
        if routes is None:
            return t.badge(tr('bank.pkhex_is_checking_each_game_8c9f63', 'PKHeX is checking each game...'), t.BLUE, "refresh")
        rows = []
        for key in NAMES:
            route = routes.get(key, {"ok": False, "reason": ""})
            ok, chosen = route["ok"], key == self.target
            lines = translate(route["reason"]).split("\n")
            warning = pokemon.HOME_TRACKER_WARNINGS.get(route.get("home_tracker", "")) if ok else None
            why = lines[0] + (tr('bank.more_86f3b0', ' (+{value0} more)', value0=len(lines) - 1) if len(lines) > 1 else "") if not ok else (
                tr('bank.its_own_game_6e5aee', 'Its own game') if key == entry.game else translate(warning) if warning else tr('bank.moves_as_home_would_move_it_5731e1', 'Moves as HOME would move it'))
            rows.append(ft.Container(ft.Row([
                game_icon(self.app, key, 24),
                ft.Column([t.text(NAMES[key], 13, t.TEXT if ok else t.FAINT, weight=ft.FontWeight.W_600),
                           t.text(why, 11, t.AMBER if warning else t.MUTED if ok else t.FAINT, max_lines=1,
                                  overflow=ft.TextOverflow.ELLIPSIS)], spacing=0, expand=True),
                t.pixel_icon("chevron-right", color=t.BLUE) if chosen else ft.Container(),
            ], spacing=10), padding=ft.Padding(8, 6, 8, 6), border_radius=10,
                bgcolor=t.SELECTED if chosen else None, tooltip=None if ok else route["reason"],
                on_click=(lambda e, k=key: self._choose(k)) if ok else None))
        body = [ft.Column(rows, spacing=2)]
        if self.target:
            buttons = [t.button(tool.name, lambda e, x=tool, f=field: self._send(entry, x, f),
                                "arrows-horizontal", filled=n == 0, disabled=self.working,
                                tooltip=tool_role(tool))
                       for n, (tool, field) in enumerate(trade_tools(self.target))]
            body.append(t.text(tr('bank.queue_it_for_a_trade_a3f68e', 'Queue it for a {value0} trade:', value0=NAMES[self.target]), 12, t.MUTED))
            body.append(ft.Row(buttons, spacing=8, wrap=True))
        return ft.Column(body, spacing=10)

    def _choose(self, key: str) -> None:
        self.target = key
        self.render_detail()
        self.detail.update()

    def _send(self, entry: bank.Entry, tool, field) -> None:
        self.working = True
        self._say(tr('bank.moving_it_to_38b799', 'Moving it to {value0}...', value0=NAMES[self.target]), t.BLUE)
        self.render_detail()
        self.detail.update()
        game = self.target

        def work():
            try:
                item = bank.offer(entry, game, self.app.settings.trainer(game))
                problem = bank.enqueue(self.app.settings, tool, field, item)
            except (OSError, pokemon.BuilderError) as error:
                problem = translate(str(error))

            def done():
                self.working = False
                if problem:
                    self._say(problem, t.RED)
                    self.render_detail()
                    self.detail.update()
                    return
                self.app.navigate("games", game=game, tool=tool.key)
            self.app.ui(done)
        threading.Thread(target=work, daemon=True).start()

    def _open(self, tool_key: str) -> None:
        game = next((g for g in GAMES for tool in g.tools if tool.key == tool_key), None)
        if game is None:
            self._say(tr('bank.trade_unavailable', 'That trade is no longer available.'), t.AMBER)
            return
        self.app.navigate("games", game=game.key, tool=tool_key)

    def _dequeue(self, entry: bank.Entry) -> None:
        bank.dequeue(self.app.settings, entry.id)
        self.render_grid()
        self.render_detail()
        self.control.update()

    def _create(self, e=None) -> None:
        """Open the full editor with its source game selected here, in the Bank."""
        BankPokemonDialog(self).show()

    def _edit(self, entry: bank.Entry) -> None:
        self._say(tr('bank.reading_it_dda821', 'Reading it...'), t.BLUE)

        def work():
            try:
                data = bank.data(entry)
                info = SERVICE.check_bytes(entry.game, data)
                owner = SERVICE.owner(entry.game, data)
                problem = ""
            except (OSError, pokemon.BuilderError) as error:
                info, owner, problem = {}, {}, translate(str(error))

            def done():
                self._say(problem, t.RED)
                if not problem:
                    BankPokemonDialog(self, entry, info, owner).show()
            self.app.ui(done)
        threading.Thread(target=work, daemon=True).start()

    def edited(self, entry: bank.Entry) -> None:
        self.routes.pop(entry.id, None)
        self.refresh()
        self.select(entry.id)
        self._say(tr('bank.saved_pkhex_checks_again_where_it_can_go_e19eb7', 'Saved. PKHeX checks again where it can go.'), t.MUTED)

    async def _export(self, entry: bank.Entry) -> None:
        extension = os.path.splitext(entry.path)[1][1:]
        path = await save_file(
            self.app.picker,
            dialog_title=tr('bank.export_pokemon_0cfbf8', 'Export Pokemon'),
            file_name=os.path.basename(entry.path),
            file_type=ft.FilePickerFileType.CUSTOM,
            allowed_extensions=[extension], src_bytes=bank.data(entry),
            on_error=lambda error: self.app.ui(lambda: self._say(str(error), t.RED)))
        if not path:     # a browser or a phone's web view saved src_bytes itself
            return
        path += "" if path.lower().endswith(f".{extension}") else f".{extension}"
        try:
            with open(path, "wb") as out:
                out.write(bank.data(entry))
            self._say(tr('bank.exported_to_58eb1e', 'Exported to {value0}', value0=path), t.MUTED)
        except OSError as error:
            self._say(str(error), t.RED)

    def _duplicate(self, entry: bank.Entry) -> None:
        try:
            copy = bank.duplicate(entry)
        except OSError as error:
            self._say(str(error), t.RED)
            return
        self.refresh()
        self.select(copy.id)

    def _remove(self, entry: bank.Entry) -> None:
        def done(e):
            bank.dequeue(self.app.settings, entry.id)
            bank.remove(entry.id)
            self.app.page.pop_dialog()
            self.refresh()

        self.app.page.show_dialog(t.dialog(
            title=t.text(tr('bank.remove_this_pokemon_81b928', 'Remove this Pokemon?'), 18),
            content=t.text(tr('bank.is_deleted_from_the_bank_on_this_computer_export_it_fir_c61b92', '{value0} is deleted from the bank on this computer. Export it first to keep a file.', value0=self._summary(entry).split(' · ')[0]), 13, t.MUTED, width=380),
            actions=[t.button(tr('bank.cancel_19766e', 'Cancel'), lambda e: self.app.page.pop_dialog(), filled=False),
                     t.button(tr('bank.remove_c3812f', 'Remove'), done, color=t.RED)]))

    # Importing

    async def _pick(self, e) -> None:
        files = await self.app.picker.pick_files(dialog_title=tr('bank.import_pokemon_eed048', 'Import Pokemon'), allow_multiple=True)
        self._import([file.path for file in files or () if file.path])

    def _import(self, paths: list[str]) -> None:
        """Bank what each file holds, off the page's thread; the files are only read [bank.import_file]."""
        if self.working or not paths:
            return
        self.working = True
        trainers = {key: self.app.settings.trainer(key) for key in NAMES}

        def work():
            done, failed = [], []
            for n, path in enumerate(paths, 1):
                self.app.ui(lambda n=n, path=path: self._say(
                    tr('bank.reading_f1029d', 'Reading {value0}', value0=os.path.basename(path)) + (tr('bank.of_91ec22', ' ({value0} of {value1})', value0=n, value1=len(paths)) if len(paths) > 1 else "")
                    + "...", t.BLUE))
                try:
                    done.append(bank.import_file(path, trainers))
                except (OSError, pokemon.BuilderError) as error:
                    failed.append(tr('bank._6a7768', '{value0}: {value1}',
                                     value0=os.path.basename(path), value1=translate(str(error))))

            def finish():
                self.working = False
                self._say("", t.MUTED)
                self.refresh()
                ImportDialog(self.app, done, failed, self.refresh).show()
            self.app.ui(finish)
        threading.Thread(target=work, daemon=True).start()

    def _say(self, text: str, color: str) -> None:
        self.note.value, self.note.color = text, color
        try:
            self.note.update()
        except RuntimeError:
            pass


class BankPokemonDialog:
    """Create or rebuild a Pokemon inside the Bank with the full source-game editor."""

    def __init__(self, view: BankView, entry: bank.Entry | None = None, info: dict | None = None,
                 owner: dict | None = None):
        self.view = view
        self.entry = entry
        self.trainer = ({
            "ot": str(owner.get("ot", "")), "tid": int(owner.get("tid", 0)),
            "sid": int(owner.get("sid", 0)), "language": int(owner.get("language", 2)),
            "gender": int(owner.get("gender", 0)),
        } if entry is not None and owner is not None else None)
        self.source = entry.game if entry else (
            view.shown if view.shown in NAMES else "swsh" if "swsh" in NAMES else next(iter(NAMES)))
        self.saving = False
        self.message = t.text("", 12, t.MUTED)
        self.source_control = t.dropdown(
            [(game.key, game.name) for game in GAMES],
            self.source,
            on_select=self._source_changed,
            disabled=entry is not None,
        )
        self.editor_slot = ft.Container()
        self.picker = None
        self.dialog = None
        self.cancel_button = t.secondary_button(
            tr('bank.cancel_19766e', 'Cancel'), lambda e: self.close())
        self._install_picker(editor_value(entry, info) if entry else {})

        source = t.labeled_control(
            tr('bank.source_series', 'Source series'), self.source_control, expand=True)
        intro = t.text(
            tr('bank.source_series_detail',
               'Choose the game this Pokemon comes from, then edit its complete record here.'),
            12, t.MUTED)
        content = ft.Container(
            ft.Column([
                ft.Row([source], spacing=8),
                intro,
                self.message,
                self.editor_slot,
            ], spacing=10, tight=True, scroll=ft.ScrollMode.AUTO),
            width=None if t.compact else 640,
            height=520 if t.compact else 680,
        )
        title = (tr('bank.create_pokemon_title', 'Create Pokemon') if entry is None
                 else tr('bank.edit_pokemon_title', 'Edit Pokemon'))
        self.dialog = t.dialog(
            title=t.text(title, 18, weight=ft.FontWeight.W_600),
            content=content,
            actions=[
                self.cancel_button,
                self.picker.build_button,
            ],
        )
        self.picker.build_button.content = tr('bank.save_to_bank', 'Save to Bank')
        self.picker.on_saved = self._saved

    def _install_picker(self, value: dict) -> None:
        old = self.picker
        if old is not None:
            # The old control is leaving the dialog; keep its async callbacks from touching the new one.
            old.on_saved = None
        version = self.view.app.settings.version(self.source) if self.source == "frlg" else ""
        self.picker = PokemonPicker(self.view.app, self.source, value, lambda _: None, version=version,
                                    trainer=self.trainer, preserve_details=self.entry is not None)
        self.picker.options.reveal()
        self.picker.build_button.content = tr('bank.save_to_bank', 'Save to Bank')
        self.picker.on_saved = self._saved
        self.editor_slot.content = self.picker.control
        if self.dialog is not None:
            self.dialog.actions = [
                self.cancel_button,
                self.picker.build_button,
            ]
            try:
                self.dialog.update()
            except RuntimeError:
                pass

    def _source_changed(self, e) -> None:
        if self.entry is not None or self.saving:
            return
        source = e.control.value
        if source not in NAMES or source == self.source:
            return
        self.source = source
        self.message.value, self.message.color = "", t.MUTED
        self._install_picker({})
        try:
            self.editor_slot.update()
        except RuntimeError:
            pass

    def show(self) -> None:
        self.view.app.page.show_dialog(self.dialog)

    def close(self) -> None:
        self.saving = True
        self.view.app.page.pop_dialog()

    def _saved(self) -> None:
        if self.saving or self.picker is None or not self.picker.value.get("file"):
            return
        self.saving = True
        self.message.value = tr('bank.saving_to_bank', 'Saving to the Bank...')
        self.message.color = t.BLUE
        self.cancel_button.disabled = True
        self.picker._set_build_disabled(True)
        try:
            self.dialog.update()
        except RuntimeError:
            pass
        value = dict(self.picker.value)
        source = self.source

        def work():
            try:
                info = SERVICE.check(source, value["file"])
                if not info.get("legal"):
                    raise pokemon.BuilderError(info.get("problems") or info.get("report")
                                               or tr('pokemon.not_legal_c66729', 'Not legal'))
                if self.entry is not None:
                    ribbons = {
                        str(ribbon["id"]): int(ribbon["value"])
                        for ribbon in SERVICE.ribbons(source, value["file"])
                        if int(ribbon.get("value") or 0)
                    }
                    info = SERVICE.check(source, value["file"], {
                        "ribbons": ribbons,
                        "mark": str(value.get("mark_id", "")),
                    })
                    if not info.get("legal"):
                        raise pokemon.BuilderError(info.get("problems") or info.get("report")
                                                   or tr('pokemon.not_legal_c66729', 'Not legal'))
                    value["file"] = SERVICE.keep(source, info)
                saved = (bank.replace(self.entry, source, value["file"], info)
                         if self.entry is not None else
                         bank.deposit(source, value["file"], info))
                problem = ""
            except (OSError, pokemon.BuilderError) as error:
                saved, problem = None, translate(str(error))

            def done():
                if problem:
                    self.saving = False
                    self.message.value = tr('bank.not_saved_0c5892',
                                            'Not saved: {value0}', value0=problem)
                    self.message.color = t.RED
                    self.cancel_button.disabled = False
                    self.picker._set_build_disabled(False)
                    try:
                        self.dialog.update()
                    except RuntimeError:
                        pass
                    return
                self.close()
                if saved is None:
                    self.view._load_async()
                    self.view._say(tr('bank.already_in_the_bank_0dd815',
                                      'Already in the bank'), t.AMBER)
                    return
                self.view.routes.pop(saved.id, None)
                self.view.battle.pop(saved.id, None)
                self.view.info.pop(saved.id, None)
                self.view.shown = saved.game
                self.view._load_async(saved.id, note=(
                    tr('bank.saved_to_bank', 'Saved to the Bank.'), t.MUTED))
            self.view.app.ui(done)
        threading.Thread(target=work, daemon=True).start()


class ImportDialog:
    """One row per Pokemon found, grouped by file: its sprite, where it was, and whether it was banked."""

    @staticmethod
    def states():
        return {
            "banked": (tr('bank.banked_c89116', 'Banked'), "check", t.GREEN),
            "already": (tr('bank.already_in_the_bank_0dd815', 'Already in the bank'), "copy", t.MUTED),
            "gone": (tr('bank.imported_before', 'Imported before'), "repeat", t.MUTED),
            "refused": (tr('bank.not_imported_a37f7e', 'Not imported'), "warning-diamond", t.AMBER),
        }

    def __init__(self, app, done: list[bank.Imported], failed: list[str], banked=None):
        self.app, self.banked = app, banked or (lambda: None)
        states = self.states()
        counts = {state: sum(r.count(state) for r in done) for state in states}
        summary = [t.chip(tr('bank._54ef3b', '{value0} {value1}', value0=counts[s], value1=label.lower()), icon, color)
                   for s, (label, icon, color) in states.items() if counts[s] and s != "banked"]
        self.states = states
        if failed:
            summary.append(t.chip(tr('bank.file_unreadable_0fd8f4', '{value0} file{value1} unreadable', value0=len(failed), value1='s' if len(failed) > 1 else ''), "close", t.RED))
        groups: list[ft.Control] = [self._file(result) for result in done]
        groups += [self._unreadable(line) for line in failed]
        note = (tr('bank.template_records_are_rebuilt_with_the_game_trainer_when_sent_8b2d6f',
                   "Template records are checked and rebuilt with the game's trainer when you send them.")
                if any(result.template for result in done) else
                tr('bank.pkhex_checks_every_pokemon_your_files_are_not_changed_da3f29',
                   'PKHeX checks every Pokemon. Your files are not changed.'))
        self.dialog = t.dialog(
            title=t.text(tr('bank.pokemon_banked_b85a56', '{value0} Pokemon banked', value0=counts['banked']) if counts["banked"] else tr('bank.nothing_new_to_bank_566ae1', 'Nothing new to bank'), 18),
            content=ft.Column([
                *([ft.Row(summary, spacing=6, wrap=True, run_spacing=6)] if summary else []),
                ft.Column(groups, spacing=18, scroll=ft.ScrollMode.AUTO, tight=True,
                          horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
                          height=None if sum(len(r.pokemon) for r in done) + len(failed) < 6 else 440),
                t.text(note, 12, t.FAINT),
            ], spacing=16, tight=True, width=520),
            actions=[t.button(tr('bank.close_7d9eb7', 'Close'), lambda e: app.page.pop_dialog())])

    def show(self) -> None:
        self.app.page.show_dialog(self.dialog)

    def _file(self, result: bank.Imported) -> ft.Control:
        head = ft.Row([t.pixel_icon("save" if result.save else "file", size=18, color=t.MUTED),
                       t.text(result.name, 13, weight=ft.FontWeight.W_600, expand=True,
                              max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                       t.text(translate(result.save.replace(", ", " · ")), 12, t.FAINT)],
                      spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER)
        shown = result.pokemon[:30]
        rows = [self._pokemon(p, result.path) for p in shown] or [
            ft.Container(t.text(tr('bank.no_pokemon_in_this_file_bf95cd', 'No Pokemon in this file.'), 12, t.MUTED), padding=12)]
        if len(result.pokemon) > len(shown):
            rows.append(t.text(tr('bank.and_more_pokemon_87f0e5', '… and {value0} more Pokemon',
                                  value0=len(result.pokemon) - len(shown)), 12, t.MUTED))
        return ft.Column([head, ft.Container(ft.Column(rows, spacing=2), bgcolor=t.CARD, border_radius=14,
                                             padding=ft.Padding(6, 6, 12, 6))], spacing=8, tight=True,
                         horizontal_alignment=ft.CrossAxisAlignment.STRETCH)

    def _pokemon(self, found: bank.ImportedPokemon, path: str = "") -> ft.Control:
        label, icon, color = self.states[found.state]
        if found.state == "gone":
            found = dataclasses.replace(
                found, detail=tr('bank.imported_before_detail', 'Traded or removed since'))
        about = [t.text(translate(found.species) or tr('bank.unknown_pokemon_40e13e', 'Unknown Pokemon'), 13, t.TEXT if found.state != "refused" else t.SOFT,
                        weight=ft.FontWeight.W_600)]
        if found.where:
            about.append(t.text(translate(found.where), 11, t.FAINT))
        if found.detail:
            detail = " · ".join(translate(part) for part in found.detail.split(" · "))
            about.append(t.text(detail, 11, t.AMBER if found.state == "refused" else t.MUTED,
                                max_lines=2, overflow=ft.TextOverflow.ELLIPSIS, tooltip=detail))
        status = [ft.Container(game_icon(self.app, found.game, 18), tooltip=tr('bank.kept_as_a_pokemon_8c187f', 'Kept as a {value0} Pokemon', value0=NAMES[found.game]))
                  ] if found.game and found.state != "refused" else []
        status.append(t.chip(label, icon, color))
        if found.state == "gone" and path and found.key:
            status.append(t.secondary_button(
                tr('bank.import_again', 'Import again'),
                lambda e: self._again(row, found, path), "repeat"))
        row = ft.Container(ft.Row([
            ft.Container(Sprite(self.app, found.species_id, found.shiny, size=MINI).control,
                         opacity=0.45 if found.state == "refused" else 1),
            ft.Column(about, spacing=1, expand=True, tight=True),
            ft.Row(status, spacing=6, tight=True, vertical_alignment=ft.CrossAxisAlignment.CENTER),
        ], spacing=12, vertical_alignment=ft.CrossAxisAlignment.CENTER), padding=ft.Padding(0, 4, 0, 4))
        return row

    def _again(self, row: ft.Container, found: bank.ImportedPokemon, path: str) -> None:
        """Bank one remembered record again, then redraw only its row."""
        row.disabled = True
        t.update_own(row)
        trainers = {key: self.app.settings.trainer(key) for key in NAMES}

        def work():
            try:
                back = bank.import_again(path, found.key, trainers)
            except (OSError, pokemon.BuilderError) as error:
                back = dataclasses.replace(found, state="refused",
                                           detail=str(error).splitlines()[0])

            def finish():
                fresh = self._pokemon(
                    back or dataclasses.replace(found, state="refused", detail=""), path)
                row.content, row.disabled = fresh.content, False
                row.update()
                self.banked()
            self.app.ui(finish)
        threading.Thread(target=work, daemon=True).start()

    @staticmethod
    def _unreadable(line: str) -> ft.Control:
        name, _, why = line.partition(": ")
        return ft.Column([
            ft.Row([t.pixel_icon("file", size=18, color=t.MUTED), t.text(name, 13, weight=ft.FontWeight.W_600)],
                   spacing=8),
            ft.Container(t.badge(translate(why), t.RED, "close"), bgcolor=t.CARD, border_radius=14, padding=14),
        ], spacing=8, tight=True, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)


NONE = "-"


class EditDialog:
    """What a player could change in the game itself: nickname, level (only up), moves and held item. PKHeX
    checks the result, and a legal Pokemon is never saved illegal [pokeldn.app.bank.edit]."""

    def __init__(self, view: BankView, entry: bank.Entry, info: dict, moves: list[dict], items: list[dict]):
        self.view, self.entry, self.info = view, entry, info
        self.nickname = t.field(value=info["nickname"], hint=info["species"], expand=True,
                                limit=10 if entry.game in GEN3 else 12)
        self.level = t.field(value=str(info["level"]), mono=True, width=90, digits=True, limit=3)
        move_options = [(NONE, tr('bank.none_dc937b', 'None'))] + [(str(n["id"]), n["name"]) for n in moves]
        known = (list(info["move_ids"]) + [0] * 4)[:4]
        self.pp_ups_available = bool(info.get("pp_ups_available"))
        self.max_pp_requested = False
        self.known_moves = list(known)
        self.move_data = {int(n["id"]): n for n in moves}
        self.move_pp = (list(info.get("move_pp", [])) + [0] * 4)[:4]
        self.move_pp_ups = (list(info.get("move_pp_ups", [])) + [0] * 4)[:4]
        self.moves, self.pp_labels, move_controls = [], [], []
        for slot, move in enumerate(known):
            box = t.dropdown(move_options, str(move) if move else NONE, enable_filter=True, editable=True,
                             menu_height=320, on_select=lambda e, n=slot: self._move_changed(n))
            label = t.text("", 11, t.MUTED)
            self.moves.append(box)
            self.pp_labels.append(label)
            move_controls.append(ft.Column([box, label], spacing=1, expand=True))
        self.max_pp_button = (t.secondary_button(tr('pokemon.pp_max', 'Max PP'), self._maximize)
                              if self.pp_ups_available else None)
        move_label = ft.Row([t.text(tr('bank.moves_26c84a', 'Moves'), 11, t.MUTED),
                             *([self.max_pp_button] if self.max_pp_button else [])],
                            spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER)
        moves_section = ft.Column([move_label, ft.Row(move_controls[:2], spacing=6),
                                   ft.Row(move_controls[2:], spacing=6)], spacing=4)
        self._show_pp()
        self.alpha = (t.switch(bool(info.get("is_alpha")), self._alpha_changed)
                      if info.get("alpha_available") else None)
        alpha_section = (t.labeled_control(tr('pokemon.alpha', 'Alpha'), self.alpha)
                         if self.alpha else None)
        self.item = t.dropdown([(NONE, tr('bank.nothing_67e1bc', 'Nothing'))] + [(str(n["id"]), n["name"]) for n in items],
                               str(info["held_item_id"]) if info["held_item_id"] else NONE,
                               enable_filter=True, editable=True, menu_height=320)
        self.message = t.text("", 12, t.MUTED)
        self.save = t.button(tr('bank.save_1509f5', 'Save'), self._save, "save")
        self.dialog = t.dialog(
            title=t.text(tr('bank.edit_44b87f', 'Edit {value0}', value0=info['species']), 18),
            content=ft.Column([
                ft.Row([t.labeled_control(tr('bank.nickname_d720f6', 'Nickname'), self.nickname, expand=True),
                        t.labeled_control(tr('bank.level_170930', 'Level'), self.level)], spacing=10),
                moves_section,
                *([alpha_section] if alpha_section else []),
                t.labeled_control(tr('bank.held_item_6af4a4', 'Held item'), self.item),
                t.text(tr('bank.only_what_the_game_itself_lets_a_player_change_pkhex_ch_363411', 'Only what the game itself lets a player change. PKHeX checks every edit; one that would make it not legal is refused.'), 12, t.FAINT),
                self.message,
            ], spacing=14, tight=True, width=420),
            actions=[t.button(tr('bank.cancel_19766e', 'Cancel'), lambda e: view.app.page.pop_dialog(), filled=False), self.save])

    def show(self) -> None:
        self.view.app.page.show_dialog(self.dialog)

    def _pp_text(self, slot: int) -> str:
        value = self.moves[slot].value
        if not value or value == NONE:
            return ""
        try:
            move = int(value)
        except (TypeError, ValueError):
            return ""
        found = self.move_data.get(move, {})
        base = int(found.get("pp") or 0)
        if not base:
            return ""
        ups = int(self.move_pp_ups[slot])
        if self.max_pp_requested and found.get("pp_up", True):
            ups = 3
        maximum = base * (5 + ups) // 5
        current = (maximum if self.max_pp_requested or move != self.known_moves[slot]
                   else min(int(self.move_pp[slot]), maximum))
        return tr('pokemon.pp_value', 'PP {value0}/{value1}', value0=current, value1=maximum)

    def _show_pp(self) -> None:
        for slot, label in enumerate(self.pp_labels):
            label.value = self._pp_text(slot)

    def _move_changed(self, slot: int) -> None:
        self.pp_labels[slot].value = self._pp_text(slot)
        try:
            self.dialog.update()
        except (AttributeError, RuntimeError):
            pass

    def _maximize(self, e) -> None:
        self.max_pp_requested = True
        self._show_pp()
        try:
            self.dialog.update()
        except (AttributeError, RuntimeError):
            pass

    def _alpha_changed(self, e) -> None:
        try:
            self.dialog.update()
        except (AttributeError, RuntimeError):
            pass

    def _changes(self) -> dict | str:
        info, fields = self.info, {}
        nickname = self.nickname.value.strip()
        if nickname != info["nickname"]:
            fields["nickname"] = nickname
        level = self.level.value.strip()
        if not level.isdigit() or not info["level"] <= int(level) <= 100:
            return tr('bank.the_level_goes_from_to_100_f53f78', 'The level goes from {value0} to 100.', value0=info['level'])
        if int(level) != info["level"]:
            fields["level"] = int(level)
        moves = [int(box.value) for box in self.moves if box.value and box.value != NONE]
        if not moves:
            return tr('bank.it_needs_at_least_one_move_7a18ff', 'It needs at least one move.')
        if len(set(moves)) < len(moves):
            return tr('bank.a_move_appears_twice_d477e7', 'A move appears twice.')
        if moves != list(info["move_ids"]):
            fields["moves"] = moves
        item = 0 if self.item.value in (None, NONE) else int(self.item.value)
        if item != info["held_item_id"]:
            fields["held_item"] = item
        if self.max_pp_requested:
            fields["max_pp"] = True
        if self.alpha is not None and bool(self.alpha.value) != bool(info.get("is_alpha")):
            fields["alpha"] = bool(self.alpha.value)
        return fields

    def _say(self, text: str, color: str) -> None:
        self.message.value, self.message.color = text, color
        self.dialog.update()

    def _save(self, e) -> None:
        fields = self._changes()
        if isinstance(fields, str):
            self._say(fields, t.RED)
            return
        if not fields:
            self.view.app.page.pop_dialog()
            return
        self.save.disabled = True
        self._say(tr('bank.pkhex_is_checking_it_e51442', 'PKHeX is checking it...'), t.BLUE)

        def work():
            try:
                bank.edit(self.entry, fields)
                problem = ""
            except (OSError, pokemon.BuilderError) as error:
                problem = str(error)

            def done():
                if problem:
                    self.save.disabled = False
                    self._say(tr('bank.not_saved_0c5892', 'Not saved: {value0}', value0=problem), t.RED)
                    return
                self.view.app.page.pop_dialog()
                self.view.edited(self.entry)
            self.view.app.ui(done)
        threading.Thread(target=work, daemon=True).start()
