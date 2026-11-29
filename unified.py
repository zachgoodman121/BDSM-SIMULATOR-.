"""Windows emulator bridge. Run with Python 3.11+."""
from __future__ import annotations

import argparse
import ctypes as C
import hashlib
import json
import os
import re
import struct
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, build_opener

FIRMWARE = {"JP": "scph5500.bin", "NA": "scph5501.bin", "EU": "scph5502.bin"}
TARGET = {"psx": "pcsx_rearmed", "gc": "dolphin"}
ENGINE = {"psx": "psx-gameshark", "gc": "gecko"}
HEX = {"psx": r"[0-9A-Fa-f]{8} [0-9A-Fa-f]{4}", "gc": r"[0-9A-Fa-f]{8} [0-9A-Fa-f]{8}"}


@dataclass(frozen=True)
class Game:
    system: str
    path: Path
    digest: str
    region: str | None = None
    serial: str | None = None
    revision: int | None = None


@dataclass(frozen=True)
class Hardware:
    cpu: tuple[str, ...]
    cores: int
    ram_gib: float
    gpus: tuple[dict, ...]
    d3d11: bool
    vulkan: bool
    discrete_vulkan: bool


@dataclass(frozen=True)
class Settings:
    renderer: str | None
    scale: int
    vsync: bool = True


@dataclass(frozen=True)
class Controller:
    family: str
    name: str
    guid: str


# SDL uses Xbox-style logical labels for these physical Sony controls.
SONY = {
    "cross": "a", "circle": "b", "square": "x", "triangle": "y",
    "l1": "leftshoulder", "r1": "rightshoulder",
    "l2": "lefttrigger", "r2": "righttrigger",
    "l3": "leftstick", "r3": "rightstick", "dpad": "dp*",
    "left_stick": "leftx,lefty", "right_stick": "rightx,righty",
    "share_create": "back", "options": "start", "ps": "guide",
}


def sha(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def json_file(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def inspect_game(system: str, path: Path, regions: dict) -> Game:
    path = path.resolve(strict=True)
    if system == "gc" and path.suffix.lower() in {".iso", ".gcm"}:
        with path.open("rb") as image:
            header = image.read(32)
        if header[28:32] != bytes.fromhex("C2339F3D") or not re.fullmatch(rb"[A-Z0-9]{6}", header[:6]):
            raise ValueError("Expected a raw GameCube disc image")
        return Game(system, path, sha(path), serial=header[:6].decode("ascii"), revision=header[7])
    if system != "psx" or path.suffix.lower() != ".cue":
        raise ValueError("Supported inputs are PS1 .cue and raw GameCube .iso/.gcm")
    cue = path.read_bytes()
    tracks = []
    for line in cue.decode("utf-8-sig").splitlines():
        if not re.match(r"^\s*FILE\b", line, re.I):
            continue
        match = re.fullmatch(r'\s*FILE\s+(?:"([^"]+)"|(\S+))\s+BINARY\s*', line, re.I)
        if not match:
            raise ValueError(f"Unsupported CUE file declaration: {line}")
        track = (path.parent / (match[1] or match[2])).resolve(strict=True)
        if not track.is_relative_to(path.parent) or not track.is_file():
            raise ValueError("CUE tracks must stay under the disc directory")
        tracks.append(sha(track))
    if not tracks:
        raise ValueError("CUE must reference at least one binary track")
    identity = hashlib.sha256(b"PSX-CUE-v1\0" + hashlib.sha256(cue).digest())
    for digest in tracks:
        identity.update(bytes.fromhex(digest))
    digest = identity.hexdigest()
    return Game(system, path, digest, region=regions.get(digest))


def atomic_write(path: Path, data: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
    try:
        temp.write_bytes(data)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


@contextmanager
def launch_lock(state: Path):
    state.mkdir(parents=True, exist_ok=True)
    with (state / "launch.lock").open("a+b") as stream:
        if sys.platform == "win32":
            import msvcrt
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def verified_bytes(entry: dict, limit: int) -> bytes:
    url = urlsplit(entry["url"])
    if url.scheme != "https" or not url.hostname or url.username is not None:
        raise ValueError("Use a direct HTTPS source without credentials in its URL")
    checksum = entry["sha256"].lower()
    if not re.fullmatch(r"[0-9a-f]{64}", checksum):
        raise ValueError("A pinned SHA-256 is required")
    with build_opener(NoRedirect()).open(entry["url"], timeout=20) as response:
        data = response.read(limit + 1)
    if len(data) > limit or hashlib.sha256(data).hexdigest() != checksum:
        raise ValueError("Download failed size or SHA-256 verification")
    return data


def bios_review_token(entry: dict) -> str:
    canonical = json.dumps(entry, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(canonical).hexdigest()


def bios_install(state: Path, manifest: dict, region: str, accepted: bool, local: Path | None,
                 review_token: str | None = None):
    entry = manifest.get(region)
    if not entry:
        raise ValueError(f"No firmware metadata configured for {region}")
    if not accepted or not entry.get("rights"):
        raise ValueError("Review the configured rights statement and confirm your entitlement first")
    if review_token and review_token != bios_review_token(entry):
        raise ValueError("Firmware metadata changed. Review the current source before continuing")
    if local is not None and local.stat().st_size != 524288:
        raise ValueError("Expected a 512 KiB firmware image")
    data = local.read_bytes() if local is not None else verified_bytes(entry, 524288)
    if len(data) != 524288 or hashlib.sha256(data).hexdigest() != entry["sha256"].lower():
        raise ValueError("Firmware image does not match the selected regional manifest")
    path = state / "bios" / region / FIRMWARE[region]
    atomic_write(path, data)
    return path


def cheat_payload(raw: dict, game: Game):
    if raw.get("version") != 1 or raw.get("game_sha256") != game.digest or raw.get("system") != game.system:
        raise ValueError("Cheats must match this exact game digest and system")
    ids = set()
    for cheat in raw["cheats"]:
        cid, label, lines = cheat["id"], cheat["label"], cheat["lines"]
        if not re.fullmatch(r"[a-z0-9_-]{1,40}", cid) or cid in ids:
            raise ValueError("Invalid or duplicate cheat ID")
        if not re.fullmatch(r"[A-Za-z0-9 ()_.+/-]{1,100}", label):
            raise ValueError("Invalid cheat label")
        if cheat["engine"] != ENGINE[game.system] or not lines or not all(
            re.fullmatch(HEX[game.system], line) for line in lines
        ):
            raise ValueError(f"Unsupported code engine or syntax for {cid}")
        ids.add(cid)
    return raw["cheats"]


def native_cheats(game: Game, cheats: list, selected: set[str]) -> str:
    if selected - {cheat["id"] for cheat in cheats}:
        raise ValueError("Selected cheat ID is absent from the exact-build payload")
    if game.system == "psx":
        output = [f'cheats = "{len(cheats)}"']
        for index, cheat in enumerate(cheats):
            prefix = f"cheat{index}"
            output.extend([
                f'{prefix}_desc = "{cheat["label"]}"',
                f'{prefix}_handler = "0"',
                f'{prefix}_code = "{"+".join(cheat["lines"])}"',
                f'{prefix}_enable = "{str(cheat["id"] in selected).lower()}"',
            ])
    else:
        output = ["[Gecko]"]
        enabled = ["[Gecko_Enabled]"]
        for cheat in cheats:
            label = f'UL {cheat["id"]} - {cheat["label"]}'
            output.extend([f"${label}", *cheat["lines"]])
            if cheat["id"] in selected:
                enabled.append(f"${label}")
        output.extend(enabled)
    return "\n".join(output) + "\n"


def hardware_d3d11() -> bool:
    try:
        create = C.WinDLL("d3d11.dll").D3D11CreateDevice
    except (AttributeError, OSError):
        return False
    uint, ptr = C.c_uint, C.c_void_p
    create.argtypes = [ptr, uint, ptr, uint, ptr, uint, uint, C.POINTER(ptr), C.POINTER(uint), ptr]
    create.restype = C.c_long
    device, level = ptr(), uint()
    # Driver type HARDWARE. No WARP/software fallback.
    if create(None, 1, None, 0, None, 0, 7, C.byref(device), C.byref(level), None) < 0:
        return False
    table = C.cast(device, C.POINTER(C.POINTER(ptr))).contents
    C.WINFUNCTYPE(C.c_ulong, ptr)(table[2])(device)
    return level.value >= 0xB000


def probe_hardware(vulkaninfo: str | None) -> Hardware:
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
         "$ErrorActionPreference='Stop'; [Console]::OutputEncoding=[Text.Encoding]::UTF8; "
         "$cpu=Get-CimInstance Win32_Processor; $gpu=Get-CimInstance Win32_VideoController; "
         "@{cpu=@($cpu.Name); cores=($cpu | Measure-Object NumberOfCores -Sum).Sum; "
         "ram=(Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory; "
         "gpu=@($gpu | Select-Object Name,DriverVersion,PNPDeviceID)} | ConvertTo-Json -Depth 4 -Compress"],
        capture_output=True, encoding="utf-8", timeout=20, check=True,
    )
    host = json.loads(result.stdout)
    gpu_types = set()
    if vulkaninfo:
        try:
            summary = subprocess.run(
                [str(Path(vulkaninfo).resolve(strict=True)), "--summary"],
                capture_output=True, text=True, timeout=12, check=True,
            )
            gpu_types = set(re.findall(
                r"deviceType\s*=\s*PHYSICAL_DEVICE_TYPE_(DISCRETE_GPU|INTEGRATED_GPU)", summary.stdout
            ))
        except (OSError, subprocess.SubprocessError):
            pass
    return Hardware(tuple(host["cpu"]), int(host["cores"]), host["ram"] / 2**30,
                    tuple(host["gpu"]), hardware_d3d11(), bool(gpu_types), "DISCRETE_GPU" in gpu_types)


def recommend(system: str, hw: Hardware) -> Settings:
    if system == "psx":
        return Settings("d3d11" if hw.d3d11 else "vulkan" if hw.vulkan else None, 1)
    renderer = "Vulkan" if hw.vulkan else "D3D" if hw.d3d11 else None
    scale = 2 if hw.discrete_vulkan and hw.cores >= 6 and hw.ram_gib >= 16 else 1
    return Settings(renderer, scale)


def sony_controllers() -> list[Controller]:
    import pygame
    from pygame._sdl2 import controller

    pygame.joystick.init()
    controller.init()
    found = []
    for index in range(pygame.joystick.get_count()):
        if not controller.is_controller(index):
            continue
        pad = pygame.joystick.Joystick(index)
        guid, name = pad.get_guid(), pad.get_name()
        vendor = guid.lower()[8:12]
        if vendor != "4c05":
            continue
        product = guid.lower()[16:20]
        families = {"c405": "DS4", "cc09": "DS4", "a00b": "DS4",
                    "e60c": "DualSense", "f20d": "DualSense Edge"}
        family = families.get(product)
        if family:
            found.append(Controller(family, name, guid))
    return found


def xinput_slots() -> list[int]:
    try:
        get_state = C.WinDLL("xinput1_4.dll").XInputGetState
    except (AttributeError, OSError):
        return []
    get_state.argtypes = [C.c_uint32, C.c_void_p]
    get_state.restype = C.c_uint32
    # DWORD packet number followed by a 12-byte XINPUT_GAMEPAD.
    state = (C.c_uint32 * 4)()
    return [slot for slot in range(4) if get_state(slot, C.byref(state)) == 0]


def retro_config(values: dict[str, str]) -> bytes:
    if any(any(char in value for char in '"\r\n') for value in values.values()):
        raise ValueError("Unsupported character in RetroArch configuration value")
    return "".join(f'{key} = "{value}"\n' for key, value in values.items()).encode("utf-8")


def checked_file(value: str) -> Path:
    path = Path(value).resolve(strict=True)
    if not path.is_file():
        raise ValueError(f"Expected a file at {path}")
    return path


class RetroArch:
    def launch(self, spec, state, game, cheats, selected, settings, slot):
        exe = checked_file(spec["exe"])
        core = checked_file(spec["core"])
        base = checked_file(spec["config"])
        if game.region not in FIRMWARE:
            raise ValueError("Assign EU, NA or JP to this PS1 disc digest")
        firmware = state / "bios" / game.region / FIRMWARE[game.region]
        if not firmware.is_file():
            raise ValueError("Assign a PS1 region by digest and install its verified BIOS first")
        with tempfile.TemporaryDirectory(dir=state) as scratch:
            scratch = Path(scratch)
            cheat_root = scratch / "cheats"
            cheat_file = cheat_root / "PCSX-ReARMed" / (game.path.stem + ".cht")
            atomic_write(cheat_file, native_cheats(game, cheats, selected).encode())
            saves = state / "retroarch" / game.digest / "saves"
            states = state / "retroarch" / game.digest / "states"
            for directory in (saves, states):
                directory.mkdir(parents=True, exist_ok=True)
            options = {
                "cheat_database_path": cheat_root.as_posix(),
                "cheat_user_path": cheat_root.as_posix(),
                "apply_cheats_after_load": "true",
                "system_directory": firmware.parent.as_posix(),
                "savefile_directory": saves.as_posix(),
                "savestate_directory": states.as_posix(),
                "config_save_on_exit": "false",
                "auto_overrides_enable": "false",
                "game_specific_options": "false",
            }
            if settings:
                options["video_vsync"] = str(settings.vsync).lower()
                if settings.renderer:
                    options["video_driver"] = settings.renderer
            if slot is not None:
                options.update(input_joypad_driver="xinput", input_autodetect_enable="true",
                               input_player1_joypad_index=str(slot))
            overlay = scratch / "session.cfg"
            atomic_write(overlay, retro_config(options))
            argv = [str(exe), "--config", str(base), "--appendconfig", str(overlay), "-L", str(core), str(game.path)]
            return subprocess.run(argv, cwd=exe.parent, check=False).returncode


def dolphin_pad(slot: int) -> str:
    bindings = {
        "Buttons/A": "Button A", "Buttons/B": "Button B",
        "Buttons/X": "Button X", "Buttons/Y": "Button Y",
        "Buttons/Z": "Shoulder R", "Buttons/Start": "Start",
        "D-Pad/Up": "Pad N", "D-Pad/Down": "Pad S",
        "D-Pad/Left": "Pad W", "D-Pad/Right": "Pad E",
        "Main Stick/Up": "Left Y+", "Main Stick/Down": "Left Y-",
        "Main Stick/Left": "Left X-", "Main Stick/Right": "Left X+",
        "C-Stick/Up": "Right Y+", "C-Stick/Down": "Right Y-",
        "C-Stick/Left": "Right X-", "C-Stick/Right": "Right X+",
        "Triggers/L-Analog": "Trigger L", "Triggers/R-Analog": "Trigger R",
        "Triggers/L": "Shoulder L", "Triggers/R": "Trigger R",
    }
    rows = [f"[GCPad1]\nDevice = XInput/{slot}/Gamepad"]
    rows.extend(f"{key} = `{value}`" for key, value in bindings.items())
    return "\n".join(rows) + "\n"


class Dolphin:
    def launch(self, spec, state, game, cheats, selected, settings, slot):
        exe = checked_file(spec["exe"])
        user = state / "dolphin"
        user.mkdir(parents=True, exist_ok=True)
        if slot is not None:
            pad_path = user / "Config" / "GCPadNew.ini"
            if not pad_path.exists():
                atomic_write(pad_path, dolphin_pad(slot).encode())
            config = pad_path.read_text(encoding="utf-8-sig")
            port1 = re.search(r"(?m)^\[GCPad1\][ \t]*$([^[]*)", config)
            expected = rf"(?m)^Device\s*=\s*XInput/{slot}/Gamepad\s*$"
            if not port1 or not re.search(expected, port1[1]):
                raise ValueError(f"Configure Dolphin Standard Controller port 1 for XInput/{slot}/Gamepad")
        argv = [str(exe), "--user", str(user), "--batch", "--exec", str(game.path)]
        if slot is not None:
            argv += ["-C", "Dolphin.Core.SIDevice0=6"]
        if settings:
            if settings.renderer:
                argv += ["--video_backend", settings.renderer]
            argv += ["-C", f"Graphics.Settings.InternalResolution={settings.scale}",
                     "-C", f"Graphics.Hardware.VSync={settings.vsync}"]
        argv += ["-C", f"Dolphin.Core.EnableCheats={bool(selected)}"]
        ini = user / "GameSettings" / f"{game.serial}r{game.revision}.ini"
        if not selected:
            return subprocess.run(argv, cwd=exe.parent, check=False).returncode
        if ini.exists():
            raise ValueError(f"Existing revision INI must be reviewed before staging Gecko codes: {ini}")
        generated = native_cheats(game, cheats, selected).encode()
        atomic_write(ini, generated)
        try:
            return subprocess.run(argv, cwd=exe.parent, check=False).returncode
        finally:
            if ini.is_file() and ini.read_bytes() == generated:
                ini.unlink(missing_ok=True)


ADAPTERS = {"psx": RetroArch(), "gc": Dolphin()}


def scan(config, system):
    suffixes = {"psx": {".cue"}, "gc": {".iso", ".gcm"}}
    for root in config.get("roots", {}).get(system, []):
        for path in sorted(Path(root).rglob("*")):
            if path.is_file() and path.suffix.lower() in suffixes[system]:
                yield path.resolve()


def cli() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gui-errors", action="store_true")
    entrypoint = Path(sys.executable) if getattr(sys, "frozen", False) else Path(__file__)
    parser.add_argument("--config", type=Path, default=entrypoint.with_name("config.json"))
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("hardware")
    commands.add_parser("controllers")
    for action in ("identify", "launch", "cheats"):
        command = commands.add_parser(action)
        command.add_argument("system", choices=TARGET)
        command.add_argument("path", type=Path)
        if action == "cheats":
            command.add_argument("--fetch", action="store_true")
        if action == "launch":
            command.add_argument("--apply-settings", action="store_true")
            command.add_argument("--xinput", action="store_true")
            command.add_argument("--cheat", action="append", default=None)
    scanner = commands.add_parser("scan")
    scanner.add_argument("system", choices=TARGET)
    bios = commands.add_parser("bios")
    bios.add_argument("region", choices=FIRMWARE)
    bios.add_argument("--install", action="store_true")
    bios.add_argument("--accept-rights", action="store_true")
    bios.add_argument("--local", type=Path)
    bios.add_argument("--review-token")
    args = parser.parse_args()
    cfg_file = args.config.resolve()
    config = json_file(cfg_file)
    state = Path(config["state"]).resolve()
    if args.action == "controllers":
        report = {"sony_sdl": [asdict(pad) for pad in sony_controllers()],
                  "xinput_slots": xinput_slots(), "mapping": SONY}
    elif args.action == "hardware":
        hw = probe_hardware(config.get("vulkaninfo"))
        report = {"hardware": asdict(hw), "settings": {key: asdict(recommend(key, hw)) for key in TARGET}}
    elif args.action == "scan":
        report = [str(path) for path in scan(config, args.system)]
    elif args.action == "bios":
        manifest = json_file(cfg_file.with_name("bios-sources.json"))
        entry = manifest.get(args.region)
        target = state / "bios" / args.region / FIRMWARE[args.region]
        if args.install:
            bios_install(state, manifest, args.region, args.accept_rights, args.local, args.review_token)
        report = {"source": entry, "review_token": bios_review_token(entry) if entry else None,
                  "installed": str(target),
                  "verified": bool(entry and target.is_file() and sha(target) == entry["sha256"].lower())}
    else:
        game = inspect_game(args.system, args.path, config.get("regions", {}))
        cached = state / "cheats" / (game.digest + ".json")
        if args.action == "identify":
            report = asdict(game)
        elif args.action == "cheats":
            entry = json_file(cfg_file.with_name("cheat-sources.json")).get(game.digest)
            if args.fetch:
                if not entry:
                    raise ValueError("No cheat source indexed for this game revision")
                data = verified_bytes(entry, 1024 * 1024)
                cheat_payload(json.loads(data), game)
                atomic_write(cached, data)
            report = {"indexed": bool(entry), "cheats": cheat_payload(json_file(cached), game) if cached.is_file() else []}
        else:
            selected = set(args.cheat if args.cheat is not None else config.get("enabled_cheats", {}).get(game.digest, []))
            cheats = cheat_payload(json_file(cached), game) if cached.is_file() else []
            if selected - {cheat["id"] for cheat in cheats}:
                raise ValueError("A selected cheat ID is absent from the exact-build cache")
            slots = xinput_slots() if args.xinput or config.get("xinput") else []
            if (args.xinput or config.get("xinput")) and len(slots) != 1:
                raise ValueError("The managed controller route requires exactly one active XInput slot")
            use_settings = args.apply_settings or config.get("apply_settings", False)
            settings = recommend(game.system, probe_hardware(config.get("vulkaninfo"))) if use_settings else None
            with launch_lock(state):
                if game.system == "psx" and game.region in FIRMWARE:
                    manifest = json_file(cfg_file.with_name("bios-sources.json"))
                    entry = manifest.get(game.region)
                    bios_path = state / "bios" / game.region / FIRMWARE[game.region]
                    if not entry or not bios_path.is_file() or sha(bios_path) != entry["sha256"].lower():
                        raise ValueError("Regional PS1 firmware is missing or failed verification")
                return ADAPTERS[game.system].launch(config["emulators"][TARGET[game.system]], state,
                                                    game, cheats, selected, settings, slots[0] if slots else None)
    print(json.dumps(report, indent=2, default=str))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(cli())
    except (OSError, ValueError, KeyError, TypeError, ImportError, subprocess.SubprocessError) as exc:
        message = f"Unified launcher: {exc}"
        if "--gui-errors" in sys.argv and sys.platform == "win32":
            C.windll.user32.MessageBoxW(None, message, "Unified Launcher", 0x10)
        elif sys.stderr:
            print(message, file=sys.stderr)
        sys.exit(2)
