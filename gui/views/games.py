import asyncio
import os
import shlex
import threading
import time
from pathlib import Path

import flet as ft

from gui import drop
from gui.app import keys_problem
from pokeldn import console_trainer, panel, progress
from pokeldn.app import bank, command, raid_rewards, failure, events_gallery, gift_builder, received, runner
from pokeldn.swsh import raid as swsh_raid, raid_event as swsh_raid_event
from pokeldn.sv import raid_event as raid_events
from gui import theme as t
from pokeldn.app.catalog import GAMES, Field, Game, Tool
from pokeldn.app.introspect import flags_of
from pokeldn.app.paths import SESSION
from pokeldn.app.settings import VERSIONS, trainer_target
from pokeldn.app.sprite_forms import display_form
from gui.views.event_gifts import EventGiftPicker, EventGiftQueue
from gui.views.pokemon import NAME_LISTS, LinkCodePicker, NamePicker, OfferEditor, OfferQueue, PokemonPicker, stat_label
from gui.views.raid_event import FOLDED, RaidEventPicker
from gui.views.encounter import EncounterPicker
from gui.views.raid_partners import RaidPartnersPicker
from gui.views.raid_seed import RaidSeedPicker
from gui.views.lair_seed import LairSeedPicker
from gui.views.rewards import RewardPicker
from gui.views.reward_boss import RewardBossFinder
from gui.views.gifts import GiftBuilder
from gui.views.panels import card_control
from gui.views.sprites import MINI, Sprite
from gui.views.trainer import TrainerHeader
from gui.views.widgets import CodeBlock, DigitCode, Log, PathField, open_folder
from gui.localization import SERVICE, summary as pokemon_summary, summary_lines, summary_text, translate
from pokeldn.app.i18n import help_text, t as tr

EMPTY = "-"   # a dropdown option cannot carry an empty key
WAIT_HINT = 60
RETRY_DELAY, RETRIES = 15, 3
SETTLE_S = 0.25   # a pause in typing that saves the settings and redraws the session panel
# The Tera Raid host's event fields (pokeldn/app/catalog.py) and the context fields an event narrows.
RAID_EVENT, RAID_DEN, RAID_CATCH = "--raid-event", "--raid-event-group", "--raid-catch-normal"
RAID_TOOLS = ("sv-raid-host", "sv-raid-join")
SWSH_RAID_TOOLS = ("swsh-raid-host", "swsh-raid-join")
REWARD_DEN_KEYS = ("--raid-boss", "--raid-gigantamax")   # a Max Raid's den follows its boss
RAID_BOSS, GIGANTAMAX, EVENT_BOSS, REWARDS = "--raid-boss", "--raid-gigantamax", "--raid-version", "--raid-reward"
WANTED_REWARD = "#wanted-reward"
RAID_CONTEXT = {"--raid-version": ("version", "violet"), "--raid-map": ("map_name", "paldea"),
                "--raid-progress": ("progress", "4star"), "--raid-content": ("content", "standard")}
ADVANCED_NOTE = (tr('games.the_tested_defaults_work_for_most_players_change_these__1815f2', 'The tested defaults work for most players. Change these only when a guide or a bug report asks you to. A value set here overrides the Basic tab.'))
def version_names() -> dict[str, str]:
    return {
        "firered": tr('settings.game_firered', 'FireRed'),
        "leafgreen": tr('settings.game_leafgreen', 'LeafGreen'),
        "pikachu": tr('settings.game_pikachu', "Let's Go Pikachu"),
        "eevee": tr('settings.game_eevee', "Let's Go Eevee"),
        "sword": tr('settings.game_sword', 'Sword'),
        "shield": tr('settings.game_shield', 'Shield'),
        "bd": tr('settings.game_brilliant_diamond', 'Brilliant Diamond'),
        "sp": tr('settings.game_shining_pearl', 'Shining Pearl'),
        "pla": tr('settings.game_legends_arceus', 'Legends Arceus'),
        "scarlet": tr('settings.game_scarlet', 'Scarlet'),
        "violet": tr('settings.game_violet', 'Violet'),
        "za": tr('settings.game_legends_z_a', 'Legends Z-A'),
    }


def tool_icon(tool: Tool):
    if "circle" in tool.key:
        return "users"
    # "Trade (Host)" and "Mystery Gift - Simulated" take their kind's icon.
    return ("line-gift" if "gift" in tool.key else
            "line-raid" if "raid" in tool.key else "line-trade")


def tool_role(tool: Tool) -> str:
    """Who looks for whom, said from the console's side."""
    if tool.key.endswith("-host"):
        return tr('games.your_console_joins_pokeldn_269e96', 'Your console joins PKFORGE')
    if tool.key.endswith("-join"):
        return tr('games.pokeldn_joins_your_console_7e1f2f', 'PKFORGE joins your console')
    return ""


GROUP_ACCENT = {"games.group_trade": "#3B82F6", "games.group_raid": "#F5C451",
                "games.group_union": "#A78BFA", "games.group_gift": "#3DDC97"}
GAME_BG, GAME_PANEL, GAME_PANEL_2 = "#06070A", "#10141B", "#151A23"
GAME_TEXT, GAME_MUTED, GAME_DIM = "#E8EDF6", "#9AA5B6", "#78828F"
GAME_BLUE, GAME_BLUE_LIGHT, GAME_AMBER = "#3B82F6", "#60A5FA", "#F5C451"
GAME_LINE = ft.Colors.with_opacity(0.075, "#FFFFFF")
GAME_LINE_STRONG = ft.Colors.with_opacity(0.14, "#FFFFFF")


def game_chip(label: str, tone: str = "muted", small: bool = False) -> ft.Container:
    colors = {"muted": (GAME_MUTED, GAME_LINE_STRONG, ft.Colors.with_opacity(0.045, "#FFFFFF")),
              "blue": ("#CFE2FF", ft.Colors.with_opacity(0.34, GAME_BLUE),
                       ft.Colors.with_opacity(0.12, GAME_BLUE)),
              "green": ("#9DF0C8", ft.Colors.with_opacity(0.3, "#3DDC97"),
                        ft.Colors.with_opacity(0.09, "#3DDC97"))}
    ink, border, fill = colors.get(tone, colors["muted"])
    return ft.Container(t.text(label, 10.5 if small else 11, ink, weight=ft.FontWeight.W_500),
                        padding=ft.Padding(6, 1, 6, 1) if small else ft.Padding(8, 2, 8, 2),
                        border=ft.Border.all(1, border),
                        border_radius=5 if small else 999, bgcolor=fill)


def game_card(content: ft.Control, padding=0, radius: float = 10) -> ft.Container:
    return ft.Container(content, padding=padding, border_radius=radius,
                        gradient=ft.LinearGradient(colors=[GAME_PANEL_2, GAME_PANEL]),
                        border=ft.Border.all(1, GAME_LINE), clip_behavior=ft.ClipBehavior.ANTI_ALIAS)


def game_hot(number: int, color: str = GAME_BLUE) -> ft.Container:
    return ft.Container(t.text(str(number), 11, "#FFFFFF", weight=ft.FontWeight.W_700,
                               font_family=t.MONO, text_align=ft.TextAlign.CENTER),
                        width=22, height=22, border_radius=11, bgcolor=color,
                        alignment=ft.Alignment.CENTER)


def game_button(label: str, on_click=None, disabled: bool = False) -> ft.Button:
    return ft.Button(
        label, on_click=on_click, disabled=disabled, height=t.control_height(), elevation=0,
        style=ft.ButtonStyle(
            bgcolor={ft.ControlState.DISABLED: "#1B2432", ft.ControlState.DEFAULT: "#2563EB"},
            color={ft.ControlState.DISABLED: "#77839A", ft.ControlState.DEFAULT: "#FFFFFF"},
            shape=ft.RoundedRectangleBorder(radius=8), padding=ft.Padding(14, 7, 14, 7),
            side={ft.ControlState.DISABLED: ft.BorderSide(1, "#26313F"),
                  ft.ControlState.DEFAULT: ft.BorderSide(1, ft.Colors.with_opacity(0.6, GAME_BLUE_LIGHT))},
            text_style=t.text_style(size=13, weight=ft.FontWeight.W_600)))


def tool_group(tool: Tool) -> str:
    """The business group a tool belongs to in the Games list."""
    if "circle" in tool.key:
        return "games.group_union"
    if "raid" in tool.key:
        return "games.group_raid"
    if "gift" in tool.key:
        return "games.group_gift"
    return "games.group_trade"


def tool_tag(tool: Tool) -> str:
    if "gift" in tool.key:
        return tr('games.simulated_tag', 'Simulated') if tool.key.endswith("-host") else \
            tr('games.mystery_gift_tag_13db6c', 'Mystery Gift')
    if "circle" in tool.key:
        return tr('games.union_circle_tag_5d7a21', 'Union Circle')
    if tool.key.endswith("-host"):
        return tr('games.host_tag_5a984f', 'Host')
    if tool.key.endswith("-join"):
        return tr('games.join_tag_9dcdae', 'Join')
    return ""


def tool_chips(tool: Tool) -> list[str]:
    group = tool_group(tool)
    if group == "games.group_union":
        detail = (tr('games.up_to_9_999_999_bp_5d7a21', 'Up to 9,999,999 BP')
                  if tool.key == "sv-circle-join" else
                  tr('games.25_legendaries_5d7a21', '25 legendaries')
                  if tool.key == "sv-circle-quests-join" else
                  tr('games.crafted_wild_encounters_5d7a21', 'Crafted wild encounters'))
        return [tr('games.union_circle_tag_5d7a21', 'Union Circle'), detail]
    if group == "games.group_raid":
        return [tr('games.switch_local_chip_f50450', 'Switch local'),
                tr('games.up_to_three_chip_181b31', 'Up to 3')]
    if group == "games.group_gift":
        simulated = tool.key.endswith("-host")
        return [tr('games.sent_by_trade_chip_d61f69', 'Sent by trade') if simulated else
                tr('games.game_aware_chip_392316', 'Game-aware')]
    if tool.key.endswith("-host"):
        return [tr('games.local_wireless_chip_36c8c5', 'Local wireless'),
                tr('games.host_chip_93a9e7', 'Host')]
    return [tr('games.room_code_chip_3d01e8', '6-digit code')]


def group_name(group: str) -> str:
    """Resolve the label when drawn, not at import: a language pack selected at launch must be used."""
    if group == "games.group_trade":
        return tr('games.group_trade', 'Local Trade')
    if group == "games.group_union":
        return tr('games.group_union', 'Union Circle')
    if group == "games.group_raid":
        return tr('games.group_raid', 'Tera Raid')
    if group == "games.group_gift":
        return tr('games.group_gift', 'Mystery Gift')
    return group


def game_of(view) -> str:
    """-> the shown game's key; a raid view without one is Scarlet/Violet's."""
    return getattr(getattr(view, "game", None), "key", "sv")


def is_sv_raid_tool(tool) -> bool:
    """Whether the tool is one of Scarlet/Violet's two Tera Raid pages."""
    return getattr(tool, "key", "") in RAID_TOOLS


def is_swsh_raid_tool(tool) -> bool:
    """Whether the tool is one of Sword/Shield's two Max Raid pages."""
    return getattr(tool, "key", "") in SWSH_RAID_TOOLS


def is_raid_tool(tool) -> bool:
    """Whether the tool has one PKFORGE-controlled Pokemon rather than a trade queue."""
    return is_sv_raid_tool(tool) or is_swsh_raid_tool(tool)


def is_offer_field(tool: Tool, field: Field) -> bool:
    """A Pokemon field that is traded or sent, rather than a raid boss chosen as a setting."""
    return field.kind == "pokemon" and not (getattr(tool, "key", "") == "swsh-raid-host"
                                            and field.key == RAID_BOSS)


def missing_offer_field(tool: Tool, values: dict) -> Field | None:
    """The first required Pokemon field that has no built file yet."""
    for field in tool.fields:
        if field.kind != "pokemon" or not command.applies(field, tool, values):
            continue
        entries = command.offers(command.value_of(field, values))[:field.queue] or [{}]
        if not field.required and len(entries) == 1:
            continue
        for entry in entries:
            path = entry.get("file", "")
            if not path or not os.path.isfile(path):
                return field
    return None


def raid_pokemon_short(value) -> str:
    """The one Raid Pokemon as 'Species · Lv.level', or the empty choice."""
    current = command.offers(value)
    entry = current[0] if current and current[0].get("file") else {}
    parts = entry.get("summary", "").split(" · ") if entry.get("summary") else []
    name = summary_text(parts[0]) if parts else tr('games.raid_no_pokemon_7c8d9e', 'No Pokemon selected')
    level = next((part.removeprefix("level ") for part in parts if part.startswith("level ")), "")
    return name + (f" · Lv.{level}" if level else "")


def forget_unremembered(tool_values: dict, catalog: list[Game]) -> None:
    """Empties each field that is not `remembered` in the stored tool values, at launch."""
    for tool in (tool for game in catalog for tool in game.tools):
        for field in tool.fields:
            if not field.remembered:
                tool_values.get(tool.key, {}).get("values", {}).pop(field.key, None)


def translated_card(card: dict) -> dict:
    """A built-in run's English `[panel]` card in the selected pack's words."""
    return {**card, "title": translate(card["title"]),
            "chips": [(translate(label), value) for label, value in card["chips"]],
            "lines": [[translate(part) for part in line] if isinstance(line, list) else translate(line)
                      for line in card["lines"]]}


MASCOTS = {"frlg": 6, "lgpe": 25, "swsh": 889, "bdsp": 483, "pla": 493, "sv": 1007, "za": 718,
           "rse": 383}   # each game's box mascot, as the row's mark


class GamesView:
    def __init__(self, app):
        self._settling: threading.Timer | None = None
        self.app = app
        self.catalog = GAMES
        self.game: Game = self.catalog[0]
        self.tool: Tool = self.game.tools[0]
        self.page = "overview"
        self.tab = "basic"
        self.raid_page = False
        self.gift_page = False
        self.raid_pokemon_open = None
        self.raid_advanced_open = False
        self.inline_pickers: dict[str, PokemonPicker] = {}
        self.search = ""
        self.game_query = ""
        self.sprites: dict[str, Sprite] = {}   # a species field's key -> the sprite on its card
        self.visible = False
        # The Tera Raid host's Raid event card is unfolded while its event is in use (show_raid_event).
        self.raid_event_open = False
        # Its Raid NPC partners card only folds: the choice stays in force (show_raid_partners). The
        # width its cards last had lets a redraw start on the columns that fit.
        self.raid_partners_open = False
        self.raid_partners_width = 0
        self.raid_partners = None              # the card shown, whose level follows Our Pokemon
        self.editor = None                     # the standalone Pokemon editor, while its page is open
        self.locks = []                        # (field, switch, note) the chosen gift can lock (command.locked)
        # The override of a boss a save catches once starts unchecked at every launch.
        for stored in app.settings.tool_values.values():
            stored.get("values", {}).pop(RAID_CATCH, None)
            self.raid_event_open = self.raid_event_open or bool(stored.get("values", {}).get(RAID_EVENT))
        forget_unremembered(app.settings.tool_values, self.catalog)
        self.tree = ft.ListView(spacing=3, padding=ft.Padding(12, 2, 12, 12), expand=True)
        self.game_search = t.field(value="", hint=tr('games.search_games_c67f99', 'Search games'),
                                   prefix_icon=ft.Container(t.pixel_icon("search", color=GAME_DIM),
                                                            width=40, alignment=ft.Alignment.CENTER),
                                   on_change=self._game_search_changed)
        self.compact_game = t.dropdown([], self.game.key, on_select=self._compact_game_changed)
        self.summary = t.text("", 12, t.MUTED, text_align=ft.TextAlign.CENTER)
        self.page_head = ft.Container()
        self.cards = ft.Column(spacing=t.GAP, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
        self.game_count = t.text("", 11, GAME_DIM, font_family=t.MONO)
        self.run_panel = ft.Column(spacing=t.GAP, visible=False)    # show_run_cards
        self.session = SessionPanel(app, self)
        # Overview is the designed workbench itself; tool pages alone use the floating toolbar.
        self.body = ft.ListView([self.page_head, self.run_panel, self.cards],
                                spacing=18, padding=ft.Padding(22, 20, 22, 32), expand=True)
        self.tabs = ft.Container()
        self.back_button = t.icon_button("arrow-left", lambda e: self.go_back(),
                                         tr('games.back_to_overview_250248', 'Back to overview'))
        self.breadcrumb = t.text("", 12, t.MUTED, expand=True)
        self.toolbar = ft.Row([self.back_button, self.breadcrumb, self.tabs], spacing=8,
                              vertical_alignment=ft.CrossAxisAlignment.CENTER)
        self.toolbar_host = ft.Container(t.notch(self.toolbar), top=0, left=0, right=0,
                                         visible=False)
        center = ft.Stack([
            t.fade(self.body, 48),
            self.toolbar_host,
        ], expand=True)
        if t.compact:   # a phone: the workspace or Session, one at a time
            workspace = t.panel(ft.Column([t.panel_header(tr('games.workspace_e9da88', 'Workspace')),
                                            ft.Row([self.compact_game]), center], spacing=8, expand=True))
            self.panes = t.Panes(
                (tr('games.workspace_e9da88', 'Workspace'), "gamepad", workspace),
                (tr('games.pane_session', 'Session'), "play", self.session.control),
            )
            self.panes.on_show = lambda index: self.session.flush() if index == 1 else None
            self.control = self.panes.control
        else:           # games left, the current workspace centre and widest, Session right
            games_head = ft.Container(ft.Row([
                t.text(tr('games.game_list_a4c107', 'Game list'), 12, GAME_MUTED,
                       weight=ft.FontWeight.W_700),
                self.game_count,
            ], alignment=ft.MainAxisAlignment.SPACE_BETWEEN), padding=ft.Padding(16, 14, 16, 8))
            games_pane = ft.Container(ft.Column([
                games_head,
                ft.Container(self.game_search, padding=ft.Padding(12, 0, 12, 8)),
                t.fade(self.tree),
            ], spacing=0, expand=True), width=240, bgcolor=ft.Colors.with_opacity(0.55, "#090C11"),
                border=ft.Border(right=ft.BorderSide(1, GAME_LINE)))
            center = ft.Container(center, expand=True)
            self.session.control.expand = None
            self.session.control.width = 350
            self.control = ft.Row([games_pane, center, self.session.control], spacing=0, expand=True,
                                  vertical_alignment=ft.CrossAxisAlignment.STRETCH)
        self.select(self.game, self.tool, update=False)
        self.show_overview(update=False)

    def enter(self, game: str = "", tool: str = "", **_) -> None:
        """`game` and `tool` are catalog keys: the bank opens the trade it queued a Pokemon for."""
        self.visible = True
        chosen = next(((g, x) for g in self.catalog for x in g.tools if g.key == game and x.key == tool), None)
        if chosen:   # once the view is back on the page: a list rebuilt off it shows empty
            self.app.ui(lambda: self.select(*chosen))
        else:
            wanted = next((g for g in self.catalog if g.key == game), None)
            if wanted is not None:
                self.game, self.tool = wanted, wanted.tools[0]
            self.app.ui(lambda: self.show_overview())
        self.session.refresh(update=False)
        self.app.check_if_unknown()

    def leave(self) -> None:
        self.visible = False

    # State

    def _game_search_changed(self, e) -> None:
        self.game_query = (e.control.value or "").strip().lower()
        self.render_tree()
        self.tree.update()

    def _compact_game_changed(self, e) -> None:
        game = next((game for game in self.catalog if game.key == e.control.value), None)
        if game is not None:
            self.show_game(game)

    def available_groups(self, game: Game) -> tuple[str, ...]:
        """The non-empty task groups in their fixed product order."""
        groups = {tool_group(tool) for tool in game.tools}
        return tuple(group for group in ("games.group_trade", "games.group_union",
                                         "games.group_raid", "games.group_gift")
                     if group in groups)

    def show_game(self, game: Game) -> None:
        self.game = game
        self.tool = next((tool for tool in game.tools if tool_group(tool) == "games.group_trade"
                          and tool.key.endswith("-host")), game.tools[0])
        self.tab, self.search = "basic", ""
        self.show_overview()

    def overview_head(self) -> ft.Control:
        slots, entries = self.session.offered_slots(), self.session.offered_entries()
        first = slots[0] if slots else None
        title = [t.text(self.game.name, 22, GAME_TEXT, weight=ft.FontWeight.W_700)]
        if entries:
            title.append(game_chip(tr('games.session_active_ff78b4', 'Session active'), "green"))
        head = ft.Row([
            ft.Row(title, spacing=8, wrap=True, expand=True,
                   vertical_alignment=ft.CrossAxisAlignment.CENTER),
            game_button(tr('games.edit_pokemon_939274', 'Edit Pokemon'),
                        lambda e: self.show_editor(*first) if first else None, disabled=not first),
        ], spacing=16, vertical_alignment=ft.CrossAxisAlignment.START)
        self.trainer_header = TrainerHeader(
            self.app, self.game.key,
            versions=VERSIONS.get(self.game.key, ()),
            version_labels=version_names(),
            on_version=self._pick_trainer_version,
            on_changed=self._trainer_changed)
        return ft.Container(ft.Column([head, self.trainer_header.control], spacing=12, tight=True),
                            padding=ft.Padding(0, 8, 0, 4))

    def tool_page_head(self, tool: Tool) -> ft.Control:
        return ft.Container(ft.Column([
            t.text(self.game.short, 10.5, GAME_DIM, weight=ft.FontWeight.W_600, font_family=t.MONO),
            ft.Row([t.text(tool.name, 22, GAME_TEXT, weight=ft.FontWeight.W_700),
                    *( [game_chip(tool_tag(tool))] if tool_tag(tool) else [] )], spacing=8,
                   vertical_alignment=ft.CrossAxisAlignment.CENTER),
            t.text(tool.summary, 12.5, GAME_MUTED),
        ], spacing=5, tight=True), padding=ft.Padding(0, 8, 0, 4))

    def raid_page_head(self) -> ft.Control:
        """A compact Tera Raid head: the title, Host/Join and Back; the mode says the rest."""
        host = self.tool.key == "sv-raid-host"
        title = self.tool.name.split(" (", 1)[0].split("（", 1)[0]

        def mode(key: str, label: str) -> ft.Container:
            on = (key == "sv-raid-host") == host
            return ft.Container(t.text(label, 11.5, "#FFFFFF" if on else GAME_MUTED,
                                       weight=ft.FontWeight.W_600),
                                padding=ft.Padding(13, 7, 13, 7), border_radius=7,
                                bgcolor=GAME_BLUE if on else None,
                                on_click=lambda e, k=key: self.switch_raid(k))

        modes = ft.Container(ft.Row([
            mode("sv-raid-host", tr('games.raid_host_mode_1e3a4b', 'Host')),
            mode("sv-raid-join", tr('games.raid_join_mode_2f5c6d', 'Join')),
        ], spacing=2, tight=True), padding=2, border_radius=9,
            bgcolor=ft.Colors.with_opacity(0.05, "#FFFFFF"),
            border=ft.Border.all(1, GAME_LINE))
        info = t.text(title, 22, GAME_TEXT, weight=ft.FontWeight.W_700)
        actions = ft.Row([modes, t.secondary_button(
            tr('games.raid_back_to_games_5c8d9e', 'Back to games'),
            lambda e: self.show_overview(), "arrow-left")], spacing=8, wrap=True,
            vertical_alignment=ft.CrossAxisAlignment.CENTER)
        if t.compact:
            content = ft.Column([info, actions], spacing=10,
                                horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
        else:
            info.expand = True
            content = ft.Row([info, actions], spacing=16,
                             vertical_alignment=ft.CrossAxisAlignment.START)
        return ft.Container(content, padding=ft.Padding(0, 2, 0, 4))

    def switch_raid(self, key: str) -> None:
        tool = next((tool for tool in self.game.tools if tool.key == key), None)
        if tool is not None:
            self.select(self.game, tool)

    def gift_page_head(self) -> ft.Control:
        """The design's Mystery Gift page head."""
        info = ft.Column([
            t.text(tr('games.gift_crumb_6d7e8f', 'Games / {value0} / Mystery Gift',
                      value0=self.game.name), 10.5, GAME_DIM, font_family=t.MONO),
            t.text(tr('games.gift_eyebrow', 'MYSTERY GIFT'), 10.5, GAME_DIM, weight=ft.FontWeight.W_600,
                   font_family=t.MONO),
            ft.Row([
                t.text(tr('games.gift_title_7e8f9a', 'Mystery Gift'), 22, GAME_TEXT,
                       weight=ft.FontWeight.W_700),
                game_chip(tr('catalog.mystery_gift_simulated_d9d548', 'Mystery Gift - Simulated'), "blue"),
                game_chip(self.game.short),
            ], spacing=8, wrap=True, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            t.text(tr('games.gift_subtitle_8f9a0b',
                      'Official event Pokemon sent to the console through local trade'), 12.5, GAME_MUTED),
        ], spacing=4)
        back = t.secondary_button(tr('games.raid_back_to_games_5c8d9e', 'Back to games'),
                                  lambda e: self.show_game(self.game), "arrow-left")
        if t.compact:
            content = ft.Column([info, ft.Row([back])], spacing=10,
                                horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
        else:
            info.expand = True
            content = ft.Row([info, back], spacing=16,
                             vertical_alignment=ft.CrossAxisAlignment.START)
        return ft.Container(content, padding=ft.Padding(0, 2, 0, 4))

    def editor_page_head(self) -> ft.Control:
        value = self.editor.picker.value
        species = int(value.get("species") or 0)
        self.editor_dex = game_chip(f"#{species:04d}" if species else "", "muted", small=True)
        self.editor_dex.visible = bool(species)
        self.editor_legal = game_chip(tr('pokemon.legal_4787ea', 'Legal'), "green", small=True)
        self.editor_legal.visible = bool(value.get("file") and value.get("legal"))
        self.editor.build_button.content = tr('games.save_to_session_d4f3a1', 'Save and return')
        info = ft.Column([
            t.text(tr('games.editor_crumb_5e4a11', 'Games / {value0} / Pokemon editor',
                      value0=self.game.name), 10.5, GAME_DIM, font_family=t.MONO),
            t.text(tr('games.editor_eyebrow', 'POKÉMON EDITOR'), 10.5, GAME_DIM, weight=ft.FontWeight.W_600,
                   font_family=t.MONO),
            ft.Row([t.text(tr('games.edit_pokemon_939274', 'Edit Pokemon'), 22, GAME_TEXT,
                           weight=ft.FontWeight.W_700),
                    self.editor_dex, self.editor_legal], spacing=8, wrap=True,
                   vertical_alignment=ft.CrossAxisAlignment.CENTER),
            t.text(tr('games.edit_pokemon_subtitle_5f71ba',
                      'Change this queued Pokemon, then save it to this session.'), 12.5, GAME_MUTED),
        ], spacing=4)
        actions = ft.Row([self.editor.build_button], spacing=8, wrap=True,
                         vertical_alignment=ft.CrossAxisAlignment.CENTER)
        if t.compact:
            content = ft.Column([info, actions], spacing=10,
                                horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
        else:
            info.expand = True
            content = ft.Row([info, actions], spacing=16,
                             vertical_alignment=ft.CrossAxisAlignment.START)
        return ft.Container(content, padding=ft.Padding(0, 2, 0, 4))

    def show_overview(self, update: bool = True) -> None:
        if tool_group(self.tool) != "games.group_trade":
            self.tool = next((tool for tool in self.game.tools
                              if tool_group(tool) == "games.group_trade" and tool.key.endswith("-host")),
                             self.tool)
        self.page = "overview"
        self.raid_page = False
        self.gift_page = False
        self.editor = None
        self.summary.value = tr('games.choose_an_activity_4db7e2', 'Choose an activity')
        self.tabs.visible = False
        self.back_button.visible = False
        self.breadcrumb.value = self.game.name
        self.toolbar_host.visible = False
        self.body.padding = ft.Padding(22, 20, 22, 32)
        self.cards.spacing = 24
        if self.game.key == "frlg":
            self.values["--version"] = self.app.settings.version("frlg")
        self.render_tree()
        self.session.show(self.tool)
        self.page_head.content = self.overview_head()
        self.render_body()
        if update:
            self.control.update()
            self._scroll_top()

    def _scroll_top(self) -> None:
        """A phone opens every page at its top instead of where the previous page was scrolled."""
        run = getattr(getattr(self.app, "page", None), "run_task", None)
        if not t.compact or run is None:
            return

        async def reset():
            # The new page gets measured after the update returns; a second call settles it.
            for wait in (0.15, 0.4):
                await asyncio.sleep(wait)
                try:
                    await self.body.scroll_to(offset=0)
                except RuntimeError:
                    pass

        run(reset)

    def go_back(self) -> None:
        """Keep a saved edit; otherwise leave the editor as Cancel would."""
        if self.page == "editor" and self.editor is not None:
            (self.editor.done if self.editor.saved else self.editor.cancel)()
        else:
            self.show_overview()

    def show_editor(self, queue: OfferQueue, slot: dict, update: bool = True) -> None:
        """Edit one queued Pokemon in the centre workspace, with the Session still beside it."""
        self.page = "editor"
        self.raid_page = False
        self.gift_page = False
        self.summary.value = tr('games.edit_pokemon_939274', 'Edit Pokemon')
        self.tabs.visible = False
        self.back_button.visible = False
        self.toolbar_host.visible = False
        self.body.padding = ft.Padding(22, 20, 22, 32)
        self.cards.spacing = 18
        self.editor = OfferEditor(queue, slot, lambda: self.show_overview())
        self.editor.picker.on_view = lambda: self.refresh_editor_hero()
        self.editor.picker.parent_scroll = self.body
        self.editor.control = self.editor_layout()
        self.editor.picker.control = self.editor.control
        self.page_head.content = self.editor_page_head()
        self.refresh_editor_hero()
        self.cards.controls = [
            self.editor.control,
        ]
        if update:
            self.control.update()
            self._scroll_top()

    def editor_layout(self) -> ft.Control:
        """The design's editor: a Pokemon identity panel beside basic fields and the existing options form."""
        picker = self.editor.picker
        hero = self.editor_hero(picker)
        species = t.labeled_control(tr('pokemon.species_56205e', 'Species'), picker.species, expand=True)
        nickname = t.labeled_control(tr('pokemon.nickname_label_8ac2b0', 'Nickname'),
                                     picker.nickname, expand=True)
        level = t.labeled_control(tr('pokemon.level_170930', 'Level'), picker.level)
        shiny = t.labeled_control(tr('pokemon.shiny_039a0a', 'Shiny'),
                                  ft.Container(picker.shiny, width=64, height=t.control_height(),
                                               alignment=ft.Alignment.CENTER))
        nature_fields = (picker.nature_fields() if hasattr(picker, "nature_fields") else
                         [t.labeled_control(tr('pokemon.nature_c71ce8', 'Nature'), picker.nature_slot, expand=True)])
        gender = t.labeled_control(tr('pokemon.gender_a04630', 'Gender'), picker.gender_slot, expand=True)
        if t.compact:
            nature_rows = [ft.Row([field]) for field in nature_fields]
        else:
            nature_rows = [ft.Row(nature_fields, spacing=10, vertical_alignment=ft.CrossAxisAlignment.START)]
        basic = game_card(ft.Column([
            ft.Container(ft.Row([
                t.text(tr('games.basic_information_1c4e2a', 'Basic information'), 14, GAME_TEXT,
                       weight=ft.FontWeight.W_600, expand=True),
                t.text(tr('games.this_session_short_c2a6d4', 'This session'), 10.5, GAME_DIM),
            ]), padding=ft.Padding(14, 12, 14, 10),
                border=ft.Border(bottom=ft.BorderSide(1, GAME_LINE))),
            ft.Container(ft.Column([
                ft.Row([species, nickname], spacing=12,
                       vertical_alignment=ft.CrossAxisAlignment.START),
                ft.Row([level, shiny, gender], spacing=10,
                       vertical_alignment=ft.CrossAxisAlignment.START),
                *nature_rows,
            ], spacing=12), padding=ft.Padding(14, 12, 14, 14)),
        ], spacing=0, tight=True))
        options = ft.Container(
            picker.options.control,
            padding=ft.Padding(14, 2, 14, 14), border_radius=10,
            gradient=ft.LinearGradient(colors=[GAME_PANEL_2, GAME_PANEL]),
            border=ft.Border.all(1, ft.Colors.with_opacity(0.34, GAME_BLUE)))
        advanced = getattr(picker, "advanced", None)
        bottom_save = t.button(tr('games.save_to_session_d4f3a1', 'Save and return'),
                               getattr(picker, "_build", None),
                               disabled=getattr(picker.build_button, "disabled", False))
        if hasattr(picker, "extra_save_buttons"):
            picker.extra_save_buttons = [bottom_save]
        right = ft.Column([basic, options, *([advanced.control] if advanced is not None else []),
                           picker.marks.control, picker.ribbons.control, picker.result,
                           ft.Row([bottom_save], alignment=ft.MainAxisAlignment.END)],
                          spacing=16, tight=True)
        if t.compact:
            return ft.Column([hero, right], spacing=16)
        return ft.Row([ft.Container(hero, width=292), ft.Container(right, expand=True)], spacing=16,
                      vertical_alignment=ft.CrossAxisAlignment.START)

    def editor_hero(self, picker) -> ft.Control:
        self.hero_name = t.text("", 18, GAME_TEXT, weight=ft.FontWeight.W_700,
                                text_align=ft.TextAlign.CENTER)
        self.hero_shiny = t.pixel_icon("sparkles", size=18, color=GAME_AMBER, visible=False,
                                       tooltip=tr('pokemon.shiny_039a0a', 'Shiny'))
        self.hero_meta = t.text("", 11, GAME_DIM, font_family=t.MONO,
                                text_align=ft.TextAlign.CENTER)
        self.hero_chips = ft.Row([], spacing=6, wrap=True,
                                 alignment=ft.MainAxisAlignment.CENTER)
        self.hero_facts = ft.Column([], spacing=0)
        self.hero_stats = ft.Column([], spacing=7)
        return game_card(ft.Container(ft.Column([
            ft.Container(picker.sprite.control, margin=ft.Margin(0, 2, 0, 2)),
            ft.Row([self.hero_name, self.hero_shiny], spacing=6, tight=True,
                   alignment=ft.MainAxisAlignment.CENTER,
                   vertical_alignment=ft.CrossAxisAlignment.CENTER),
            self.hero_meta,
            self.hero_chips,
            ft.Container(height=1, bgcolor=GAME_LINE, margin=ft.Margin(0, 6, 0, 2)),
            self.hero_facts,
            ft.Container(
                ft.Column([t.text(tr('pokemon.base_stats_3db273', 'Base stats'), 10.5, GAME_DIM,
                                  font_family=t.MONO, weight=ft.FontWeight.W_600),
                           self.hero_stats], spacing=7),
                padding=ft.Padding(0, 10, 0, 0)),
        ], spacing=7, horizontal_alignment=ft.CrossAxisAlignment.CENTER), padding=16))

    @staticmethod
    def _summary_parts(value: dict) -> list[str]:
        # The summary API keeps stable English markers; translate only its display fields.
        return value.get("summary", "").split(" · ") if value.get("summary") else []

    def _editor_species_name(self, picker, parts: list[str]) -> str:
        wanted = str(picker.value.get("species") or "")
        for option in getattr(picker.species, "options", ()) or ():
            if str(option.key) == wanted:
                return option.text
        return summary_text(parts[0]) if parts else ""

    def refresh_editor_hero(self) -> None:
        """Refresh the identity panel after the species dropdown or the options load."""
        if not hasattr(self, "hero_name") or self.editor is None:
            return
        picker = self.editor.picker
        value = picker.value
        parts = self._summary_parts(value)
        name = self._editor_species_name(picker, parts)
        level = value.get("level") or next((part.removeprefix("level ") for part in parts
                                            if part.startswith("level ")), "")
        species = int(value.get("species") or 0)
        shiny = bool(value.get("shiny"))
        self.hero_name.value = name or "—"
        self.hero_shiny.visible = shiny
        self.hero_meta.value = f"Lv.{level or '—'} · #{species:04d}" if species else (
            f"Lv.{level or '—'}" if level else "—")
        start = 2
        if len(parts) > 2 and parts[2].lower() == "shiny":
            start = 3
        if start < len(parts) and parts[start].startswith("'"):
            start += 1
        details = parts[start:]
        nature = translate(details[0]) if len(details) > 0 else ""
        ability = translate(details[1]) if len(details) > 1 else ""
        ball = translate(details[2]) if len(details) > 2 else ""
        tera = translate(next((part.removeprefix("Tera ").strip() for part in details
                               if part.startswith("Tera ")), ""))
        held = translate(next((part.removeprefix("holding ").strip() for part in details
                               if part.startswith("holding ")), ""))
        game = self.editor.queue.game
        owner = self.app.settings.trainer(game)
        trainer = owner["ot"] or "—"
        if game in ("frlg", "rse"):
            trainer += f" / {int(owner['tid']):05d}"
        elif tid := getattr(self.app.settings, "switch_tid", 0):
            trainer += f" / {int(tid):06d}"

        def fact(label: str, number: str) -> ft.Container:
            return ft.Container(ft.Row([
                t.text(label, 11, GAME_DIM, expand=True),
                t.text(number or "—", 11, GAME_TEXT, font_family=t.MONO,
                       text_align=ft.TextAlign.RIGHT),
            ]), padding=ft.Padding(0, 6, 0, 6),
                border=ft.Border(bottom=ft.BorderSide(1, ft.Colors.with_opacity(0.045, "#FFFFFF"))))

        self.hero_facts.controls = [
            fact(tr('pokemon.trainer_0db2cf', 'Trainer'), trainer),
            fact(tr('pokemon.ball_ae5859', 'Ball'), ball),
            fact(tr('pokemon.nature_c71ce8', 'Nature'), nature),
            fact(tr('pokemon.ability_9c40ae', 'Ability'), ability),
            fact(tr('pokemon.held_item_6af4a4', 'Held item'), held),
        ]
        chips = []
        if tera:
            chips.append(game_chip(tr('encounter.tera_type_short_2c3d6f', 'Tera {value0}', value0=tera),
                                   "blue", small=True))
        if value.get("legal") and value.get("file"):
            chips.append(game_chip(tr('pokemon.legal_4787ea', 'Legal'), "green", small=True))
        self.hero_chips.controls = chips

        base = getattr(picker.options, "base", {}) or {}
        rows = []
        for key in ("hp", "atk", "def", "spa", "spd", "spe"):
            found = base.get(key)
            try:
                amount = max(0, min(255, int(found)))
            except (TypeError, ValueError):
                amount = 0
            rows.append(ft.Row([
                t.text(stat_label(key), 9.5, GAME_DIM, width=26, font_family=t.MONO),
                ft.Container(ft.ProgressBar(value=amount / 255, color=GAME_BLUE,
                                            bgcolor=ft.Colors.with_opacity(0.07, "#FFFFFF"),
                                            bar_height=5, border_radius=3), expand=True),
                t.text("—" if found is None else str(amount), 10, GAME_MUTED, width=24,
                       font_family=t.MONO, text_align=ft.TextAlign.RIGHT),
            ], spacing=7))
        self.hero_stats.controls = rows
        if hasattr(self, "editor_dex"):
            self.editor_dex.content.value = f"#{species:04d}" if species else ""
            self.editor_dex.visible = bool(species)
            self.editor_legal.content.value = tr('pokemon.legal_4787ea', 'Legal')
            self.editor_legal.visible = bool(value.get("file") and value.get("legal"))
        for control in (self.hero_name, self.hero_meta, self.hero_chips, self.hero_facts,
                        self.hero_stats, getattr(self, "editor_dex", None),
                        getattr(self, "editor_legal", None)):
            if control is None:
                continue
            try:
                control.update()
            except RuntimeError:
                pass

    def stored(self, tool: Tool | None = None) -> dict:
        return self.app.settings.tool_values.setdefault((tool or self.tool).key, {"values": {}, "extra": {}})

    @property
    def values(self) -> dict:
        return self.stored()["values"]

    @property
    def extra(self) -> dict:
        return self.stored()["extra"]

    def set_value(self, field: Field, value, rebuild: bool = False, typed: bool = False) -> None:
        self.values[field.key] = value
        if typed:
            # A key press stores the value; the save and the session panel's redraw wait for a pause in typing.
            ft.context.disable_auto_update()
            tool = self.tool
            self.settle(lambda: self.set_value(field, self.values.get(field.key, value)) if self.tool is tool
                        else self.app.settings.save())
            return
        if field.key == "--version" and str(value) in version_names():
            self.app.settings.played[self.game.key] = str(value)
        self.app.settings.save()
        if field.events and hasattr(self.session, "build_queues"):
            self.session.build_queues()
        picker = getattr(self, "reward_picker", None)
        if picker is not None and picker.den_of is not None and field.key in REWARD_DEN_KEYS and not rebuild:
            try:
                picker.follow()
            except RuntimeError:   # the card was redrawn away
                pass
        if rebuild:
            self.render_body()
            self.cards.update()
        elif field.kind == "pokemon" and self.raid_partners:
            self.raid_partners.follow_host()
        elif field.events:
            self.follow_locks()
        if field.kind == "pokemon" and getattr(self, "page", "") == "overview":
            self.refresh_overview()
        self.session.refresh()

    def settle(self, fn, delay: float = SETTLE_S) -> None:
        """Runs fn on the page once no other settle() call came for `delay` seconds."""
        if self._settling is not None:
            self._settling.cancel()
        self._settling = threading.Timer(delay, lambda: self.app.ui(fn))
        self._settling.daemon = True
        self._settling.start()

    def refresh_overview(self) -> None:
        """Redraw the session party and the head count after a trade is added or removed."""
        self.page_head.content = self.overview_head()
        self.render_body()
        for control in (self.page_head, self.cards):
            try:
                control.update()
            except RuntimeError:    # not on the page: the next overview draw rebuilds them
                pass

    def switched(self, field: Field, on: bool) -> None:
        """A switch redraws the cards only when another field shows, hides or changes with it: a redraw reads
        a Mystery Gift card's gift list again. A Shiny switch turns the sprites in place."""
        drives = any(field.key in (f.unless, f.requires) or f.when[:1] == (field.key,) for f in self.tool.fields)
        self.set_value(field, on, rebuild=drives)
        if field.shiny and not drives:
            for f in self.tool.fields:
                if f.key in self.sprites:
                    species = str(command.value_of(f, self.values) or "")
                    self.sprites[f.key].show(int(species) if species.isdigit() else 0, self.shiny())

    def follow_locks(self) -> None:
        """The switches the chosen Mystery Gift Pokemon locks follow it without a redraw, which would read the
        gift list again: off and disabled, their note saying why, while it has its own trainer."""
        for field, control, note in self.locks:
            why = command.locked(field, self.tool, self.values)
            control.value = bool(command.value_of(field, self.values)) and not why
            control.disabled, control.opacity = bool(why), 0.45 if why else 1.0
            note.value = self.description(field)
            for shown in (control, note):
                try:
                    shown.update()
                except RuntimeError:    # the card was redrawn away
                    pass

    def redraw(self) -> None:
        """Saves the values and redraws the cards and the session on them."""
        self.app.settings.save()
        self.render_body()
        self.cards.update()
        self.session.refresh()

    def reward_finder(self, field: Field) -> ft.Control | None:
        """Sword/Shield Max Raid: find a hostable boss whose den gives a wanted item."""
        if self.tool.key != "swsh-raid-host" or field.key not in (RAID_BOSS, EVENT_BOSS):
            return None
        event = self.raid_event() if field.key == EVENT_BOSS else None
        return t.pill_button(
            tr('games.find_by_reward', 'Find by reward'),
            lambda _e: RewardBossFinder(
                self.app, self.pick_reward_boss, event,
                self.values.get(WANTED_REWARD, "")).open(),
            tooltip=tr('games.find_by_reward_tip',
                       'Find the bosses whose den gives an item'))

    def pick_reward_boss(self, species, form, gigantamax, rank, count, event_key, item) -> None:
        """Host the boss the finder picked, with `item` among the rewards its den accepts."""
        row = swsh_raid.hosted_row(species, form, gigantamax)
        if row is None:
            return
        field = next(f for f in self.tool.fields if f.key == REWARDS)
        rows = command.value_of(field, self.values)
        self.values[REWARDS] = raid_rewards.with_wanted(
            rows if isinstance(rows, list) else [],
            swsh_raid.reward_choices(row, rank),
            swsh_raid.den_rewards(row, rank), item, count)
        self.values[WANTED_REWARD] = str(item)
        if event_key:
            self.values[EVENT_BOSS] = event_key
            self.redraw()
            return
        level = swsh_raid.rank_level(rank)
        options = {"form": form} if form else {}

        def work():
            try:
                info = SERVICE.make("swsh", species, self.app.settings.trainer("swsh"),
                                    level=level, options=options)
                made = {
                    "file": info["file"], "summary": pokemon_summary(info, english=False),
                    "legal": info["legal"],
                    "encounter": info.get("canonical", info).get("encounter", ""),
                    "moves": info.get("canonical", info).get("moves", []),
                    "species": info["species_id"], "shiny": info["shiny"],
                    "form_id": info.get("form_id", 0), "options": options,
                }
                error = ""
            except Exception as exc:
                made, error = None, str(exc)

            def done():
                if made is None:
                    self.log.add(f"[app] {error}")
                    self.refresh()
                    return
                self.values[RAID_BOSS] = made
                self.values[GIGANTAMAX] = bool(gigantamax)
                self.redraw()
                self.session.build_queues()
                self.session.refresh()
            self.app.ui(done)

        threading.Thread(target=work, daemon=True).start()

    def set_raid_context(self, context: dict) -> None:
        """The raid finder's choice brings its version, region, progress and crystal with it; an
        event raid's, its den's delivery group in place of the crystal."""
        self.values.update({
            "--raid-version": context["version"],
            "--raid-map": context["map_name"],
            "--raid-progress": context["progress"],
        })
        if "event" in context:
            self.values[RAID_DEN] = str(context["group"])
        else:
            self.values["--raid-content"] = context["content"]
        self.redraw()

    # Event raids

    def show_raid_event(self, unfolded: bool) -> None:
        """Unfolds or folds the Raid event card. Folding sets its event aside, and the raid, its finder
        and the command are a standard raid's; unfolding brings the event back."""
        self.raid_event_open = unfolded
        if unfolded and not self.values.get(RAID_EVENT) and self.values.get(FOLDED):
            self.values[RAID_EVENT] = self.values.pop(FOLDED)
        elif not unfolded and self.values.get(RAID_EVENT):
            self.values[FOLDED] = self.values.pop(RAID_EVENT)
        self.redraw()

    # NPC partners

    def show_raid_partners(self, unfolded: bool) -> None:
        """Unfolds or folds the Raid NPC partners card; its choice goes to the raid either way."""
        self.raid_partners_open = unfolded
        self.redraw()

    def raid_event(self):
        """-> the event the Raid event card chose, or None: none chosen, folded, or not in the gallery."""
        key = self.values.get(RAID_EVENT)
        if not key:
            return None
        try:
            return events_gallery.load(key, game=game_of(self))
        except (OSError, ValueError):
            return None

    def raid_context(self) -> dict:
        """-> the raid the tool's fields describe; an event's carries the event, its group and den."""
        context = {name: str(self.values.get(key, default)) for key, (name, default) in RAID_CONTEXT.items()}
        event = self.raid_event()
        if event is None:
            return context
        context = raid_events.constrain(event, {**context, "group": self.values.get(RAID_DEN)})
        den = next(d for d in raid_events.dens(event, context["version"]) if d.group == context["group"])
        return {**context, "event": event, "den": den.label}

    def constrain_raid(self) -> None:
        """Keeps the stored version, region, progress and den ones the chosen event spawns."""
        if game_of(self) != "sv" or self.raid_event() is None:
            return
        context = self.raid_context()
        wanted = {"--raid-version": context["version"], "--raid-map": context["map_name"],
                  "--raid-progress": context["progress"], RAID_DEN: str(context["group"])}
        if any(self.values.get(key) != value for key, value in wanted.items()):
            self.values.update(wanted)
            self.app.settings.save()

    def raid_choices(self, field: Field) -> tuple | None:
        """-> the choices of a raid context field the chosen event allows, or None to keep them all."""
        if game_of(self) != "sv":
            return None
        event = self.raid_event()
        if event is None or field.key not in ("--raid-version", "--raid-map", "--raid-progress"):
            return None
        context = self.raid_context()
        allowed = {"--raid-version": raid_events.versions(event), "--raid-map": ["paldea"],
                   "--raid-progress": raid_events.progresses(event, context["version"], context["group"])}
        return tuple((key, label) for key, label in field.choices if key in allowed[field.key])

    def gallery_changed(self) -> None:
        """The event gallery was downloaded or updated: the card and the raid redraw on it."""
        events_gallery.forget()
        self.redraw()

    # Rendering

    def select(self, game: Game, tool: Tool, update: bool = True) -> None:
        session = getattr(self, "session", None)
        if (session is not None and getattr(session, "retry_at", None) is not None
                and tool is not getattr(session, "running_tool", None)):
            session._cancel_retry()
        if tool is not self.tool:
            self.tab, self.search = "basic", ""
        self.page = "tool"
        self.editor = None
        self.game, self.tool = game, tool
        if self.game.key == "frlg":
            self.values["--version"] = self.app.settings.version("frlg")
            self.app.settings.save()
        self.summary.value = tool.summary
        self.raid_page = game.key == "sv" and tool.key in ("sv-raid-host", "sv-raid-join")
        self.gift_page = game.key == "sv" and tool.key == "sv-gift-host"
        if self.raid_page:
            self.raid_pokemon_open = None
            self.raid_advanced_open = False
            self.page_head.content = self.raid_page_head()
            self.back_button.visible = False
            self.toolbar_host.visible = False
            self.body.padding = ft.Padding(22, 20, 22, 32)
        elif self.gift_page:
            self.page_head.content = self.gift_page_head()
            self.back_button.visible = False
            self.toolbar_host.visible = False
            self.body.padding = ft.Padding(22, 20, 22, 32)
        else:
            self.page_head.content = self.tool_page_head(tool)
            self.back_button.visible = True
            self.toolbar_host.visible = True
            self.body.padding = ft.Padding(22, 62, 22, 72)
        self.cards.spacing = t.GAP
        self.breadcrumb.value = f"{game.short} / {tool.name}"
        self.tabs.content = t.segmented([("basic", tr('games.basic_0e35f6', 'Basic'), "sliders-horizontal"),
                                          ("all", tr('games.advanced_9f088d', 'Advanced'), "bulletlist")], self.tab, self._tab)
        self.render_tree()
        self.render_body()
        self.session.show(tool)
        if update:
            self.control.update()
            self._scroll_top()

    def pick(self, game: Game, tool: Tool) -> None:
        """A tool chosen in the overview opens its existing options page."""
        self.select(game, tool)

    def render_tree(self) -> None:
        rows, query = [], self.game_query.strip().lower()
        games = [game for game in self.catalog
                 if not query or query in f"{game.name} {game.short}".lower()]
        self.game_count.value = str(len(games))
        for game in games:
            active = game is self.game
            rows.append(ft.Container(ft.Row([
                ft.Container(Sprite(self.app, MASCOTS.get(game.key, 0), size=MINI).control,
                             width=34, height=34, alignment=ft.Alignment.CENTER),
                t.text(game.name, 12.5, GAME_TEXT, weight=ft.FontWeight.W_600,
                       max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, expand=True),
                *( [t.text(tr('games.current_c4d5e6', 'Current'), 10.5, GAME_DIM)] if active else [] ),
            ], spacing=9, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                padding=ft.Padding(8, 7, 8, 7), border_radius=9,
                bgcolor=ft.Colors.with_opacity(0.1, GAME_BLUE) if active else None,
                border=ft.Border(
                    left=ft.BorderSide(2, GAME_BLUE if active else ft.Colors.TRANSPARENT),
                    top=ft.BorderSide(1, ft.Colors.with_opacity(0.16, GAME_BLUE) if active else ft.Colors.TRANSPARENT),
                    right=ft.BorderSide(1, ft.Colors.with_opacity(0.16, GAME_BLUE) if active else ft.Colors.TRANSPARENT),
                    bottom=ft.BorderSide(1, ft.Colors.with_opacity(0.16, GAME_BLUE) if active else ft.Colors.TRANSPARENT)),
                on_click=lambda e, g=game: self.show_game(g)))
        if not rows:
            rows = [t.text(tr('games.no_game_matches_0b7b3c', 'No game matches.'), 12, GAME_DIM)]
        self.tree.controls = rows
        self.compact_game.options = [ft.DropdownOption(key=game.key, text=game.name) for game in self.catalog]
        self.compact_game.value = self.game.key

    def show_run_cards(self, update: bool = True) -> None:
        """A built-in run's `[panel]` cards, above its tool's options while it runs and that tool is
        shown (SessionPanel.show_card)."""
        session = self.session
        running = bool(self.app.process and self.app.process.running)
        cards = session.run_cards if running and self.tool is session.running_tool else {}
        self.run_panel.controls = [card_control(translated_card(c)) for c in cards.values()]
        self.run_panel.visible = bool(cards)
        if update:
            try:
                self.run_panel.update()
            except RuntimeError:    # not on the page: the next render_body draws it
                pass

    def render_body(self) -> None:
        self.raid_partners = self.reward_picker = None
        self.seed_picker = None
        self.show_run_cards(update=False)
        if self.page == "overview":
            self.tabs.visible = False
            self.cards.controls = self.overview_cards()
            return
        if self.page == "editor" and self.editor is not None:
            self.tabs.visible = False
            return
        if self.raid_page:
            self.tabs.visible = False
            self.cards.controls = self.raid_cards()
            return
        if self.gift_page:
            self.tabs.visible = False
            self.cards.controls = self.basic_cards()
            return
        if self.tool.unavailable:
            self.tabs.visible = False
            self.cards.controls = [t.card(tr('games.not_available_yet_787406', 'Not available yet'), None, self.tool.unavailable)]
            return
        self.tabs.visible = True
        self.cards.controls = self.basic_cards() if self.tab == "basic" else self.all_rows()

    def overview_cards(self) -> list[ft.Control]:
        """The designed task groups; the session's trade queue sits inside Local Trade."""
        slots = self.session.offered_slots()
        entries = self.session.offered_entries()
        offer_queue = next((q for q in self.session.queues if isinstance(q, OfferQueue)), None)
        party = []
        for queue, slot in slots:
            party.append(ft.Container(
                self.overview_party_row(slot["value"], queue, slot), expand=1,
                padding=ft.Padding(8, 7, 8, 7), border_radius=9,
                bgcolor=ft.Colors.with_opacity(0.024, "#FFFFFF"),
                border=ft.Border.all(1, GAME_LINE)))
        if not slots:
            party = [ft.Container(
                self.overview_party_row(entry), expand=1,
                padding=ft.Padding(8, 7, 8, 7), border_radius=9,
                bgcolor=ft.Colors.with_opacity(0.024, "#FFFFFF"),
                border=ft.Border.all(1, GAME_LINE)) for entry in entries]
        if not party:
            party.append(ft.Container(
                t.text(tr('games.no_pokemon_in_this_session_7db650', 'No Pokemon in this session yet.'),
                       12, GAME_DIM, text_align=ft.TextAlign.CENTER), alignment=ft.Alignment.CENTER,
                padding=ft.Padding(14, 26, 14, 26), border_radius=9,
                border=ft.Border.all(1, GAME_LINE_STRONG), expand=1))
        if offer_queue is not None and (offer_queue.limit is None
                                       or len(offer_queue.slots) < offer_queue.limit):
            add = tr('games.queue_add_pokemon', 'Add a Pokemon')
            add_tile = ft.Container(
                ft.Row([t.pixel_icon("plus", size=12, color=GAME_BLUE_LIGHT),
                        t.text(add, 12, GAME_BLUE_LIGHT, weight=ft.FontWeight.W_500)], spacing=7,
                       alignment=ft.MainAxisAlignment.CENTER),
                expand=1, padding=ft.Padding(8, 7, 8, 7), border_radius=9,
                bgcolor=ft.Colors.with_opacity(0.03, GAME_BLUE),
                border=ft.Border.all(1, ft.Colors.with_opacity(0.35, GAME_BLUE)),
                tooltip=add, on_click=lambda e, q=offer_queue: q._add(e), ink=True)
            party.append(drop.target(add_tile, offer_queue._append) if drop.AVAILABLE else add_tile)
        party_grid = t.grid(party, columns=1 if t.compact else 2, spacing=8)

        editor_link = None
        if slots:
            editor_link = ft.Container(
                t.text(tr('games.enter_pokemon_editor_bf1d54', 'Enter Pokemon editor →'),
                       12, GAME_BLUE_LIGHT, weight=ft.FontWeight.W_500),
                on_click=lambda e: self.show_editor(*slots[0]))
        title = [t.text(tr('games.this_session_6e6f17', "This session's Pokemon"), 14, GAME_TEXT,
                        weight=ft.FontWeight.W_600),
                 t.text(tr('games.session_count_90b8ca', '{value0} · queued', value0=len(entries)),
                        11.5, GAME_DIM)]
        if t.compact:
            head = ft.Column([ft.Row(title, spacing=8,
                                     vertical_alignment=ft.CrossAxisAlignment.CENTER),
                              *([editor_link] if editor_link else [])], spacing=4)
        else:
            head = ft.Row([*title, *([ft.Container(expand=True), editor_link] if editor_link else [])],
                          spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER)
        session_head = ft.Container(head,
            padding=ft.Padding(14, 12, 14, 12),
            border=ft.Border(bottom=ft.BorderSide(1, GAME_LINE)))
        session_card = game_card(ft.Column([
            session_head,
            ft.Container(party_grid, padding=ft.Padding(14, 12, 14, 14)),
            *([ft.Container(offer_queue.import_row, padding=ft.Padding(14, 0, 14, 14))]
              if offer_queue is not None else []),
        ], spacing=0, tight=True))

        cards = []
        groups = self.available_groups(self.game)
        for number, group in enumerate(groups, 1):
            tools = [tool for tool in self.game.tools if tool_group(tool) == group]
            trade = group == "games.group_trade"
            body = ([self.trade_modes(tools), *self.connection_cards(), session_card] if trade else
                    [t.grid([self.overview_tool(tool) for tool in tools],
                            columns=1 if t.compact else 2, spacing=10)])
            cards.append(ft.Column([
                ft.Row([
                    game_hot(number),
                    t.text(group_name(group), 14, GAME_TEXT, weight=ft.FontWeight.W_600),
                    ft.Container(expand=True),
                    *([] if trade else [
                        t.text(tr('games.group_meta_a1b2c3', '{value0} · {value1} entries',
                                  value0=group_name(group), value1=len(tools)), 10.5, GAME_DIM,
                               font_family=t.MONO),
                    ]),
                ], spacing=9, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                *body,
            ], spacing=10, tight=True))
        if "games.group_trade" not in groups and (slots or entries):
            cards.insert(0, session_card)
        return cards

    def trade_modes(self, tools: list[Tool]) -> ft.Control:
        """The trade role switch; it changes the right-hand Session without opening another page."""
        current = next((tool for tool in tools if tool is self.tool), None)
        current = current or next((tool for tool in tools if tool.key.endswith("-host")), tools[0])
        modes = t.segmented([(tool.key, tool_tag(tool), "line-trade") for tool in tools],
                            current.key, self.switch_trade, wrap=t.compact)
        summary = t.text(current.summary, 11.5, GAME_DIM, max_lines=2,
                         overflow=ft.TextOverflow.ELLIPSIS, expand=not t.compact)
        content = (ft.Column([modes, summary], spacing=8,
                             horizontal_alignment=ft.CrossAxisAlignment.START)
                   if t.compact else
                   ft.Row([modes, summary], spacing=14,
                          vertical_alignment=ft.CrossAxisAlignment.CENTER))
        return ft.Container(content, padding=ft.Padding(13, 11, 13, 11), border_radius=9,
                            bgcolor=ft.Colors.with_opacity(0.028, "#FFFFFF"),
                            border=ft.Border.all(1, GAME_LINE))

    def connection_cards(self) -> list[ft.Control]:
        """The selected trade tool's code fields, kept on the overview beside Host/Join.

        Let's Go's code is not optional, and the other trade tools let the player agree on one;
        their full pages are still reachable through the tool cards below.
        """
        return [t.card(field.label, self.input(field), self.description(field))
                for field in self.tool.fields
                if field.kind in ("code", "linkcode") and not field.hidden
                and command.applies(field, self.tool, self.values)]

    def version_card(self) -> list[ft.Control]:
        """Choose which version's trainer a two-version game uses for this run."""
        if not self.app.settings.split(self.game.key):
            return []
        versions = VERSIONS.get(self.game.key, ())
        names = version_names()
        choices = [(key, names.get(key, label)) for key, label in versions]
        return [t.card(
            tr('games.your_game_7c5e1d', 'Your game'),
            t.dropdown(choices, self.app.settings.version(self.game.key),
                       on_select=self._pick_version),
            tr('games.your_game_help_3f4a2b',
               'Choose the save this run uses. Each version can have its own trainer in Settings.'),
        )]

    def _pick_version(self, e) -> None:
        version = e.control.value
        self.app.settings.played[self.game.key] = version
        if self.game.key == "frlg":
            self.values["--version"] = version
        self.app.settings.save()
        self.select(self.game, self.tool)

    def _pick_trainer_version(self, version: str) -> None:
        self.app.settings.played[self.game.key] = version
        if self.game.key == "frlg":
            self.values["--version"] = version
        self.app.settings.save()
        self.refresh_overview()
        self.session.refresh()

    def _trainer_changed(self) -> None:
        """Keep the session's trainer and queues in step without rebuilding the header message."""
        self.session.refresh()

    def switch_trade(self, key: str) -> None:
        tool = next((tool for tool in self.game.tools if tool.key == key), None)
        if tool is None or tool is self.tool:
            return
        self.tool = tool
        self.session.show(tool)
        self.refresh_overview()

    def overview_party_row(self, entry: dict, queue=None, slot=None) -> ft.Control:
        """One party card as the design shows it: name, level and the Tera type on its own line."""
        raw = entry.get("summary", "").split(" · ") if entry.get("summary") else []
        name = summary_text(raw[0]) if raw else tr('games.pokemon_2e8f0a', 'Pokemon')
        shiny = bool(entry.get("shiny"))
        level = entry.get("level") or next((part.removeprefix("level ") for part in raw
                                            if part.startswith("level ")), "")
        tera = translate(next((part.removeprefix("Tera ") for part in raw if part.startswith("Tera ")), ""))
        detail = [translate(part) for part in raw[1:]
                  if not part.startswith("level ") and part.lower() != "shiny"
                  and not part.startswith("Tera ") and not part.startswith("'")]
        meta = f"Lv.{level}" if level else ""
        meta = (meta + " · " if meta else "") + " · ".join(detail[:2])
        actions = []
        if queue is not None and slot is not None:
            def action(icon: str, tip: str, on_click) -> ft.Container:
                size = 44 if t.compact else 22
                return ft.Container(t.pixel_icon(icon, size=12, color=GAME_DIM),
                                    width=size, height=size, border_radius=5,
                                    border=ft.Border.all(1, GAME_LINE), alignment=ft.Alignment.CENTER,
                                    tooltip=tip, on_click=on_click, ink=True)
            actions = [
                action("edit", tr('games.edit_trade_7cc1a3', "Edit this trade's Pokemon"),
                       lambda e, q=queue, s=slot: self.show_editor(q, s)),
                action("trash", tr('pokemon.remove_this_trade_311a79', 'Remove this trade'),
                       lambda e, q=queue, s=slot: q._remove(s)),
            ]
        return ft.Row([
            Sprite(self.app, int(entry.get("species") or 0), shiny, size=MINI,
                   form=int(entry.get("form_id") or (entry.get("options") or {}).get("form") or 0)).control,
            ft.Column([
                ft.Row([t.text(name, 12.5, GAME_TEXT, weight=ft.FontWeight.W_600,
                               max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, expand=True),
                        *([t.pixel_icon("sparkles", size=12, color=GAME_AMBER,
                                        tooltip=tr('pokemon.shiny_039a0a', 'Shiny'))] if shiny else [])],
                       spacing=4),
                t.text(meta or "—", 10.5, GAME_DIM, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                *([ft.Row([ft.Container(width=5, height=5, border_radius=3, bgcolor=GAME_BLUE),
                           t.text(tr('encounter.tera_type_short_2c3d6f', 'Tera {value0}', value0=tera),
                                  10, GAME_MUTED)], spacing=5)] if tera else []),
            ], spacing=0, expand=True),
            *([ft.Column(actions, spacing=3, tight=True)] if actions else []),
        ], spacing=9, vertical_alignment=ft.CrossAxisAlignment.CENTER)

    def overview_tool(self, tool: Tool) -> ft.Control:
        title = tool.name.split(" (", 1)[0].split("（", 1)[0]
        head = [t.text(title, 13.5, GAME_TEXT if not tool.unavailable else GAME_DIM,
                       weight=ft.FontWeight.W_600)]
        if tag := tool_tag(tool):
            head.append(game_chip(tag, small=True))
        body = ft.Column([
            ft.Row(head, spacing=7, wrap=True, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            t.text(tool.summary, 11.5, GAME_DIM, max_lines=2, overflow=ft.TextOverflow.ELLIPSIS),
            ft.Row([game_chip(chip, small=True) for chip in tool_chips(tool)], spacing=5, wrap=True),
        ], spacing=3, expand=True, tight=True)
        return ft.Container(ft.Row([
            ft.Container(t.pixel_icon(tool_icon(tool), size=18,
                                      color=GAME_BLUE_LIGHT if not tool.unavailable else GAME_DIM),
                         width=34, height=34, border_radius=8, alignment=ft.Alignment.CENTER,
                         bgcolor=ft.Colors.with_opacity(0.11, GAME_BLUE),
                         border=ft.Border.all(1, ft.Colors.with_opacity(0.22, GAME_BLUE))),
            body,
            t.pixel_icon("chevron-right", color=GAME_DIM),
        ], spacing=12, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            padding=ft.Padding(13, 12, 13, 12), border_radius=9,
            bgcolor=ft.Colors.with_opacity(0.028, "#FFFFFF"),
            border=ft.Border.all(1, GAME_LINE), opacity=1 if not tool.unavailable else 0.55,
            tooltip=tool.summary,
            on_click=None if tool.unavailable else lambda e, x=tool: self.pick(self.game, x))

    def _tab(self, key: str) -> None:
        self.tab = key
        self.render_body()
        self.cards.update()

    # Basic tab

    def basic_cards(self) -> list[ft.Control]:
        cards, groups = [], {}
        self.constrain_raid()
        cards.extend(("version", item) for item in self.version_card())
        for field in self.tool.fields:
            if field.hidden or not command.applies(field, self.tool, self.values):
                continue
            if field.group:
                if field.group not in groups:
                    groups[field.group] = []
                    cards.append(("group", field.group))
                groups[field.group].append(field)
            else:
                cards.append(("field", field))
        out = []
        self.sprites = {}
        self.inline_pickers = {}
        self.locks = []
        out.extend(item for kind, item in cards if kind == "version")
        if self.tool.key == "sv-gift-host":
            out.append(self.gift_info_banner())
        for kind, item in cards:
            if kind == "version":
                continue
            if kind == "field" and item.kind == "builder":
                out.extend(GiftBuilder(self, item).cards())
            elif kind == "field" and item.kind == "raidevent":
                out.append(RaidEventPicker(self, item).control)
            elif kind == "field" and item.kind == "encounter":
                out.append(t.card(item.label, EncounterPicker(self, item).control, self.description(item)))
            elif kind == "field" and item.kind == "raidpartners":
                self.raid_partners = RaidPartnersPicker(self, item)
                out.append(self.raid_partners.control)
            elif kind == "field" and item.kind == "switch" and item.your_ot:
                control, note = self.input(item), t.text(self.description(item), 12, t.MUTED)
                self.locks.append((item, control, note))
                out.append(t.card(item.label, note, trailing=control))
            elif kind == "field" and item.kind == "switch":
                out.append(t.card(item.label, None, item.help, trailing=self.input(item)))
            elif kind == "field" and item.kind == "pokemon" and item.events:
                picker = EventGiftPicker(self.app, self.game.key,
                                         command.value_of(item, self.values),
                                         lambda v, f=item: self.set_value(f, v),
                                         limit=item.queue)
                out.append(t.card(tr('event_gifts.official_event_pokemon_7a8b9c', 'Official event Pokemon'),
                                  picker.control, self.description(item)))
            elif kind == "field" and item.kind == "pokemon":
                if is_swsh_raid_tool(self.tool):
                    # A Max Raid brings one partner Pokemon, not a trade queue: pick it here like
                    # the boss and keep the Session panel as a read-only confirmation.
                    out.append(t.card(item.label, self.inline_pokemon_input(item),
                                      self.description(item),
                                      trailing=self.reward_finder(item)))
                continue   # trade queues live in the right-hand pane (SessionPanel)
            elif kind == "field":
                out.append(t.card(
                    item.label, self.input(item), self.description(item),
                    trailing=self.species_sprite([item]) or self.reward_finder(item)))
            else:
                fields = groups[item]
                per_row = 2 if len(fields) > 3 else len(fields)
                sprite = self.species_sprite(fields)
                rows = [ft.Row([
                    t.labeled_control(f.label, self.input(f, grouped=True), expand=True)
                    for f in fields[i:i + per_row]], spacing=10, vertical_alignment=ft.CrossAxisAlignment.START)
                    for i in range(0, len(fields), per_row)]
                if item == tr('catalog.console_29a408', 'Console') and self.tool.key == "frlg-gift":
                    rows.append(ft.Column([
                        t.text(tr('games.game_language_233497', 'Game language'), 12, t.MUTED),
                        t.text(tr('games.detected_automatically_ff4f09', 'Detected automatically'), 13, t.TEXT),
                        t.text(tr('games.english_french_german_italian_spanish_japanese_54bc86', 'English · French · German · Italian · Spanish · Japanese'), 12, t.MUTED),
                        t.text(tr('games.after_you_choose_pokeldn_in_the_friend_list_your_game_r_1fb839', 'After you choose PKFORGE in the Friend list, your game reports its language.'),
                               12, t.MUTED),
                    ], spacing=4))
                out.append(t.card(item, ft.Column(rows, spacing=10),
                                  " ".join(f.help for f in fields if f.help), trailing=sprite))
        if not self.tool.fields:
            out.append(t.text(tr('games.nothing_to_fill_in_10f2c5', 'Nothing to fill in.'), 13, t.MUTED))
        return out

    def gift_info_banner(self) -> ft.Control:
        return ft.Container(ft.Row([
            t.pixel_icon("circle-info", size=18, color=GAME_BLUE_LIGHT),
            t.text(tr('games.gift_sim_banner_8c9d0e',
                      'Scarlet and Violet use Simulated Mystery Gifts: official event Pokemon join a gift queue and are traded to the console one at a time.'),
                   12, GAME_MUTED, expand=True),
        ], spacing=10, vertical_alignment=ft.CrossAxisAlignment.START),
            padding=ft.Padding(14, 11, 14, 11), border_radius=9,
            bgcolor=ft.Colors.with_opacity(0.08, GAME_BLUE),
            border=ft.Border.all(1, ft.Colors.with_opacity(0.26, GAME_BLUE)))

    def raid_cards(self) -> list[ft.Control]:
        """The compact Tera Raid page: one Pokemon card, optional event, one host form, partners."""
        self.constrain_raid()
        self.sprites, self.inline_pickers, self.locks = {}, {}, []
        pokemon = self.raid_pokemon_card()
        cards = [pokemon] if pokemon is not None else []
        if self.tool.key == "sv-raid-join":
            next_step = self.raid_next_step()
            return cards + ([next_step] if next_step is not None else [])
        event = self.raid_field(RAID_EVENT)
        if event is not None:
            cards.append(RaidEventPicker(self, event).control)
        cards.append(self.raid_host_card())
        partner = self.raid_field("--raid-partner")
        if partner is not None:
            self.raid_partners = RaidPartnersPicker(self, partner)
            cards.append(self.raid_partners.control)
        next_step = self.raid_next_step()
        if next_step is not None:
            cards.append(next_step)
        return cards

    def raid_field(self, key: str) -> Field | None:
        field = next((field for field in self.tool.fields if field.key == key), None)
        if field is None or field.hidden or not command.applies(field, self.tool, self.values):
            return None
        return field

    def raid_input(self, key: str, expand=True) -> ft.Control | None:
        field = self.raid_field(key)
        return t.labeled_control(field.label, self.input(field), expand=expand) if field else None

    def raid_pokemon_input(self, field: Field, on_changed=None) -> ft.Control:
        """The raid page's inline Pokemon picker with the Build button the picker needs outside a dialog."""
        picker = self.inline_pokemon_picker(field, on_changed)
        self.raid_pokemon_picker = picker
        return self.inline_picker_column(picker)

    def inline_pokemon_picker(self, field: Field, on_changed=None) -> PokemonPicker:
        """A single Pokemon picker, kept with its field key so its Build button and value stay paired."""
        current = command.offers(command.value_of(field, self.values))
        picker = PokemonPicker(self.app, self.game.key, current[0] if current else {},
                               on_changed or (lambda value: self.set_value(field, value)),
                               version=self.selected_version())
        self.inline_pickers[field.key] = picker
        return picker

    @staticmethod
    def inline_picker_column(picker: PokemonPicker) -> ft.Control:
        """The picker plus its Build button; a standalone picker does not place the button itself."""
        return ft.Column([
            picker.control,
            ft.Row([picker.build_button], alignment=ft.MainAxisAlignment.END),
        ], spacing=8, tight=True)

    def inline_pokemon_input(self, field: Field, on_changed=None) -> ft.Control:
        """An inline single Pokemon choice for a raid setting or partner outside a trade queue."""
        return self.inline_picker_column(self.inline_pokemon_picker(field, on_changed))

    def raid_next_step(self) -> ft.Control | None:
        """A phone shows the Session on its own tab; this is the one clear way to reach Start."""
        if not t.compact:
            return None
        return ft.Row([
            t.button(tr('games.raid_next_session_2b4c6d', 'Next: Session'),
                     lambda e: self.panes.show(1), "arrow-right")
        ], alignment=ft.MainAxisAlignment.END)

    def raid_pokemon_card(self) -> ft.Control | None:
        """The only Raid Pokemon control, the same card for Host and Join."""
        field = self.raid_field("--raid-pokemon")
        if field is None:
            return None

        def change_word(value) -> str:
            chosen = any(entry.get("file") for entry in command.offers(value))
            return (tr('games.raid_change_3f5a7b', 'Change') if chosen
                    else tr('games.raid_choose_7d3e5f', 'Choose'))

        current = command.offers(command.value_of(field, self.values))
        entry = current[0] if current and current[0].get("file") else {}
        opened = self.raid_pokemon_open if self.raid_pokemon_open is not None else not entry
        chevron = t.pixel_icon("chevron-down" if opened else "chevron-right", color=GAME_DIM)
        hint = t.text(tr('games.raid_collapse_2e4f6a', 'Collapse') if opened
                      else change_word(command.value_of(field, self.values)),
                      11, GAME_BLUE_LIGHT)
        summary = t.text(raid_pokemon_short(command.value_of(field, self.values)), 12,
                         GAME_TEXT if entry else GAME_DIM, expand=True,
                         text_align=ft.TextAlign.RIGHT, max_lines=1,
                         overflow=ft.TextOverflow.ELLIPSIS)
        body = ft.Container(visible=opened)

        def changed(value):
            self.set_value(field, value)
            self.raid_pokemon_open = False
            body.visible = False
            hint.value = change_word(value)
            chevron.src = "icons/chevron-right.svg"
            summary.value = raid_pokemon_short(value)
            summary.color = (GAME_TEXT if any(e.get("file") for e in command.offers(value))
                             else GAME_DIM)
            for control in (body, hint, chevron, summary):
                try:
                    control.update()
                except RuntimeError:
                    pass

        def toggle(e=None):
            body.visible = not body.visible
            self.raid_pokemon_open = body.visible
            hint.value = (tr('games.raid_collapse_2e4f6a', 'Collapse') if body.visible
                          else change_word(command.value_of(field, self.values)))
            chevron.src = f"icons/chevron-{'down' if body.visible else 'right'}.svg"
            for control in (body, hint, chevron):
                try:
                    control.update()
                except RuntimeError:
                    pass

        body.content = ft.Column([
            ft.Container(height=1, bgcolor=GAME_LINE),
            ft.Container(self.raid_pokemon_input(field, changed), padding=ft.Padding(16, 12, 16, 16)),
        ], spacing=0, tight=True)
        header = ft.Container(ft.Row([
            chevron,
            t.text(tr('games.raid_session_pokemon_1a2b3c', 'Raid Pokemon'), 14, GAME_TEXT,
                   weight=ft.FontWeight.W_600),
            summary,
            hint,
        ], spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            padding=ft.Padding(16, 12, 16, 12), on_click=toggle,
            tooltip=tr('games.raid_pokemon_toggle_6c8f1a', 'Show or hide the Raid Pokemon'))
        return game_card(ft.Column([header, body], spacing=0, tight=True))

    def raid_host_card(self) -> ft.Control:
        def pair(left, right) -> ft.Control | None:
            controls = [control for control in (left, right) if control is not None]
            if not controls:
                return None
            if len(controls) == 1:
                return controls[0]
            if t.compact:
                return ft.Column(controls, spacing=10, tight=True)
            return ft.Row(controls, spacing=12, vertical_alignment=ft.CrossAxisAlignment.START)

        version_field = self.raid_field("--raid-version")
        region_field = self.raid_field("--raid-map")
        progress_field = self.raid_field("--raid-progress")
        crystal_field = self.raid_field("--raid-event-group" if self.raid_event() is not None
                                        else "--raid-content")
        consoles_field = self.raid_field("--raid-players")
        advanced_fields = [field for field in (version_field, region_field, progress_field,
                                               crystal_field, consoles_field) if field is not None]
        advanced_summary = " · ".join(
            self.raid_choice_label(field, command.value_of(field, self.values))
            for field in advanced_fields)
        two_columns = not t.compact

        def setting(field, expand=True):
            return (t.labeled_control(field.label, self.input(field), expand=expand)
                    if field is not None else None)

        version = setting(version_field, expand=two_columns)
        region = setting(region_field, expand=two_columns)
        progress = setting(progress_field, expand=two_columns)
        crystal = setting(crystal_field, expand=two_columns)
        consoles = setting(consoles_field, expand=False)
        advanced_rows = [row for row in (pair(version, region), pair(progress, crystal), consoles)
                         if row is not None]

        more_open = self.raid_advanced_open
        more_chevron = t.pixel_icon("chevron-down" if more_open else "chevron-right", color=GAME_DIM)
        more_summary = t.text(advanced_summary, 11, GAME_DIM, expand=True, max_lines=1,
                              overflow=ft.TextOverflow.ELLIPSIS, text_align=ft.TextAlign.RIGHT,
                              visible=not more_open)
        more_hint = t.text(tr('games.raid_collapse_2e4f6a', 'Collapse') if more_open
                           else tr('games.raid_expand_8c1f2a', 'Expand'), 11, GAME_BLUE_LIGHT)
        more_body = ft.Container(ft.Column(advanced_rows, spacing=10, tight=True),
                                 visible=more_open, padding=ft.Padding(0, 10, 0, 0))

        def toggle_more(_e=None):
            self.raid_advanced_open = not self.raid_advanced_open
            more_body.visible = self.raid_advanced_open
            more_summary.visible = not self.raid_advanced_open
            more_hint.value = (tr('games.raid_collapse_2e4f6a', 'Collapse') if self.raid_advanced_open
                               else tr('games.raid_expand_8c1f2a', 'Expand'))
            more_chevron.src = f"icons/chevron-{'down' if self.raid_advanced_open else 'right'}.svg"
            for control in (more_body, more_summary, more_hint, more_chevron):
                try:
                    control.update()
                except RuntimeError:
                    pass

        more_header = ft.Container(ft.Row([
            more_chevron,
            t.text(tr('games.raid_more_settings_4e2a9b', 'More settings'), 12, GAME_MUTED,
                   weight=ft.FontWeight.W_600),
            more_summary,
            more_hint,
        ], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            padding=ft.Padding(12, 9, 12, 9), border_radius=8,
            bgcolor=ft.Colors.with_opacity(0.025, "#FFFFFF"),
            border=ft.Border.all(1, GAME_LINE), on_click=toggle_more)

        seed = self.raid_input("--raid-seed", expand=False)
        rewards = self.raid_input("--raid-reward", expand=False)
        body = [
            *([seed] if seed is not None else []),
            *([rewards] if rewards is not None else []),
            *([ft.Column([more_header, more_body], spacing=0, tight=True)] if advanced_rows else []),
        ]
        head = ft.Container(ft.Row([
            t.text(tr('games.raid_host_settings_9a0d1e', 'Host settings'), 14, GAME_TEXT,
                   weight=ft.FontWeight.W_600),
        ], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            padding=ft.Padding(16, 12, 16, 11),
            border=ft.Border(bottom=ft.BorderSide(1, GAME_LINE)))
        return game_card(ft.Column([
            head,
            ft.Container(ft.Column(body, spacing=14), padding=ft.Padding(16, 12, 16, 16)),
        ], spacing=0, tight=True))

    def raid_choice_label(self, field: Field, value) -> str:
        """One compact display label for a host context setting, localized."""
        if field is None:
            return ""
        if field.kind == "raidden":
            event = self.raid_event()
            if event is not None:
                try:
                    context = self.raid_context()
                    den = next(d for d in raid_events.dens(event, context["version"])
                               if d.group == str(value))
                    return translate(den.label)
                except (KeyError, StopIteration, ValueError):
                    pass
            return str(value)
        choices = self.raid_choices(field) or field.choices
        return translate(dict(choices).get(str(value), str(value)))

    def shiny(self) -> bool:
        return any(bool(command.value_of(f, self.values)) for f in self.tool.fields
                   if f.shiny and command.applies(f, self.tool, self.values))

    def species_sprite(self, fields: list[Field]) -> ft.Control | None:
        field = next((f for f in fields if f.kind == "species"), None)
        if field is None:
            return None
        value = str(command.value_of(field, self.values) or "")
        sprite = Sprite(self.app, int(value) if value.isdigit() else 0, self.shiny(), size=MINI)
        self.sprites[field.key] = sprite
        return sprite.control

    def description(self, field: Field) -> str:
        selected = command.value_of(field, self.values)
        detail = dict(field.choice_help).get(selected, "") if field.kind == "choice" else ""
        why = command.locked(field, self.tool, self.values) if field.your_ot else ""
        return " ".join(part for part in (field.help, detail, translate(why)) if part)

    def offer_queue(self, field: Field) -> OfferQueue:
        return OfferQueue(self.app, self.game.key, command.value_of(field, self.values), field.queue,
                          lambda v: self.set_value(field, v), version=self.selected_version())

    def selected_version(self) -> str:
        field = next((f for f in self.tool.fields if f.key == "--version"), None)
        if field is not None:
            return str(command.value_of(field, self.values) or "")
        return self.app.settings.version(self.game.key) if self.app.settings.split(self.game.key) else ""

    def input(self, field: Field, grouped: bool = False) -> ft.Control:
        value = command.value_of(field, self.values)
        if field.kind == "switch":
            why = command.locked(field, self.tool, self.values) if field.your_ot else ""
            control = t.switch(bool(value) and not why, lambda e: self.switched(field, e.control.value))
            control.disabled, control.opacity = bool(why), 0.45 if why else 1.0   # follow_locks
            return control
        if field.kind == "choice":
            choices = self.raid_choices(field) or field.choices
            control = t.dropdown([(k or EMPTY, translate(label)) for k, label in choices], value or EMPTY,
                                 on_select=lambda e: self.set_value(
                                     field, "" if e.control.value == EMPTY else e.control.value, rebuild=True))
            control.disabled = len(choices) == 1 and len(field.choices) > 1   # an event leaves one
            return control
        if field.kind == "raideventboss":
            event = self.raid_event()
            bosses = swsh_raid_event.hostable(event) if event is not None else []
            options = [(f"{v}:{stars}:{n}:{area}",
                        f"{'★' * stars} {b.name} · Lv {b.level} · {v.title()}" + (f" · {area}" if area != "Wild Area" else ""))
                       for v, stars, n, area, b in bosses]
            keys = [k for k, _ in options]
            chosen = value if value in keys else (keys[-1] if keys else "")
            if chosen != value and chosen:
                self.values[field.key] = chosen
            options = [(key, translate(label)) for key, label in options]
            control = t.dropdown(options or [(EMPTY, tr('games.no_boss_of_this_event_shows_in_a_den_8a4b1e', 'No boss of this event shows in a den'))],
                                 chosen or EMPTY, on_select=lambda e: self.set_value(field, e.control.value, rebuild=True))
            control.disabled = not options
            return control
        if field.kind == "raidden":
            event, context = self.raid_event(), self.raid_context()
            dens = raid_events.dens(event, context["version"]) if event is not None else []
            control = t.dropdown([(str(d.group), translate(d.label)) for d in dens], str(context.get("group", "")),
                                 on_select=lambda e: self.set_value(field, e.control.value, rebuild=True))
            control.disabled = len(dens) == 1
            return control
        if field.kind in NAME_LISTS:
            def picked(v):
                self.set_value(field, v)
                if field.key in self.sprites:
                    self.sprites[field.key].show(int(v) if str(v).isdigit() else 0, self.shiny())
            return NamePicker(self.app, self.game.key, field.kind, value, picked,
                              optional=not field.default).control
        if field.kind == "pokemon" and field.events:
            values = self.values

            def picked(chosen):
                if self.values is values:
                    self.set_value(field, chosen)
                else:
                    values[field.key] = chosen
                    self.app.settings.save()

            return EventGiftPicker(self.app, self.game.key, value, picked,
                                   limit=field.queue).control
        if field.kind == "pokemon" and field.queued:
            return self.offer_queue(field).control
        if field.kind == "pokemon":
            first = command.offers(value)
            return PokemonPicker(self.app, self.game.key, first[0] if first else {},
                                 lambda v: self.set_value(field, v),
                                 version=self.selected_version()).control
        if field.kind == "rewards":
            den = (lambda: command.reward_den(self.tool, self.values)) if self.tool.key == "swsh-raid-host" else None
            self.reward_picker = RewardPicker(self.app, self.game.key, value, lambda v: self.set_value(field, v), den=den)
            return self.reward_picker.control
        if field.kind == "raidseed":
            self.seed_picker = RaidSeedPicker(
                self.app, value, lambda v: self.set_value(field, v),
                context=self.raid_context, on_context_change=self.set_raid_context)
            return self.seed_picker.control
        if field.kind == "lairseed":
            return LairSeedPicker(self.app, value, lambda v: self.set_value(field, v)).control
        if field.kind == "linkcode":
            return LinkCodePicker(self.app, value, lambda v: self.set_value(field, v)).control
        if field.kind == "code":
            return DigitCode(value, lambda v: self.set_value(field, v), length=field.length).control
        if field.kind == "file":
            return PathField(self.app.picker, lambda: os.path.expanduser("~"), value or "", "file", field.exts,
                             lambda v: self.set_value(field, v)).control
        def refused(value) -> str:
            return (command.limit_error(field, value) if field.limits
                    else command.code_error(field, value) if field.bounds else "")

        def changed(e):
            if field.limits or field.bounds:
                e.control.error = refused(e.control.value) or None
                e.control.update()
            self.set_value(field, e.control.value, typed=True)

        box = t.field(value=str(value), mono=field.kind == "number", error_max_lines=2,
                      digits=field.kind == "number",
                      width=180 if field.kind == "number" and not grouped else None,
                      error=refused(value) or None, on_change=changed,
                      expand=field.kind != "number" or grouped)
        return box if grouped or field.kind == "number" else ft.Row([box])

    # All tab

    def all_rows(self) -> list[ft.Control]:
        search = t.field(value=self.search, hint=tr('games.search_the_options_596033', 'Search the options'), autofocus=False,
                         prefix_icon=ft.Container(t.pixel_icon("search", color=t.FAINT),
                                                  width=40, alignment=ft.Alignment.CENTER),
                         on_change=self._search)
        self.flag_list = ft.Column(spacing=0)
        self._fill_flags()
        return [t.card(tr('games.advanced_options_9443ff', 'Advanced options'), ft.Column([search, self.flag_list], spacing=10,
                                                     horizontal_alignment=ft.CrossAxisAlignment.STRETCH),
                       ADVANCED_NOTE)]

    def _search(self, e) -> None:
        self.search = e.control.value
        self._fill_flags()
        self.flag_list.update()

    def _fill_flags(self) -> None:
        try:
            flags = flags_of(self.tool.script)
        except Exception as error:
            self.flag_list.controls = [t.text(tr('games.could_not_read_the_options_8d9eb8', 'Could not read the options: {value0}', value0=error), 12, t.RED)]
            return
        query = self.search.lower().strip()
        hidden = {f.key: f for f in self.tool.fields if f.hidden}
        if any(f.kind == "builder" for f in self.tool.fields):   # the Gift card sets these
            owned = gift_builder.owned_flags(self.tool)
            flags = [f for f in flags if f.option not in owned]
        rows = []
        # The settings kept off the Basic tab come first.
        for flag in sorted(flags, key=lambda f: f.option not in hidden):
            field = hidden.get(flag.option)
            localized = help_text(self.tool.key, flag.option, flag.help)
            text = " ".join((flag.option, flag.help, localized, field.label, field.help) if field else (flag.option, flag.help, localized))
            if query and query not in text.lower():
                continue
            rows.append(self.flag_row(flag))
        empty = tr('games.no_option_matches_278e25', 'No option matches.') if flags else tr('games.this_tool_takes_no_options_beyond_its_basic_fields_260710', 'This tool takes no options beyond its Basic fields.')
        self.flag_list.controls = rows[:200] or [t.text(empty, 12, t.MUTED)]

    def flag_row(self, flag) -> ft.Control:
        # A field kept off the Basic tab is set here, on its own value, default included.
        bound = next((f for f in self.tool.fields if f.hidden and f.key == flag.option), None)
        value = command.value_of(bound, self.values) if bound else self.extra.get(flag.option)

        def store(v, typed=False):
            if bound:
                self.set_value(bound, v if v not in (None, "") else bound.default, typed=typed)
                return
            if v in (None, "", False):
                self.extra.pop(flag.option, None)
            else:
                self.extra[flag.option] = v
            if typed:
                ft.context.disable_auto_update()
                self.settle(lambda: (self.app.settings.save(), self.session.refresh()))
                return
            self.app.settings.save()
            self.session.refresh()
            if flag.kind == "choice":
                self._fill_flags()
                self.flag_list.update()

        if flag.kind == "switch":
            control = t.switch(bool(value), lambda e: store(e.control.value))
        elif flag.kind == "choice":
            control = ft.Container(t.dropdown([(EMPTY, tr("games.default_choice", "default"))] + [(c, translate(c)) for c in flag.choices],
                                              value or EMPTY,
                                              on_select=lambda e: store("" if e.control.value == EMPTY else e.control.value)),
                                   width=220)
        else:
            default = "" if flag.default in (None, [], "") else str(flag.default)
            control = ft.Container(t.field(value=value or "", hint=default, mono=True,
                                           on_change=lambda e: store(e.control.value, typed=True)), width=220)
        detail = ""
        for field in self.tool.fields:
            if field.flag == flag.option and field.choice_help:
                detail = dict(field.choice_help).get(value or flag.default, "")
                break
        lines = ([bound.help] if bound and bound.help else [help_text(self.tool.key, flag.option, flag.help)])
        if detail:
            lines.append(detail)
        help_ = t.text("\n".join(l for l in lines if l) or tr('games.no_description_06a694', 'No description.'), 12, t.MUTED, max_lines=4,
                       overflow=ft.TextOverflow.ELLIPSIS)

        def toggle(e):
            help_.max_lines = None if help_.max_lines else 4
            help_.update()

        return ft.Container(ft.Row([
            ft.Column([ft.Row([t.text(bound.label, 13, weight=ft.FontWeight.W_600),
                               t.text(flag.option, 12, t.BLUE if value != bound.default else t.MUTED,
                                      font_family=t.MONO)], spacing=8) if bound else
                       t.text(flag.option, 13, t.BLUE if value else t.TEXT, font_family=t.MONO),
                       ft.Container(help_, on_click=toggle, tooltip=tr('games.show_all_2150d8', 'Show all') if len(lines) > 4 else None)],
                      spacing=3, expand=True),
            control,
        ], spacing=12, vertical_alignment=ft.CrossAxisAlignment.START),
            border=ft.Border(top=ft.BorderSide(1, t.DIVIDER)), padding=ft.Padding(0, 12, 0, 12))


def pokemon_row(app, species: int, shiny: bool, summary: str, tip: str = "", form: int = 0,
                sweet: int | None = None) -> ft.Control:
    """A small sprite, then pokeldn.pokemon.summary on two lines: species, level and shininess, then the rest."""
    head, rest = summary_lines(summary)
    lines = [t.text(head, 13, weight=ft.FontWeight.W_600, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS)]
    if rest:
        lines.append(t.text(rest, 12, t.MUTED, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS))
    return ft.Container(ft.Row([Sprite(app, species, shiny, size=MINI, form=form, sweet=sweet).control,
                                ft.Column(lines, spacing=0, expand=True)],
                               spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                        tooltip=tip or None)


def amount_of(done: int, total: int, unit: str) -> str:
    """'1.20 of 5.20 GB' in the unit the total reads best in, or '3 of 12'."""
    if unit != "bytes":
        return tr('games.of_ca6c5e', '{value0} of {value1}', value0=done, value1=total)
    scale, name = next(((s, n) for s, n in ((1e9, "GB"), (1e6, "MB"), (1e3, "KB")) if total >= s), (1, "B"))
    return tr('games.of_75b2ec', '{value0:.2f} of {value1:.2f} {value2}',
              value0=done / scale, value1=total / scale, value2=name)


def per_second(rate: float, unit: str) -> str:
    if unit != "bytes":
        return tr('games.a_second_5442a7', '{value0:.1f} a second', value0=rate)
    scale, name = (1e6, "MB/s") if rate >= 1e6 else (1e3, "KB/s")
    return f"{rate / scale:.2f} {name}"


def time_left(seconds: float | None) -> str:
    if seconds is None:
        return ""
    minutes = round(seconds / 60)
    if minutes < 1:
        return tr('games.under_a_minute_left_782d1a', 'under a minute left')
    if minutes < 60:
        return tr('games.min_left_5a8279', '{value0} min left', value0=minutes)
    return tr('games.h_min_left_2f1238', '{value0} h {value1:02d} min left', value0=minutes // 60,
              value1=minutes % 60)


class SessionPanel:
    def __init__(self, app, games: GamesView):
        self.app, self.games = app, games
        self.tool: Tool | None = None
        self.stopping = False
        self.pulsing = False
        self.status_dot = ft.Container(width=6, height=6, border_radius=3, bgcolor=t.MUTED,
                                       animate_opacity=ft.Animation(800, ft.AnimationCurve.EASE_IN_OUT),
                                       on_animation_end=self._pulse)
        self.status_text = t.text(tr('games.not_connected_6f2a1b', 'Not connected'), 11, GAME_MUTED, no_wrap=True)
        self.status_label = ft.Semantics(content=ft.Row([self.status_dot, self.status_text], spacing=6, tight=True),
                                         label=tr('games.idle_ab0171', 'Idle'))
        self.status = ft.Container(self.status_label, padding=ft.Padding(8, 3, 8, 3),
                                   border=ft.Border.all(1, GAME_LINE_STRONG), border_radius=999,
                                   tooltip=tr('games.idle_ab0171', 'Idle'))
        self.conn_state = t.text(tr('games.standby_7a3c2d', 'Standby'), 11, GAME_TEXT, font_family=t.MONO)
        self.conn_radio = t.text(tr('games.not_ready_b7e1f4', 'Not ready'), 11, GAME_TEXT, font_family=t.MONO)
        self.conn_host = t.text(tr('games.off_2c8d5e', 'Off'), 11, GAME_TEXT, font_family=t.MONO)
        self.conn_offering = t.text(tr('games.n_pokemon_4e9a6b', '{value0} Pokemon', value0=0),
                                    11, GAME_TEXT, font_family=t.MONO)
        self.conn_host_label = t.text(tr('games.host_d4a1c7', 'Host'), 11, GAME_DIM, expand=True)

        def conn_row(label, value: ft.Text, last: bool = False) -> ft.Container:
            left = t.text(label, 11, GAME_DIM, expand=True) if isinstance(label, str) else label
            return ft.Container(ft.Row([
                left, value,
            ], vertical_alignment=ft.CrossAxisAlignment.CENTER),
                padding=ft.Padding(10, 7, 10, 7),
                border=None if last else ft.Border(bottom=ft.BorderSide(1, GAME_LINE)))

        self.conn_last_row = conn_row(tr('games.waiting_to_trade_8e5b3f', 'To trade'),
                                      self.conn_offering, last=True)
        self.conn_list = ft.Container(ft.Column([
            conn_row(tr('games.connection_state_c3f7a8', 'Connection'), self.conn_state),
            conn_row(tr('games.local_wireless_5b2e9d', 'Local wireless'), self.conn_radio),
            conn_row(self.conn_host_label, self.conn_host),
            self.conn_last_row,
        ], spacing=0, tight=True), border=ft.Border.all(1, GAME_LINE), border_radius=9,
            bgcolor=ft.Colors.with_opacity(0.2, "#000000"))
        self.board_line = ft.Container()   # the checklist before Start, or one line once all is set
        self.raid_pokemon = ft.Container(visible=False)
        self.offering = ft.Container(visible=False)
        self.transfer = ft.Container(visible=False)   # a save transfer's or a `[progress]` line's bar
        self.rates: dict[str, progress.Rate] = {}     # each `[progress]` title's rate
        self.run_cards: dict[str, dict] = {}          # a built-in run's `[panel]` cards by id
        self.offered = None                # what the offering card shows, to rebuild it only on a change
        self.traded = 0                    # the run's completed trades, from its `[done] trade N` lines
        self.last_trainer = None           # the console trainer the run last named
        self.bank_trades = bank.TradeSession([])
        self.running_game: Game | None = None
        self.running_tool: Tool | None = None
        self.restart: tuple[Game, Tool] | None = None   # Start on another tool: stop this run, then start that one
        self.notice = ft.Container(visible=False)
        self.watch = failure.Watch(False)
        self.failure = None
        self.elapsed = 0
        self.skip = 0              # offers traded in an earlier run of a retried chain
        self.retries = 0
        self.retry_at = None
        self.received = ft.Container(visible=False)
        self.run = None                    # (process, stamp, game) of the last run started
        self.seen: dict[str, tuple] = {}   # a received file -> (size, mtime, what PKHeX read, or None)
        self.steps = ft.Container()
        self.shown_steps = None     # the steps last drawn
        self.steps_open = False     # the session shows the first console hint until asked for all
        self._checklist_key = None
        self._action_key = None
        self._command = None
        self._connection = None
        self._raid_key = None
        self._queue_size = None
        self._queues_dirty = True
        self._pending_updates: list[ft.Control] = []
        self.action = ft.Container()
        command_block = CodeBlock(app)
        self.command_text = command_block.text
        self.command_box = command_block.control
        self.command_box.visible = False
        self.log = Log(app.page, tr('games.the_session_s_output_appears_here_07c340', "The session's output appears here."),
                       private=lambda: app.settings.names())
        self.queues: list = []                 # the right pane's trade queues, one per Pokemon field
        self.queue_previews: list = []         # (editable queue, Session preview) on the overview
        self.queue_host = ft.Column(spacing=14)
        self.queue_footer_host = ft.Column(spacing=8)
        self.queue_box = ft.Container(self.queue_host, clip_behavior=ft.ClipBehavior.HARD_EDGE)
        self.queue_preview_hint = t.text(
            tr('games.queue_preview_hint', 'Preview · edit this queue in Local Trade'), 11, GAME_DIM)
        tools = ft.Row([
            t.icon_button("code", self._toggle_command, tr('games.show_the_command_324bde', 'Show the command')),
            t.icon_button("copy", self._copy_log, tr('games.copy_the_log_e01862', 'Copy the log')),
            t.icon_button("folder", self._open_received, tr('games.open_the_received_folder_aae612', 'Open the Received folder')),
        ], spacing=0)
        # The steps and the output live in the middle pane, under the tool's options.
        self.output = ft.Container(ft.Column([
            ft.Row([ft.Container(expand=True), tools]),
            self.command_box,
            ft.Container(self.log.control, height=132),
        ], spacing=10))
        session_head = ft.Container(ft.Row([
            t.text(tr('games.pane_session', 'Session'), 14, GAME_TEXT,
                   weight=ft.FontWeight.W_700, expand=True),
            self.status,
        ], vertical_alignment=ft.CrossAxisAlignment.CENTER),
            padding=ft.Padding(14, 12, 14, 12),
            border=ft.Border(bottom=ft.BorderSide(1, GAME_LINE)))
        self.session_scroll = ft.Container(t.fade(ft.Column([
            self.notice, self.conn_list, self.board_line, self.raid_pokemon, self.queue_box, self.queue_footer_host,
            self.offering, self.transfer, self.received, self.steps, self.output,
        ], spacing=14, scroll=ft.ScrollMode.AUTO)),
            padding=ft.Padding(14, 12, 14, 12), expand=True)
        self.action_footer = ft.Container(
            self.action, padding=ft.Padding(14, 10, 14, 10),
            border=ft.Border(top=ft.BorderSide(1, GAME_LINE)))
        body = ft.Column([
            session_head,
            # Checks, queue, steps and output scroll; Start/Stop stays anchored at the bottom.
            self.session_scroll,
            self.action_footer,
        ], spacing=0, expand=True, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
        if t.compact:
            self.control = t.panel(body)
        else:
            card = game_card(body, radius=12)
            card.expand = True
            self.control = ft.Container(card, expand=True,
                                        padding=ft.Padding(14, 14, 14, 14),
                                        bgcolor=ft.Colors.with_opacity(0.55, "#090C11"),
                                        border=ft.Border(left=ft.BorderSide(1, GAME_LINE)))
        self.set_status(tr('games.ready_5fa7aa', 'Ready'), t.MUTED)
        app.board_listeners.append(lambda: self.refresh() if games.visible else None)

    def set_status(self, label: str, color: str) -> None:
        description = tr('games.idle_ab0171', 'Idle') if label == tr("games.ready_5fa7aa", "Ready") else label
        running = label.startswith(tr('games.running_f4ccae', 'Running'))
        self.status_dot.bgcolor = color
        self.status_text.value = (tr('games.not_connected_6f2a1b', 'Not connected') if
                                  label == tr('games.ready_5fa7aa', 'Ready') else
                                  tr('games.running_short_9d4e2f', 'Running') if running else label)
        self.conn_state.value = (tr('games.standby_7a3c2d', 'Standby') if
                                 label == tr('games.ready_5fa7aa', 'Ready') else
                                 tr('games.running_short_9d4e2f', 'Running') if running else label)
        self.status.tooltip = description
        self.status_label.label = description
        if running and not self.pulsing:
            self.status_dot.opacity = 0.35
        elif not running:
            self.status_dot.opacity = 1
        self.pulsing = running

    def _pulse(self, e) -> None:
        if self.pulsing:
            self.status_dot.opacity = 1 if self.status_dot.opacity < 1 else 0.35
            self.status_dot.update()

    def show(self, tool: Tool) -> None:
        if tool is not self.tool:
            self._checklist_key = self._action_key = self._command = None
            self._connection = self._raid_key = self._queue_size = None
        if tool is not self.tool and not (self.app.process and self.app.process.running):
            self.log.clear()
            self.set_status(tr('games.ready_5fa7aa', 'Ready'), t.MUTED)
            self.failure = None
            self.retry_at = None
            self.retries = 0
            self.skip = 0
            self.render_notice(update=False)
            self.seen, self.received.content, self.received.visible = {}, None, False
            self.transfer.content, self.transfer.visible = None, False
            self.run_cards = {}
            self.traded = 0
        self.tool, self.shown_steps = tool, None
        self.conn_host_label.value = (
            tr('games.raid_join_status_6a8d9e', 'Join status')
            if tool.key in ("sv-raid-join", "swsh-raid-join")
            else tr('games.host_d4a1c7', 'Host'))
        self.steps_open = False
        self.build_queues()
        self.refresh(update=False)

    def build_queues(self) -> None:
        """The right pane's trade queues, one per Pokemon field of the tool (usually exactly one)."""
        self.queues = []
        self.queue_previews = []
        self.queue_host.controls = []
        self.queue_footer_host.controls = []
        self._queues_dirty = True
        raid = is_raid_tool(self.tool)
        self.queue_box.visible = not raid
        if hasattr(self, "conn_last_row"):
            self.conn_last_row.visible = not raid
        if hasattr(self, "raid_pokemon"):
            self.raid_pokemon.visible = raid
        if raid:
            self.queue_host.visible = False
            self.queue_footer_host.visible = False
            return
        if hasattr(self, "raid_pokemon"):
            self.raid_pokemon.content = None
        overview_preview = getattr(self.games, "page", "") == "overview"
        for field in self.tool.fields:
            if (not is_offer_field(self.tool, field)
                    or not command.applies(field, self.tool, self.games.values)):
                continue
            value = command.value_of(field, self.games.values)
            if field.events:
                queue = EventGiftQueue(self.app, self.games.game.key, value,
                                       lambda v, f=field: self.games.set_value(f, v),
                                       limit=field.queue)
                self.queues.append(queue)
                if overview_preview:
                    preview = EventGiftQueue(self.app, self.games.game.key, value,
                                             lambda value: None, limit=field.queue,
                                             read_only=True)
                    preview.values = queue.values
                    preview.render()
                    preview._source_snapshot = repr(queue.values)
                    self.queue_previews.append((queue, preview))
                    self.queue_host.controls.append(preview.control)
                else:
                    self.queue_host.controls.append(queue.control)
                continue
            queue = OfferQueue(self.app, self.games.game.key, value,
                               field.queue, lambda v, f=field: self.games.set_value(f, v),
                               version=str(self.games.values.get("--version", "")))
            queue.on_edit = lambda slot, q=queue: self.games.show_editor(q, slot)
            self.queues.append(queue)
            if overview_preview:
                preview = OfferQueue(self.app, self.games.game.key, value, field.queue,
                                     lambda value: None, version=queue.version, read_only=True)
                # A preview must not share the editable queue's row controls: it renders a read-only
                # copy, and the centre keeps its edit and remove buttons.
                preview.slots = [{"value": dict(slot["value"]), "row": ft.Row(spacing=10)}
                                 for slot in queue.slots]
                preview._render()
                preview._source_snapshot = repr([slot["value"] for slot in queue.slots])
                self.queue_previews.append((queue, preview))
                self.queue_host.controls.append(preview.control)
            else:
                self.queue_host.controls.append(queue.control)
                self.queue_footer_host.controls.append(queue.footer)
        if overview_preview and self.queue_previews:
            self.queue_host.controls.append(self.queue_preview_hint)
        self.queue_host.visible = bool(self.queues)
        self.queue_footer_host.visible = bool(self.queue_footer_host.controls)
        self._size_queue(update=False)

    def _session_visible(self) -> bool:
        """Whether the Session pane is on screen on a phone; on a computer it always is."""
        panes = getattr(self.games, "panes", None)
        return panes is None or getattr(panes, "index", 0) == 1

    def _send(self, control: ft.Control) -> None:
        try:
            control.update()
        except RuntimeError:
            pass

    def _touch(self, control: ft.Control, changed: bool, update: bool) -> None:
        """Send only the control that changed; while hidden, hold it until Session opens."""
        if not changed:
            return
        if not update or not self._session_visible():
            pending = getattr(self, "_pending_updates", None)
            if pending is None:
                self._pending_updates = pending = []
            if not any(item is control for item in pending):
                pending.append(control)
            return
        self._send(control)

    def flush(self) -> None:
        """Send what changed while the phone's Session pane was hidden."""
        if not self._session_visible():
            return
        pending = getattr(self, "_pending_updates", None)
        if not pending:
            return
        self._pending_updates = []
        for control in pending:
            self._send(control)

    def _sync_queue_previews(self, update: bool = True) -> None:
        """The Session preview reads the same slots; the centre keeps every edit control."""
        for queue, preview in getattr(self, "queue_previews", ()):
            snapshot = repr(queue.values if isinstance(preview, EventGiftQueue)
                            else [slot["value"] for slot in queue.slots])
            if snapshot == getattr(preview, "_source_snapshot", None):
                continue
            preview._source_snapshot = snapshot
            if isinstance(preview, EventGiftQueue):
                preview.values = queue.values
                preview.render()
            else:
                preview.slots = [{"value": dict(slot["value"]), "row": ft.Row(spacing=10)}
                                 for slot in queue.slots]
                preview._render()
            self._touch(preview.control, True, update)

    def _size_queue(self, update: bool = True) -> None:
        """Keep a full party inside the design's offering height; the rows scroll instead of growing."""
        count = sum(len(queue.slots) for queue in self.queues if isinstance(queue, OfferQueue))
        size = (188, ft.ScrollMode.AUTO) if count > 3 else (None, None)
        if size == getattr(self, "_queue_size", None):
            return
        self._queue_size = size
        self.queue_box.height, self.queue_host.scroll = size
        self._touch(self.queue_box, True, update)

    def render_raid_pokemon(self) -> bool:
        """Session's read-only confirmation of the one raid partner chosen in the workspace."""
        if not hasattr(self, "raid_pokemon"):
            return False
        if not is_raid_tool(self.tool):
            changed = (getattr(self, "_raid_key", None) is not None
                       or self.raid_pokemon.visible or self.raid_pokemon.content is not None)
            self._raid_key = None
            self.raid_pokemon.visible = False
            self.raid_pokemon.content = None
            return changed
        entries = self.offered_entries()
        entry = entries[0] if entries else {}
        summary = (raid_pokemon_short(entry) if entry
                   else tr('games.raid_console_party_5b7e2a', "Console's first party Pokemon")
                   if getattr(self.tool, "key", "") == "swsh-raid-join"
                   else tr('games.raid_no_pokemon_7c8d9e', 'No Pokemon selected'))
        key = (summary, bool(entry), entry.get("file", ""), entry.get("species", 0),
               bool(entry.get("shiny")))
        if key == getattr(self, "_raid_key", None):
            return False
        self._raid_key = key
        self.raid_pokemon.content = ft.Column([
            t.text(tr('games.raid_session_pokemon_1a2b3c', 'Raid Pokemon'), 11, GAME_MUTED,
                   weight=ft.FontWeight.W_600),
            t.text(summary, 13, GAME_TEXT if entry else GAME_DIM, weight=ft.FontWeight.W_600,
                   max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
        ], spacing=4, tight=True)
        self.raid_pokemon.padding = ft.Padding(12, 10, 12, 10)
        self.raid_pokemon.border_radius = 9
        self.raid_pokemon.bgcolor = ft.Colors.with_opacity(0.03, "#FFFFFF")
        self.raid_pokemon.border = ft.Border.all(1, GAME_LINE)
        self.raid_pokemon.visible = True
        return True

    def render_steps(self) -> bool:
        """The console steps as the tool's fields stand: a task's own steps follow its choice."""
        steps = command.steps(self.tool, self.games.values)
        shown = (tuple(steps), self.steps_open)
        if shown == self.shown_steps:
            return False
        self.shown_steps = shown
        if not steps:
            body = None
            trailing = None
        elif self.steps_open:
            body = t.step_list(steps)
            trailing = t.link_button(tr('games.hide_steps_7e2c11', 'Hide'), self._toggle_steps)
        else:
            body = t.text(steps[0], 11.5, GAME_MUTED, max_lines=2,
                          overflow=ft.TextOverflow.ELLIPSIS)
            trailing = (t.link_button(
                tr('games.show_all_steps_f0b3d7', 'Show all ({value0})', value0=len(steps)),
                self._toggle_steps) if len(steps) > 1 else None)
        head = ft.Row([ft.Container(expand=True), trailing], spacing=8) if trailing else None
        self.steps.content = ft.Column([*([head] if head else []), *([body] if body else [])],
                                       spacing=8, tight=True)
        return True

    def _toggle_steps(self, e=None) -> None:
        self.steps_open = not self.steps_open
        self._touch(self.steps, self.render_steps(), True)

    def checklist(self, status=None) -> list[tuple[str, str, str, str]]:
        """(state, what, how to fix it, the page that fixes it) for each thing Start needs.
        state is ok, wait, warn (Start still allowed) or block."""
        items = [
            ("ok", tr('games.switch_keys_added_0e91df', 'Switch keys added'), "", "") if not keys_problem(self.app.settings.keys) else
            ("block", tr('games.add_your_switch_keys_c4f190', 'Add your Switch keys'),
             keys_problem(self.app.settings.keys) or tr('games.choose_prod_keys_in_settings_259956', 'Choose prod.keys in Settings.'), "settings"),
        ]
        if self.app.settings.radio:
            radio = self.app.plugin_radio()
            items.append(("ok", tr('games.radio_78fa73', 'Radio: {value0}', value0=radio.label), "", "") if radio else
                         ("block", tr('games.radio_plugin_not_loaded_199762', 'Radio plugin not loaded'), tr('games.turn_its_plugin_on_or_pick_the_board_d49846', 'Turn its plugin on, or pick the board.'),
                          "settings"))
        else:
            status = status or self.app.board_status()
            board_state = ("ok" if status.ready else "wait" if status.state == "checking" else
                           "block" if status.state in ("missing", "choose", "controller") else "warn")
            items.append((board_state, status.title, "" if status.ready else status.detail, "board"))
        game = getattr(getattr(self, "games", None), "game", None)
        game_key = getattr(game, "key", None) or self.tool.key.split("-")[0]
        if error := getattr(self.app.settings, "name_error", lambda game: "")(game_key):
            items.append(("block", tr('games.check_your_trainer_name_2f4e6a', 'Check your trainer name'),
                          translate(error), "settings"))
        missing = command.missing_offer(self.tool, self.games.values)
        if missing:
            if is_sv_raid_tool(self.tool):
                text = (tr('games.raid_pokemon_missing_5f3b7c',
                           'Choose and build the Raid Pokemon first.')
                        if missing.startswith("Build the Pokemon") else translate(missing))
                items.append(("block", tr('games.raid_session_pokemon_1a2b3c', 'Raid Pokemon'),
                              text, ""))
            elif is_swsh_raid_tool(self.tool):
                field = missing_offer_field(self.tool, self.games.values)
                boss = field is not None and field.key == RAID_BOSS
                text = (tr('games.raid_boss_missing_7d2e4a',
                           'Choose and build the Raid Boss first.') if boss else
                        tr('games.raid_pokemon_missing_5f3b7c',
                           'Choose and build the Raid Pokemon first.')
                        if missing.startswith("Build the Pokemon") else translate(missing))
                items.append(("block",
                              tr('catalog.boss_8f6c1d', 'Boss') if boss
                              else tr('games.raid_session_pokemon_1a2b3c', 'Raid Pokemon'),
                              text, ""))
            else:
                shown = translate(missing)
                hint = (tr('games.pick_a_species_then_press_build_e1b97f',
                           ' Pick a species, then press Build.')
                        if shown.startswith(tr('games.build_bdd254', 'Build')) else "")
                items.append(("block", tr('games.pokemon_to_offer_585ae1', 'Pokemon to offer'),
                              shown + hint, ""))
        items += [("block", tr('games.check_the_options_c715a0', 'Check the options'), translate(problem), "") for problem in
                  command.problems(self.tool, self.games.values)]
        return items

    def render_checklist(self, items) -> ft.Control:
        colors = {"ok": t.GREEN, "wait": t.BLUE, "warn": t.AMBER, "block": t.RED}
        labels = {"settings": tr('games.settings_74a883', 'Settings'), "board": tr('games.board_4816cb', 'Board')}
        rows = []
        for state, what, how, page in items:
            detail = ([t.text(how, 10.5, GAME_DIM, max_lines=2, overflow=ft.TextOverflow.ELLIPSIS)] if how else [])
            row = ft.Row([
                ft.Container(width=5, height=5, border_radius=3, bgcolor=colors[state]),
                ft.Column([t.text(what, 11.5, GAME_MUTED, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS), *detail],
                          spacing=0, expand=True),
                *([t.text(labels[page], 10.5, GAME_BLUE_LIGHT)] if page and state != "ok" else []),
            ], spacing=7, vertical_alignment=ft.CrossAxisAlignment.START)
            if page and state != "ok":
                row.on_click = lambda e, key=page: self.app.navigate(key)
                row.tooltip = labels[page]
            rows.append(row)
        return ft.Column(rows, spacing=5, tight=True)

    def refresh(self, update: bool = True) -> None:
        tool, s = self.tool, self.app.settings
        self._sync_queue_previews(update=update)
        self._size_queue(update=update)
        if getattr(self, "_queues_dirty", False):
            self._queues_dirty = False
            for control in (self.queue_box, self.queue_footer_host, self.conn_list):
                self._touch(control, True, update)
        running = bool(self.app.process and self.app.process.running)
        session = running and self.run is not None and self.run[0] is self.app.process
        here = session and self.running_tool is tool
        status = self.app.board_status()
        items = self.checklist(status)
        connection = (
            self.conn_state.value,
            tr('games.ready_5fa7aa', 'Ready') if status.ready else tr('games.not_ready_b7e1f4', 'Not ready'),
            tr('games.on_2a7c9e', 'On') if running else tr('games.off_2c8d5e', 'Off'),
            tr('games.n_pokemon_4e9a6b', '{value0} Pokemon', value0=len(self.offered_entries())),
        )
        if connection != getattr(self, "_connection", None):
            self._connection = connection
            for control, value in zip(
                    (self.conn_state, self.conn_radio, self.conn_host, self.conn_offering), connection):
                if control.value != value:
                    control.value = value
                    self._touch(control, True, update)
        checklist_key = (here, tuple(items))
        if checklist_key != getattr(self, "_checklist_key", None):
            self._checklist_key = checklist_key
            self.board_line.content = None if here else self.render_checklist(items)
            self._touch(self.board_line, True, update)
        blocked = any(state == "block" for state, *_ in items)
        if here:
            action_key = ("stop", tool.key)
        elif session:
            running_tool = getattr(self, "running_tool", None)
            action_key = ("restart", getattr(running_tool, "key", ""),
                          getattr(running_tool, "name", ""), bool(self.restart), blocked,
                          bool(tool.unavailable))
        else:
            action_key = ("start", tool.key, bool(self.app.busy), blocked, bool(tool.unavailable))
        if action_key != getattr(self, "_action_key", None):
            self._action_key = action_key
            if here:
                action = t.button(tr('games.stop_cae7d5', 'Stop'), self._stop, "stop", t.RED,
                                  expand=True, height=t.control_height())
            elif session:
                action = t.button(
                    tr('games.stop_and_start_7d52f6', 'Stop {value0} and start',
                       value0=getattr(getattr(self, "running_tool", None), "name", "")),
                    self._start, "play", expand=True, height=t.control_height(),
                    disabled=self.restart or blocked or bool(tool.unavailable))
            else:
                action = t.button(tr('games.start_e4bb9f', 'Start'), self._start, "play", expand=True,
                                  height=t.control_height(),
                                  disabled=self.app.busy or blocked or bool(tool.unavailable))
            self.action.content = ft.Row([action])
            self._touch(self.action, True, update)
        self._touch(self.raid_pokemon, self.render_raid_pokemon(), update)
        self._touch(self.steps, self.render_steps(), update)
        self._touch(self.offering, self.render_offering(), update)
        try:
            command_line = shlex.join([tool.script, *command.build(
                tool, self.games.values, self.games.extra, s, stamp="STAMP")])
        except OSError as error:
            command_line = f"{error}"
        if command_line != getattr(self, "_command", None):
            self._command = command_line
            self.command_text.value = command_line
            if self.command_box.visible:
                self._touch(self.command_text, True, update)
        if update:
            self.flush()

    def offered_entries(self, values: dict | None = None, tool: Tool | None = None) -> list[dict]:
        """The queued offers in the order the launcher trades them."""
        tool = tool or self.tool
        values = self.games.values if values is None else values
        return [entry for field in tool.fields
                if is_offer_field(tool, field) and command.applies(field, tool, values)
                for entry in command.offers(command.value_of(field, values))[:field.queue]
                if entry.get("file")]

    def _stored(self, tool: Tool | None = None) -> dict:
        """The saved values for a tool, with a small fallback for lightweight test views."""
        stored = getattr(self.games, "stored", None)
        if callable(stored):
            return stored(tool)
        return {"values": getattr(self.games, "values", {}),
                "extra": getattr(self.games, "extra", {})}

    def remaining(self, skip: int, tool: Tool | None = None) -> dict | None:
        """The tool's values with the first `skip` offers left out, for a retried trade chain."""
        tool = tool or self.tool
        values = dict(self._stored(tool)["values"])
        for field in tool.fields:
            if (not is_offer_field(tool, field) or not skip
                    or not command.applies(field, tool, values)):
                continue
            entries = command.offers(command.value_of(field, values))[:field.queue]
            if entries:
                if skip >= len(entries):
                    return None
                values[field.key] = entries[skip:]
        return values

    def render_notice(self, update: bool = True) -> None:
        """Show a failed run, its fix, and any retry countdown above the session."""
        notice = getattr(self, "notice", None)
        if notice is None:
            return
        running = bool(self.app.process and self.app.process.running)
        elapsed = getattr(self, "elapsed", 0)
        clock = f"{elapsed // 60}:{elapsed % 60:02d}"
        watch = getattr(self, "watch", None) or failure.Watch(False)
        if getattr(self, "failure", None) is not None:
            pages = {
                "board": (tr('games.board_4816cb', 'Board'), "cpu"),
                "settings": (tr('games.settings_74a883', 'Settings'), "gear"),
            }
            action = None
            if self.failure.action in pages:
                label, icon = pages[self.failure.action]
                action = t.secondary_button(label, lambda e, key=self.failure.action: self.app.navigate(key), icon)
            elif self.failure.action == "copy":
                action = t.secondary_button(tr('games.copy_the_log_e01862', 'Copy the log'),
                                            self._copy_log, "copy")
            if getattr(self, "retry_at", None) is not None:
                left = max(0, round(self.retry_at - time.monotonic()))
                hint = tr('games.retrying', 'Trying again in {value0} s, attempt {value1} of {value2}.',
                          value0=left, value1=self.retries, value2=RETRIES)
                action = t.secondary_button(tr('games.cancel_retry', 'Do not retry'),
                                            self._cancel_retry, "close")
            else:
                hint = ""
            notice.content = ft.Column([
                ft.Row([t.pixel_icon("warning-diamond", color=t.RED),
                        ft.Column([t.text(self.failure.text, 12, t.TEXT, weight=ft.FontWeight.W_600),
                                   *([t.text(hint, 11, t.MUTED)] if hint else [])],
                                  spacing=2, expand=True)], spacing=8,
                       vertical_alignment=ft.CrossAxisAlignment.START),
                *([ft.Row([action], alignment=ft.MainAxisAlignment.END)] if action else []),
            ], spacing=8)
            notice.visible = True
        elif watch.linking and watch.waited and running:
            notice.content = ft.Row([
                t.pixel_icon("clock", color=t.AMBER if elapsed >= WAIT_HINT else t.BLUE),
                t.text(tr('games.waiting_for_the_console', 'Waiting for the console · {value0}', value0=clock),
                      12, t.TEXT),
            ], spacing=8)
            notice.visible = True
        else:
            notice.visible = False
        if update:
            try:
                notice.update()
            except RuntimeError:
                pass

    def _schedule_retry(self, target: tuple[Game, Tool] | None = None) -> None:
        if target is None:
            target = (getattr(self, "running_game", None) or self.games.game,
                      getattr(self, "running_tool", None) or self.tool)
        at = self.retry_at = time.monotonic() + RETRY_DELAY

        def wait():
            while self.retry_at == at and time.monotonic() < at:
                self.app.ui(lambda: self.render_notice() if self.retry_at == at else None)
                time.sleep(1)
            if self.retry_at == at:
                self.app.ui(lambda: self._start(None, retry=True, target=target)
                            if self.retry_at == at else None)

        threading.Thread(target=wait, daemon=True).start()

    def _cancel_retry(self, e=None) -> None:
        self.retry_at = None
        self.render_notice()

    def offered_slots(self) -> list[tuple[OfferQueue, dict]]:
        """The queued Pokemon with the queue row that can edit each one."""
        return [(queue, slot) for queue in self.queues if isinstance(queue, OfferQueue)
                for slot in queue.slots if slot["value"].get("file")]

    def render_offering(self) -> bool:
        if is_raid_tool(getattr(self, "tool", None)):
            changed = (self.offering.visible or self.offering.content is not None
                       or self.offered is not None)
            self.offering.visible = False
            self.offering.content = None
            self.offered = None
            return changed
        entries = self.offered_entries()
        # The queue rows already say what is waiting; the extra sprite strip would duplicate them.
        if (getattr(self, "offered_slots", lambda: [])()
                or any(isinstance(queue, EventGiftQueue) for queue in getattr(self, "queues", ()))):
            entries = []
        games = getattr(self, "games", None)
        game = games.game.key if getattr(games, "game", None) is not None else ""
        version = games.selected_version() if hasattr(games, "selected_version") else ""
        shown = [(int(e.get("species") or 0), bool(e.get("shiny")), e.get("summary", ""),
                  display_form(game, int(e.get("species") or 0),
                               int(e.get("form_id") or (e.get("options") or {}).get("form") or 0), version),
                  (e.get("options") or {}).get("sweet"))
                 for e in entries]
        if (shown, self.traded) == self.offered:
            return False
        self.offered = (shown, self.traded)
        self.offering.visible = bool(shown)
        done = t.text(tr('games.traded_55a859', '{value0} traded', value0=self.traded), 12, t.GREEN) if self.traded else None
        if not shown:
            self.offering.content = None
        elif len(shown) == 1:
            species, shiny, summary, form, sweet = shown[0]
            row = pokemon_row(self.app, species, shiny, summary, form=form, sweet=sweet)
            self.offering.content = t.section(tr('games.offering_300e2b', 'Offering'), row,
                                              trailing=done)
        else:
            tiles = []
            for n, (species, shiny, summary, form, sweet) in enumerate(shown, start=1):
                sprite = Sprite(self.app, species, shiny, size=MINI, form=form, sweet=sweet)
                traded = n <= self.traded
                sprite.frame.tooltip = tr('games.trade_f2b1e2', 'Trade {value0}{value1}: {value2}', value0=n, value1=tr('games.done_28c78e', ' (done)') if traded else '', value2=summary_text(summary))
                tiles.append(ft.Stack([sprite.control, ft.Container(
                    t.pixel_icon("checkbox-on", color=t.GREEN), right=0, bottom=0, visible=traded)]))
            progress = (tr('games.of_traded_639878', '{value0} of {value1} traded', value0=min(self.traded, len(shown)), value1=len(shown)) if self.traded
                        else tr('games.trades_in_order_398ee7', '{value0} trades, in order', value0=len(shown)))
            self.offering.content = t.section(tr('games.offering_300e2b', 'Offering'), ft.Row(tiles, spacing=6, run_spacing=6, wrap=True),
                                              trailing=t.text(progress, 12, t.GREEN if self.traded else t.MUTED))
        return True

    def show_transfer(self, what: str, done: int, total: int) -> None:
        unit = tr('games.kb_59281a', 'KB') if what == "backup" else tr('games.parts', 'parts')
        title = tr('games.backing_up_the_save_caed94', 'Backing up the save') if what == "backup" else tr('games.putting_the_save_on_the_console_1871fd', 'Putting the save on the console')
        self.show_bar(title, done, total, tr('games.of_keep_the_switch_near_the_board_2c1cac', '{value0} of {value1} {value2}. Keep the Switch near the board.', value0=done, value1=total, value2=unit))

    def show_progress(self, done: int, total: int, unit: str, title: str) -> None:
        """A run's `[progress]` line (pokeldn.progress): the bar, how much, the rate and the time left."""
        rate = self.rates.setdefault(title, progress.Rate())
        rate.add(done, time.monotonic())
        parts = [amount_of(done, total, unit)]
        if rate.per_second and done < total:
            parts.append(per_second(rate.per_second, unit))
            parts.append(time_left(rate.left(total)))
        self.show_bar(title, done, total, " · ".join(parts))

    def show_bar(self, title: str, done: int, total: int, detail: str) -> None:
        self.transfer.visible = True
        self.transfer.content = t.section(title, ft.Column([
            ft.ProgressBar(value=min(done / total, 1) if total else None, color=t.BLUE, bgcolor=t.BORDER,
                           bar_height=6, border_radius=3),
            t.text(detail, 12, t.MUTED)], spacing=6))
        try:
            self.transfer.update()
        except RuntimeError:
            pass

    def show_card(self, card: dict) -> None:
        """A built-in run's `[panel]` card, as the run updates it, kept while it runs
        (GamesView.show_run_cards)."""
        if card.get("clear"):
            self.run_cards.pop(card["id"], None)
        else:
            self.run_cards[card["id"]] = card
        self.games.show_run_cards()

    def scan_received(self, run: tuple) -> None:
        """Read each Pokemon file the run has saved so far; a file still growing is read again."""
        process, stamp, game = run
        changed = False
        for path in received.session_files(self.app.settings.received, stamp):
            try:
                size, mtime = os.path.getsize(path), os.path.getmtime(path)
            except OSError:
                continue
            if path in self.seen and self.seen[path][:2] == (size, mtime):
                continue
            try:
                info = SERVICE.check(game, path)
            except Exception:
                info = None
            if self.run is not run:
                return
            self.seen[path] = (size, mtime, info)
            changed = True
            if info is not None:
                try:
                    bank.deposit(game, path, info)
                except OSError as error:
                    self.app.ui(lambda m=f'[app] Not banked: {error}': self.log.add(m))
                self.learn_trainer(game, path)
        if changed:
            self.app.ui(lambda: self.render_received(process))

    def learn_trainer(self, game: str, path: str) -> None:
        """A traded Pokemon caught by the console's save names that save's trainer."""
        if game not in console_trainer.GAME_VERSIONS:
            return
        try:
            found = console_trainer.own(game, SERVICE.owner(game, Path(path).read_bytes()))
        except Exception:
            return
        if found:
            self.take_trainer({"game": game, "source": "pokemon", **found})

    def take_trainer(self, found: dict) -> None:
        """Keep the console trainer for its own game save, and log where Sync my trainer takes it."""
        target = trainer_target(found.get("game"), found.get("version"))
        if target is None:
            return
        key = (target, found["ot"], found["tid"], found["sid"])
        if key == self.last_trainer:
            return
        self.last_trainer = key
        self.app.ui(lambda: self.app.settings.remember_trainer(found))
        tid, sid = console_trainer.shown(found["game"], found["tid"], found["sid"])
        self.log.add(f"[app] {tr('games.trainer_found', 'Recorded your {game} trainer: {name!r}, TID {tid}, SID {sid}. Use Sync my trainer on that game page.', game=console_trainer.title(found), name=found['ot'], tid=tid, sid=sid)}")

    def render_received(self, process) -> None:
        if self.run is None or self.run[0] is not process:
            return
        rows = []
        for path, (_, _, info) in list(self.seen.items()):
            name = os.path.basename(path)
            if info is None:
                rows.append(pokemon_row(self.app, 0, False, tr('games.not_read_by_pkhex_ba6380', 'Not read by PKHeX · {value0}', value0=name), path))
            else:
                rows.append(pokemon_row(self.app, int(info.get("species_id") or 0), bool(info.get("shiny")),
                                        pokemon_summary(info), path, form=info.get("form_id") or 0,
                                        sweet=(info.get("options") or {}).get("sweet")))
        self.received.visible = True
        self.received.content = t.section(tr('games.received_49f19b', 'Received'), ft.Column(rows, spacing=8),
                                       trailing=t.icon_button("folder", self._open_received,
                                                              tr('games.open_the_received_folder_aae612', 'Open the Received folder')))
        self.received.update()

    def _toggle_command(self, e) -> None:
        self.command_box.visible = not self.command_box.visible
        self.command_box.update()

    async def _copy_log(self, e) -> None:
        await self.app.copy(self.log.text())

    def _open_received(self, e) -> None:
        open_folder(os.path.expanduser(self.app.settings.received))

    def _start(self, e, retry: bool = False, *, target: tuple[Game, Tool] | None = None) -> None:
        if self.restart:
            return
        game, tool = target or (self.games.game, self.tool)
        s = self.app.settings
        self.retry_at = None
        if not retry:
            self.skip = self.retries = 0
        stored = self._stored(tool)
        run_values = self.remaining(self.skip, tool) if retry else stored["values"]
        if run_values is None:
            return
        process = self.app.process
        if (process and process.running and self.run is not None and self.run[0] is process
                and self.running_tool is not tool):
            # one board, one session: the running one leaves the network first
            self.restart = (game, tool)
            self._stop(e)
            self.refresh()
            return
        if self.app.busy:
            self.refresh()
            return
        radio = self.app.plugin_radio() if s.radio else None
        port = radio.scheme if radio else "" if s.radio else self.app.radio_port()
        keys = keys_problem(s.keys)
        problems = [p for p in (
            "" if port else tr('games.the_radio_plugin_is_not_loaded_3f5a2c', 'The radio plugin is not loaded.') if s.radio else
            tr('games.no_board_found_plug_it_in_or_pick_one_on_the_board_page_39a182', 'No board found. Plug it in, or pick one on the Board page.'),
            "" if not keys else
            tr('games.choose_your_prod_keys_in_settings_eb3db2', 'Choose your prod.keys in Settings.')
            if not os.path.isfile(os.path.expanduser(s.keys)) else keys,
            s.name_error(tool.key.split("-")[0]),
            command.missing_offer(tool, run_values), *command.problems(tool, run_values)) if p]
        self.log.clear()
        if problems:
            for p in problems:
                self.log.add(f'[app] {p}')
            self.set_status(tr('games.not_started_ba35f0', 'Not started'), t.RED)
            self.refresh()
            return
        try:
            filled = command.prepare(tool, run_values, game.key,
                                     s.trainer(game.key),
                                     str(run_values.get("--version") or ""))
        except (OSError, ValueError) as error:
            self.log.add(f'[app] {error}')
            self.set_status(tr('games.not_started_ba35f0', 'Not started'), t.RED)
            self.refresh()
            return
        stamp = time.strftime("%Y%m%d-%H%M%S")
        args = command.build(tool, filled, stored["extra"], s, stamp)
        for folder in (SESSION / "captures", os.path.expanduser(s.received)):
            os.makedirs(folder, exist_ok=True)
        trace = f"captures/{tool.key}-{stamp}_esp32.trace" if s.board_trace else None
        self.log.add(f'[app] {tool.name} · {game.name} · radio {port}')
        for field in tool.fields:
            if field.random and filled.get(field.key) is not run_values.get(field.key):
                chosen = command.offers(filled.get(field.key))
                if chosen:
                    self.log.add(f'[app] {tr("games.random_offer", "Random offer")}: '
                                 f'{chosen[0].get("summary", "")}')
        self.seen, self.received.content, self.received.visible = {}, None, False
        self.transfer.content, self.transfer.visible, self.rates = None, False, {}
        self.run_cards = {}
        self.traded = 0
        self.last_trainer = None
        self.watch = failure.Watch(True)
        self.failure = None
        self.elapsed = 0
        self.render_notice(update=False)
        self.bank_trades = bank.TradeSession(self.offered_entries(run_values, tool))
        self.stopping = False
        self.app.process_label = tool.name
        self.running_game = game
        self.running_tool = tool
        self.app.process = runner.Process(["--run", tool.script, *args], str(SESSION),
                                          runner.base_env(s, port, trace), self._line, self._exited,
                                          popups=self.app.popups, label=tool.name)
        self.run = (self.app.process, stamp, game.key)
        if t.compact and self.tool is tool:   # a phone brings the session pane forward; the desktop shows every pane at once
            self.games.panes.show(len(self.games.panes.panes) - 1)   # the last pane is Session
        threading.Thread(target=self._tick, daemon=True).start()
        self.refresh()

    def _line(self, line: str) -> None:
        watch = getattr(self, "watch", None)
        if watch is not None:
            watch.line(line)
        if moved := progress.read(line):
            self.app.ui(lambda: self.show_progress(*moved))
            return
        if line.startswith(panel.PREFIX):
            shown = panel.read(line)
            if shown is None:
                self.log.add(f"[app] {tr('games.panel_unreadable', 'A [panel] line the app cannot read:')} {line[:160]}")
            elif "id" in shown:
                self.app.ui(lambda: self.show_card(shown))
            return
        if found := console_trainer.read(line):
            self.take_trainer(found)
            return
        self.log.add(line)
        if saving := received.save_progress(line):
            self.app.ui(lambda: self.show_transfer(*saving))
        n = received.trades_done(line)
        if n is not None and n > self.traded:
            bank_trades = self.bank_trades
            def mark():
                if self.bank_trades is not bank_trades:
                    return
                try:
                    bank_trades.advance(n)
                except OSError as error:
                    self.log.add(f'[app] Bank completion failed: {error}')
                self.traded = bank_trades.completed
                self.render_offering()
                self.offering.update()
            self.app.ui(mark)

    def _tick(self) -> None:
        run = self.run
        process = run[0]
        while process.running:
            elapsed = int(time.monotonic() - process.started)
            def show(e=elapsed):
                if self.app.process is not process or not process.running:
                    return
                self.elapsed = e
                self.set_status(tr('games.running_f261eb', 'Running {value0:02d}:{value1:02d}',
                                   value0=e // 60, value1=e % 60), t.BLUE)
                self.status.update()
                self.render_notice()
            self.app.ui(show)
            self.scan_received(run)
            time.sleep(1)
        self.scan_received(run)   # a launcher may write its last file as it closes

    def _stop(self, e) -> None:
        self.stopping = True
        self.log.add('[app] Stopping: the entry point leaves the network and closes the board.')
        self.app.process.stop()

    def _exited(self, code: int) -> None:
        def done():
            watch = getattr(self, "watch", None)
            self.failure = watch.verdict(code, self.stopping) if watch else None
            if self.failure is not None or (code and not self.stopping):
                self.set_status(tr('games.failed_1df702', 'Failed ({value0})', value0=code), t.RED)
            elif self.stopping:
                self.set_status(tr('games.stopped_1a4f63', 'Stopped'), t.MUTED)
            else:
                self.set_status(tr('games.finished_7804f7', 'Finished'), t.GREEN)
            self.log.add(f'[app] Exited with code {code}.')
            if self.traded:
                self.retries = 0
            retry_game = getattr(self, "running_game", None) or getattr(
                getattr(self, "games", None), "game", None)
            retry_tool = getattr(self, "running_tool", None) or getattr(self, "tool", None)
            if (self.failure is not None and self.failure.retry
                    and self.app.settings.retry_trades
                    and retry_game is not None and retry_tool is not None
                    and tool_group(retry_tool) == "games.group_trade"
                    and self.retries < RETRIES
                    and not self.restart
                    and self.remaining(self.skip + self.traded, retry_tool) is not None):
                self.skip += self.traded
                self.retries += 1
                self._schedule_retry((retry_game, retry_tool))
            self.render_notice()
            self.run_cards = {}
            self.games.show_run_cards()
            bank.prune(self.app.settings)     # the traded ones leave the queue too
            if self.games.visible and self.games.tool is self.running_tool:
                self.games.render_body()      # a backup has joined the save library
                self.games.cards.update()
            if self.restart:
                target, self.restart = self.restart, None
                self._start(None, target=target)
                return
            self.refresh()
        self.app.ui(done)
