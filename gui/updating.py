"""The small window the new app shows while it replaces the old one (pokeldn.app.update.apply).

The old app closes its window once this one is up (update.READY); this one closes once the new app
has opened (it removes update.OUTCOME). docs/gui.md (Updates).
"""
from pokeldn.app.i18n import t as tr
import json
import os
import threading
from pathlib import Path

from pokeldn.app import update
from pokeldn.app.paths import ROOT


def run(new: Path, target: Path, pid: int, version: str) -> int:
    shown: list = []          # the page, once the window is up
    window_up = threading.Event()
    closed = threading.Event()
    result = {}
    # Beside the unpacked work folder, not this process's own data folder: an administrator's
    # helper may be another user, while the old app still watches WORK/helper.ready.
    outcome, ready = update.helper_paths(new)

    def work():
        try:
            result["ok"] = update.apply(new, target, pid, version, outcome=outcome, helper=os.getpid())
        except Exception as error:
            # A swap that fails halfway must still tell the app that opens next and close this
            # window: an unguarded raise would hang here on "Updating pokeforge..." forever.
            result["ok"] = False
            try:
                outcome.write_text(json.dumps({"version": version, "error": f"the update failed ({error})",
                                               "helper": os.getpid()}), encoding="utf-8")
            except OSError:
                pass
        if result["ok"]:
            update.wait_for(lambda: not outcome.exists(), 60.0)
        window_up.wait(5.0)
        if shown and not closed.is_set():
            # os._exit with the window open leaves Flet's viewer orphaned on its "Working..." screen.
            try:
                shown[0].run_task(shown[0].window.destroy)
            except Exception:
                pass
        if closed.wait(10.0):
            return
        os._exit(0 if result["ok"] else 1)

    # The window is a courtesy: the swap never waits on it, and runs to its end if the window fails.
    worker = threading.Thread(target=work)
    worker.start()
    try:
        import flet as ft
        from gui import drop, theme as t

        def main(page: ft.Page) -> None:
            page.title = "pokeforge"
            page.theme_mode = ft.ThemeMode.DARK
            page.theme = page.dark_theme = t.app_theme()
            page.bgcolor = page.window.bgcolor = t.BG
            page.padding = 24
            page.window.width, page.window.height = 400, 150
            page.window.resizable = page.window.maximizable = False
            page.add(ft.Row([
                ft.ProgressRing(width=24, height=24, stroke_width=3, color=t.BLUE),
                ft.Column([t.text(tr('updating.updating_pokeldn_to_79e623', 'Updating pokeforge to {value0}', value0=version), 15, weight=ft.FontWeight.W_600),
                           t.text(tr('updating.pokeldn_opens_again_in_a_moment_b63bb9', 'pokeforge opens again in a moment.'), 12, t.MUTED)], spacing=4, tight=True),
            ], spacing=18, vertical_alignment=ft.CrossAxisAlignment.CENTER, expand=True))
            page.run_task(page.window.center)
            shown.append(page)
            window_up.set()
            ready.touch()

        drop.use_client()
        ft.run(main, assets_dir=os.path.join(ROOT, "gui", "assets"))
    except Exception:   # no window: the swap goes on without one
        window_up.set()
        ready.touch()
    closed.set()
    worker.join()       # a window the user closed early waits here for the swap
    return 0 if result.get("ok") else 1
