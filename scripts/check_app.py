#!/usr/bin/env python3
"""Check a frozen desktop app without keys or a connected board."""
import os
import struct
import subprocess
import sys
import tempfile
from pathlib import Path


# scripts/build_client.py compiles gui/flet_drop into the client; Flet's own client lacks it.
DROP = b"package:flet_drop"

METADATA_NAMES = {".DS_Store", "Thumbs.db", "desktop.ini"}


def shadow_files(folder: Path) -> list[Path]:
    """OS metadata sidecars that must never ship in a desktop release."""
    found = []
    for base, _folders, files in os.walk(folder):
        for name in files:
            if name.startswith("._") or name in METADATA_NAMES:
                found.append(Path(base) / name)
    return sorted(found)


MACOS_FLOOR = (12, 0)   # what the desktop release promises


def macho_minos(data: bytes) -> tuple[int, int] | None:
    """The oldest macOS a 64-bit Mach-O image targets, the newest of a universal file's; None for others."""
    if data[:4] == b"\xca\xfe\xba\xbe":
        count = int.from_bytes(data[4:8], "big")
        if count > 8:   # a Java class shares the magic
            return None
        slices = [struct.unpack_from(">5I", data, 8 + 20 * i) for i in range(count)]
        return max(filter(None, (macho_minos(data[at:at + size]) for _, _, at, size, _ in slices)), default=None)
    if data[:4] != b"\xcf\xfa\xed\xfe":
        return None
    at = 32
    for _ in range(int.from_bytes(data[16:20], "little")):
        command, size = struct.unpack_from("<2I", data, at)
        if command in (0x32, 0x24):   # LC_BUILD_VERSION, LC_VERSION_MIN_MACOSX
            version, = struct.unpack_from("<I", data, at + (12 if command == 0x32 else 8))
            return version >> 16, version >> 8 & 0xFF
        at += size
    return None


def too_new(bundle: Path) -> list[str]:
    """The bundle's binaries that need a newer macOS than MACOS_FLOOR."""
    found = []
    for path in sorted(bundle.rglob("*")):
        if path.is_file() and not path.is_symlink():
            minos = macho_minos(path.read_bytes())
            if minos and minos > MACOS_FLOOR:
                found.append(f"{path.relative_to(bundle)} needs macOS {minos[0]}.{minos[1]}")
    return found


def check() -> None:
    from pokeldn import __version__
    from pokeldn import gifts, pokemon
    from pokeldn.app import paths, runner
    import gui.app
    import gui.views.games
    import gui.views.pokemon
    from serial.tools import list_ports

    assert getattr(sys, "frozen", False)
    root = Path(sys._MEIPASS)
    leaked = shadow_files(root)
    assert not leaked, f"OS metadata files in the bundle: {[str(p.relative_to(root)) for p in leaked[:8]]}"
    assert Path(pokemon.HERE) == root / "services/pkhex"
    assert (root / "gui/firmware/pokeldn-radio.bin").is_file()
    assert (root / "gui/firmware/pokeldn-radio-s3.bin").is_file()
    assert (root / "gui/firmware/pokeldn-radio-c3.bin").is_file()
    assert (root / "gui/firmware/pokeldn-radio-c6.bin").is_file()
    assert (root / "gui/firmware/pokeldn-radio-cyd.bin").is_file()
    for name in ("pokeldn-radio-ble.bin", "pokeldn-radio-ble-c6.bin",
                 "pokeldn-pad-s3.bin", "pokeldn-pad.bin"):
        assert not (root / "gui/firmware" / name).exists()
    assert not (root / "config/host.local.toml").exists()
    assert not (root / "scratchpad").exists()
    assert (root / "LICENSE").is_file()
    assert (root / "vendor/LDN/LICENSE").is_file()
    from pokeldn.frlg.rom import custom_code
    # mov r0, #1; bx lr: Check offline runs it under the bundled Unicorn.
    assert custom_code.check(bytes.fromhex("0100a0e31eff2fe1")).frames == 1
    import unicorn
    # scripts/build_unicorn.py's library: ARM and ARM64 only.
    assert unicorn.uc_arch_supported(unicorn.UC_ARCH_ARM64) and not unicorn.uc_arch_supported(unicorn.UC_ARCH_X86)
    if sys.platform.startswith("linux"):
        import flet_desktop
        import tarfile
        assert str(root) not in os.environ.get("LD_LIBRARY_PATH", ""), os.environ["LD_LIBRARY_PATH"]
        client = Path(flet_desktop.get_package_bin_dir()) / flet_desktop.get_artifact_filename()
        with tarfile.open(client) as archive:
            assert DROP in archive.extractfile("flet/lib/libapp.so").read()
    if sys.platform == "win32":
        import flet_desktop
        import zipfile
        with zipfile.ZipFile(Path(flet_desktop.get_package_bin_dir()) / "flet-windows.zip") as archive:
            assert DROP in archive.read("flet/data/app.so")
    if sys.platform == "darwin":
        import plistlib
        import tarfile
        with tempfile.TemporaryDirectory(prefix="pokeldn-view-check-") as folder:
            with tarfile.open(root / "flet_desktop/app/flet-macos.tar.gz") as archive:
                archive.extractall(folder, filter="data")
            bundle, = Path(folder).glob("*.app")
            assert DROP in (bundle / "Contents/Frameworks/App.framework/App").read_bytes()
            result = subprocess.run(["codesign", "--display", "--entitlements", "-", "--xml", str(bundle)],
                                    capture_output=True, check=True)
            entitlements = plistlib.loads(result.stdout) if result.stdout else {}
            assert entitlements.get("com.apple.security.files.user-selected.read-write"), entitlements
            subprocess.run(["codesign", "--verify", "--deep", "--strict", str(bundle)],
                           capture_output=True, check=True)
    # The raid finder scans in the bundled PKHeX helper (services/pkhex/RaidScan.cs), trimmed with it.
    from pokeldn.sv import raid_search
    assert raid_search.FAST
    found = raid_search.search(0, 10_000_000, raid_search.contexts("violet", "paldea", "6star", "standard"),
                               shiny=True)
    assert len(found) == 12 and all(f.is_shiny for f in found), found
    trainer = {"ot": "POKELDN", "tid": 12345, "sid": 54321, "language": 2, "gender": 0}
    with tempfile.TemporaryDirectory(prefix="pokeldn-check-") as folder:
        pokemon.POKEMON = Path(folder)
        for game in pokemon.EXTENSIONS:
            result = pokemon.SERVICE.make(game, 25, trainer)
            assert result["legal"] and pokemon.SERVICE.check(game, result["file"])["legal"]
        for game, script, options in (
                ("frlg", "bin/frlg_mg_host.py", ("--gift", "celebi")),
                ("frlg-code", "bin/frlg_mg_host.py", ("--buffer-script", "save-dump", "--dump-size", "64")),
                ("swsh", "bin/swsh_gift_host.py", ("--species", "25"))):
            source, copy = Path(folder) / f"{game}.pokegift", Path(folder) / f"{game}-copy.pokegift"
            for args in ((*options, "--export-gift", str(source)),
                         ("--gift-file", str(source), "--export-gift", str(copy))):
                subprocess.run(runner.command("--run", script, *args),
                               capture_output=True, text=True, encoding="utf-8", timeout=30, check=True)
            assert source.read_bytes() == copy.read_bytes()
            assert gifts.load(copy, game="frlg" if game == "frlg-code" else game).variants
        print("FRLG gifts, console code and Sword/Shield gift files verified")
    list(list_ports.comports())
    scripts = sorted((Path(paths.ROOT) / "bin").glob("*.py"))
    for path in scripts:
        result = subprocess.run(runner.command("--run", str(path), "--help"),
                                capture_output=True, text=True, encoding="utf-8", timeout=30, check=True)
        assert "usage:" in result.stdout and not result.stderr, (path.name, result.stdout, result.stderr)
    result = subprocess.run(runner.command("--module", "esptool", "version"),
                            capture_output=True, text=True, encoding="utf-8", timeout=30, check=True)
    assert "esptool" in result.stdout and not result.stderr, (result.stdout, result.stderr)
    result = subprocess.run(runner.command("--module", "gui.board", "--help"),
                            capture_output=True, text=True, encoding="utf-8", timeout=30, check=True)
    assert "--firmware" in result.stdout and not result.stderr, (result.stdout, result.stderr)
    print(f"{len(scripts)} launchers and seven Pokemon formats verified")
    print(f"pokeforge {__version__}")


if __name__ == "__main__":
    if len(sys.argv) == 2:
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
        from pokeldn import __version__

        executable = Path(sys.argv[1]).resolve()
        bundle = next((p for p in executable.parents if p.suffix == ".app"), executable.parent)
        leaked = shadow_files(bundle)
        assert not leaked, f"OS metadata files in the bundle: {[str(p.relative_to(bundle)) for p in leaked[:8]]}"
        result = subprocess.run([sys.argv[1], "--run", str(Path(__file__).resolve())],
                                capture_output=True, text=True, encoding="utf-8", timeout=180)
        assert result.returncode == 0, (hex(result.returncode & 0xFFFFFFFF), result.stdout, result.stderr)
        assert "seven Pokemon formats verified" in result.stdout, (result.stdout, result.stderr)
        assert not result.stderr, result.stderr
        assert f"pokeforge {__version__}\n" in result.stdout, result.stdout
        if sys.platform == "darwin":
            import plistlib
            newer = too_new(bundle)
            assert not newer, "\n".join(newer)
            with (bundle / "Contents/Info.plist").open("rb") as source:
                info = plistlib.load(source)
            assert info["CFBundleShortVersionString"] == __version__, info
            assert info["CFBundleVersion"] == __version__, info
            assert info.get("LSUIElement") is True, info   # one Dock icon: the viewer's
            assert not info.get("LSBackgroundOnly"), info   # macOS 27 refuses a background-only launch
            assert info.get("NSBluetoothAlwaysUsageDescription"), info   # or macOS kills the controller service
            # The controller service runs from a bare-signed copy: as the bundle's main executable macOS 26
            # delivers it no Bluetooth discoveries (scripts/pack_app.py).
            helper = bundle / "Contents/Helpers/pokeforge-bluetooth"
            signature = subprocess.run(["codesign", "-dv", str(helper)], capture_output=True, text=True).stderr
            assert "Identifier=pokeforge-bluetooth" in signature and "Info.plist=not bound" in signature, signature
            started = subprocess.run([str(helper), "--module", "platform"], capture_output=True, text=True, timeout=60)
            assert started.returncode == 0 and "macOS" in started.stdout, (started.stdout, started.stderr)
        print(result.stdout, end="")
    else:
        check()
