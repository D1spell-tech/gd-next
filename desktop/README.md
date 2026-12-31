# GD Next desktop application

The native UI is written in Rust with eframe/egui. It calls a bundled `gdnext-core` executable, which is a PyInstaller build of the existing Python CLI. Parsing, ranking, local databases, and catalog behavior therefore remain in one implementation.

## Build locally

Build the Python sidecar from the repository root:

```bash
python -m pip install . pyinstaller
python -m PyInstaller --noconfirm --clean --onefile --name gdnext-core --paths src packaging/core_entry.py
```

Build the Rust UI:

```bash
cargo build --release --manifest-path desktop/Cargo.toml
```

Copy `dist/gdnext-core` (or `dist/gdnext-core.exe` on Windows) next to the `gd-next-ui` executable from `desktop/target/release`.

The self-contained Windows and Linux bundles are built by `.github/workflows/desktop.yml`.
