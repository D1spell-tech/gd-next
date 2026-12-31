# GD Next Telemetry — Geode companion

This is an optional Geode mod for GD Next. It records attempt-level information locally and writes it into the mod's own Geode save data.

## Consent and privacy

**Collection is disabled by default.** No attempt telemetry is collected or written until the player explicitly enables **Enable attempt telemetry** in the mod settings.

When enabled, the mod records:
- level ID, level type, and level name;
- run start percentage and furthest/end percentage;
- outcome: death, completion, or manual abandon/restart;
- whether the run was in practice mode;
- attempt index and local timestamp.

The companion does not read or modify `CCGameManager.dat`, does not collect player names, account identifiers, IP addresses, device identifiers, or network activity, and makes no network requests. It does not change gameplay. Only classic-mode levels are recorded; platformer levels are skipped because this schema represents progress as percentages.

The **Include practice-mode attempts** setting is enabled by default, but only has an effect after the main telemetry consent is enabled. Disabling the main consent stops further recording. Previously recorded local data remains in the mod's saved data until the player removes it through Geode's mod data controls.

## Import into GD Next

After enabling telemetry and playing levels, locate this mod's Geode save file:

```text
Geode save directory / d1spell.gdnext-telemetry / saved.json
```

Then import it in GD Next:

```powershell
gdnext telemetry import "C:\path\to\saved.json"
gdnext telemetry summary
gdnext analyze
```

The save file contains the Geode wrapper key `stats`; GD Next supports that wrapper as well as a direct schema-v1 export. Re-imports are idempotent.

## Build

The companion targets Geometry Dash **2.2081** on Windows and Android 64-bit and is built with the official **Geode 5.11.2 SDK**. The repository workflow builds both packages against this SDK; the mod is not declared compatible with 2.2091.

For a local build, install the Geode CLI/SDK for the target platform and run the standard CMake configure/build commands from this directory:

```powershell
cmake -B build -G Ninja -DCMAKE_BUILD_TYPE=Release
cmake --build build --parallel
```

The Geode CLI must have installed the matching SDK and configured `GEODE_SDK` in the environment. The local CMake configure may need the target-specific preset supplied by your CLI installation.


## License

This companion is licensed under **GNU General Public License v3.0 only (GPL-3.0-only)**. See the repository-root `LICENSE` file.

## Downloads

Prebuilt packages are attached to the [latest GD Next Telemetry release](https://github.com/D1spell-tech/gd-next/releases/latest):

- [Windows x64](https://github.com/D1spell-tech/gd-next/releases/latest/download/gdnext-telemetry-windows.geode)
- [Android 64-bit](https://github.com/D1spell-tech/gd-next/releases/latest/download/gdnext-telemetry-android64.geode)

Download the matching package and install it through Geode's file-install flow. Collection remains disabled until `Enable attempt telemetry` is explicitly enabled in the mod settings.
