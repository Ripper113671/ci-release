#!/usr/bin/env python3
"""Build a desktop bundle, including PKHeX and the required radio firmware."""
import argparse
import os
import importlib.util
import platform
import plistlib
import shutil
import tempfile
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from pokeldn import __version__
from gui.flet_client import CLIENT, MARKER, platform_key

FIRMWARE = ROOT / "gui" / "firmware" / "pokeldn-radio.bin"
FIRMWARE_S3 = ROOT / "gui" / "firmware" / "pokeldn-radio-s3.bin"
FIRMWARE_C3 = ROOT / "gui" / "firmware" / "pokeldn-radio-c3.bin"
FIRMWARE_C6 = ROOT / "gui" / "firmware" / "pokeldn-radio-c6.bin"
FIRMWARE_CYD = ROOT / "gui" / "firmware" / "pokeldn-radio-cyd.bin"
APP_ID = "io.github.decryptu.pokeldn"
UNICORN = ROOT / "gui" / "unicorn"
MARKER_UNICORN = "pokeldn-unicorn"


def runtime_id() -> str:
    arch = "arm64" if platform.machine().lower() in ("arm64", "aarch64") else "x64"
    return {"darwin": f"osx-{arch}", "win32": f"win-{arch}"}.get(sys.platform, f"linux-{arch}")


def runtime_files() -> list[str]:
    # Tracked files plus untracked working-tree files (a fresh language pack ships before its commit;
    # examples/android/stage.py stages the same set).
    tracked = subprocess.check_output(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                                      cwd=ROOT).decode().split("\0")
    folders = ("bin/", "pokeldn/", "vendor/LDN/ldn/", "docs/", "gui/assets/", "language-packs/")
    return [name for name in tracked if (name.startswith(folders) or name in
            ("config/host.toml", "gui/guide.md", "LICENSE", "vendor/LDN/LICENSE")) and (ROOT / name).is_file()]


def platform_excludes():
    excluded = ["pytest", "_pytest", "PyInstaller", "flet_cli", "pip", "setuptools",
                "pycparser.lextab", "pycparser.yacctab",
                # Flet's web server, auth and raw-image extras; the desktop view uses none of them.
                "flet_web", "fastapi", "starlette", "uvicorn", "uvloop", "httptools", "watchfiles",
                "pydantic", "pydantic_core", "httpx", "httpcore", "oauthlib", "yaml", "PIL",
                # rich's syntax highlighting, Markdown and tracebacks (Pygments, markdown-it, pydoc): esptool
                # prints through rich and rich-click and reaches none of them. No code starts processes.
                "pygments", "rich.syntax", "rich.markdown", "rich.traceback", "rich.__main__",
                "multiprocessing", "_pydecimal"]
    if sys.platform != "win32":
        excluded += ["serial.tools.list_ports_windows", "serial.serialwin32", "serial.win32",
                     "flet_desktop.win_taskbar", "click._winconsole"]
    if sys.platform != "darwin":
        excluded.append("serial.tools.list_ports_osx")
    else:
        # East Asian codecs: macOS Python reads and writes UTF-8 whatever the locale.
        excluded += ["_multibytecodec", *(f"_codecs_{c}" for c in ("cn", "hk", "iso2022", "jp", "kr", "tw"))]
    if not sys.platform.startswith("linux"):
        excluded.append("serial.tools.list_ports_linux")
    return excluded


# Standard-library modules pokeldn never imports, bundled so a plugin can (docs/plugins.md, What a plugin
# can import). Developer tools, multiprocessing and the platform-only modules stay out.
PLUGIN_STDLIB = ("cmath", "cmd", "code", "codeop", "dbm", "filecmp", "fileinput", "graphlib", "imaplib",
                 "mailbox", "optparse", "pickletools", "poplib", "sched", "shelve", "smtplib", "socketserver",
                 "sqlite3", "symtable", "syslog", "timeit", "wave", "wsgiref", "xmlrpc", "zipapp", "zoneinfo")


# docs/plugins.md, What a plugin can import: shipped whole, not only what pokeldn imports. flet, bleak
# and unicorn are collected below on their own terms.
PLUGIN_PACKAGES = ("trio", "Crypto", "zstandard", "serial", "websockets", "certifi")


def plugin_stdlib() -> list[str]:
    return [name for name in PLUGIN_STDLIB if importlib.util.find_spec(name) is not None]


def strip_local_symbols(app: Path, keep: set[Path]) -> None:
    """Drops local symbols from the bundle's Mach-O libraries (1 to 2 MB); the exports stay. Never the
    executable or the PKHeX helper: both carry an archive after their Mach-O image."""
    for path in app.rglob("*"):
        if path.is_file() and not path.is_symlink() and path not in keep:
            with path.open("rb") as f:
                if f.read(4) not in (b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe"):
                    continue
            subprocess.run(["strip", "-x", str(path)], check=True, capture_output=True)


def clear_cfg(exe: Path) -> None:
    """PyInstaller's Windows bootloader enables Control Flow Guard; Unicorn faults in a CFG process
    (unicorn-engine/unicorn#2281), python.exe has it off. Clear GUARD_CF in DllCharacteristics.
    Trap: a stale header CheckSum reads as a tampered file to antivirus heuristics; recompute it."""
    data = bytearray(exe.read_bytes())
    pe = int.from_bytes(data[0x3C:0x40], "little")
    assert data[pe:pe + 4] == b"PE\0\0", exe
    field = pe + 24 + 70
    flags = int.from_bytes(data[field:field + 2], "little")
    data[field:field + 2] = (flags & ~0x4000).to_bytes(2, "little")
    checksum = pe + 24 + 64
    data[checksum:checksum + 4] = pe_checksum(data, checksum).to_bytes(4, "little")
    exe.write_bytes(data)


def pe_checksum(data: bytes, field: int) -> int:
    """The PE optional header CheckSum (imagehlp CheckSumMappedFile), skipping its own four bytes."""
    padded = bytes(data[:field]) + b"\0\0\0\0" + bytes(data[field + 4:]) + b"\0" * (len(data) % 2)
    total = sum(memoryview(padded).cast("H"))
    while total >> 16:
        total = (total & 0xFFFF) + (total >> 16)
    return total + len(data)


def pe_cet_compatible(exe: Path) -> bool:
    """Whether a Windows PE declares IMAGE_DLLCHARACTERISTICS_EX_CET_COMPAT."""
    data = exe.read_bytes()
    if data[:2] != b"MZ":
        raise ValueError(f"Not a Windows executable: {exe}")
    pe = int.from_bytes(data[0x3C:0x40], "little")
    if data[pe:pe + 4] != b"PE\0\0":
        raise ValueError(f"Invalid PE header: {exe}")
    optional_size = int.from_bytes(data[pe + 20:pe + 22], "little")
    optional = pe + 24
    magic = int.from_bytes(data[optional:optional + 2], "little")
    if magic not in (0x10B, 0x20B):
        raise ValueError(f"Unsupported PE format: {exe}")
    directories = optional + (96 if magic == 0x10B else 112)
    debug_rva = int.from_bytes(data[directories + 6 * 8:directories + 6 * 8 + 4], "little")
    debug_size = int.from_bytes(data[directories + 6 * 8 + 4:directories + 6 * 8 + 8], "little")
    if not debug_rva or not debug_size:
        return False
    sections = optional + optional_size
    section_count = int.from_bytes(data[pe + 6:pe + 8], "little")

    def raw_offset(rva: int) -> int:
        for index in range(section_count):
            section = sections + index * 40
            virtual_size = int.from_bytes(data[section + 8:section + 12], "little")
            virtual_address = int.from_bytes(data[section + 12:section + 16], "little")
            raw_size = int.from_bytes(data[section + 16:section + 20], "little")
            raw_pointer = int.from_bytes(data[section + 20:section + 24], "little")
            if virtual_address <= rva < virtual_address + max(virtual_size, raw_size):
                offset = raw_pointer + rva - virtual_address
                if offset < len(data):
                    return offset
                break
        raise ValueError(f"Unmapped PE data directory in {exe}")

    debug = raw_offset(debug_rva)
    for index in range(debug_size // 28):
        entry = debug + index * 28
        kind = int.from_bytes(data[entry + 12:entry + 16], "little")
        size = int.from_bytes(data[entry + 16:entry + 20], "little")
        pointer = int.from_bytes(data[entry + 24:entry + 28], "little")
        if kind == 20:   # IMAGE_DEBUG_TYPE_EX_DLLCHARACTERISTICS
            if size < 2 or pointer + 2 > len(data):
                raise ValueError(f"Truncated CET characteristics in {exe}")
            return bool(int.from_bytes(data[pointer:pointer + 2], "little") & 1)
    return False


def main() -> int:
    argparse.ArgumentParser(description=__doc__).parse_args()
    firmware = (FIRMWARE, FIRMWARE_CYD, FIRMWARE_S3, FIRMWARE_C3, FIRMWARE_C6)
    missing = [str(path) for path in firmware if not path.is_file()]
    if missing:
        raise SystemExit(f"Missing firmware: {', '.join(missing)}. Build all five images "
                         "as described in docs/gui.md before packing.")
    client = CLIENT / platform_key()
    if not (client / MARKER).is_file():
        raise SystemExit("Missing the Flet client that takes file drops. Build it with "
                         "python scripts/build_client.py (needs Flutter) before packing.")
    if not (UNICORN / MARKER_UNICORN).is_file():
        raise SystemExit("Missing the ARM-only Unicorn. Build it with python scripts/build_unicorn.py "
                         "(needs CMake) before packing.")
    if importlib.util.find_spec("PyInstaller") is None:
        raise SystemExit("Install desktop build dependencies: python -m pip install -r gui/requirements.txt")
    service = ROOT / "services" / "pkhex"
    subprocess.run(["dotnet", "publish", str(service), "-c", "Release", "-r", runtime_id(),
                    "-o", str(service / "dist"), "-warnaserror"], check=True)
    executable = service / "dist" / ("pokeldn-pkhex.exe" if sys.platform == "win32" else "pokeldn-pkhex")
    if sys.platform == "win32" and pe_cet_compatible(executable):
        raise SystemExit("The PKHeX helper must disable CET compatibility for older Windows; "
                         "keep <CETCompat>false</CETCompat> in services/pkhex/pkhex.csproj.")
    icon = {"darwin": "icon.icns", "win32": "icon.ico"}.get(sys.platform, "icon.png")
    with tempfile.TemporaryDirectory(prefix="pokeldn-pack-") as folder:
        stage = Path(folder)
        for name in runtime_files():
            dest = stage / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / name, dest)
        dependencies = stage / "dependencies"
        if sys.platform == "darwin":
            import serial
            shutil.copytree(Path(serial.__file__).parent, dependencies / "serial",
                            ignore=shutil.ignore_patterns("__pycache__"))
            ports = dependencies / "serial/tools/list_ports_osx.py"
            source = ports.read_text().replace("import ctypes\n", "import ctypes\nimport ctypes.util\n")
            for framework in ("IOKit", "CoreFoundation"):
                source = source.replace(f"'/System/Library/Frameworks/{framework}.framework/{framework}'",
                                        f"ctypes.util.find_library('{framework}')")
            ports.write_text(source)
        data = [(stage / name, name) for name in
                ("bin", "pokeldn", "vendor/LDN/ldn", "docs", "config", "gui/assets", "language-packs")]
        data += [(stage / "gui/guide.md", "gui"), (executable, "services/pkhex/dist")]
        data += [(stage / "LICENSE", "."), (stage / "vendor/LDN/LICENSE", "vendor/LDN")]
        data += [(path, "gui/firmware") for path in firmware]
        # scripts/build_unicorn.py's ARM-only library, not the wheel's; unicorn looks in its own lib/.
        data += [(path, "unicorn/lib") for path in (UNICORN / "lib").iterdir()]
        args = [sys.executable, str(ROOT / "scripts/pack_flet.py"), "pack", str(ROOT / "gui" / "main.py"),
                "--name", "pokeforge", "-y",
                "--distpath", str(ROOT / "dist"), "--product-name", "pokeforge",
                "--product-version", __version__, "--file-version", f"{__version__}.0",
                "--bundle-id", APP_ID, "--add-data",
                *[f"{src}{os.pathsep}{dest}" for src, dest in data]]
        if sys.platform in ("darwin", "win32"):
            args += ["--icon", str(ROOT / "gui" / "assets" / icon)]
        scripts = sorted(p.stem for p in (stage / "bin").glob("*.py"))
        console = ["--console", "--hide-console=hide-early"] if sys.platform == "win32" else []
        # A single file unpacks all of itself at every launch and every run (docs/gui.md). Flet's own
        # --onedir refuses macOS; this later PyInstaller flag wins over the --onefile Flet passes.
        onedir = ["--onedir"]
        for option in (f"--paths={dependencies}", f"--paths={ROOT}", f"--paths={ROOT / 'bin'}", f"--paths={ROOT / 'vendor' / 'LDN'}",
                       *console, *onedir,
                       *[f"--hidden-import={s}" for s in scripts],
                       "--hidden-import=gui.board_report",
                       *[f"--collect-submodules={m}" for m in plugin_stdlib()],
                       *[f"--collect-all={m}" for m in PLUGIN_PACKAGES],
                       *[f"--exclude-module={m}" for m in platform_excludes()], "--collect-all=esptool", "--collect-submodules=unicorn",
                       "--collect-all=esp_pylib", "--collect-submodules=pokeldn", "--collect-submodules=bleak",
                       "--collect-submodules=ldn"):
            args.append(f"--pyinstaller-build-args={option}")
        result = subprocess.run(args, cwd=stage, env=dict(os.environ, FLET_VIEW_PATH=str(client))).returncode
        expected = ROOT / "dist" / (("pokeforge.app" if sys.platform == "darwin" else "pokeforge"))
        if result == 0 and not expected.exists():
            raise SystemExit("The packer produced no desktop application.")
        if result == 0:
            from check_app import shadow_files
            leaked = shadow_files(expected)
            if leaked:
                names = ", ".join(str(p.relative_to(expected)) for p in leaked[:8])
                raise SystemExit(f"OS metadata files leaked into the bundle: {names}")
        if result == 0 and sys.platform == "darwin":
            info_path = expected / "Contents/Info.plist"
            with info_path.open("rb") as source:
                info = plistlib.load(source)
            # The Flet viewer is the window; LSUIElement keeps the one-folder Python process out of the
            # Dock without making macOS 27 refuse to launch the bundle (docs/gui.md).
            info.pop("LSBackgroundOnly", None)
            info.update(CFBundleShortVersionString=__version__, CFBundleVersion=__version__, LSUIElement=True)
            # macOS kills a process that opens Bluetooth without this key: the controller service
            # (pokeldn.pad.service) runs as this app's child.
            info["NSBluetoothAlwaysUsageDescription"] = "pokeforge presses buttons on your Switch through the controller board."
            with info_path.open("wb") as dest:
                plistlib.dump(info, dest)
            strip_local_symbols(expected, {expected / "Contents/MacOS/pokeforge",
                                           expected / "Contents/Frameworks/services/pkhex/dist" / executable.name})
            # macOS 26 gives a background process signed as the bundle's main executable a passive Bluetooth
            # scan with no discoveries; a bare-signed copy gets an active one (docs/gui.md, The controller).
            # The bootloader finds its files in _internal beside it.
            helpers = expected / "Contents/Helpers"
            helpers.mkdir(exist_ok=True)
            helper = helpers / "pokeforge-bluetooth"
            shutil.copy2(expected / "Contents/MacOS/pokeforge", helper)
            (helpers / "_internal").symlink_to("../Frameworks")
            subprocess.run(["codesign", "--force", "--deep", "--sign", "-", str(expected)], check=True)
            subprocess.run(["codesign", "--force", "--sign", "-", "--identifier", "pokeforge-bluetooth", str(helper)],
                           check=True)
            subprocess.run(["codesign", "--force", "--sign", "-", str(expected)], check=True)
        if result == 0 and sys.platform == "win32":
            clear_cfg(expected / "pokeforge.exe")
        if result == 0 and sys.platform.startswith("linux"):
            (ROOT / "dist" / f"{APP_ID}.desktop").unlink(missing_ok=True)
        return result


if __name__ == "__main__":
    sys.exit(main())
