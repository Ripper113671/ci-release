import asyncio
import os
import re
import struct
import subprocess
import sys
import threading
import time
from dataclasses import dataclass

import serial
from serial.tools import list_ports

from pokeldn.app.paths import ROOT
from pokeldn.ldn import esp32
from pokeldn.app.i18n import t as tr

# USB-to-serial bridges found on ESP32 boards, by USB vendor and product id.
BRIDGES = {
    (0x10C4, 0xEA60): 'Silicon Labs CP210x',
    (0x1A86, 0x7523): 'WCH CH340',
    (0x1A86, 0x55D3): 'WCH CH343',
    (0x1A86, 0x55D4): 'WCH CH9102',
    (0x0403, 0x6001): 'FTDI FT232R',
    (0x0403, 0x6010): 'FTDI FT2232',
    (0x0403, 0x6015): 'FTDI FT231X',
    (0x303A, 0x1001): 'Espressif USB (S3, C3, C6)',
}
NATIVE_USB = (0x303A, 0x1001)
# An S3 running the controller firmware is a HID controller with no serial port (firmware/pad/main/usb_s3.c).
PAD_USB = (0x0F0D, 0x0092)

DRIVERS = {
    "Silicon Labs CP210x": "https://www.silabs.com/developer-tools/usb-to-uart-bridge-vcp-drivers",
    "WCH CH340": "https://www.wch-ic.com/downloads/CH341SER_EXE.html",
}
DRIVER_STEPS = {   # Windows, docs/gui.md USB drivers
    "Silicon Labs CP210x": tr('board.download_the_cp210x_universal_windows_driver_zip_extrac_11f0ca', 'Download the CP210x Universal Windows Driver zip, extract it, right-click silabser.inf and choose Install, then unplug and replug the board.'),
    "WCH CH340": tr('board.download_ch341ser_exe_run_it_and_press_install_then_unp_bba26a', 'Download CH341SER.EXE, run it and press Install, then unplug and replug the board.'),
}

FIRMWARE = os.path.join(ROOT, "gui", "firmware", "pokeldn-radio.bin")   # written by the release build
FIRMWARE_S3 = os.path.join(ROOT, "gui", "firmware", "pokeldn-radio-s3.bin")
FIRMWARE_C3 = os.path.join(ROOT, "gui", "firmware", "pokeldn-radio-c3.bin")
FIRMWARE_C6 = os.path.join(ROOT, "gui", "firmware", "pokeldn-radio-c6.bin")
FIRMWARE_CYD = os.path.join(ROOT, "gui", "firmware", "pokeldn-radio-cyd.bin")




# The hatch timer and Bluetooth link live in RAM: reopening the port resets the board. Keep one
# connection for the whole hatch session and reuse it for start/status/stop.
_hatch_links: dict[str, esp32.Radio] = {}
_hatch_lock = threading.RLock()


def _hatch_radio(port: str) -> esp32.Radio:
    radio = _hatch_links.get(port)
    if radio is None:
        radio = esp32.Radio.open_serial(port, fast_baud=0, check_protocol=False)
        radio._monitor_link = False   # the hatch firmware only answers commands; silence is normal
        _hatch_links[port] = radio
    return radio


def close_hatch(port: str = "") -> None:
    with _hatch_lock:
        for key in ([port] if port else list(_hatch_links)):
            radio = _hatch_links.pop(key, None)
            if radio is not None:
                try:
                    radio.close()
                except Exception:
                    pass


@dataclass(frozen=True)
class Firmware:
    """One firmware a board can run; the Board page lists them in this order."""
    kind: str
    name: str
    summary: str
    icon: str
    chips: tuple[str, ...]
    role: str     # what the board is while it runs this, after "the board stops working as"


FIRMWARES = (
    Firmware("radio", tr('board.wireless_da1d2f', 'Wireless'), tr('board.the_board_is_the_radio_for_trades_mystery_gift_and_ever_9d0251', 'The board is the radio for trades, Mystery Gift and every tool on the Games page.'), "globe", ("ESP32", "ESP32-S3", "ESP32-C3", "ESP32-C6"), tr('board.the_radio_for_trades_a18fb5', 'the radio for trades')),
    Firmware("radio_cyd", tr('board.wireless_cyd', 'Wireless for CYD'), tr('board.wireless_cyd_summary', 'The Wireless firmware built for the CYD colour screen.'), "globe", ("ESP32",), tr('board.the_radio_for_trades_a18fb5', 'the radio for trades')),
)
FIRMWARE_BY_KIND = {f.kind: f for f in FIRMWARES}
CHIP_NAMES = {"esp32": "ESP32", "esp32s3": "ESP32-S3", "esp32c3": "ESP32-C3", "esp32c6": "ESP32-C6"}


def image_for(kind: str, chip: str) -> str:
    if kind == "radio_cyd":
        return FIRMWARE_CYD
    return bundled_firmware(chip)


APP_DESC_MAGIC = 0xABCD5432   # esp_app_desc_t: magic, secure version, two reserved words, version[32]


def image_info(path: str) -> tuple[str, str]:
    """The project name and version an ESP-IDF image carries in its app descriptor, ("", "") if none."""
    try:
        with open(path, "rb") as f:
            data = f.read(IMAGE_BYTES)
    except OSError:
        return "", ""
    at = data.find(struct.pack("<I", APP_DESC_MAGIC))
    if at < 0:
        return "", ""
    version, project = data[at + 16:at + 48], data[at + 48:at + 80]
    return (project.split(b"\0")[0].decode(errors="replace"), version.split(b"\0")[0].decode(errors="replace"))


def image_version(path: str) -> str:
    return image_info(path)[1]


PROJECTS = {"pokeldn_radio": "radio"}   # firmware/esp32/CMakeLists.txt project()


def version_key(version: str) -> tuple[int, ...]:
    return tuple(int(n) if n.isdigit() else 0 for n in re.split(r"[.\-]", version)) if version else ()


def update_for(installed: str, kind: str, chip: str) -> str:
    """The included version when it is newer than the installed one, else ""."""
    if kind not in FIRMWARE_BY_KIND or chip not in FIRMWARE_BY_KIND[kind].chips:
        return ""
    included = image_version(image_for(kind, chip))
    return included if installed and version_key(included) > version_key(installed) else ""


IMAGE_BYTES = 4 * 1024 * 1024   # a merged image fills at most the 4 MB flash


def bundled_firmware(chip: str) -> str:
    """Select by the chip esptool detected; native USB IDs are shared by S3, C3 and C6."""
    return {"ESP32": FIRMWARE, "ESP32-S3": FIRMWARE_S3, "ESP32-C3": FIRMWARE_C3, "ESP32-C6": FIRMWARE_C6}[chip]


@dataclass(frozen=True)
class Port:
    device: str
    bridge: str
    serial_number: str
    native: bool = False   # the chip's own USB, not a USB-to-serial bridge


def wrong_port(port: Port, chip: str) -> bool:
    """S3, C3 and C6 firmware talks over native USB only; flashing through a UART bridge still works."""
    return chip in ("ESP32-S3", "ESP32-C3", "ESP32-C6") and not port.native


@dataclass(frozen=True)
class Identity:
    sta_mac: str
    ap_mac: str
    chip_revision: int
    firmware: str
    protocol: int
    firmware_version: str = ""

    @property
    def current(self) -> bool:
        return self.protocol == esp32.PROTOCOL_VERSION

    @property
    def chip(self) -> str:
        """From the HELLO text, `pokeldn-radio esp32c3 version=1.0.0 idf=v6.1`."""
        words = self.firmware.split()
        return CHIP_NAMES.get(words[1], "") if len(words) > 1 else ""

    @property
    def ble(self) -> bool:
        """The Bluetooth build says `link=ble` in its HELLO text (firmware radio.c send_info)."""
        return "link=ble" in self.firmware.split()

    @property
    def stock(self) -> bool:
        """A build for one board's own screen says `display=NAME`: the app's images are not for it."""
        return not any(word.startswith("display=") for word in self.firmware.split())

    @property
    def mode(self) -> str:
        return next((part.removeprefix("mode=") for part in self.firmware.split()
                     if part.startswith("mode=")), "radio")

    @property
    def hatch(self) -> bool:
        """The firmware says `features=hatch`: it can switch into the hatch controller mode."""
        return "features=hatch" in self.firmware.split()


def ports() -> list[Port]:
    found = []
    for info in list_ports.comports():
        if info.vid is None:
            continue
        # macOS lists each USB serial device twice; /dev/cu.* is the one to open.
        if info.device.startswith("/dev/tty.") and os.path.exists(info.device.replace("/tty.", "/cu.")):
            continue
        bridge = BRIDGES.get((info.vid, info.pid), f"USB serial {info.vid:04x}:{info.pid:04x}")
        found.append(Port(info.device, bridge, info.serial_number or "", (info.vid, info.pid) == NATIVE_USB))
    return sorted(found, key=lambda p: p.device)


def bridges_without_port(sysfs: str = "/sys/bus/usb/devices") -> list[str]:
    """Linux: the known bridges on USB that no driver gave a tty. Ubuntu 22.04's brltty claims every
    CH340 and its node never appears (docs/gui.md, Linux serial ports)."""
    import glob
    found = []
    for device in sorted(glob.glob(os.path.join(sysfs, "*"))):
        try:
            with open(os.path.join(device, "idVendor")) as v, open(os.path.join(device, "idProduct")) as p:
                ids = (int(v.read(), 16), int(p.read(), 16))
        except (OSError, ValueError):
            continue
        if ids in BRIDGES and not glob.glob(os.path.join(device, "*:*", "tty*")):
            found.append(BRIDGES[ids])
    return found


# Present devices with a Device Manager problem; a bridge with no driver has code 28 and no COM port.
PROBLEM_DEVICES = ("Get-CimInstance Win32_PnPEntity -Filter 'ConfigManagerErrorCode <> 0' | ForEach-Object { $_.PNPDeviceID }")
USB_ID = re.compile(r"VID_([0-9A-F]{4})&PID_([0-9A-F]{4})", re.I)


def bridges_without_driver(run=subprocess.run) -> list[str]:
    """Windows: the known bridges plugged in with no working driver, so with no COM port."""
    try:
        out = run(["powershell", "-NoProfile", "-NonInteractive", "-Command", PROBLEM_DEVICES],
                  capture_output=True, text=True, timeout=20,
                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    found = []
    for vid, pid in USB_ID.findall(out or ""):
        name = BRIDGES.get((int(vid, 16), int(pid, 16)))
        if name and name not in found:
            found.append(name)
    return found


def controllers(platform: str = "", run=subprocess.run,
                sysfs: str = "/sys/bus/usb/devices") -> int:
    """How many S3 controller boards are on this computer's USB. They have no serial port, so ports()
    never lists them. A retail HORI Pokken controller carries the same ids."""
    platform = platform or sys.platform
    try:
        if platform == "darwin":
            out = run(["ioreg", "-p", 'IOUSB', "-l", "-w0"], capture_output=True, text=True, timeout=10).stdout
            return sum(1 for block in (out or "").split("+-o ")
                       if re.search(rf'"idVendor" = {PAD_USB[0]}\b', block)
                       and re.search(rf'"idProduct" = {PAD_USB[1]}\b', block))
        if platform == "win32":
            out = run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                       'Get-CimInstance Win32_PnPEntity -Filter "PNPDeviceID LIKE \'USB%\'" | ForEach-Object { $_.PNPDeviceID }'],
                      capture_output=True, text=True, timeout=20,
                      creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
            return sum(1 for line in (out or "").splitlines()
                       if (m := USB_ID.search(line)) and "&MI_" not in line.upper()
                       and (int(m[1], 16), int(m[2], 16)) == PAD_USB)
    except (OSError, subprocess.SubprocessError):
        return 0
    import glob
    found = 0
    for device in glob.glob(os.path.join(sysfs, "*")):
        try:
            with open(os.path.join(device, "idVendor")) as v, open(os.path.join(device, "idProduct")) as p:
                found += (int(v.read(), 16), int(p.read(), 16)) == PAD_USB
        except (OSError, ValueError):
            continue
    return found


@dataclass(frozen=True)
class PadIdentity:
    """A classic ESP32 answering with the controller firmware on its serial port."""
    version: str


def identify_pad(port: str, seconds: float = 3.0) -> PadIdentity:
    """The controller firmware's status frame [pokeldn.pad.serial_link]. Opening the port for the radio
    check may have reset the board, so this asks until it has booted."""
    from pokeldn.pad.serial_link import SerialPad, SerialError
    pad = SerialPad(port)
    try:
        end = time.monotonic() + seconds
        while True:
            try:
                return PadIdentity(asyncio.run(pad.status()).version)
            except SerialError:
                if time.monotonic() > end:
                    raise
    finally:
        pad.serial.close()


def identify(port: str, blink: bool = True) -> Identity:
    """HELLO, then blink GPIO2 on classic boards to identify them (docs/hardware_esp32.md).
    Raises esp32.RadioError when no pokeldn firmware answers. Opening the port can reset it."""
    with _hatch_lock:
        cached = _hatch_links.get(port)
        if cached is not None:
            try:
                info = esp32.Info.parse(cached.request(esp32.CMD_HELLO, b"", esp32.MSG_INFO, timeout=1.0))
                return Identity(bytes(info.sta_mac).hex(":"), bytes(info.ap_mac).hex(":"),
                                info.chip_revision, info.text, info.version, info.firmware_version)
            except Exception:
                close_hatch(port)
    # Another protocol version is reported, not refused.
    radio = esp32.Radio.open_serial(port, fast_baud=0, check_protocol=False)
    info = radio.info
    try:
        if blink and info.version == esp32.PROTOCOL_VERSION:
            time.sleep(1.0)   # the boot pulse
            radio.led("blink", 255, 300, 5000)
        return Identity(bytes(info.sta_mac).hex(":"), bytes(info.ap_mac).hex(":"), info.chip_revision,
                        info.text, info.version, info.firmware_version)
    finally:
        radio.close()


def set_mode(port: str, mode: str) -> None:
    """Switch the board between radio and hatch. The board acknowledges, then restarts."""
    close_hatch(port)
    radio = esp32.Radio.open_serial(port, fast_baud=0, check_protocol=False)
    try:
        radio.request(esp32.CMD_MODE, esp32.mode_payload(mode), esp32.MSG_RESULT, timeout=2)
    finally:
        try:
            radio.close()
        except Exception:
            pass


def hatch(port: str, action: str, minutes: int = 0):
    """Start/stop the hatch timer, or ask for its status."""
    try:
        with _hatch_lock:
            radio = _hatch_radio(port)
            reply = esp32.MSG_HATCH if action == "status" else esp32.MSG_RESULT
            data = radio.request(esp32.CMD_HATCH, esp32.hatch_payload(action, minutes), reply, timeout=2)
            return esp32.HatchStatus.parse(data) if action == "status" else None
    except Exception:
        close_hatch(port)
        raise


def detect_chip(port: str) -> str:
    """The chip's name from its ROM bootloader, then a reset back into the firmware. Works with no
    firmware and through an S3's UART socket, where the radio firmware never answers."""
    import esptool

    close_hatch(port)
    with esptool.detect_chip(port, connect_attempts=2) as chip:
        name = chip.CHIP_NAME
        chip.hard_reset()
    return name


def flash(port: str, firmware: str = "", kind: str = "radio") -> None:
    """Detect, validate and flash on one connection (docs/hardware_esp32.md, Building and flashing)."""
    import esptool
    from esptool.bin_image import LoadFirmwareImage

    close_hatch(port)
    if kind not in FIRMWARE_BY_KIND:
        raise ValueError(f"Unknown firmware kind: {kind}")
    with esptool.detect_chip(port) as chip:
        if chip.CHIP_NAME not in ("ESP32", "ESP32-S3", "ESP32-C3", "ESP32-C6"):
            raise esptool.FatalError(tr('board.is_not_supported_use_an_esp32_esp32_s3_esp32_c3_or_esp3_9f0b35', '{value0} is not supported. Use an ESP32, ESP32-S3, ESP32-C3 or ESP32-C6.', value0=chip.CHIP_NAME))
        path = firmware or image_for(kind, chip.CHIP_NAME)
        if not os.path.isfile(path):
            raise esptool.FatalError(tr('board.missing_firmware_for_c62c63', 'Missing firmware for {value0}: {value1}', value0=chip.CHIP_NAME, value1=path))
        # esptool skips its image check on a merged ESP32 image's 0x1000 padding.
        # Validate the bootloader at the detected chip's offset before any erase or write.
        # docs/hardware_esp32.md, Building and flashing.
        with open(path, "rb") as source:
            source.seek(chip.BOOTLOADER_FLASH_OFFSET)
            data = source.read()
        if len(data) < 24 or data[0] != 0xE9 or int.from_bytes(data[12:14], "little") != chip.IMAGE_CHIP_ID:
            raise esptool.FatalError(tr('board.merged_firmware_does_not_match_941ee6', 'Merged firmware does not match {value0}: {value1}', value0=chip.CHIP_NAME, value1=path))
        try:
            image = LoadFirmwareImage(chip.CHIP_NAME, data)
        except (struct.error, RuntimeError, TypeError) as error:
            raise esptool.FatalError(tr('board.invalid_merged_firmware_4c494b', 'Invalid merged firmware: {value0}', value0=path)) from error
        image.verify()
        if image.checksum != image.calculate_checksum() or (
                image.append_digest and image.stored_digest != image.calc_digest):
            raise esptool.FatalError(tr('board.firmware_checksum_does_not_match_2d4963', 'Firmware checksum does not match: {value0}', value0=path))
        print(f"[app] Firmware for {chip.CHIP_NAME}: {path}", flush=True)
        esptool.main(["--baud", "460800", "--after", "hard-reset", "write-flash",
                      "0x0", os.path.abspath(path)], esp=chip)


def main() -> int:
    import argparse
    import esptool

    parser = argparse.ArgumentParser(description=tr('board.flash_pokeldn_firmware_for_the_connected_chip_6c0357', 'Flash pokeforge firmware for the connected chip.'))
    parser.add_argument("--port", required=True)
    parser.add_argument("--firmware", default="", help=tr('board.custom_merged_image_default_bundled_firmware_8495cf', 'custom merged image; default: bundled firmware'))
    parser.add_argument("--kind", choices=("radio", "radio_cyd"), default="radio",
                        help=tr('board.radio_wireless_trades_pad_the_s3_as_a_switch_controller_04c7e1', 'radio: wireless trades; radio_cyd: the CYD colour-screen build'))
    args = parser.parse_args()
    try:
        flash(args.port, args.firmware, args.kind)
    except (esptool.FatalError, OSError, ValueError) as error:
        print(f"[app] {error}", flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
