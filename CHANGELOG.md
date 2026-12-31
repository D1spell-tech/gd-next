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

