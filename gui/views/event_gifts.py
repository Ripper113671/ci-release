"""The Mystery Gift - Simulated card: every Pokemon gift the game gave, from PKHeX's event database
(pokeldn.pokemon.Service.gift_events), searched by anything a tile shows. Up to the field's queue limit are
picked in order, each made fresh and legal for the app's trainer, then offered by the trade host
(docs/gift_simulated.md)."""
from pokeldn.app.i18n import t as tr

import threading
from datetime import date

import flet as ft

from gui import theme as t
from gui.views.sprites import MINI, Sprite
from gui.views.widgets import PixelActivity
from gui.localization import SERVICE, error_message, summary_text, translate
from pokeldn import pokemon as builder
from pokeldn.app.command import offers

PAGE = 24   # tiles shown at once, and how many Show more adds: each tile loads a sprite
BOX = 440   # the height of the list's scroll box, for more tiles than FIT
FIT = 10    # tiles that show whole without one: Legends Z-A has 8 gifts
LANGUAGES = {1: tr('event_gifts.japanese_be4ee9', 'Japanese'), 2: tr('event_gifts.english_ba118b', 'English'), 3: tr('event_gifts.french_745819', 'French'), 4: tr('event_gifts.italian_fe1d9c', 'Italian'), 5: tr('event_gifts.german_a659b6', 'German'), 7: tr('event_gifts.spanish_341105', 'Spanish'), 8: tr('event_gifts.korean_04656c', 'Korean'),
             9: tr("event_gifts.simplified_chinese", "Simplified Chinese"),
             10: tr("event_gifts.traditional_chinese", "Traditional Chinese")}
UNMADE = tr('event_gifts.illegal_pkhex_makes_no_legal_copy_3e6796', 'Illegal: PKHeX makes no legal copy')


def day(iso: str) -> str:
    try:
        return date.fromisoformat(iso).strftime(tr('event_gifts.d_b_y_ede2cc', '%d %b %Y')).lstrip("0")
    except ValueError:
        return ""


def species(event: dict) -> str:
    return translate(f"{event['species']}-{event['form']}" if event.get("form") else event["species"])


def facts(event: dict) -> str:
    """The Pokemon: species, level, Tera type, shininess and held item."""
    parts = [species(event), tr('event_gifts.lv_05ae97', 'Lv {value0}', value0=event['level']),
             tr('event_gifts.tera_163a27', 'Tera {value0}', value0=translate(event['tera'])) if event.get("tera") else "",
             {"always": tr("presentation.shiny", "shiny"), "random": tr('event_gifts.may_be_shiny_5d8e28', 'may be shiny')}.get(event["shiny"], ""), translate(event.get("held_item", ""))]
    return " · ".join(p for p in parts if p)


def origin(event: dict) -> str:
    """Whose it is, the language the card fixes, and when it was given."""
    parts = [tr('event_gifts.ot_a74fcc', 'OT {value0}', value0=event['ot']) if event.get("ot")
             else tr('event_gifts.your_ot_b89e3b', 'Your OT'), LANGUAGES.get(event.get("language"), ""),
             day(event.get("date", ""))]
    return " · ".join(p for p in parts if p)


def problem(event: dict) -> str:
    """Why a gift's copy is illegal, or "" for a legal one: PKHeX makes none, or no save in the trainer's
    language received the card (pokeldn.pokemon.Service.gift_event)."""
    if event.get("legal", True):
        return ""
    return tr('event_gifts.illegal_058818', 'Illegal: {value0}', value0=translate(event['refused'])) if event.get("refused") else UNMADE


def warning(event: dict) -> str:
    """What the HOME tracker setting gave a gift HOME gave (docs/gui.md, The HOME tracker setting), or ""."""
    return translate(builder.HOME_TRACKER_WARNINGS.get(event.get("home_tracker", ""), ""))


def haystack(event: dict) -> str:
    return " ".join([event["title"], facts(event), origin(event), translate(event.get("ball", "")), *(translate(m) for m in event.get("moves", ())),
                     str(event.get("card_id", "")), problem(event), warning(event)]).casefold()


def matches(event: dict, words: list[str]) -> bool:
    """A number matches a whole card or trainer ID (leading zeros and # allowed); other words match text."""
    ids, text = {event["card_id"], event.get("trainer_id")}, haystack(event)
    return all(int(n) in ids or n in text.split() if (n := word.lstrip("#")).isdecimal() else word in text
               for word in words)


def hover(event: dict) -> str:
    """Card and trainer IDs distinguish gifts sharing a title and OT; then the moves."""
    ids = tr("event_gifts.card_id", "Card {value0}", value0=f"{event['card_id']:04d}")
    if event.get("trainer_id") is not None:
        ids += " · " + tr("event_gifts.trainer_id", "ID {value0}",
                          value0=f"{event['trainer_id']:06d}")
    return "\n".join(filter(None, [ids, ", ".join(event.get("moves", ()))]))


class EventGiftPicker:
    """An ordered queue of built Pokemon entries, each with its event's key and title."""

    def __init__(self, app, game: str, value: dict | list[dict] | None, on_change,
                 limit: int | None = 1):
        self.app, self.game, self.on_change = app, game, on_change
        self.limit = None if limit is None else max(1, int(limit))
        self.queued = self.limit is None or self.limit > 1
        self.values = [dict(v) for v in offers(value)[:self.limit] if v.get("file")]
        self.events: list[dict] | None = None
        self.shown = PAGE
        self.busy = False
        self.search = t.field(hint=tr('event_gifts.search_mew_gavin_tera_fire_shiny_korean_2024_97d63d', 'Search: Mew, Gavin, Tera Fire, shiny, Korean, 2024...'), expand=True,
                              on_change=self._searched)
        self.count = t.text("", 12, t.MUTED)
        self.tiles = ft.Column(spacing=6, tight=True,
                               horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
        self.more = t.secondary_button(tr('event_gifts.show_more_f5c9bd', 'Show more'), self._more, "chevron-down", visible=False)
        self.status = ft.Container()
        self.result = ft.Container()
        self.scroller = ft.Column([self.tiles], spacing=10,
                                  horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
        self.box = ft.Container(self.scroller)
        self.control = ft.Column([
            self.result, self.status, ft.Row([self.search]), self.count, self.box,
            ft.Row([self.more], alignment=ft.MainAxisAlignment.CENTER),
        ], spacing=10, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
        self.tiles.controls = [ft.Row([PixelActivity(tr('event_gifts.reading_the_events_1abdf0', 'Reading the events')),
                                       t.text(tr('event_gifts.reading_pkhex_s_event_database_b686bc', "Reading PKHeX's event database..."), 12, t.MUTED)], spacing=8)]
        self._show_result()
        threading.Thread(target=self._load, daemon=True).start()

    # The events

    def _load(self) -> None:
        try:
            events, error = SERVICE.gift_events(self.game, self.app.settings.trainer(self.game)), ""
        except Exception as exc:
            events, error = [], error_message(exc) or type(exc).__name__

        def show():
            if error:
                self.tiles.controls = [t.text(tr('event_gifts.the_events_could_not_be_read_523a5c', 'The events could not be read: {value0}', value0=error), 12, t.RED, selectable=True)]
            else:
                self.events = events
                self._render()
            self._refresh()
        self.app.ui(show)

    def _render(self) -> None:
        if self.events is None:
            return
        words = self.search.value.casefold().split()
        found = [e for e in self.events if matches(e, words)]
        self.tiles.controls = (t.grid_rows([self._tile(e) for e in found[:self.shown]], columns=1)
                               if t.compact else [self._table(found[:self.shown])])
        if not found:
            self.tiles.controls = [t.text(tr('event_gifts.no_event_pokemon_matches_ab000b', 'No event Pokemon matches.'), 12, t.MUTED)]
        self.count.value = tr('event_gifts.of_event_pokemon_newest_first_fbcbea', '{value0} of {value1} event Pokemon, newest first', value0=len(found), value1=len(self.events))
        self.more.visible = len(found) > self.shown
        few = len(found) <= FIT
        self.box.height, self.scroller.scroll = (None, None) if few else (BOX, ft.ScrollMode.AUTO)

    def _table(self, events: list[dict]) -> ft.Control:
        """The design's gift table: one row per event, newest first."""
        def head(label: str, width=None, expand=None) -> ft.Control:
            return ft.Container(t.text(label, 10.5, t.MUTED, weight=ft.FontWeight.W_600),
                                width=width, expand=expand)

        header = ft.Container(ft.Row([
            head(tr('event_gifts.card_6c7d8e', 'Card'), width=64),
            head(tr('event_gifts.pokemon_2e8f0a', 'Pokemon'), expand=3),
            head(tr('event_gifts.level_170930', 'Level'), width=54),
            head(tr('event_gifts.tera_type_163a27', 'Tera type'), width=70),
            head(tr('event_gifts.shiny_header_039a0a', 'Shiny'), width=44),
            head(tr('event_gifts.received_7d8e9f', 'Received'), width=88),
            head(tr('event_gifts.legality_8e9f0a', 'Legality'), width=66),
            head(tr('event_gifts.action_9f0a1b', 'Action'), width=58),
        ], spacing=10), padding=ft.Padding(10, 7, 10, 7),
            border=ft.Border(bottom=ft.BorderSide(1, t.BORDER)))
        rows = [self._row(event) for event in events]
        return ft.Column([header, *rows], spacing=0, tight=True,
                         horizontal_alignment=ft.CrossAxisAlignment.STRETCH)

    def _row(self, event: dict) -> ft.Control:
        chosen = sum(event["key"] == value.get("event") for value in self.values)
        disabled = self.busy or (self.queued and self.limit is not None
                                 and len(self.values) >= self.limit)
        legal = event.get("legal", True)
        why, warned = problem(event), warning(event)
        shiny = event["shiny"]
        note = why or warned
        action = ft.Container(ft.Column([
            t.text(tr('event_gifts.add_c7d8e9', 'Add'), 11,
                   t.BLUE, weight=ft.FontWeight.W_500),
            *([t.text(warned, visible=False)] if warned else []),
        ], spacing=0, tight=True, horizontal_alignment=ft.CrossAxisAlignment.CENTER),
            padding=ft.Padding(8, 5, 8, 5), border_radius=6,
            border=ft.Border.all(1, ft.Colors.with_opacity(0.3, t.BLUE)),
            alignment=ft.Alignment.CENTER, opacity=0.6 if disabled else 1,
            on_click=lambda e, k=event["key"]: self._pick(k))
        top = t.BLUE if chosen else t.AMBER if warned else t.RED if why else t.BORDER
        return ft.Container(ft.Row([
            ft.Container(t.text(str(event.get("card_id", "")), 10.5, t.FAINT,
                                font_family=t.MONO, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                         width=64),
            ft.Container(ft.Row([
                Sprite(self.app, event["species_id"], event["shiny"] == "always", size=MINI,
                       form=event.get("form_id", 0)).control,
                ft.Column([
                    ft.Row([
                        t.text(species(event), 12, t.TEXT, weight=ft.FontWeight.W_600, max_lines=1,
                               overflow=ft.TextOverflow.ELLIPSIS, expand=True),
                        *([t.pixel_icon("warning-diamond", size=12, color=t.AMBER,
                                        tooltip=note)] if warned and legal else []),
                    ], spacing=4),
                    t.text(event["title"], 10.5, t.MUTED, max_lines=1,
                           overflow=ft.TextOverflow.ELLIPSIS),
                    t.text(facts(event), visible=False),
                    t.text(origin(event), visible=False),
                ], spacing=1, expand=True),
            ], spacing=8), expand=3),
            ft.Container(t.text(f"Lv.{event['level']}", 11, t.SOFT, font_family=t.MONO), width=54),
            ft.Container(t.text(translate(event["tera"]) if event.get("tera") else "—", 11, t.SOFT), width=70),
            ft.Container(
                t.pixel_icon("sparkles", size=12, color=t.AMBER)
                if shiny == "always" else
                t.text("?", 12, t.AMBER) if shiny == "random" else
                t.text("—", 12, t.FAINT),
                width=44, alignment=ft.Alignment.CENTER_LEFT),
            ft.Container(t.text(day(event.get("date", "")) or "—", 11, t.MUTED), width=88),
            ft.Container(ft.Column([
                t.text(tr('event_gifts.legal_4787ea', 'Legal') if legal
                       else tr('event_gifts.review_4c5d6e', 'Review'),
                       10.5, t.GREEN if legal else t.AMBER, tooltip=note),
                *([t.text(why, visible=False)] if why else []),
            ], spacing=0, tight=True), width=66),
            ft.Container(action, width=58),
        ], spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            padding=ft.Padding(10, 5, 10, 5),
            border=ft.Border(top=ft.BorderSide(1, top), bottom=ft.BorderSide(1, t.DIVIDER)),
            bgcolor=t.SELECTED if chosen else None,
            tooltip="\n".join(filter(None, [note, hover(event)])) or None,
            disabled=disabled,
            on_click=lambda e, k=event["key"]: self._pick(k))

    def _tile(self, event: dict) -> ft.Control:
        """An illegal copy's tile has a red outline, chosen or not, and says why; one with a HOME tracker
        warning, an amber one."""
        chosen = sum(event["key"] == value.get("event") for value in self.values)
        disabled = self.busy or (self.queued and self.limit is not None
                                 and len(self.values) >= self.limit)
        shiny = event["shiny"] == "always"
        why, warned = problem(event), warning(event)
        head = [t.text(event["title"], 13, weight=ft.FontWeight.W_600, max_lines=1,
                       overflow=ft.TextOverflow.ELLIPSIS, expand=True)]
        if shiny:
            head.append(t.pixel_icon("sparkles", size=12, color=t.AMBER, tooltip=tr('event_gifts.shiny_039a0a', 'Shiny')))
        if chosen and self.queued:
            head.append(t.text(tr('event_gifts.queued_3dddf6', '{value0} queued', value0=chosen), 11, t.BLUE))
        lines = [ft.Row(head, spacing=6),
                 t.text(facts(event), 12, t.SOFT, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                 t.text(origin(event), 12, t.MUTED, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS)]
        for note, color in ((why, t.RED), (warned, t.AMBER)):
            if note:
                lines.append(ft.Row([t.pixel_icon("warning-diamond", size=12, color=color),
                                     t.text(note, 12, color, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS,
                                            expand=True)], spacing=6))
        return ft.Container(ft.Row([
            Sprite(self.app, event["species_id"], shiny, size=MINI, form=event.get("form_id", 0)).control,
            ft.Column(lines, spacing=0, expand=True),
        ], spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            padding=ft.Padding(10, 8, 10, 8), border_radius=10, tooltip=hover(event),
            border=ft.Border.all(1, t.RED if why else t.AMBER if warned else t.BLUE if chosen else t.BORDER),
            bgcolor=t.SELECTED if chosen else None, disabled=disabled, opacity=0.5 if disabled else 1.0,
            on_click=lambda e, key=event["key"]: self._pick(key))

    async def _searched(self, _e) -> None:
        self.shown = PAGE
        self._render()
        self._refresh()
        await self.scroller.scroll_to(offset=0)     # the matches start at the top

    def _more(self, _e) -> None:
        self.shown += PAGE
        self._render()
        self._refresh()

    def _refresh(self) -> None:
        try:
            self.control.update()
        except RuntimeError:    # the card was redrawn away
            pass

    # The gifts picked

    def _pick(self, key: str) -> None:
        """Makes a fresh copy and adds it to the queue. A one-slot picker keeps the old single-value shape."""
        if self.busy:
            return
        if self.queued and self.limit is not None and len(self.values) >= self.limit:
            self.status.content = t.text(tr('event_gifts.the_queue_is_full_one_session_carries_at_most_gifts_2e4715', 'The queue is full: one session carries at most {value0} gifts.', value0=self.limit),
                                         12, t.AMBER)
            self._refresh()
            return
        self.busy = True
        trainer = self.app.settings.trainer(self.game)
        self.status.content = ft.Row([PixelActivity(tr('event_gifts.making_the_pokemon_3eb53d', 'Making the Pokemon')),
                                      t.text(tr('event_gifts.making_a_fresh_copy_ab1ca3', 'Making a fresh copy...'), 12, t.MUTED)], spacing=8)
        self._render()
        self._refresh()

        def work():
            try:
                info = SERVICE.gift_event(self.game, key, trainer)
                if info["refused"]:
                    raise ValueError(tr('event_gifts.your_trainer_from_settings_cannot_receive_this_gift_91fa4c', 'Your trainer from Settings cannot receive this gift: {value0}.', value0=translate(info['refused'])))
                value, error = {"file": info["file"], "event": key, "title": info["title"],
                                "species": info["species_id"], "shiny": info["shiny"],
                                "form_id": info.get("form_id", 0),
                                "summary": builder.summary(info), "legal": info["legal"],
                                "home_tracker": info.get("home_tracker", ""),
                                "encounter": info.get("canonical", info)["encounter"], "moves": info.get("canonical", info)["moves"], "ot": info["ot"],
                                "your_ot": info["your_ot"], "handled": info.get("handled", False)}, ""
            except Exception as exc:
                value, error = None, error_message(exc) or type(exc).__name__

            def done():
                self.busy = False
                if value is None:
                    self.status.content = t.text(error, 12, t.RED, selectable=True)
                else:
                    self.status.content = None
                    if not self.queued:
                        self.values = [value]
                        self.on_change(dict(value))
                    else:
                        self.values.append(value)
                        self.on_change([dict(v) for v in self.values])
                    self._show_result()
                self._render()
                self._refresh()
            self.app.ui(done)
        threading.Thread(target=work, daemon=True).start()

    def _remove(self, index: int) -> None:
        """Removes one queued gift without rebuilding the others."""
        if not 0 <= index < len(self.values):
            return
        self.values.pop(index)
        if not self.busy:
            self.status.content = None
        self.on_change([dict(v) for v in self.values] if self.queued else
                       (dict(self.values[0]) if self.values else {}))
        self._render()
        self._show_result()
        self._refresh()

    def _result_card(self, value: dict, number: int | None = None) -> ft.Control:
        legal = value.get("legal", False)
        title = value.get("title", "")
        if number is not None:
            title = tr('event_gifts._04903a', '{value0}. {value1}', value0=number, value1=title)
        detail = " · ".join(p for p in (tr("presentation.list_separator", ", ").join(translate(move) for move in value.get("moves", ())), f"OT {value.get('ot', '')}") if p)
        lines = [ft.Row([t.text(title, 13, weight=ft.FontWeight.W_600, expand=True),
                         t.badge(tr('event_gifts.legal_4787ea', 'Legal') if legal else tr('event_gifts.not_legal_c66729', 'Not legal'), t.GREEN if legal else t.RED,
                                 "check" if legal else "warning-diamond")], spacing=8),
                 t.text(summary_text(value.get("summary", "")), 12, t.SOFT),
                 t.text(detail, 12, t.MUTED)]
        if warned := builder.HOME_TRACKER_WARNINGS.get(value.get("home_tracker", "")):
            lines.append(ft.Row([t.badge(translate(warned), t.AMBER, "warning-diamond")]))
        trailing = ([t.icon_button("close", lambda e, n=number - 1: self._remove(n), tr('event_gifts.remove_this_gift_17ade5', 'Remove this gift'))]
                    if number is not None else [])
        return ft.Container(ft.Row([
            Sprite(self.app, int(value.get("species") or 0), bool(value.get("shiny")), size=MINI,
                   form=value.get("form_id", 0)).control,
            ft.Column(lines, spacing=2, expand=True),
            *trailing,
        ], spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            padding=ft.Padding(10, 8, 10, 8), border_radius=10, bgcolor=ft.Colors.with_opacity(0.04, "#FFFFFF"),
            border=None if legal else ft.Border.all(1, t.RED))

    def _show_result(self) -> None:
        if not self.values:
            self.result.content = (
                t.text(tr('event_gifts.choose_gifts_they_trade_in_this_order',
                          'Choose as many gifts as you like; they trade in this order.'), 12, t.MUTED)
                if self.queued and self.limit is None else
                t.text(tr('event_gifts.choose_up_to_gifts_they_trade_in_this_order_e405ff',
                          'Choose up to {value0} gifts; they trade in this order.', value0=self.limit),
                       12, t.MUTED)
                if self.queued else None)
            return
        if not self.queued:
            self.result.content = self._result_card(self.values[0])
            return
        full = self.limit is not None and len(self.values) >= self.limit
        note = (tr('event_gifts.n_gifts_queued_traded_in_this_order',
                   '{value0} gifts queued, traded in this order', value0=len(self.values))
                if self.limit is None else
                tr('event_gifts.of_gifts_queued_traded_in_this_order_35fe63',
                   '{value0} of {value1} gifts queued, traded in this order',
                   value0=len(self.values), value1=self.limit)
                + (tr('event_gifts.queue_full_2a0ffa', ' · queue full') if full else ""))
        self.result.content = ft.Column([
            t.text(note, 12, t.MUTED),
            *[self._result_card(value, n) for n, value in enumerate(self.values, start=1)],
        ], spacing=6)


class EventGiftQueue:
    """The right pane's compact gift queue."""

    def __init__(self, app, game: str, value, on_change, limit: int | None = None,
                 read_only: bool = False):
        self.app, self.game, self.on_change = app, game, on_change
        self.read_only = read_only
        self.limit = None if limit is None else max(1, int(limit))
        self.values = [dict(v) for v in offers(value)[:self.limit]
                       if v.get("file") or v.get("species")]
        self.slots = max(6, len(self.values) + 1) if self.limit is None else self.limit
        self.control = ft.Column([], spacing=8,
                                 horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
        self.render()

    def _remove(self, index: int) -> None:
        self.values.pop(index)
        self.on_change([dict(v) for v in self.values])

    def _slot(self, number: int) -> ft.Control:
        if number < len(self.values):
            value = self.values[number]
            parts = value.get("summary", "").split(" · ") if value.get("summary") else []
            name = summary_text(parts[0]) if parts else tr('event_gifts.event_pokemon_5a1b2c', 'Event Pokemon')
            level = next((part.removeprefix("level ") for part in parts if part.startswith("level ")), "")
            remove = [] if self.read_only else [ft.Container(
                t.pixel_icon("trash", size=12, color=t.FAINT),
                width=44 if t.compact else 22, height=44 if t.compact else 22,
                border_radius=5, border=ft.Border.all(1, t.BORDER),
                alignment=ft.Alignment.CENTER,
                tooltip=tr('event_gifts.remove_this_gift_17ade5', 'Remove this gift'),
                on_click=lambda e, n=number: self._remove(n))]
            return ft.Container(ft.Column([
                ft.Row([
                    Sprite(self.app, int(value.get("species") or 0), bool(value.get("shiny")),
                           size=MINI, form=value.get("form_id", 0)).control,
                    ft.Container(expand=True),
                    *remove,
                ], spacing=4),
                t.text(name, 11.5, t.TEXT, weight=ft.FontWeight.W_600, max_lines=1,
                       overflow=ft.TextOverflow.ELLIPSIS),
                t.text(f"Lv.{level}" if level else "", 10.5, t.MUTED),
            ], spacing=2, tight=True),
                padding=ft.Padding(8, 6, 8, 6), border_radius=9,
                border=ft.Border.all(1, ft.Colors.with_opacity(0.22, t.BLUE)),
                bgcolor=ft.Colors.with_opacity(0.05, t.BLUE))
        return ft.Container(ft.Column([
            t.text(tr('event_gifts.slot_n_3c4d5e', 'SLOT {value0}', value0=number + 1), 9.5,
                   t.FAINT, font_family=t.MONO),
            ft.Container(t.text(tr('event_gifts.empty_6b7c8d', 'Empty'), 11, t.FAINT),
                         expand=True, alignment=ft.Alignment.CENTER),
        ], spacing=2, tight=True, horizontal_alignment=ft.CrossAxisAlignment.CENTER),
            height=76, padding=ft.Padding(8, 6, 8, 6), border_radius=9,
            border=ft.Border.all(1, t.BORDER))

    def render(self) -> None:
        self.slots = max(6, len(self.values) + 1) if self.limit is None else self.limit
        self.control.controls = [
            t.text(tr('event_gifts.tray_hint_4e5f6a',
                      'Choose gifts in the middle list; they trade one by one in this order.'), 11, t.MUTED),
            t.grid([self._slot(n) for n in range(self.slots)], columns=2, spacing=6),
        ]
