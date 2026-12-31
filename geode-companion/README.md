# GD Next Telemetry — Geode companion

This is an optional Geode mod for GD Next. It records attempt-level information locally and writes it into the mod's own Geode save data.

## Supported versions

The release workflow builds separate packages for each supported Geometry Dash / Geode combination:

| Geometry Dash | Geode SDK | Windows x64 | Android 64-bit |
|---|---|---|---|
| 2.2081 | 5.11.2 | Supported | Supported |
| 2.2091 | 6.2.0 | Supported | Supported |

Do not install a package for a different game version. Geode's version metadata is exact, and the SDK/API differs between major Geode generations. New game/Geode versions are added only after the matching Windows and Android builds pass CI. This is a maintained compatibility matrix, not a promise that every historical or future version works.

**Linux:** there is no native Linux Geometry Dash build supported by the current official Geode toolchain, so this mod does not ship a Linux target. Geode's Linux development guide describes cross-compiling Windows mods for the Windows game running through Wine. On Linux/Wine, use the Windows x64 package only when the game and Geode installation are the Windows build inside that Wine prefix.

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

The CI workflow builds four packages independently: Windows x64 and Android 64-bit for both supported game versions. Each job writes exact `gd` and `geode` metadata before building against the corresponding official SDK.

## License

This companion is licensed under **GNU General Public License v3.0 only (GPL-3.0-only)**. See the repository-root `LICENSE` file.

## Downloads

Open the [latest GD Next Telemetry release](https://github.com/D1spell-tech/gd-next/releases?q=gdnext-telemetry) and select the package matching your platform and Geometry Dash version:

- `gdnext-telemetry-win-gd2081.geode` — Windows, GD 2.2081 / Geode 5.11.2
- `gdnext-telemetry-android64-gd2081.geode` — Android 64-bit, GD 2.2081 / Geode 5.11.2
- `gdnext-telemetry-win-gd2091.geode` — Windows, GD 2.2091 / Geode 6.2.0
- `gdnext-telemetry-android64-gd2091.geode` — Android 64-bit, GD 2.2091 / Geode 6.2.0

The generic `gdnext-telemetry-windows.geode` and `gdnext-telemetry-android64.geode` assets point to the 2.2091 builds. Collection remains disabled until `Enable attempt telemetry` is explicitly enabled in the mod settings.

## Geode Index

The mod source and versioned packages are prepared for submission. The actual index entry requires the maintainer to sign in on the [Geode website](https://geode-sdk.org/), submit a direct `.geode` download URL from an immutable GitHub release, and wait for approval. Do not delete or replace the release assets after submission: Geode checksums the downloaded package. See [`docs/GEODE_SUBMISSION.md`](../docs/GEODE_SUBMISSION.md) for the submission steps.
