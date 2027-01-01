import asyncio
import os
import subprocess
import sys
import tarfile
import threading
import time
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pokeldn.app import paths as _paths, update  # noqa: E402,F401  (puts the repository and vendor/LDN on sys.path)

if len(sys.argv) > 2 and sys.argv[1] in ("--run", "--module"):
    from pokeldn.app.runner import child
    child(sys.argv[1:])
    sys.exit(0)

if len(sys.argv) == 6 and sys.argv[1] == "--apply-update":
    # The new app, unpacked by the old one, replaces it; pokeldn.app.update.start_swap passes these.
    from pathlib import Path
    from gui.updating import run
    new, target, pid, version = sys.argv[2:]
    os.chdir(Path(new).parent)   # an older app started this helper in target; Windows then refuses the rename
    sys.exit(run(Path(new), Path(target), int(pid), version))

# The app's own process never drives a board: an inherited POKELDN_RADIO would open the port as
# soon as pokeldn.ldn is imported.
os.environ.pop("POKELDN_RADIO", None)

# The lite build ships its Chinese language pack in language-packs/; POKELDN_PLUGINS names the pack
# folders, which discovers and enables them whatever Settings says. Settings still picks any other
# installed pack. A frozen entry's __file__ is a bare "main.py" relative to the CWD, so the pack
# root hangs off _MEIPASS there; a source run has no _MEIPASS and falls back to this file's path.
if getattr(sys, "_MEIPASS", ""):
    _pack_root = os.path.join(sys._MEIPASS, "language-packs")
else:
    _pack_root = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "language-packs")
_packs = sorted(os.path.join(_pack_root, name) for name in
                (n for n in os.listdir(_pack_root) if not n.startswith("."))
                if os.path.isfile(os.path.join(_pack_root, name, "plugin.toml"))) \
    if os.path.isdir(_pack_root) else []
if _packs:
    _named = os.environ.get("POKELDN_PLUGINS", "").split(os.pathsep)
    _missing = [p for p in _packs if p not in _named]
    if _missing:
        os.environ["POKELDN_PLUGINS"] = os.pathsep.join([*filter(None, _named), *_missing])
    # Windows' installer seeds the data folder's plugins/ from its bundled pack; a frozen app has no
    # installer, so the bundled pack lands there too and discovery finds it whatever became of the
    # environment (a macOS process env is unreadable and uninheritable across the Flet client).
    import shutil
    from pathlib import Path
    from pokeldn.app.paths import DATA
    for _pack in _packs:
        _dest = DATA / "plugins" / os.path.basename(_pack)
        if _dest.is_dir():
            _source_files = [p for p in Path(_pack).rglob("*")
                             if p.is_file() and "__pycache__" not in p.parts]
            if all((_dest / p.relative_to(_pack)).is_file()
                   and (_dest / p.relative_to(_pack)).read_bytes() == p.read_bytes()
                   for p in _source_files):
                continue
        try:
            shutil.copytree(_pack, _dest, dirs_exist_ok=True)
        except OSError:
            pass   # a read-only data folder still uses the bundled pack

from pokeldn.app.i18n import select, t as tr  # noqa: E402
from pokeldn.app.settings import load as load_settings  # noqa: E402
_settings = load_settings()
if not _settings.lite_defaults:
    # The lite build starts in Chinese once; the Settings language dropdown switches anytime.
    _settings.lite_defaults = 1
    _settings.app_language = "pokeldn-language-zh-hans"
    if _settings.app_language not in _settings.plugins:
        _settings.plugins.append(_settings.app_language)
    _settings.save()
select(_settings.app_language)

import flet as ft  # noqa: E402

from gui import drop, screen, theme as t  # noqa: E402
from gui.app import App, keys_found  # noqa: E402
from gui.localization import flet_locale, translate  # noqa: E402
from gui.views.widgets import note_interface_error, page_key  # noqa: E402
from pokeldn import __version__, popup  # noqa: E402
from pokeldn.app.paths import ROOT  # noqa: E402


# Flet reports an event handler's exception to the client as a banner and moves on; the server
# keeps no copy (flet/messaging/session.py, Session.error). errors.log keeps one.
import flet.messaging.session as _flet_session  # noqa: E402
_orig_session_error = _flet_session.Session.error


def _logged_session_error(self, message, *args, **kwargs):
    note_interface_error(message if isinstance(message, str) else repr(message))
    return _orig_session_error(self, message, *args, **kwargs)


_flet_session.Session.error = _logged_session_error

# The lite build has two main places: the workbench and the Bank. The Board page and Settings stay
# reachable from the top bar.
PAGES = (
    ("games", tr('main.workbench', 'Workbench'), "gamepad"),
    ("bank", tr('main.bank_tab_676c47', 'Bank'), "ball-box"),
)
SETTINGS = ("settings", tr('main.settings_74a883', 'Settings'), "gear")


ANDROID = os.environ.get("POKELDN_PLATFORM") == "android"


def watch_updates(app: App) -> None:
    """Show the update dialog once the background Gitee check finds a newer version."""
    def update_ready() -> None:
        if app.update:
            offer_update(app)
    app.update_listeners.append(update_ready)


def main(page: ft.Page) -> None:
    t.compact = bool(page.width) and page.width < t.COMPACT_WIDTH
    t.field_density = 8.0 if page.platform in (ft.PagePlatform.MACOS, ft.PagePlatform.WINDOWS,
                                               ft.PagePlatform.LINUX) else 0.0
    page.title = "pokeforge"
    page.window.icon = "icon.png"
    page.theme_mode = ft.ThemeMode.DARK
    page.theme = page.dark_theme = t.app_theme()
    page.locale_configuration = flet_locale()
    page.bgcolor = t.BG
    page.padding = 0
    # 1440 x 900 overflows a 13-inch MacBook Air (1440 x 932 points less the menu bar): fit, then center.
    (width, height), (min_width, min_height) = screen.fit((1440, 900), (1180, 720), screen.size())
    page.window.min_width, page.window.min_height = min_width, min_height
    page.window.width, page.window.height = width, height
    page.window.bgcolor = t.BG
    if not page.web:
        page.window.title_bar_hidden = True
        page.window.title_bar_buttons_hidden = False

    app = App(page)
    close_requested = False

    async def close_app(e=None) -> None:
        nonlocal close_requested
        if close_requested:
            return
        close_requested = True
        try:
            await asyncio.to_thread(app.shutdown)
        finally:
            # The native close request is held until the hardware children have stopped.
            page.window.prevent_close = False
            try:
                page.update()
            except RuntimeError:
                pass
            await page.window.destroy()

    if not page.web:
        async def window_event(e) -> None:
            if e.type == ft.WindowEventType.CLOSE:
                await close_app(e)

        page.window.prevent_close = True
        page.window.on_event = window_event

    views: dict[str, object] = {}
    content = ft.Container(expand=True)
    current = {"key": "games"}

    def build(key: str):
        if key == "games":
            from gui.views.games import GamesView
            return GamesView(app)
        if key == "board":
            from gui.views.boards import BoardView
            return BoardView(app)
        if key == "bank":
            from gui.views.bank import BankView
            return BankView(app)
        from gui.views.settings import SettingsView
        return SettingsView(app)

    # The lite top bar (the design has no navigation rail): the logo returns to Games, the board
    # pill opens the Board page, the gear opens Settings. On a phone the bottom tab bar stays.
    board_dot = ft.Container(width=8, height=8, border_radius=4, bgcolor=t.MUTED)
    board_pill_text = t.text("", 12, t.MUTED, no_wrap=True)
    board_pill = ft.Container(ft.Row([board_dot, board_pill_text], spacing=7),
                              padding=ft.Padding(10, 7, 10, 7), border_radius=8,
                              on_click=lambda e: navigate("board"), ink=True)

    def refresh_board_pill() -> None:
        status = app.board_status()
        board_pill_text.value = status.title
        board_dot.bgcolor = t.GREEN if status.ready else t.BLUE if status.state == "checking" else t.RED
        try:
            board_pill.update()
        except RuntimeError:
            pass
    app.board_listeners.append(refresh_board_pill)
    refresh_board_pill()

    keys_dot = ft.Container(width=8, height=8, border_radius=4, bgcolor=t.MUTED)
    keys_pill_text = t.text("", 12, t.MUTED, no_wrap=True)
    keys_pill = ft.Container(ft.Row([keys_dot, keys_pill_text], spacing=7),
                             padding=ft.Padding(10, 7, 10, 7), border_radius=8,
                             on_click=lambda e: navigate("settings"), ink=True)

    def refresh_keys_pill() -> None:
        ok = keys_found(os.path.expanduser(app.settings.keys))
        keys_pill_text.value = (tr('games.switch_keys_added_0e91df', 'Switch keys added') if ok else
                                tr('games.add_your_switch_keys_c4f190', 'Add your Switch keys'))
        keys_dot.bgcolor = t.GREEN if ok else t.RED
        try:
            keys_pill.update()
        except RuntimeError:
            pass

    if t.compact:   # a phone: the two statuses keep their dots, not their long labels
        board_pill.content = ft.Row([board_dot, t.pixel_icon("cpu", size=18, color=t.MUTED)], spacing=6)
        board_pill.tooltip = tr('main.board_4816cb', 'Board')
        board_pill.height = t.TOUCH_HEIGHT
        board_pill.alignment = ft.Alignment.CENTER
        keys_pill.content = ft.Row([keys_dot, t.pixel_icon("key", size=18, color=t.MUTED)], spacing=6)
        keys_pill.tooltip = tr('settings.switch_keys_f1b42d', 'Switch keys')
        keys_pill.height = t.TOUCH_HEIGHT
        keys_pill.alignment = ft.Alignment.CENTER

    back_btn = t.icon_button("arrow-left", lambda e: navigate("games"),
                             tr('main.back_to_games_3b7f21', 'Back to Games'))
    back_btn.visible = False
    settings_btn = t.icon_button("gear", lambda e: navigate("settings"),
                                 tr('main.settings_74a883', 'Settings'))

    def item(entry) -> ft.Control:
        """A phone's bottom tab tile."""
        key, label, icon = entry
        active = key == current["key"]
        color = t.RED if active else t.MUTED
        return ft.Container(ft.Column([
            t.pixel_icon(icon, size=24, color=color),
            t.text(label, 10, color, weight=ft.FontWeight.W_500, no_wrap=True),
        ], spacing=1, horizontal_alignment=ft.CrossAxisAlignment.CENTER), expand=True,
            padding=ft.Padding(0, 7, 0, 6), border_radius=12, on_click=lambda e, k=key: navigate(k),
            bgcolor=ft.Colors.with_opacity(0.12, t.RED) if active else None)

    def rail_item(entry) -> ft.Control:
        """A main place in the desktop rail: the workbench or the Bank."""
        key, label, icon = entry
        active = key == current["key"]
        color = t.BLUE if active else t.MUTED
        return ft.Container(
            ft.Column([
                t.pixel_icon(icon, size=24, color=color),
                t.text(label, 10.5, color if active else t.SOFT,
                       weight=ft.FontWeight.W_600 if active else ft.FontWeight.W_500,
                       no_wrap=True, text_align=ft.TextAlign.CENTER),
            ], spacing=4, horizontal_alignment=ft.CrossAxisAlignment.CENTER),
            width=68, padding=ft.Padding(4, 11, 4, 10), border_radius=12,
            border=ft.Border(left=ft.BorderSide(2, color if active else ft.Colors.TRANSPARENT)),
            bgcolor=t.SELECTED if active else None,
            tooltip=label, on_click=lambda e, k=key: navigate(k), ink=True)

    rail_items = ft.Column(spacing=4)

    def refresh_rail() -> None:
        rail_items.controls = [rail_item(entry) for entry in PAGES]
        try:
            rail_items.update()
        except RuntimeError:
            pass

    def navigate(key: str, **kwargs) -> None:
        if key == "update":
            offer_update(app)
            return
        previous = views.get(current["key"])
        if previous is not None and hasattr(previous, "leave"):
            previous.leave()
        current["key"] = key
        if key not in views:
            views[key] = build(key)
        view = views[key]
        if hasattr(view, "enter"):
            view.enter(**kwargs)
        content.content = view.control
        back_btn.visible = key not in ("games", "bank") and not t.compact
        if not t.compact:
            refresh_rail()
        refresh_board_pill()
        refresh_keys_pill()
        if t.compact:
            tabs.controls = [item(p) for p in (*PAGES, SETTINGS)]
        page.update()

    app.navigate = navigate
    page.on_keyboard_event = page_key     # set once, before a code box takes the focus
    tabs = ft.Row(spacing=2)

    # The top bar doubles as the drag area; the window buttons stay at its far end on Windows/Linux.
    mac = sys.platform == "darwin"
    brand = ft.Container(
        ft.Row([
            ft.Container(ft.Image(src="logo.svg", width=22, height=22,
                                  filter_quality=ft.FilterQuality.NONE),
                         width=30, height=30, border_radius=8, alignment=ft.Alignment.CENTER,
                         bgcolor="#15171E",
                         border=ft.Border.all(1, ft.Colors.with_opacity(0.14, "#FFFFFF"))),
            t.text("POKEFORGE", 13, "#F2F5FB", weight=ft.FontWeight.W_800, no_wrap=True),
        ], spacing=10, tight=True),
        on_click=lambda e: navigate("games"), ink=True, border_radius=8,
        padding=ft.Padding(4, 2, 6, 2))
    if t.compact:
        brand.height = t.TOUCH_HEIGHT
        brand.alignment = ft.Alignment.CENTER
    bar_controls = [brand, back_btn, ft.Container(expand=True),
                    board_pill, keys_pill, settings_btn]
    if not page.web and not mac:
        async def close(e):
            await close_app(e)

        def minimize(e):
            page.window.minimized = True
            page.update()

        def maximize(e):
            page.window.maximized = not page.window.maximized
            page.update()

        bar_controls += [ft.IconButton(ft.Icons.REMOVE, tooltip=tr('main.minimize_d72e31', 'Minimize'), on_click=minimize, icon_size=16),
                         ft.IconButton(ft.Icons.CROP_SQUARE, tooltip=tr('main.maximize_or_restore_9e47a6', 'Maximize or restore'), on_click=maximize, icon_size=14),
                         ft.IconButton(ft.Icons.CLOSE, tooltip=tr('main.close_7d9eb7', 'Close'), on_click=close, icon_size=16)]
    bar_row = ft.Row(bar_controls, spacing=12)
    # macOS draws the window buttons inside the bar: leave room so the logo is not behind them.
    top = ft.Container(bar_row if page.web else ft.WindowDragArea(bar_row), height=58,
                       padding=ft.Padding(88 if mac else 12, 0, 12, 0), alignment=ft.Alignment.CENTER,
                       bgcolor=ft.Colors.with_opacity(0.86, "#080A0F"),
                       border=ft.Border(bottom=ft.BorderSide(
                           1, ft.Colors.with_opacity(0.075, "#FFFFFF"))))

    if t.compact:
        bar = t.glass(ft.Container(tabs, padding=4), radius=18)
        window = t.backdrop(ft.Column([top, content, bar], spacing=8, expand=True))
        window.padding = ft.Padding(8, 8, 8, 8)
        page.add(window)
        navigate("games")
        compact_start(app)
        watch_updates(app)
        if ANDROID and app.settings.check_updates:
            app.check_update()
        return
    # The header sits on the checkerboard so the grid runs under the hidden title bar too.
    left_rail = ft.Container(
        ft.Column([rail_items, ft.Container(expand=True)], spacing=0, expand=True),
        width=88, padding=ft.Padding(10, 16, 10, 16),
        bgcolor=ft.Colors.with_opacity(0.56, "#090C11"),
        border=ft.Border(right=ft.BorderSide(1, ft.Colors.with_opacity(0.1, "#FFFFFF"))),
    )
    main_row = ft.Row([left_rail, content], spacing=0, expand=True,
                      vertical_alignment=ft.CrossAxisAlignment.STRETCH)
    window = t.backdrop(ft.Column([top, main_row], spacing=0, expand=True))
    window.padding = ft.Padding(0, 0, 0, 0)
    page.add(window)
    navigate("games")
    if not page.web:
        page.run_task(page.window.center)

    watch_updates(app)

    outcome = update.finish(update.install_root())
    if not os.path.isfile(os.path.expanduser(app.settings.keys)):
        welcome(app)
    elif outcome:
        updated_notice(app, outcome)
    if not page.web and app.settings.check_updates:
        app.check_update()


def offer_update(app: App) -> None:
    """A newer Gitee release: install it here or hand it to the system installer, else open its file."""
    release = app.update
    if release is None:
        return
    android_update = ANDROID and release.installable
    root = update.install_root()
    reason = "" if android_update else (update.blocker(root) if release.installable else "manual")
    admin = not reason and not android_update and update.needs_admin(root)

    def close(e):
        app.page.pop_dialog()

    def open_(url):
        def go(e):
            app.page.pop_dialog()
            app.page.run_task(app.open_url, url)
        return go

    def install(e):
        if app.busy:
            note.value, note.color = tr('main.finish_the_running_session_flash_or_cleanup_first_4771cf',
                                        'Finish the running session, flash or cleanup first.'), t.RED
            note.update()
            return
        app.page.pop_dialog()
        install_update(app, release, admin)

    note = t.text(
        tr('main.you_have_c04a93', 'You have {value0}. ', value0=__version__)
        + (tr('main.pokeldn_downloads_it_checks_it_and_restarts_in_the_new__d1543b',
              'pokeforge downloads it, checks it and restarts in the new version. ') if not reason else
           tr('main.download_the_new_version_then_replace_this_app_with_it_880281',
              'Download the new version, then replace this app with it. ') if release.download != release.page else
           tr('main.download_the_new_version_for_your_computer_from_the_rel_47361e',
              'Download the new version for your computer from the release page, then replace this app with it. '))
        + (f"{translate(reason)} " if reason and reason != "manual" else "")
        + (tr('main.windows_asks_for_permission_to_change_5b8fb6',
              'Windows asks for permission to change {value0}. ', value0=root.parent) if admin else "")
        + tr('main.your_settings_keys_and_received_pokemon_stay_where_they_d5360a',
             'Your settings, keys and received Pokemon stay where they are.'), 13, t.MUTED)
    main_control = (t.button(tr('main.update_now_63bf04', 'Update now'), install, "download") if not reason else
                    t.button(tr('main.download_d6eafe', 'Download'), open_(release.download), "download"))
    app.page.show_dialog(t.dialog(
        semantics_label=tr('main.update_available_ff8b55', 'Update available'),
        title=t.text(tr('main.pokeldn_is_available_005454', 'pokeforge {value0} is available',
                        value0=release.version), 17, weight=ft.FontWeight.W_600),
        content=ft.Container(note, width=460),
        actions=[t.link_button(tr('main.what_s_new_135e91', "What's new"), open_(release.page)),
                 t.secondary_button(tr('main.later_73b6e4', 'Later'), close), main_control],
    ))
    app.page.update()


def install_update(app: App, release: update.Release, admin: bool = False) -> None:
    """Downloads and checks the release, then quits so the new app can take this one's place."""
    stop = threading.Event()
    status = t.text(tr('main.downloading_f976eb', 'Downloading...'), 13, t.MUTED)
    bar = ft.ProgressBar(value=None, color=t.BLUE, bgcolor=t.FIELD, height=4)
    cancel = t.secondary_button(tr('main.cancel_19766e', 'Cancel'), lambda e: stop.set())
    app.page.show_dialog(t.dialog(
        semantics_label=tr('main.updating_0b5260', 'Updating'), modal=True,
        title=t.text(tr('main.updating_to_47aca3', 'Updating to {value0}', value0=release.version),
                     17, weight=ft.FontWeight.W_600),
        content=ft.Container(ft.Column([status, bar], spacing=12, tight=True), width=460),
        actions=[cancel]))
    app.page.update()
    shown = [0.0]

    def progress(done: int, total: int) -> None:
        now = time.monotonic()
        if now - shown[0] < 0.2 and done != total:
            return
        shown[0] = now

        def show():
            mb = 1 << 20
            status.value = (tr('main.downloading_of_mb_797da4', 'Downloading {value0:.0f} of {value1:.0f} MB',
                               value0=done / mb, value1=total / mb) if total else
                            tr('main.downloading_mb_3d82fe', 'Downloading {value0:.0f} MB', value0=done / mb))
            bar.value = done / total if total else None
            app.page.update()
        app.ui(show)

    def failed(message: str) -> None:
        app.page.pop_dialog()
        app.page.show_dialog(t.dialog(
            semantics_label=tr('main.update_failed_e58282', 'Update failed'),
            title=t.text(tr('main.the_update_did_not_install_d79712', 'The update did not install'),
                         17, weight=ft.FontWeight.W_600),
            content=ft.Container(t.text(tr(
                'main.this_app_is_unchanged_you_can_download_the_new_version__8f43d1',
                '{value0}{value1}. This app is unchanged; you can download the new version yourself.',
                value0=message[:1].upper(), value1=message[1:]), 13, t.MUTED), width=460),
            actions=[t.secondary_button(tr('main.close_7d9eb7', 'Close'), lambda e: app.page.pop_dialog()),
                     t.button(tr('main.download_d6eafe', 'Download'), lambda e: (
                         app.page.pop_dialog(), app.page.run_task(app.open_url, release.download)), "download")]))
        app.page.update()

    def restart() -> None:
        status.value, bar.value, cancel.disabled = tr(
            'main.restarting_in_the_new_version_d1dfd3', 'Restarting in the new version...'), None, True
        app.page.update()

        async def quit_():
            await asyncio.to_thread(app.shutdown)
            await app.page.window.destroy()
        app.page.run_task(quit_)
        threading.Timer(5.0, lambda: os._exit(0)).start()

    def work():
        root = update.install_root()
        try:
            if ANDROID:
                from pokeldn.app import android
                apk = update.prepare_android(release, progress, stop.is_set)
                if stop.is_set():
                    raise update.Cancelled
                if not android.install_apk(str(apk)):
                    raise OSError("Android did not open the package installer.")
                app.ui(app.page.pop_dialog)
                return
            new = update.prepare(release, progress, stop.is_set)
            if stop.is_set():
                raise update.Cancelled
            update.start_swap(new, root, release.version, admin=admin)
            if not update.wait_for(update.READY.exists, 15.0):
                raise OSError("The update helper did not start.")
        except update.Cancelled:
            app.ui(app.page.pop_dialog)
            return
        except (OSError, subprocess.CalledProcessError, tarfile.TarError, zipfile.BadZipFile) as error:
            message = str(error) or type(error).__name__
            if message == "The update helper did not start.":
                message = translate(message)
            app.ui(lambda: failed(message))
            return
        except Exception as error:
            message = f"{type(error).__name__}: {error}"
            app.ui(lambda: failed(message))
            return
        app.ui(restart)

    threading.Thread(target=work, daemon=True).start()


def updated_notice(app: App, outcome: dict) -> None:
    """What the last update did, shown once by the app it opened."""
    error, version = outcome.get("error") or "", str(outcome.get("version") or "")
    if not error and version == __version__:
        app.page.show_dialog(ft.SnackBar(t.text(tr(
            'main.pokeldn_updated_to_1f62a1', 'pokeforge updated to {value0}', value0=__version__), 13),
            duration=4000))
        return
    popup.acknowledge(
        tr('main.the_update_did_not_install_d79712', 'The update did not install'),
        tr('main.pokeldn_could_not_replace_this_app_this_app_is_unchange_23fff0',
           'pokeforge {value0} could not replace this app: {value1}. This app is unchanged.',
           value0=version, value1=error or tr('main.it_opened_the_old_version_6f6d59',
                                               'it opened the old version')),
        id="update-failed", label=tr('main.close_7d9eb7', 'Close'), tone="error")


def compact_start(app: App) -> None:
    """The phone's start: the same first-run notices, without the desktop's viewer housekeeping."""
    if not os.path.isfile(os.path.expanduser(app.settings.keys)):
        welcome(app)


def welcome(app: App) -> None:
    """The one file the app cannot ship: the user's own Switch keys."""
    def close(e):
        app.page.pop_dialog()

    def use(path: str) -> None:
        app.settings.keys = path
        app.settings.save()
        app.page.pop_dialog()
        app.navigate("games")

    async def choose(e):
        files = await app.picker.pick_files(allowed_extensions=["keys"], file_type=ft.FilePickerFileType.CUSTOM)
        if files and files[0].path:
            use(files[0].path)

    def dropped(paths: list[str]) -> None:
        if path := next((p for p in paths if drop.suffix(p) == "keys"), ""):
            use(path)

    body = ft.Column([
        ft.Row([ft.Image(src="logo.svg", width=28, height=28), ft.Container(expand=True),
                t.icon_button("close", close, tr('main.close_welcome_dcd26c', 'Close welcome'))],
               vertical_alignment=ft.CrossAxisAlignment.START),
        t.text(tr('main.welcome_to_pokeldn_319d9e', 'Welcome to pokeforge'), 22, weight=ft.FontWeight.W_600),
        t.text(tr('main.trade_and_send_gifts_over_local_wireless_right_from_you_11fb42', 'Trade and send gifts over local wireless, right from your computer.'), 13, t.MUTED),
        ft.Container(height=6),
        t.step_list([
            tr('main.choose_prod_keys_dumped_from_your_own_console_the_keys__07399e', 'Choose prod.keys dumped from your own console. The keys decrypt local wireless messages and stay on this computer.'),
            tr('main.android_board_step', 'Plug an ESP32-S3, C3 or C6 into the phone with a USB data cable.') if ANDROID else
            tr('main.plug_in_your_esp32_with_a_usb_data_cable_0b0ddf', 'Plug in your ESP32 with a USB data cable.'),
            tr('main.pick_a_game_choose_a_tool_and_follow_the_console_steps_a4a338', 'Pick a game, choose a tool and follow the console steps.'),
        ]),
    ], spacing=8, tight=True)
    note = t.text(tr('main.drop_prod_keys_here_or_add_keys_later_in_settings_b49b46', 'Drop prod.keys here, or add keys later in Settings.') if drop.AVAILABLE else
                  tr('main.add_keys_later_in_settings_8bc2f9', 'Add keys later in Settings.'), 12, t.FAINT, expand=not t.compact)
    buttons = [t.secondary_button(tr('main.later_73b6e4', 'Later'), close),
               t.button(tr('main.choose_prod_keys_782614', 'Choose prod.keys'), choose, "key")]
    footer = (ft.Column([note, ft.Row(buttons, spacing=8, alignment=ft.MainAxisAlignment.END)], spacing=10) if t.compact
              else ft.Row([note, *buttons], spacing=8))
    app.page.show_dialog(t.dialog(
        modal=True, content_padding=0, actions_padding=0, inset_padding=14 if t.compact else 32,
        clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
        semantics_label=tr('main.welcome_to_pokeldn_319d9e', 'Welcome to pokeforge'),
        content=drop.target(ft.Container(ft.Column([
            ft.Container(body, padding=ft.Padding(28, 22, 18, 8)),
            ft.Container(footer, padding=ft.Padding(28, 12, 24, 24)),
        ], spacing=0, tight=True), width=500, border_radius=20), dropped),
    ))


def web_renderer() -> str:
    """The renderer that can initialize in each browser or WebView host."""
    return "canvaskit" if os.environ.get("POKELDN_PLATFORM") == "android" else "skwasm"


def run() -> None:
    assets = os.path.join(ROOT, "gui", "assets")
    drop.use_client()
    if os.environ.get("POKELDN_GUI_WEB"):   # a browser preview, for screenshots
        # Mobile WebViews currently fail to initialize skwasm and stay on Flet's loading page.
        # Canvaskit is the compatible renderer there; desktop previews keep skwasm.
        ft.run(main, assets_dir=assets, view=ft.AppView.WEB_BROWSER, no_cdn=True,
               port=int(os.environ["POKELDN_GUI_WEB"]), web_renderer=web_renderer())
    else:
        ft.run(main, assets_dir=assets)


if __name__ == "__main__":
    run()
