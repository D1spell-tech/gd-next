## Unreleased — Automatic updates

- Added an automatic stable-release check at startup, throttled to once every 24 hours, with a manual check in Settings.
- Added background update downloads and SHA-256 verification against the digest published in GitHub Release metadata.
- Added silent per-user Windows installer updates and Debian/Ubuntu package installation through PolicyKit.
- Added English and Russian strings plus version-parser tests for the updater.

## Unreleased — Onboarding, customization and localization

- Fixed Markdown code fences and inline-code rendering in the English and Russian README files.
- Added first-run GDDP catalog synchronization and a clear onboarding card; profile analysis now checks for the catalog before running.
- Added persistent language, light/dark theme, accent-color, and compact-layout settings.
- Added English and Russian UI dictionaries plus Crowdin-ready Spanish, French, German, Japanese, Korean, and Polish locales.
- Added the Crowdin configuration, GitHub Actions synchronization workflow, and contributor localization guide.

## 0.8.0 — Installer, full CLI GUI and diagnostics

- Added a per-user Windows Setup.exe installer with Start Menu shortcuts, optional desktop shortcut, and uninstall support.
- Added a Debian/Ubuntu amd64 package and a portable Linux x86_64 archive.
- Fixed hidden Windows sidecar execution with CREATE_NO_WINDOW; child output remains captured for UI status and diagnostics.
- Expanded the Rust GUI with local catalog browsing, recommendation-lane filtering, complete feedback CRUD, all GDDL sync options, cache audits, telemetry import/filtering, and Settings / Debug.
- Added a persistent opt-in debug log, sanitized diagnostic summary, clipboard copy, and report export.
- Added structured JSON output for feedback show/list and telemetry summary.
- Added exact direct .geode links for Geode Index submission.
- Reworked README badges and installation instructions.

## 0.7.0 — Native Rust GUI and Linux desktop support

- Added a native Rust/egui desktop application for Windows x86_64 and Linux x86_64.
- Bundled the established Python analysis core as a self-contained sidecar in desktop release archives.
- Kept save parsing, local data, catalog sync, feedback, and recommendation ranking in the tested Python core.
- Replaced the PySide6 launch path with the Rust desktop executable.

## 0.1.3 — Geode release matrix and index preparation

- Added a per-Geometry Dash version and operating-system compatibility table to the release notes.
- Updated the companion package version while preserving distinct Windows and Android64 builds.
- Added the Geode Index submission instructions and documented why immutable GitHub release assets must remain available.

## 0.1.2 — Multi-version Geode compatibility

- Added separate Windows x64 and Android 64-bit builds for Geometry Dash 2.2081 / Geode 5.11.2 and Geometry Dash 2.2091 / Geode 6.2.0.
- Added exact per-build Geode and Geometry Dash metadata to prevent installing a package for the wrong game version.
- Changed release packaging to retain all four compatibility variants and provide generic aliases for the current 2.2091 builds.
- Kept telemetry opt-in and local-only.

