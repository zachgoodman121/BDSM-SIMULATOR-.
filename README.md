# Unified Emulator Launcher

Playnite owns the game library, metadata, and controller-driven fullscreen interface. Its custom emulator profiles call a Python bridge that identifies a disc, resolves a route, verifies any required firmware, stages per-game cheats, applies optional settings and controller bindings, and waits for the emulator to exit. A small Tkinter setup window provides regional downloads and selected-game cheat discovery/download. Python 3.11+ keeps the bridge inspectable and uses Windows APIs through ctypes. pygame-ce provides optional SDL controller diagnostics. Emulator executables, emulator assets and firmware are installed separately.

## Supported routes

| System | Emulator | Image | BIOS | Codes |
|---|---|---|---|---|
| PlayStation | RetroArch with PCSX-ReARMed for Windows x64 | UTF-8 CUE with binary tracks | Required by this bridge. One verified regional BIOS in the core's system directory for each launch | PS1 GameShark codes serialized as RetroArch emulator-handler CHT |
| GameCube | Dolphin desktop build | Raw ISO or GCM with a recognized GC disc header | Default Dolphin high-level boot. IPL optional and outside this bridge | Gecko lines staged in a revision-specific GameINI |

Playnite can also import and launch other emulators with its built-in profiles. BIOS, cheats, recommendations, and managed input apply to the two routes above. Add an adapter for each additional emulator before advertising those features. PCSX-ReARMed uses a native-resolution software core here. Dolphin supports resolution scaling through the graphics configuration layer. A single disc and one managed controller are supported. Compressed disc images, playlists and Wii controllers require their own adapters.

## Install and connect to Playnite

1. Install Playnite, 64-bit Python with Tkinter, RetroArch with the PCSX-ReARMed core, and Dolphin. Run RetroArch once to generate a baseline configuration. Keep the emulator versions you validate together. Install SDL diagnostics with `py -m pip install pygame-ce` if you want controller identification in the setup window.
2. Copy `config.example.json` to `config.json`. Set absolute paths for the emulator files, game folders and the shared state folder. Use a fresh state folder or explicitly migrate saves. Set `xinput` to false if you want to use the emulator's existing keyboard or controller setup without managed XInput.
3. In Playnite's emulator settings add a custom emulator whose executable is your actual `pythonw.exe`. Create two custom profiles with the matching Playnite platforms and image extensions. Use these arguments, substituting the full path to the script.

   ```text
   "C:\Emulation\Unified\unified.py" --gui-errors launch psx "{ImagePath}"
   "C:\Emulation\Unified\unified.py" --gui-errors launch gc "{ImagePath}"
   ```

   Use `cue` for PlayStation and `iso,gcm` for GameCube. Import the matching directories through Playnite's emulation scanner and select the appropriate custom profile. Use the absolute `unified.py` path and keep `config.json` beside it, or pass `--config "C:\path\config.json"` before `launch`. Validate one entry from the desktop before switching to fullscreen. Playnite tracks the wrapper process for the lifetime of the emulator.
4. Open `setup_ui.py` using `pythonw.exe`. The companion window uses the same configured roots as Playnite. Regional BIOS, cheat downloads, settings preview and controller inventory are available here. Playnite Fullscreen provides controller navigation. The setup window uses desktop controls.

## Identity, ownership and module boundaries

| Module | Responsibility and records |
|---|---|
| Library scanner | Playnite handles browsing/import. `scan` lists candidates from configured roots and `identify` builds a Game record with system, canonical path, digest, and known region or disc ID/revision. PS1 digest is versioned over raw CUE bytes and the referenced track hashes in declaration order. GameCube digest is the raw image SHA-256. Set PS1 region by the reported digest. |
| Emulator launcher | Maps system to an EmulatorSpec in `config.json`, builds an argument array, stages overrides, waits for exit and returns the exit code. Only one managed launch per state directory. Keep one config per shared state and avoid running the same isolated Dolphin user folder outside the launcher concurrently. |
| BIOS manager | `bios-sources.json` holds regional BIOS entries with source URL, SHA-256 and a rights statement. The canonical regional filename is fixed by adapter code. Installs atomically and checks digest again before PS1 launch. |
| Cheat manager | `cheat-sources.json` indexes versioned payloads by exact game digest. The payload carries system and typed Cheat records. The local cache is separate from selected cheat IDs in `config.json`. Downloads occur only through an explicit selected-game action. |
| Hardware profiler | Hardware records contain CPU model names, physical cores, RAM, GPU names and driver versions, and probed graphics API availability. Settings records carry backend, resolution scale and VSync. |
| Controller manager | Reports recognized Sony SDL devices and visible XInput slots. The mapping covers logical controls and their Dolphin native expressions. RetroArch uses its shipped XInput autoconfiguration. Playnite uses the same system-wide XInput device. |

## Regional firmware

`py unified.py identify psx "D:\ROMs\PS1\Game.cue"` reports the digest. Set `"regions": {"DIGEST": "EU"}` in the main config. Repeat for the discs you import. JP maps to `scph5500.bin`, NA to `scph5501.bin`, and EU to `scph5502.bin`. The per-region directory exposes only that BIOS by default. Keep PCSX-ReARMed's BIOS option at Auto and don't put additional BIOS images into those directories.

The manifests start empty. For each firmware you are entitled to obtain, add the following fields using values from your trusted source. You can use an authorized distribution endpoint or your own private HTTPS storage for a lawful dump. A local dump can also be imported and takes the same checksum and entitlement checks. A checksum proves content identity. Distribution rights depend on license, authorization and applicable law. Ownership of a console alone does not imply permission to download a copy from a third-party repository.

```json
{
  "EU": {
    "url": "https://firmware.example.invalid/my-authorized-dump.bin",
    "sha256": "REPLACE_WITH_64_HEX_CHARACTERS",
    "rights": "Replace with the provenance and authorization for this specific source."
  }
}
```

Select the region and **Review and download BIOS**. Confirm the disclosure to install it in one action after review. Source edits are picked up at runtime. The UI ties confirmation to the reviewed manifest entry. For offline import omit the URL and run `py unified.py bios EU --install --accept-rights --local "D:\Dumps\scph5502.bin"` after checking the entry with `py unified.py bios EU`. The installer accepts direct HTTPS with a pinned SHA-256 and no redirects. Private pre-signed HTTPS links are supported. Do not place long-lived credentials in the manifest.

## Cheat discovery and activation

Use a trusted, licensed cheat source that provides the payload format below, or normalize a source you have permission to use into this format. Index each payload under the exact game digest in `cheat-sources.json` with `{"url": "...", "sha256": "..."}`. For a licensed offline payload place the JSON in `STATE/cheats/GAME_DIGEST.json`. Game title matching is deliberately avoided because codes can differ across disc revisions. A different CUE file representation also changes this version's identity.

```json
{
  "version": 1,
  "system": "gc",
  "game_sha256": "EXACT_GAME_DIGEST",
  "cheats": [
    {"id": "example", "label": "Example", "engine": "gecko", "lines": ["00000000 00000000"]}
  ]
}
```

The code above illustrates syntax only. For PS1 use `system: psx`, `engine: psx-gameshark`, and lines with eight hexadecimal address digits and four hexadecimal data digits. The common schema keeps native code semantics explicit. Adapters serialize supported codes without attempting to convert addresses between game versions, architectures or incompatible cheat engines. Syntax validation alone cannot guarantee gameplay behavior.

In the setup window list a system's games, select one or more, and choose **Find cheats for selection** or **Download cheats for selection**. Review the returned IDs. Set `"enabled_cheats": {"DIGEST": ["example"]}` in the main config for persistent selection. Use `--cheat ID` on a manual launch for a session override. With nothing enabled, downloaded definitions stay inactive. Verify actual cheat effects on a backed-up save. Dolphin's own GameINI layers can contribute built-in cheats when its cheat engine is enabled. Keep unused codes disabled in that isolated user profile. The bridge refuses to overwrite a revision INI. An abnormal launcher termination can leave the staged revision file behind. Review it before removing it or carrying its settings into your own profile.

## Hardware recommendations

| Route | Renderer | Resolution and pacing |
|---|---|---|
| RetroArch PS1 | Prefer hardware D3D11 feature level 11.0, then a reported hardware Vulkan device. If neither is known, retain the configured driver. | Keep native core rendering and enable VSync. |
| Dolphin GC | Prefer Vulkan when `vulkaninfo --summary` reports a physical integrated or discrete GPU, then hardware D3D11. If neither is known, retain the configured backend. | Start at 2× only with discrete Vulkan, six physical cores and at least 16 GiB RAM. Otherwise start at 1×. Enable VSync and keep emulator timing at nominal speed. |

CIM supplies routing context. D3D11 device creation is the positive API probe. Vulkan support stays unknown unless you provide the path to `vulkaninfo.exe`. The prototype does not measure OpenGL or frame times. On hybrid hardware the probes do not guarantee which GPU the emulator will pick. CPU model and driver identifiers are reported rather than treated as performance benchmarks. If a title cannot sustain full speed, try 1× and compare the two supported backends on that title; if neither API can initialize, configure a working emulator backend before launch. The settings preview is read-only. Set `apply_settings` to true to apply recommendations at launch, or use `--apply-settings` for one session. VSync is a starting point for fixed-refresh displays. Keep PAL timing and let each emulator handle game timing.

## DualShock 4 and DualSense

Connect by a USB data cable or pair over Windows Bluetooth using Share + PS on DS4 or Create + PS on DualSense. Use a trusted system-wide mapper with DS4 and DualSense support and set its output to a virtual Xbox 360 controller. One example is DS4Windows with its virtual gamepad driver. If Steam Input is already your working system-wide route for these processes, use one mapper and verify slot visibility. Keep one virtual XInput controller active and confirm Playnite's confirm/back, D-pad and stick actions before launching. Use HidHide if the physical and virtual pads both generate input. If physical SDL diagnostics are needed while hidden, allowlist the diagnostic Python executable as well as the mapper. SDL can expose the physical device differently over USB and Bluetooth. If a GUID is unfamiliar, diagnose via XInput slot visibility and test in Playnite.

| Surface | Mapping and limitations |
|---|---|
| Playnite Fullscreen | The virtual pad provides standard Xbox controls. Cross maps to A, Circle to B, Square to X and Triangle to Y. |
| RetroArch | Selects the lone XInput slot and uses the installed Xbox autoconfig. PCSX-ReARMed maps RetroPad to PS1. Use the core's controls menu for DualShock mode on games that support analog input and rumble. |
| Dolphin | Creates port 1's GameCube mapping if there is no existing controller config. Maps face buttons positionally to A/B/X/Y, Options to Start, R1 to Z, sticks to main/C-stick and D-pad directly. L2/R2 provide analog travel, L1 acts as the L click and R2 uses Dolphin's R threshold. Existing compatible port 1 configs are honored. Remap an existing profile if Windows assigns a different XInput slot. |

The virtual Xbox route provides standard buttons, sticks and triggers. Touchpad gestures, gyro, advanced haptics and adaptive triggers are outside that route. Dolphin rumble needs an explicit output binding in this prototype. The one-slot check cannot distinguish a physical Xbox pad from a virtual pad, so verify the correct device. The bridge does not install input drivers.

## Implementation and verification plan

1. Install the dependencies and get Playnite to launch a single title for each route. Confirm window focus, exit tracking and isolated save locations.
2. Configure authorized test BIOS entries for all three regions. Verify download, local import, rejection of incorrect hashes, missing firmware, and switching between disks from different regions.
3. Index a licensed exact-build cheat payload for each route. Confirm both selected-game downloads and emulator activation with a known test code. Repeat with a mismatched revision and with no selected cheat.
4. Check probe output on the intended Windows machine. Apply settings to one title at a time and check that the emulator reports the selected backend and scale. Try a PAL title, a 60 Hz title and a low-spec machine.
5. Verify one DS4 and one DualSense, each over USB and Bluetooth. Check Playnite, in-game mapping, analog input, duplicate events, disconnect/reconnect and emulator exit back to fullscreen. Record the exact emulator builds and mapping driver versions.
6. Add other existing emulators via explicit capability adapters. Reuse the Playnite library and schema, with per-system firmware and per-engine cheat serializers. Before expanding image formats use emulator-native metadata tools and add cached library identities with modification checks to avoid rehashing large discs at every launch.

The core currently hashes each disc at identity-dependent operations. It assumes one user, locally trusted manifests, 64-bit Windows 10/11, one managed player, and emulator binaries installed separately. The setup window configures downloads and previews. Editing the source manifests, PS1 region assignments, and persistent cheat IDs is file-based. The bridge writes disposable launch overrides or uses CLI flags. It does not migrate existing user saves.

## Upstream references

- [Playnite](https://playnite.link/) and [Dolphin's built-in Playnite profile](https://github.com/JosefNemec/Playnite/blob/master/source/Playnite/Emulation/Emulators/Dolphin/emulator.yaml)
- [PCSX-ReARMed core documentation](https://docs.libretro.com/library/pcsx_rearmed/) and [RetroArch's cheat loader](https://github.com/libretro/RetroArch/blob/master/cheat_manager.c)
- [Dolphin launch arguments](https://github.com/dolphin-emu/dolphin/blob/master/Source/Core/UICommon/CommandLineParse.cpp) and [GameINI naming](https://github.com/dolphin-emu/dolphin/blob/master/Source/Core/Core/ConfigLoaders/GameConfigLoader.cpp)
- [Dolphin XInput controls](https://github.com/dolphin-emu/dolphin/blob/master/Source/Core/InputCommon/ControllerInterface/XInput/XInput.cpp) and [SDL controller mappings](https://wiki.libsdl.org/SDL2/SDL_GameControllerAddMapping)

## Windows executables

Run `build-windows.ps1` in PowerShell on 64-bit Windows with Python 3.12 and Tkinter to build the two executables with PyInstaller. The executable distribution is the whole `dist` folder. Copy `config.example.json` to `config.json` next to `UnifiedLauncher.exe` and edit it as described above. Open `UnifiedLauncherSetup.exe` for the setup window. In Playnite set the custom startup executable to `UnifiedLauncher.exe` and use the following profile arguments:

```text
--gui-errors launch psx "{ImagePath}"
--gui-errors launch gc "{ImagePath}"
```
