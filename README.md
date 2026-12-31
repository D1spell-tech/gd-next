# GD Next

[![Desktop release](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fapi.github.com%2Frepos%2FD1spell-tech%2Fgd-next%2Freleases%2Ftags%2Fv0.8.0&query=%24.tag_name&label=desktop&logo=github)](https://github.com/D1spell-tech/gd-next/releases/tag/v0.8.0) [![CI](https://img.shields.io/github/actions/workflow/status/D1spell-tech/gd-next/tests.yml?branch=main&label=CI)](https://github.com/D1spell-tech/gd-next/actions/workflows/tests.yml) [![Desktop build](https://img.shields.io/github/actions/workflow/status/D1spell-tech/gd-next/desktop.yml?branch=main&label=desktop%20build)](https://github.com/D1spell-tech/gd-next/actions/workflows/desktop.yml) [![Downloads](https://img.shields.io/github/downloads/D1spell-tech/gd-next/v0.8.0/total?label=downloads&logo=github)](https://github.com/D1spell-tech/gd-next/releases/tag/v0.8.0) [![License](https://img.shields.io/github/license/D1spell-tech/gd-next?label=GPL-3.0-only)](LICENSE) [![Windows](https://img.shields.io/badge/Windows-x86__64-0078D6?logo=windows&logoColor=white)](#desktop-installers) [![Linux](https://img.shields.io/badge/Linux-x86__64-FCC624?logo=linux&logoColor=black)](#desktop-installers) [![Rust](https://img.shields.io/badge/Rust-egui-orange?logo=rust&logoColor=white)](desktop/) [![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](pyproject.toml) [![Geode mod](https://img.shields.io/badge/Geode%20mod-v0.1.2-7952B3?logo=github)](docs/GEODE_SUBMISSION.md)

**GD Next** is a cross-platform Geometry Dash profile analyzer and adaptive level recommender. A native Rust desktop interface runs on top of the established Python analysis core, combining a local game save with public progression catalogs, ratings, and community skill tags.

Version `0.8.0` ships a native Rust desktop application with Windows and Linux installers. The GUI uses the same Python core as the CLI, runs it as a hidden background process on Windows, and exposes profile analysis, recommendation ranking, catalog synchronization, cache audits, feedback management, and practice telemetry. End users do not need to install Python or Rust.

## Why this project exists

The goal is not to make another generic demon list. GD Next should answer:

> Given the levels I have actually completed, my current progress, and the skills I demonstrate, what should I play next — and why?

The recommender has three lanes:

- **Comfort** — achievable levels around the player's demonstrated range.
- **Stretch** — levels that add a manageable new difficulty or skill demand.
- **Reach** — ambitious goals, not random difficulty spikes.

## Current prototype

- Reads Windows `CCGameManager.dat` without modifying it.
- Decrypts the Windows save format (XOR `0x0B` → URL-safe Base64 → GZip → XML).
- Extracts online level completions (`GS_completed`, `c_<levelID>`), official completions, best percentages (`GS_7`), and selected profile statistics (`GS_value`).
- Reads `GLM_03` online-level records to identify already-played levels and import their per-level attempt totals plus normal/practice best percentages.
- Downloads and caches the public GDDP `main-list.json` and `skill-badges.json` files.
- Enriches the 385 unique main-tier GDDP level IDs with GDDL v4 difficulty ratings, rating counts, names (when returned by the API), and community skill-tag votes.
- Rate-limits GDDL requests to one every 0.75 seconds (80 requests/minute), below its published base limit of 100 requests/minute.
- Saves the GDDL cache atomically after every level. Interrupted syncs resume by skipping fresh cache entries; records older than 14 days are refreshed by default.
- With `--include-completed`, syncs completed levels first, then prioritizes the current GDDP tier and the next two tiers before the remaining catalog.
- With `--include-discovery`, searches GDDL's public rated solo-level catalog by popularity, stores a resumable bounded sample (250 IDs by default), and considers candidates outside GDDP in all three personalized lanes. When enough GDDP candidates are eligible, each five-item lane retains at least three GDDP recommendations and uses up to two Discovery recommendations.
- `gdnext verify-cache` reports unique GDDP cache completeness and the available/rated/tagged coverage of Comfort, Stretch, and Reach.
- Stores per-level player feedback in local SQLite: played/completed status, difficulty, preference, notes, and manual ranking adjustments.
- Partial feedback updates preserve other fields; feedback can be shown, listed, or cleared through the CLI.
- Merges manual played/completed marks into the in-memory profile without modifying the Geometry Dash save; disliked levels are excluded from recommendations.
- Provides a native Rust/egui desktop UI for profile overview, Finish First / Comfort / Stretch / Reach recommendations, feedback actions, attempt-history import, and catalog synchronization.
- Builds per-skill estimates from the GDDL ratings of completed levels and their normalized community tag-vote shares. Sparse skill evidence is shrunk toward the player's overall rating.
- Ranks **Comfort**, **Stretch**, and **Reach** candidates by the gap between each candidate's GDDL rating and the player's estimated ability in the candidate's tagged skill mix.
- Summarizes normal-mode full-run repeatability from the latest 5–20 retained runs per online level; practice, abandoned attempts, and checkpoint starts are excluded.
- Adds cross-level practice themes only when the same dominant community GDDL tag is seen across at least three distinct online levels with repeated normal-mode death hotspots; these tags are context, not a diagnosis of a player's mechanics.
- Explains the score and exposes a low/medium/high skill-match confidence label.
- Processes the save, derived profile, and recommendations on the user's device. Internet access is used to retrieve public catalogs and ratings; downloaded metadata is cached.

Personalized rankings replace the GDDP baseline only after at least 8 completed levels have GDDL ratings, at least 6 of those have skill tags, and at least 3 distinct skills are represented. Until then, the app keeps the GDDP tier recommendations as the primary result and labels skill estimates provisional.

**Interpretation caveat:** GDDL tag votes describe the community's view of what a level tests; they are not direct measurements of a player's mechanics. GD Next therefore labels its profile as an estimate, reports evidence coverage, and shrinks estimates with little evidence toward the overall completed-level rating. The progression baseline still uses the current and upcoming GDDP tiers. A separate bounded sample of popular rated GDDL demons outside those curated tiers broadens the candidate pool without replacing GDDP when enough curated candidates are eligible; the sample does not attempt to download the entire GDDL database.

The save contains per-level attempt totals and best percentages, but not the full sequence of attempts or exact death positions. Fine-grained practice analytics would require an optional Geode telemetry mod or manual feedback inside GD Next.

## Requirements

- Windows Geometry Dash save file (Windows save format is supported first).
- Python 3.11 or newer.
- Internet access for the initial catalog sync and metadata refresh. Once the relevant data is cached, profile analysis can run without a network connection.

## Install for development

Use the Python interpreter already available on PATH. The Python Launcher (`py`) may not have a specific version registered even when `python` itself works (for example, a Scoop-managed install).

```powershell
python --version
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
```

## First run

Download the curated progression catalog:

```powershell
gdnext sync-catalog
```

Enrich the GDDP levels with GDDL ratings and skill tags:

```powershell
gdnext sync-gddl
```

The default sync targets the curated GDDP level IDs and writes progress to `data/gddl-levels.json`. To also fetch GDDL data for your completed online levels from the local save, run:

```powershell
gdnext sync-gddl --include-completed
```

This option reads the save locally and does not upload it. Completed-level IDs are fetched first, followed by candidates in the current GDDP tier and the next two tiers. This makes limited batches reach active Comfort / Stretch / Reach candidates sooner. Remaining catalog entries then follow in GDDP order. For a smaller batch, use `gdnext sync-gddl --include-completed --limit 25`; run it again to continue. Use `--force` to refresh every cached record, or `--max-age-days 30` to change the normal cache lifetime.

To broaden the candidate pool beyond GDDP, opt in to a popularity-sorted sample of rated GDDL solo demons:

```powershell
gdnext sync-gddl --include-discovery --discovery-limit 250 --limit 25
```

The discovery list is a bounded sample, not a full download of GDDL. Its IDs are stored in `data/gddl-discovery.json`; rerunning the command resumes discovery and metadata sync. Increase `--discovery-limit` to sample more levels, or use `--refresh-discovery` to restart the search. Discovered candidates are ranked alongside GDDP candidates in Comfort / Stretch / Reach.

Check exact catalog and lane coverage at any time:

```powershell
gdnext verify-cache
```

Analyze the default Windows save location:

```powershell
gdnext analyze
```

Or pass a copied save file explicitly:

```powershell
gdnext analyze "C:\Users\you\AppData\Local\GeometryDash\CCGameManager.dat"
```

Machine-readable output:

```powershell
gdnext analyze --json
```

### Desktop installers

Download the installer for your operating system from the [GD Next v0.8.0 release](https://github.com/D1spell-tech/gd-next/releases/tag/v0.8.0):

| Operating system | Architecture | Installer |
|---|---|---|
| Windows | x86_64 | `GD-Next-Setup-0.8.0.exe` |
| Debian / Ubuntu | amd64 | `GD-Next_0.8.0_amd64.deb` |
| Linux portable | x86_64 | `GD-Next-0.8.0-linux-x86_64.tar.gz` |

On Windows, run the setup executable. It installs per-user, creates a Start Menu shortcut, optionally creates a desktop shortcut, and registers an uninstaller. It does not need administrator rights.

On Debian or Ubuntu, install the package with:

```bash
sudo apt install ./GD-Next_0.8.0_amd64.deb
```

The portable Linux archive can be extracted anywhere; launch `./gd-next-ui` and keep `gdnext-core` beside it. Linux requires the system X11/Wayland, XKB, OpenGL/EGL and D-Bus runtime libraries.

The Rust GUI uses the same Python core as the CLI. It starts the public GDDP catalog download automatically on first launch, so profile analysis no longer fails simply because `main-list.json` is missing. Operations run in the background without opening Python console windows. The interface includes profile analysis, recommendations, catalog search, synchronization, cache checks, feedback, and practice history.

In **Settings → Appearance & language**, choose English or Russian, dark or light mode, one of five accent colors, and compact spacing. Spanish, French, German, Japanese, Korean, and Polish are available as Crowdin translation targets; until approved translations are imported, untranslated strings fall back to English. See [the localization guide](docs/LOCALIZATION.md) for the Crowdin workflow.

GD Next checks the latest stable GitHub Release automatically at most once every 24 hours. You can also use **Settings → Software updates → Check for updates**. Before installing, the app downloads the platform-specific package and verifies its SHA-256 digest against the GitHub release metadata. Windows runs the per-user setup installer silently; Debian/Ubuntu starts the system package installer through `pkexec` and asks for authorization. Portable Linux builds are not modified by the system-package updater: download the latest `GD-Next-<version>-linux-x86_64.tar.gz` archive from the release page and replace the old extracted folder manually. The updater intentionally does not install a separate system `.deb` package over a portable copy.

The links above are the latest tagged installers (v0.8.0). The updater is included in the next desktop release; the existing v0.8.0 installer cannot update itself because it predates this feature.

The Python core remains separately installable for scripting and terminal workflows. `gdnext gui` launches the Rust executable when it is available beside the CLI or on `PATH`.

### Importing practice history

GD Next can import a local Practice Coach v1 `saved.json` export into its own SQLite archive.

```powershell
gdnext telemetry import "C:\path\to\saved.json"
gdnext telemetry summary
gdnext telemetry summary --level-id 123456
```

The importer preserves lifetime counters and retained attempt records, distinguishing deaths, completions, manual abandons/restarts, and practice-mode attempts. Re-importing the same file is safe and does not duplicate records. The desktop UI includes a Practice data tab with attempt counts and preliminary death-hotspot intervals.

Attempt history stays on the device in `data/telemetry.sqlite3`. The source export and Geometry Dash save are read-only. Practice-only clears do not count as level completions; a retained normal-mode clear can update the local profile. No telemetry is sent over the network.

### Player feedback

Mark a level as played or completed:

```powershell
gdnext feedback set 123456 --status played
gdnext feedback set 123456 --status completed
```

Add difficulty and preference feedback:

```powershell
gdnext feedback set 123456 --difficulty too-hard --preference liked
gdnext feedback set 123456 --preference disliked
gdnext feedback set 123456 --adjustment 8 --note "show similar levels higher"
```

Inspect or remove feedback:

```powershell
gdnext feedback show 123456
gdnext feedback list
gdnext feedback clear 123456
```

Difficulty values are `too-easy`, `about-right`, and `too-hard`; preferences are `liked` and `disliked`. Manual ranking adjustments are integers from -25 to +25. Disliked levels are excluded, liked levels receive a small bonus, and explicit adjustments are added directly. Difficulty feedback nudges estimated skill fit by at most 0.5 GDDL rating points and is shrunk toward zero with sparse evidence.

The analyzer only reads the save. It does not write to the Geometry Dash directory.

## Related existing functionality

GDDL already offers a save-file importer on its submission settings page. The browser parses the save locally and previews played levels; only after the user clicks Import are level IDs, percentages, and attempt counts sent to GDDL. GD Next has a different goal: a desktop client that combines local player data with public catalogs and keeps the personal profile on the user's device.

## Data sources

- [GDDP mod database](https://github.com/Minemaker0430/gddp-mod-database) — tier order, tier requirements, level IDs, and skill-badge vocabulary.
- [GDDL API documentation](https://gdladder.com/api/docs) — source for public demon metadata and community skill tags. The published base limit is 100 requests per minute. GD Next targets the v4 `/api/levels/{id}` and `/tags` routes used by the [official Geode integration](https://github.com/B1rtek/Geode-GDDLIntegration/blob/master/src/Values.h). The discovery client follows its [public search implementation](https://github.com/B1rtek/Geode-GDDLIntegration/blob/master/src/objects/SearchObject.cpp). Its [tag parser](https://github.com/B1rtek/Geode-GDDLIntegration/blob/master/src/objects/Skillsets.cpp) confirms the v4 `tagId` + `ReactCount` fields.
- [AREDL API](https://api.aredl.net/v2/docs) — planned specialist source for extreme demons.
- [GD Docs: save encryption](https://github.com/gd-programming/gd.docs/blob/main/docs/topics/localfiles_encrypt_decrypt.md) and [game-save fields](https://boomlings.dev/resources/client/gamesave/GS_Value) — save parsing references.

The project intentionally does not depend on the GDBrowser proxy for core data. Its own API documentation warns that it is slow/unreliable and may be removed.

## Roadmap

### 0.1 — Save import and baseline progression

- [x] Windows save decryption and XML parsing
- [x] Read completed online/official levels, played-level records, attempts, and best progress
- [x] Sync GDDP main progression catalog
- [x] Transparent Finish / Comfort / Stretch / Reach baseline
- [x] Parser and recommender tests

### 0.2 — GDDL metadata and skill profile

- [x] GDDL v4 client with caching, throttling, retries, and response validation
- [x] Resolve GDDL rating metadata and community skill-tag votes for GDDP level IDs
- [x] Build a weighted skill profile from completed levels
- [x] Shrink sparse per-skill evidence toward the overall completed-level rating
- [x] Add match confidence and explain every personalized recommendation
- [x] Verify GDDL v4 against live responses on Windows and analyze a real local save
- [x] Enrich the skill profile with completed-level IDs outside the curated GDDP list
- [x] Require minimum evidence before using personalized rankings
- [ ] Verify the full 385-level cache and recommendations across all three lanes with `gdnext verify-cache`
- [x] Add a bounded GDDL discovery pool outside the curated GDDP tiers

### 0.3 — Personal feedback

- [x] Mark a recommendation as played, completed, too easy, too hard, or disliked
- [x] Store user feedback in local SQLite
- [x] Re-rank candidates using feedback
- [x] Preserve manual overrides and exclusions

### 0.4 / 0.8 — Desktop interface

- [x] First PySide6 GUI prototype on top of the Python core
- [x] Native Rust/egui GUI with Windows and Linux installers
- [x] Profile overview and Finish First / Comfort / Stretch / Reach recommendation cards
- [x] Search the local level catalog and filter by source
- [x] Copy level IDs, record feedback, add notes, and adjust ranking manually
- [x] Open verified GDDL level pages for cached records
- [x] Import a Geode / Practice Coach attempt-history export locally

## Optional Geode companion

A separate mod lives in `geode-companion/`. It does not collect or write anything until the player explicitly enables `Enable attempt telemetry` in the mod settings. Collection is off by default. The companion writes attempt records to its own Geode `saved.json`, which can then be imported:

The published companion now has separate builds for **Geometry Dash 2.2081 / Geode 5.11.2** and **Geometry Dash 2.2091 / Geode 6.2.0**, on Windows x64 and Android 64-bit. Select the asset matching both your game version and platform.

```powershell
gdnext telemetry import "C:\path\to\saved.json"
```

The mod does not read or modify `CCGameManager.dat`, makes no network requests, and never uploads attempt history. Turning off the main setting stops new collection. Previously recorded data remains in the mod's own save file until removed through Geode's mod-data controls.

**Direct Geode Index package link — Windows, Geometry Dash 2.2091 / Geode 6.2.0:**

`https://github.com/D1spell-tech/gd-next/releases/download/gdnext-telemetry-v0.1.2/gdnext-telemetry-win-gd2091.geode`

Paste that direct URL into the Geode website's **Submit a new mod** form. Other platform/version combinations and their direct links are listed in [the Geode submission guide](docs/GEODE_SUBMISSION.md). The mod is not yet listed in the index. Keep all versioned files in GitHub Releases: the index downloads and checksums the files, so do not replace or delete an already submitted asset.

### 0.5 — Optional telemetry companion

- [x] Import Practice Coach v1 `saved.json` into a separate local SQLite archive
- [x] Idempotently preserve retained attempts, deaths, completions, and abandons
- [x] Add a Practice data tab with preliminary death-hotspot intervals
- [x] Build an optional Geode companion that emits the compatible documented JSON contract; Windows and Android 64-bit CI builds pass
- [x] Require explicit opt-in inside the mod before collection; telemetry is disabled by default
- [x] No gameplay changes and no reads/writes to `CCGameManager.dat`

### 0.6 — Adaptive attempt-aware recommendations

- [x] Use normal-mode best progress in Finish First; practice-only progress does not advance progression.
- [x] Surface repeated normal-mode death zones only after at least 3 reaches and 2 deaths in a 5% interval.
- [x] Add a normal-mode repeatability score based on the interquartile spread of at least five retained full-run attempts.
- [x] Add cross-level practice themes only when repeated hotspots occur on at least three different levels sharing the same dominant community tag.
- [x] Keep repeatability separate from skill, and community level tags separate from claims about the mechanic at a specific section.

## Development

Run tests:

```powershell
python -m pip install -e ".[dev]"
python -m pytest
```

## Privacy

GD Next is designed as a connected desktop client, not a hosted web service. It contacts GitHub's raw-content host when you run `sync-catalog` and `gdladder.com` when you run `sync-gddl`. By default, GDDL lookups cover the public GDDP candidate IDs. The opt-in `--include-completed` option sends individual completed level IDs as GDDL metadata lookups and prioritizes public GDDP candidates in the current and next two tiers. The separate `--include-discovery` option makes generic public GDDL search requests for popular rated solo demons; it does not read or send the local save. The GDDL service can observe requested IDs, but never receives the save file, username, attempt totals, derived skill profile, or recommendations. The `data/` directory is ignored by Git. The SQLite feedback database (`data/feedback.sqlite3`) and attempt-history archive (`data/telemetry.sqlite3`) stay on the device and are never sent over the network. Importing `saved.json` is an explicit user action; the source file is read-only and is not uploaded. Do not commit save files, exported profile data, API keys, or personal telemetry.

The current save-import workflow does not require Geometry Dash account credentials or an OAuth login. Private player data stays on the device; only public catalog lookups and the explicitly requested completed-level ID lookups use the network.

## License

[GNU General Public License v3.0 only](LICENSE) (GPL-3.0-only). Geometry Dash and all associated game assets and names belong to their respective owners.
