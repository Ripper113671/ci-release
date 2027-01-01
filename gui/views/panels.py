"""A built-in run's `[panel]` card at the top of its tool's page."""

import flet as ft

from gui import theme as t

TONES = {"ok": ("check", t.GREEN), "warning": ("warning-diamond", t.AMBER), "error": ("close", t.RED)}


def card_control(card: dict) -> ft.Control:
    """A `[panel]` card (pokeldn.panel.read) at the top of its tool's page."""
    head = [t.text(card["title"], 18, weight=ft.FontWeight.W_600, expand=True)]
    if card["tone"] in TONES:
        icon, color = TONES[card["tone"]]
        head.insert(0, t.pixel_icon(icon, color=color))
    chips = [t.chip(f"{label} {value}".strip(), color=t.BLUE) for label, value in card["chips"]]
    rows = []
    for line in card["lines"]:
        if isinstance(line, list):
            rows.append(ft.Row([t.text(line[0], 12, t.MUTED, width=128), t.text(line[1], 13, expand=True)],
                               spacing=12, vertical_alignment=ft.CrossAxisAlignment.START))
        else:
            rows.append(t.text(line, 13, t.SOFT))
    body = ft.Column([ft.Row(head, spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                      *([ft.Row(chips, spacing=6, wrap=True, run_spacing=6)] if chips else []),
                      *([ft.Column(rows, spacing=4)] if rows else [])], spacing=10, expand=True, tight=True)
    return t.surface(ft.Container(body, padding=16))
