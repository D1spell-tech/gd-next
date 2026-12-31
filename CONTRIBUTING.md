# Contributing to GD Next

Thank you for considering a contribution.

## Project layout

- `src/gdnext/` contains the Python analysis core and CLI.
- `desktop/` contains the native Rust/egui desktop interface.
- `geode-companion/` contains the optional Geode telemetry mod.
- `tests/` contains Python regression tests.

The Rust UI is a presentation layer. Do not reimplement save parsing, recommendation ranking, feedback storage, or telemetry import in Rust; call the Python core through its CLI/JSON interface instead.

## Development setup

Python 3.11 or newer:

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev]"
python -m pytest -q
```

On Windows PowerShell, activate with `.\.venv\Scripts\Activate.ps1`.

Rust desktop application:

```bash
cargo test --manifest-path desktop/Cargo.toml
cargo build --release --manifest-path desktop/Cargo.toml
```

Linux builds require the standard X11/Wayland, XKB, OpenGL/EGL and D-Bus development libraries used by eframe and the XDG desktop portal. The desktop release workflow installs these on its Ubuntu runner.

Geode companion builds are handled by `.github/workflows/geode-companion.yml`. Do not broaden the Geometry Dash / Geode compatibility metadata unless the matching SDK bindings and CI builds are available.

## Contribution expectations

- Keep changes focused and explain user-visible behavior.
- Add or update tests for changes to Python parsing, ranking, persistence, CLI output, or Rust-to-core integration.
- Run the Python tests and Rust build checks relevant to the change.
- Do not commit `CCGameManager.dat`, profile exports, telemetry databases, `data/`, API tokens, or other private data.
- Keep generated release packages out of source commits; CI creates them.
- Preserve the read-only save-file contract and explicit opt-in for Geode telemetry.

## Licensing

Contributions to this repository are distributed under **GNU GPL-3.0-only**. By submitting a contribution, you agree that it may be distributed under that license. Do not add code or assets whose license is incompatible with GPL-3.0-only.
